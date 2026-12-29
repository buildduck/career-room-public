"""Transition checks use only newly-created synthetic stores and projects."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store
from transition import (backup_transition, default_backup_path, diagnose,
                        inspect_data, transition, verify_backup)
from update_guard import isolated_self_test
from workspace import Workspace

HELPER = Path(__file__).resolve().parents[1] / 'skills/career-room/scripts/career_room.py'


def byte_tree(path):
    return {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob('*')
            if p.is_file() and '.updates' not in p.relative_to(path).parts}


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-transition-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.isolation = isolated_self_test(self.root)
        self.isolation.__enter__()
        self.addCleanup(self.isolation.__exit__, None, None, None)
        self.data = self.root / 'old-base/data'
        store = Store(self.data, recover=False)
        store.save_profile({'name': '가상 지원자', 'resume': '합성 이력'})
        store.put('memories', {'id': 'old', 'content': '이전 진술', 'scope': 'shared', 'status': 'superseded'})
        store.put('memories', {'id': 'corrected', 'content': '본인이 정정한 역할', 'scope': 'shared', 'supersedes': 'old'})
        store.put('memories', {'id': 'private', 'content': '합성 개인 메모', 'scope': 'personal'})
        store.put('career_documents', {'id': 'original', 'scope': 'shared', 'status': 'active', 'text': '합성 원문', 'source': {'path': 'original.md'}})
        store.put('settings', {'id': 'career_keywords', 'items': [{'term': 'Python', 'priority': 'high'}]})
        store.put('application_versions', {'id': 'submitted', 'kind': 'submitted', 'text': '합성 제출 기준본'})
        store.close()
        self.legacy = Workspace(self.data, product='space').path
        Workspace(self.data, product='space').ensure(report=False)
        (self.legacy / 'AGENTS.md').write_bytes('사용자가 고친 나의 비서 규칙\r\n'.encode())
        (self.legacy / '.codex/config.toml').write_bytes(b'# original user config\r\n')
        (self.legacy / '.codex/hooks.json').write_bytes(b'{"hooks": {}}\r\n')
        (self.data / 'original.md').write_bytes('원본 자료\r\n'.encode())
        (self.data.parent / 'launcher.json').write_text(json.dumps({'codex_path': '/synthetic/codex', 'custom': True}), encoding='utf-8')
        self.project = self.root / 'new-career'

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, str(HELPER), *map(str, args)], cwd=self.root,
                                capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return json.loads(result.stdout if ok else result.stderr)

    def test_inspection_and_diagnosis_are_read_only(self):
        before = byte_tree(self.root)
        with patch('store.Store') as constructor:
            info = inspect_data(self.data)
            diagnosis = diagnose(self.data, self.project)
        constructor.assert_not_called()
        self.assertTrue(info['read_only'])
        self.assertEqual(info['counts']['memories'], 3)
        self.assertEqual(diagnosis['legacy_project'], str(self.legacy))
        self.assertEqual(diagnosis['project'], str(self.project))
        self.assertFalse(self.project.exists())
        self.assertEqual(byte_tree(self.root), before)

    def test_missing_or_invalid_database_never_opens_store_or_writes_project(self):
        for kind in ('missing', 'empty-folder', 'empty-file', 'junk', 'foreign', 'wrong-columns', 'bad-json'):
            with self.subTest(kind=kind):
                data = self.root / kind
                if kind != 'missing': data.mkdir()
                database = data / 'career.sqlite3'
                if kind == 'empty-file': database.touch()
                elif kind == 'junk': database.write_bytes(b'not sqlite')
                elif kind in ('foreign', 'wrong-columns', 'bad-json'):
                    with closing(sqlite3.connect(database)) as db, db:
                        if kind == 'foreign': db.execute('CREATE TABLE other (x TEXT)')
                        elif kind == 'wrong-columns': db.execute('CREATE TABLE records (kind TEXT)')
                        else:
                            db.execute('CREATE TABLE records (kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id))')
                            db.execute("INSERT INTO records VALUES('memories','bad','not json')")
                before = byte_tree(self.root)
                backup = self.root / ('backup-' + kind)
                with patch('store.Store') as constructor, patch.object(Workspace, 'ensure') as ensure:
                    with self.assertRaises(ValueError): transition(self.project, data, backup)
                constructor.assert_not_called(); ensure.assert_not_called()
                self.assertFalse(backup.exists()); self.assertFalse(self.project.exists())
                self.assertEqual(byte_tree(self.root), before)
                if database.exists():
                    moved = database.with_name('moved.sqlite3')
                    database.rename(moved)
                    moved.unlink()
                    data.rmdir()
                    self.assertFalse(data.exists())

    def test_invalid_inspection_releases_database_with_exception_still_retained(self):
        data = self.root / 'invalid-inspection'
        data.mkdir()
        database = data / 'career.sqlite3'
        connections, errors = [], []
        real_connect = sqlite3.connect

        def connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connections.append(connection)
            return connection

        with patch('transition.sqlite3.connect', side_effect=connect):
            with closing(sqlite3.connect(database)) as db, db:
                db.execute('CREATE TABLE records (kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id))')
                # The first invalid row leaves the SELECT only partly consumed.
                db.executemany('INSERT INTO records VALUES(?,?,?)', [
                    ('memories', 'first', 'not json'), ('memories', 'second', '{}')])
            before = byte_tree(data)
            for inspect in (inspect_data, diagnose,
                            lambda path: transition(self.project, path, self.root / 'invalid-backup')):
                try:
                    inspect(data)
                except ValueError as error:
                    errors.append(error)
                else:
                    self.fail('Invalid records must stop inspection and transition.')

        self.assertEqual(len(errors), 3)
        self.assertTrue(all(error.__traceback__ is not None for error in errors))
        self.assertEqual(byte_tree(data), before)
        self.assertFalse(self.project.exists())
        self.assertFalse((self.root / 'invalid-backup').exists())
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute('SELECT 1')
        # Windows must allow this immediately, without GC, a retry, or teardown.
        moved = database.with_name('moved.sqlite3')
        database.rename(moved)
        moved.unlink()
        data.rmdir()
        self.assertFalse(data.exists())

    def test_actual_folder_is_required_instead_of_guessing_base_data(self):
        with self.assertRaisesRegex(ValueError, '실제 폴더'):
            diagnose(self.data.parent, self.project)
        self.assertFalse((self.data.parent / 'career.sqlite3').exists())

    def test_linked_data_database_project_and_parent_are_rejected(self):
        linked = self.root / 'linked'
        linked.symlink_to(self.data, target_is_directory=True)
        parent = self.root / 'linked-parent'
        parent.symlink_to(self.data.parent, target_is_directory=True)
        for data in (linked, parent / 'data'):
            with self.assertRaisesRegex(ValueError, '링크'): diagnose(data, self.project)
        target = self.root / 'db-link'; target.mkdir()
        (target / 'career.sqlite3').symlink_to(self.data / 'career.sqlite3')
        with self.assertRaisesRegex(ValueError, '링크'): inspect_data(target)
        linked_project = self.root / 'linked-project'
        linked_project.symlink_to(self.legacy, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, '링크'): diagnose(self.data, linked_project)
        (self.data / 'career-project.json').symlink_to(self.data.parent / 'launcher.json')
        with self.assertRaisesRegex(ValueError, '링크'): diagnose(self.data, self.project)
        self.assertFalse(self.project.exists())

    def test_pointer_mismatch_and_disconnected_registered_project_fail_before_backup(self):
        self.project.mkdir()
        (self.project / '.personal-assistant-workspace').write_text('1\n')
        pointer = self.project / '.career-room-project.json'
        pointer.write_text(json.dumps({'format': 'career-room-project/1', 'data_dir': str(self.root / 'different-data')}))
        with self.assertRaisesRegex(ValueError, '자료 경로가 다릅니다'):
            transition(self.project, self.data, self.root / 'bad-backup')
        self.assertFalse((self.root / 'bad-backup').exists())
        pointer.unlink()
        (self.data / 'career-project.json').write_text(json.dumps({'project': str(self.root / 'lost-project')}))
        with self.assertRaisesRegex(ValueError, '연결이 끊겼습니다'):
            diagnose(self.data, self.project)

    def test_backup_reads_back_original_rules_launch_preferences_and_db(self):
        expected = inspect_data(self.data)
        before = byte_tree(self.legacy)
        result = backup_transition(self.data, self.legacy, self.root / 'backup')
        self.assertTrue(result['verified'])
        self.assertEqual(result['database_fingerprint'], expected['fingerprint'])
        self.assertEqual(result['metadata']['counts'], expected['counts'])
        snapshot = Path(result['path'])
        self.assertEqual(byte_tree(snapshot / 'data/나의 비서'), before)
        launcher = next(name for name in result['metadata']['files'] if name.endswith('launcher.json'))
        self.assertEqual((snapshot / launcher).read_bytes(), (self.data.parent / 'launcher.json').read_bytes())
        self.assertEqual((snapshot / 'data/original.md').read_bytes(), (self.data / 'original.md').read_bytes())
        self.assertEqual(verify_backup(snapshot)['manifest_sha256'], result['manifest_sha256'])
        self.assertEqual(byte_tree(self.legacy), before)

    def test_transition_preserves_legacy_records_scope_and_reports_actual_materials(self):
        before_db = inspect_data(self.data)['fingerprint']
        before_legacy = byte_tree(self.legacy)
        with patch('store.Store', wraps=Store) as constructor:
            result = transition(self.project, self.data, self.root / 'transition-backup')
        self.assertEqual(len(constructor.call_args_list), 1)
        self.assertEqual(constructor.call_args.kwargs, {'recover': False, 'create': False})
        self.assertTrue(result['local_access_verified']); self.assertTrue(result['backup']['verified'])
        self.assertFalse(result['trust_verified']); self.assertFalse(result['mcp_connection_verified'])
        self.assertEqual(result['materials']['counts']['active'], 1)
        self.assertEqual(inspect_data(self.data)['fingerprint'], before_db)
        self.assertEqual(byte_tree(self.legacy), before_legacy)
        self.assertEqual(json.loads((self.project / '.career-room-project.json').read_text())['data_dir'], str(self.data))
        self.assertEqual(json.loads((self.data / 'career-project.json').read_text())['project'], str(self.project))
        self.assertFalse((self.project / '.career-room/data').exists())

    def test_repeat_transition_reuses_pointer_and_preserves_user_edits_with_recovery_copy(self):
        transition(self.project, self.data, self.root / 'first-backup')
        modified = {'AGENTS.md': '사용자 고유 규칙\r\n'.encode(), '지원서_작업규칙.md': '수정한 지원서 규칙\r\n'.encode(),
                    '.codex/config.toml': b'# user config\r\n', '.codex/hooks.json': b'{"hooks": {}}\r\n'}
        for name, raw in modified.items(): (self.project / name).write_bytes(raw)
        pointer = (self.data / 'career-project.json').read_bytes()
        result = transition(self.project, self.data, self.root / 'second-backup')
        for name, raw in modified.items():
            self.assertEqual((self.project / name).read_bytes(), raw)
            self.assertEqual((Path(result['backup']['path']) / 'project' / name).read_bytes(), raw)
        self.assertEqual((self.data / 'career-project.json').read_bytes(), pointer)
        self.assertEqual((Path(result['backup']['path']) / 'data/career-project.json').read_bytes(), pointer)
        with self.assertRaisesRegex(ValueError, '재사용'):
            transition(self.root / 'duplicate', self.data, self.root / 'third-backup')
        self.assertFalse((self.root / 'duplicate').exists()); self.assertFalse((self.root / 'third-backup').exists())

    def test_failed_backup_verification_stops_before_workspace_changes(self):
        before = byte_tree(self.legacy)
        with patch('transition.verify_backup', side_effect=ValueError('synthetic readback failure')), patch.object(Workspace, 'ensure') as ensure:
            with self.assertRaisesRegex(ValueError, 'readback failure'):
                transition(self.project, self.data, self.root / 'failed-backup')
        ensure.assert_not_called()
        self.assertFalse(self.project.exists()); self.assertFalse((self.data / 'career-project.json').exists())
        self.assertEqual(byte_tree(self.legacy), before)

    def test_tampering_no_clobber_and_unsafe_backup_locations(self):
        output = self.root / 'backup'
        backup_transition(self.data, self.legacy, output)
        manifest = (output / 'transition.json').read_bytes()
        with self.assertRaises(FileExistsError): backup_transition(self.data, self.legacy, output)
        self.assertEqual((output / 'transition.json').read_bytes(), manifest)
        (output / 'data/original.md').write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, '검증'): verify_backup(output)
        for target in (self.data / 'unsafe', self.legacy / 'unsafe', self.root / 'missing/backup'):
            with self.assertRaises(ValueError): backup_transition(self.data, self.legacy, target)
            self.assertFalse(target.exists())

    def test_committed_live_wal_is_included_in_snapshot(self):
        store = Store(self.data, recover=False, create=False)
        self.addCleanup(store.close)
        store.put('memories', {'id': 'wal', 'content': '합성 WAL 기록', 'scope': 'personal'})
        self.assertTrue((self.data / 'career.sqlite3-wal').is_file())
        before = byte_tree(self.data)
        inspect_data(self.data)
        self.assertEqual(byte_tree(self.data), before)
        receipt = backup_transition(self.data, self.legacy, self.root / 'wal-backup')
        self.assertEqual(inspect_data(Path(receipt['path']) / 'data')['fingerprint'], inspect_data(self.data)['fingerprint'])
        self.assertEqual(store.get('memories', 'wal')['content'], '합성 WAL 기록')

    def test_cli_diagnose_transition_and_missing_data(self):
        diagnosis = self.cli('diagnose', '--data-dir', self.data, '--project', self.project)
        self.assertTrue(diagnosis['read_only']); self.assertFalse(self.project.exists())
        result = self.cli('transition', '--data-dir', self.data, '--project', self.project,
                          '--backup-output', self.root / 'cli-backup')
        self.assertTrue(result['backup']['verified']); self.assertEqual(result['materials']['counts']['shared'], 1)
        moved = self.root / 'moved'; self.data.rename(moved)
        before = byte_tree(self.project)
        result = self.cli('transition', '--data-dir', self.data, '--project', self.project, ok=False)
        self.assertFalse(result['saved']); self.assertFalse(self.data.exists())
        self.assertEqual(byte_tree(self.project), before)

    def test_installed_helper_can_transition_without_source_checkout_or_bootstrap(self):
        import build_skill
        import zipfile
        archive = self.root / 'skill.zip'
        build_skill.build(archive)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(self.root / 'bootstrap')
        bootstrap = self.root / 'bootstrap/career-room/scripts/career_room.py'
        result = subprocess.run([sys.executable, '-I', str(bootstrap), 'transition',
                                 '--data-dir', str(self.data), '--project', str(self.project),
                                 '--backup-output', str(self.root / 'installed-backup')],
                                cwd=self.root, capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)['backup']['verified'])
        installed = self.project / '.agents/skills/career-room/scripts/career_room.py'
        self.assertTrue((installed.parent / 'runtime/transition.py').is_file())
        (self.root / 'bootstrap').rename(self.root / 'bootstrap-held')
        result = subprocess.run([sys.executable, '-I', str(installed), 'transition',
                                 '--data-dir', str(self.data), '--project', str(self.project),
                                 '--backup-output', str(self.root / 'installed-repeat-backup')],
                                cwd=self.root, capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout)
        self.assertTrue(response['local_access_verified'])
        self.assertEqual(response['materials']['counts']['active'], 1)

    def test_default_backup_is_outside_nested_data_and_project(self):
        path = default_backup_path(self.data, self.root)
        self.assertFalse(path.is_relative_to(self.root))
        self.assertFalse(path.exists())


if __name__ == '__main__': unittest.main()
