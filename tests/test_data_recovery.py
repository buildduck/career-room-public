"""Synthetic-only missing-store recovery and non-destructive profile backup restore."""
import io
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import importers
import update_guard
from server import CareerApp, WORK_STYLE_FIELDS
from store import Store

ROOT = Path(__file__).resolve().parents[1]
PROFILE_FIELDS = ('name', 'role', 'location', 'preferences', 'resume') + WORK_STYLE_FIELDS


class StartupCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='careerroom-startup-cleanup-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.real_connect = sqlite3.connect
        self.connections, self.leases, self.lease_streams, self.pools = [], [], [], []
        real_file_lock = update_guard.file_lock

        @contextmanager
        def track_lock(path, *args, **kwargs):
            with real_file_lock(path, *args, **kwargs) as stream:
                if Path(path).parent.name == 'leases':
                    self.lease_streams.append(stream)
                yield stream

        # Both real OS-lock registries stay within this synthetic directory.
        self.enterContext(patch('release_info.installation_root', return_value=self.root / 'installation'))
        self.enterContext(patch('update_guard.install_registry', return_value=self.root / 'installation-locks'))
        self.enterContext(patch('update_guard.file_lock', side_effect=track_lock))
        self.enterContext(patch('store.RuntimeLease', side_effect=self.track_lease))
        self.connect_mock = self.enterContext(patch('store.sqlite3.connect', side_effect=self.track_connection))

    def track_connection(self, *args, **kwargs):
        connection = self.real_connect(*args, **kwargs)
        self.connections.append(connection)
        self.addCleanup(sqlite3.Connection.close, connection)
        return connection

    def track_lease(self, *args, **kwargs):
        lease = update_guard.RuntimeLease(*args, **kwargs)
        self.leases.append(lease)
        self.addCleanup(lease.close)
        return lease

    def track_pool(self, *args, **kwargs):
        pool = ThreadPoolExecutor(*args, **kwargs)
        self.pools.append(pool)
        self.addCleanup(pool.shutdown, wait=True)
        return pool

    def seed(self, task_json='{}'):
        data = self.root / 'data'
        data.mkdir()
        with closing(self.real_connect(data / 'career.sqlite3')) as db, db:
            db.execute('CREATE TABLE records(kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id))')
            db.execute('INSERT INTO records VALUES(?,?,?)', ('tasks', 'synthetic', task_json))
        (data / 'original.txt').write_text('Synthetic original; retain on startup failure', encoding='utf-8')
        return data

    def assert_resources_closed(self):
        self.assertTrue(self.connections)
        for connection in self.connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute('SELECT 1')
        self.assertTrue(self.leases)
        self.assertEqual(len(self.lease_streams), 2 * len(self.leases))
        for lease in self.leases:
            self.assertEqual(lease.contexts, [])
        for stream in self.lease_streams:
            self.assertTrue(stream.closed)
        for pool in self.pools:
            with self.assertRaises(RuntimeError):
                pool.submit(lambda: None)

    def assert_original_retained(self, data, task_json='{}'):
        with closing(self.real_connect((data / 'career.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)) as db:
            self.assertEqual(db.execute('SELECT data FROM records WHERE id=?', ('synthetic',)).fetchone(), (task_json,))
        self.assertEqual((data / 'original.txt').read_text(encoding='utf-8'),
                         'Synthetic original; retain on startup failure')

    def test_store_recovery_failure_closes_actual_connections_and_both_leases(self):
        data = self.seed('{')
        with self.assertRaises(json.JSONDecodeError) as caught:
            Store(data, create=False)
        self.assertEqual(caught.exception.doc, '{')
        self.assertEqual(len(self.connections), 2)  # Read-only probe and runtime connection.
        self.assert_resources_closed()
        self.assert_original_retained(data, '{')

    def test_probe_operational_error_preserves_cause_and_original(self):
        data = self.seed()
        failure = sqlite3.OperationalError('database is locked')
        with patch('store.sqlite3.connect', side_effect=failure):
            with self.assertRaises(ValueError) as caught:
                Store(data, create=False)
        self.assertIn('database is locked', str(caught.exception))
        self.assertNotIn('자료 저장소가 아닙니다', str(caught.exception))
        self.assertIs(caught.exception.__cause__, failure)
        self.assertFalse(self.leases)
        self.assert_original_retained(data)

    def test_store_connect_failure_closes_acquired_lease_and_keeps_exception(self):
        data = self.seed()
        failure = sqlite3.OperationalError('Synthetic runtime connection failure')

        def connect(*args, **kwargs):
            if kwargs.get('check_same_thread') is False:
                raise failure
            return self.track_connection(*args, **kwargs)

        self.connect_mock.side_effect = connect
        with self.assertRaises(sqlite3.OperationalError) as caught:
            Store(data, create=False)
        self.assertIs(caught.exception, failure)
        self.assertEqual(len(self.connections), 1)
        self.assert_resources_closed()
        self.assert_original_retained(data)

    def test_store_close_error_does_not_replace_recovery_error_or_skip_lease(self):
        class CloseErrorConnection(sqlite3.Connection):
            def close(self):
                super().close()
                raise OSError('Synthetic close failure after closing SQLite')

        def connect(*args, **kwargs):
            if kwargs.get('check_same_thread') is False:
                kwargs['factory'] = CloseErrorConnection
            return self.track_connection(*args, **kwargs)

        data = self.seed('{')
        self.connect_mock.side_effect = connect
        with self.assertRaises(json.JSONDecodeError) as caught:
            Store(data, create=False)
        self.assertEqual(caught.exception.doc, '{')
        self.assert_resources_closed()
        self.assert_original_retained(data, '{')

    def test_app_workspace_failure_closes_store_and_preserves_original_error(self):
        data = self.seed()
        failure = ValueError('Synthetic Workspace.ensure failure')
        with patch('server.Workspace.ensure', side_effect=failure):
            with self.assertRaises(ValueError) as caught:
                CareerApp(data)
        self.assertIs(caught.exception, failure)
        self.assert_resources_closed()
        self.assert_original_retained(data)

    def test_app_second_pool_failure_closes_first_pool_and_store(self):
        data = self.seed()
        failure = RuntimeError('Synthetic second pool construction failure')

        def create_pool(*args, **kwargs):
            if self.pools:
                raise failure
            return self.track_pool(*args, **kwargs)

        with patch('server.ThreadPoolExecutor', side_effect=create_pool):
            with self.assertRaises(RuntimeError) as caught:
                CareerApp(data)
        self.assertIs(caught.exception, failure)
        self.assertEqual(len(self.pools), 1)
        self.assert_resources_closed()
        self.assert_original_retained(data)

    def test_app_late_interrupt_closes_both_pools_even_when_one_cleanup_raises(self):
        data = self.seed()
        failure = KeyboardInterrupt('Synthetic interruption after pool creation')

        def create_pool(*args, **kwargs):
            pool = self.track_pool(*args, **kwargs)
            if len(self.pools) == 2:
                shutdown = pool.shutdown

                def close_then_fail(*args, **kwargs):
                    shutdown(*args, **kwargs)
                    raise OSError('Synthetic pool shutdown failure')

                pool.shutdown = close_then_fail
            return pool

        with patch('server.ThreadPoolExecutor', side_effect=create_pool), \
                patch('server.threading.Thread', side_effect=failure):
            with self.assertRaises(KeyboardInterrupt) as caught:
                CareerApp(data)
        self.assertIs(caught.exception, failure)
        self.assertEqual(len(self.pools), 2)
        self.assert_resources_closed()
        self.assert_original_retained(data)


class DataRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='careerroom-recovery-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def app(self, data):
        app = CareerApp(data)
        self.addCleanup(app.close)
        return app

    def files(self, root):
        return {p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob('*') if p.is_file() and not p.is_symlink()}

    def test_new_absent_and_empty_data_folders_are_allowed(self):
        for exists in (False, True):
            with self.subTest(exists=exists):
                data = self.root / str(exists) / 'data'
                if exists:
                    data.mkdir(parents=True)
                app = self.app(data)
                self.assertTrue((data / 'career.sqlite3').is_file())
                self.assertEqual(app.store.list('memories'), [])

    def test_first_gui_lock_does_not_block_initial_database(self):
        owner = self.root / 'gui'; owner.mkdir()
        (owner / 'instance.lock').write_bytes(b'0')
        app = self.app(owner / 'data')
        self.assertEqual(app.store.profile()['revision'], 0)
        self.assertEqual((owner / 'instance.lock').read_bytes(), b'0')

    def test_operational_traces_never_seed_a_replacement_database(self):
        traces = ('career-project.json', 'career.sqlite3-wal', 'career.sqlite3-shm',
                  'career.sqlite3-journal', 'credentials.json', 'codex-inbox/pending.json',
                  '커리어룸/.personal-assistant-workspace', '커리어룸/.career-room-project.json',
                  '나의 비서/.personal-assistant-workspace', '나의 비서/지원기록/kept.md',
                  'unknown-original.md')
        for index, trace in enumerate(traces):
            with self.subTest(trace=trace):
                data = self.root / ('trace-' + str(index))
                original = data / trace
                original.parent.mkdir(parents=True)
                original.write_bytes(b'synthetic original; do not replace')
                before = self.files(data)
                with self.assertRaisesRegex(ValueError, '빈 DB'):
                    CareerApp(data)
                self.assertEqual(self.files(data), before)
                self.assertFalse((data / 'career.sqlite3').exists())

    def test_gui_owner_markers_block_missing_and_empty_data_folders(self):
        for marker in ('launcher.json', 'instance.json'):
            for exists in (False, True):
                with self.subTest(marker=marker, exists=exists):
                    owner = self.root / (marker + '-' + str(exists)); owner.mkdir()
                    (owner / marker).write_bytes(b'synthetic prior-use marker')
                    data = owner / 'data'
                    if exists:
                        data.mkdir()
                    before = self.files(owner)
                    with self.assertRaisesRegex(ValueError, '빈 DB'):
                        CareerApp(data)
                    self.assertEqual(self.files(owner), before)
                    self.assertEqual(data.exists(), exists)

    def test_skill_owner_markers_survive_a_moved_entire_data_folder(self):
        for marker in ('.personal-assistant-workspace', '.career-room-project.json'):
            with self.subTest(marker=marker):
                project = self.root / marker; project.mkdir()
                (project / marker).write_bytes(b'synthetic project marker')
                data = project / '.career-room' / 'data'
                with self.assertRaisesRegex(ValueError, '빈 DB'):
                    CareerApp(data)
                self.assertFalse(data.exists())
                self.assertEqual((project / marker).read_bytes(), b'synthetic project marker')

    def test_broken_project_pointer_is_prior_use_without_following_it(self):
        data = self.root / 'broken'; data.mkdir()
        pointer = data / 'career-project.json'
        pointer.symlink_to(self.root / 'missing-synthetic-project')
        with self.assertRaisesRegex(ValueError, '빈 DB'):
            CareerApp(data)
        self.assertTrue(pointer.is_symlink())
        self.assertFalse((data / 'career.sqlite3').exists())

    def test_existing_db_is_opened_without_creation_and_original_data_remains(self):
        data = self.root / 'existing'
        store = Store(data, recover=False)
        memory = store.save_memory(dict(content='Synthetic original memory', kind='fact', scope='shared'))
        store.close()
        with patch('server.Store', wraps=Store) as factory:
            app = self.app(data)
        self.assertFalse(factory.call_args.kwargs['create'])
        self.assertEqual(app.store.get('memories', memory['id'])['content'], 'Synthetic original memory')

    def test_moved_db_failure_preserves_original_then_reconnects_after_recovery(self):
        data = self.root / 'moved'
        original_app = CareerApp(data)
        memory = original_app.store.save_memory(dict(content='Synthetic recoverable memory', kind='fact', scope='personal'))
        original_app.close()
        database = data / 'career.sqlite3'
        moved = self.root / 'original.sqlite3'; database.rename(moved)
        before, raw = self.files(data), moved.read_bytes()
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                with self.assertRaisesRegex(ValueError, '빈 DB'):
                    CareerApp(data)
                self.assertFalse(database.exists())
                self.assertEqual(self.files(data), before)
                self.assertEqual(moved.read_bytes(), raw)
        moved.rename(database)
        recovered = self.app(data)
        self.assertEqual(recovered.store.get('memories', memory['id'])['content'], 'Synthetic recoverable memory')
        self.assertEqual(len(recovered.store.list('memories')), 1)

    def test_invalid_existing_database_is_not_initialized_or_overwritten(self):
        data = self.root / 'invalid'; data.mkdir()
        database = data / 'career.sqlite3'; database.write_bytes(b'')
        with self.assertRaisesRegex(ValueError, '자료 저장소'):
            CareerApp(data)
        self.assertEqual(database.read_bytes(), b'')
        self.assertEqual(set(p.name for p in data.iterdir()), {'career.sqlite3'})

    def test_actual_first_skill_setup_then_gui_reuses_the_same_database(self):
        project = self.root / 'skill-project'
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/career-room/scripts/career_room.py'),
                                 'setup', '--project', str(project)],
                                text=True, encoding='utf-8', capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        info = json.loads(result.stdout)
        app = self.app(Path(info['data_dir']))
        self.assertEqual(app.workspace.path, project.resolve())
        self.assertEqual(app.store.profile()['revision'], 0)


class ProfileRestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='careerroom-profile-restore-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = CareerApp(self.root / 'target')
        self.addCleanup(self.app.close)

    def backup(self, fields):
        store = Store(self.root / 'source', recover=False)
        try:
            store.save_profile(fields)
            return importers.export_backup(store, '0.12.0')[0]
        finally:
            store.close()

    def test_empty_resume_does_not_allow_overwriting_other_nonempty_fields(self):
        current = {k: 'Current synthetic ' + k for k in PROFILE_FIELDS if k != 'resume'}
        self.app.store.save_profile(dict(current, resume=''))
        before = self.app.store.get('profile_revisions', '1')
        backup = self.backup({k: 'Backup synthetic ' + k for k in PROFILE_FIELDS})
        with patch.object(self.app.store, 'save_profile', wraps=self.app.store.save_profile) as save:
            result = self.app.restore_backup(backup)
        self.assertEqual(save.call_args.args[0], {'resume': 'Backup synthetic resume'})
        self.assertEqual(result['added']['profile'], 1)
        for key, value in current.items():
            self.assertEqual(self.app.store.profile()[key], value)
        self.assertEqual(self.app.store.get('profile_revisions', '1'), before)
        self.assertEqual(self.app.store.profile()['revision'], 2)

    def test_each_blank_field_is_filled_even_when_resume_is_already_nonempty(self):
        self.app.store.save_profile(dict(name='Current name', resume='Current synthetic resume',
                                        location='  \t ', culture='Current culture'))
        backup = self.backup(dict(name='Backup name', resume='Backup resume', role='Backup role',
                                  location='Backup location', culture='Backup culture', energizing='Backup energy'))
        with patch.object(self.app.store, 'save_profile', wraps=self.app.store.save_profile) as save:
            result = self.app.restore_backup(backup)
        self.assertEqual(save.call_args.args[0], {'role': 'Backup role', 'location': 'Backup location',
                                                'energizing': 'Backup energy'})
        profile = self.app.store.profile()
        self.assertEqual((profile['name'], profile['resume'], profile['culture']),
                         ('Current name', 'Current synthetic resume', 'Current culture'))
        self.assertEqual(result['added']['profile'], 1)

    def test_fully_populated_profile_is_preserved_without_a_new_revision(self):
        current = {k: 'Current synthetic ' + k for k in PROFILE_FIELDS}
        self.app.store.save_profile(current)
        before = self.app.store.profile()
        backup = self.backup({k: 'Backup synthetic ' + k for k in PROFILE_FIELDS})
        with patch.object(self.app.store, 'save_profile', wraps=self.app.store.save_profile) as save:
            result = self.app.restore_backup(backup)
        save.assert_not_called()
        self.assertEqual(result['added']['profile'], 0)
        self.assertEqual(self.app.store.profile(), before)

    def test_retry_after_profile_save_failure_retains_history_and_only_fills_blanks(self):
        self.app.store.save_profile(dict(name='Original synthetic name', role='Old synthetic role'))
        self.app.store.save_profile(dict(role='Corrected synthetic role'))
        history = self.app.store.list('profile_revisions')
        backup = self.backup(dict(name='Backup name', role='Backup role', resume='Synthetic restored resume'))
        with patch.object(self.app.store, 'save_profile', side_effect=RuntimeError('synthetic save failure')):
            with self.assertRaisesRegex(RuntimeError, 'synthetic save failure'):
                self.app.restore_backup(backup)
        self.assertEqual(self.app.store.profile()['resume'], '')
        self.assertEqual(self.app.store.list('profile_revisions'), history)
        result = self.app.restore_backup(backup)
        self.assertEqual(result['added']['profile'], 1)
        current = self.app.store.profile()
        self.assertEqual((current['name'], current['role'], current['resume'], current['revision']),
                         ('Original synthetic name', 'Corrected synthetic role', 'Synthetic restored resume', 3))
        for row in history:
            self.assertEqual(self.app.store.get('profile_revisions', row['id']), row)
        before_retry = self.app.store.profile()
        self.assertEqual(self.app.restore_backup(backup)['added']['profile'], 0)
        self.assertEqual(self.app.store.profile(), before_retry)

    def test_external_profile_edit_cannot_be_erased_by_a_stale_blank_fill(self):
        self.app.store.save_profile(dict(name='Current synthetic name'))
        backup = self.backup(dict(name='Backup name', resume='Backup synthetic resume'))
        other = Store(self.app.store.directory, recover=False, create=False)
        self.addCleanup(other.close)
        original_save = self.app.store.save_profile
        writes = []
        with ThreadPoolExecutor(1) as pool:
            def interleave(fields):
                future = pool.submit(other.save_profile, dict(resume='Fresh external synthetic resume'))
                writes.append(future)
                # Force the unsafe ordering if restore has released its writer transaction.
                # A protected restore holds the writer lock; the external edit commits afterward.
                if not self.app.store.db.in_transaction:
                    future.result(timeout=5)
                return original_save(fields)
            with patch.object(self.app.store, 'save_profile', side_effect=interleave):
                self.app.restore_backup(backup)
            self.assertEqual(len(writes), 1)
            writes[0].result(timeout=5)
        self.assertEqual(self.app.store.profile()['resume'], 'Fresh external synthetic resume')
        self.assertEqual(self.app.store.profile()['name'], 'Current synthetic name')

    def test_damaged_backup_is_rejected_before_any_profile_or_history_change(self):
        self.app.store.save_profile(dict(name='Synthetic current name'))
        before = self.app.store.profile(), self.app.store.list('profile_revisions')
        raw = self.backup(dict(name='Backup name', resume='Backup resume'))
        damaged = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(damaged, 'w') as target:
            for name in source.namelist():
                target.writestr(name, b'[]' if name == 'profile.json' else source.read(name))
        with self.assertRaisesRegex(ValueError, '손상'):
            self.app.restore_backup(damaged.getvalue())
        self.assertEqual((self.app.store.profile(), self.app.store.list('profile_revisions')), before)


class RestoreWrapperTests(unittest.TestCase):
    def test_common_restore_receives_original_bytes_then_exports_on_success(self):
        app = CareerApp.__new__(CareerApp)
        app.store = object()
        app.workspace = Mock()
        raw = b'synthetic backup bytes'
        result = {'added': {'profile': 1}, 'backup_version': '0.12.0', 'created_at': 'synthetic'}
        restore = Mock(return_value=result)
        with patch.dict(sys.modules, {'backups': SimpleNamespace(restore_data=restore)}):
            self.assertIs(app.restore_backup(raw), result)
        restore.assert_called_once_with(app.store, raw)
        app.workspace.export.assert_called_once_with(app.store)

    def test_common_restore_failure_propagates_without_exporting(self):
        app = CareerApp.__new__(CareerApp)
        app.store = object()
        app.workspace = Mock()
        restore = Mock(side_effect=ValueError('synthetic restore failure'))
        with patch.dict(sys.modules, {'backups': SimpleNamespace(restore_data=restore)}):
            with self.assertRaisesRegex(ValueError, 'synthetic restore failure'):
                app.restore_backup(b'synthetic invalid bytes')
        app.workspace.export.assert_not_called()


if __name__ == '__main__':
    unittest.main()
