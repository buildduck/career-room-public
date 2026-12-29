"""Two SQLite connections and interrupted installs; synthetic data only."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_skill import build
from career import Career
from materials import Materials
from store import Store
import workspace


class AuditConcurrencyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.first = Store(self.root / 'data', recover=False)
        self.second = Store(self.root / 'data', recover=False)
        self.addCleanup(self.first.close)
        self.addCleanup(self.second.close)

    def race_after_read(self, target, attribute, operation, competing):
        reached, release, finished = threading.Event(), threading.Event(), threading.Event()
        original = getattr(target, attribute)

        def paused(*args, **kwargs):
            value = original(*args, **kwargs)
            reached.set()
            if not release.wait(4):
                raise AssertionError('read pause not released')
            return value

        def second():
            value = competing()
            finished.set()
            return value

        with patch.object(target, attribute, paused), ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(operation)
            try:
                self.assertTrue(reached.wait(3))
                b = pool.submit(second)
                # A competing write cannot complete between the owner's read and write.
                was_blocked = not finished.wait(.15)
            finally:
                release.set()
            a.result(timeout=5)
            b.result(timeout=5)
        self.assertTrue(was_blocked, 'a second writer completed inside the read/modify/write interval')

    def test_concurrent_visibility_update_keeps_latest_answer(self):
        row = self.first.create('applications', revision=1, markdown='earlier answer', hidden=False)
        self.race_after_read(self.first, 'get',
            lambda: self.first.update('applications', row['id'], hidden=True),
            lambda: self.second.update('applications', row['id'], revision=2, markdown='latest answer'))
        final = self.second.get('applications', row['id'])
        self.assertEqual((final['revision'], final['markdown'], final['hidden']), (2, 'latest answer', True))

    def test_concurrent_profile_patches_keep_both_changes_and_revisions(self):
        self.first.save_profile({'name': 'initial', 'role': 'initial role'})
        self.race_after_read(self.first, 'profile',
            lambda: self.first.save_profile({'name': 'new name'}),
            lambda: self.second.save_profile({'role': 'new role'}))
        final = self.second.profile()
        self.assertEqual((final['name'], final['role'], final['revision']), ('new name', 'new role', 3))
        self.assertEqual({r['id'] for r in self.first.list('profile_revisions')}, {'1', '2', '3'})

    def test_material_profile_call_sends_only_user_changes(self):
        self.first.save_profile({'name': 'initial', 'role': 'initial role'})
        original = self.first.save_profile

        def intervening(fields):
            self.second.save_profile({'role': 'new role'})
            return original(fields)

        with patch.object(self.first, 'save_profile', intervening):
            Materials(self.first).call(action='profile', fields={'name': 'new name'})
        self.assertEqual(self.first.profile()['role'], 'new role')

    def test_next_profile_edit_preserves_restored_higher_revision_history(self):
        self.first.save_profile({'name': 'current'})
        imported = self.first.put('profile_revisions', {'id': '7', 'name': 'historical backup', 'revision': 7})
        final = self.second.save_profile({'role': 'new role'})
        self.assertEqual(final['revision'], 8)
        self.assertEqual(self.first.get('profile_revisions', '7'), imported)

    def binding(self, native='practice-native'):
        self.first.put('career_practice_bindings', {'id': hashlib.sha256(native.encode()).hexdigest()[:32],
            'session_id': native, 'active': True, 'application_id': 'a' * 32})
        return native

    def candidate(self, message):
        return dict(source_quote=message, kind='experience', scope='shared', subject='self',
                    supersedes='', duplicate_of='')

    def test_capture_is_not_visible_before_interview_classification(self):
        native = self.binding()
        reached, release = threading.Event(), threading.Event()
        original = workspace.classify_capture
        message = 'Fictional practice answer about a fictional achievement.'
        identifier = hashlib.sha256((native+'\0turn\0'+message).encode()).hexdigest()[:32]

        def paused(*args):
            reached.set()
            if not release.wait(4): raise AssertionError('classification pause not released')
            return original(*args)

        with patch.object(workspace, 'classify_capture', paused), ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(workspace.capture, self.first, message, native, 'turn')
            try:
                self.assertTrue(reached.wait(3))
                pending = workspace.call_tool(self.second, 'memory_pending', {}, observe_connection=False)
                self.assertFalse(any(r['id'] == identifier for r in pending['conversations']))
                b = pool.submit(self.second.apply_extraction, identifier, [self.candidate(message)])
            finally:
                release.set()
            self.assertEqual(a.result(timeout=5)['purpose'], 'interview_practice')
            with self.assertRaisesRegex(ValueError, '면접'):
                b.result(timeout=5)
        self.assertEqual(self.second.list('memories'), [])

    def test_active_practice_binding_blocks_unclassified_legacy_turn(self):
        native = self.binding()
        row = self.first.create('conversations', origin='codex', session_id=native,
                                message='Fictional achievement', memory_status='pending')
        self.assertEqual(workspace.call_tool(self.second, 'memory_pending', {}, observe_connection=False)['conversations'], [])
        with self.assertRaisesRegex(ValueError, '면접'):
            self.second.apply_extraction(row['id'], [self.candidate(row['message'])])
        self.assertEqual(self.first.list('memories'), [])

    def import_file(self, body, scope):
        folder = self.root / 'sources'
        folder.mkdir(exist_ok=True)
        (folder / 'project.md').write_text(body, encoding='utf-8')
        materials = Materials(self.first)
        scan = materials.call(action='scan', folder=str(folder))
        return materials.call(action='import', scan_id=scan['scan_id'], paths=['project.md'], scope=scope)

    def test_identical_import_can_narrow_shared_scope_and_keeps_original(self):
        old = self.import_file('Fictional project source', 'shared')['documents'][0]
        result = self.import_file('Fictional project source', 'personal')
        self.assertEqual(result['saved'], 1)
        self.assertEqual(result['documents'][0]['scope'], 'personal')
        self.assertFalse(Materials(self.first).has_shared_material())
        self.assertEqual(self.first.get('career_documents', old['id'])['status'], 'superseded')
        self.assertEqual(self.first.get('career_documents', old['id'])['text'], 'Fictional project source')

    def test_private_source_correction_preserves_private_scope(self):
        self.import_file('Fictional private project source', 'personal')
        result = self.import_file('Corrected fictional private project source', 'shared')
        self.assertEqual(result['documents'][0]['scope'], 'personal')
        self.assertFalse(Materials(self.first).has_shared_material())
        repeated = self.import_file('Corrected fictional private project source', 'shared')
        self.assertEqual(repeated['already_documents'][0]['scope'], 'personal')

    def test_nested_update_does_not_commit_owner_transaction(self):
        row = self.first.create('jobs', title='original')
        with self.assertRaisesRegex(ValueError, 'rollback'):
            with self.first.write_transaction():
                self.first.update('jobs', row['id'], title='uncommitted')
                raise ValueError('rollback')
        self.assertEqual(self.second.get('jobs', row['id'])['title'], 'original')

    def test_first_installed_mcp_and_hook_survive_bootstrap_folder_move(self):
        bundle = self.root / 'skill.zip'
        build(bundle)
        bootstrap = self.root / 'bootstrap'
        with zipfile.ZipFile(bundle) as archive: archive.extractall(bootstrap)
        helper = bootstrap / 'career-room/scripts/career_room.py'
        project = self.root / 'project'
        subprocess.run([sys.executable, str(helper), 'setup', '--project', str(project)],
                       capture_output=True, text=True, encoding='utf-8', timeout=20, check=True)
        bootstrap.rename(self.root / 'moved-bootstrap')
        cfg = tomllib.loads((project / '.codex/config.toml').read_text(encoding='utf-8'))['mcp_servers']['personal_brain']
        request = dict(jsonrpc='2.0', id=1, method='tools/call', params=dict(name='career_materials', arguments={'action': 'status'}))
        result = subprocess.run([cfg['command'], *cfg['args']], input=json.dumps(request)+'\n',
            capture_output=True, text=True, encoding='utf-8', timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)['result'].get('isError'))
        hooks = json.loads((project / '.codex/hooks.json').read_text(encoding='utf-8'))
        for definitions in hooks['hooks'].values():
            self.assertIn(str(project), definitions[0]['hooks'][0]['command'])
            self.assertNotIn(str(bootstrap), definitions[0]['hooks'][0]['command'])


if __name__ == '__main__':
    unittest.main()
