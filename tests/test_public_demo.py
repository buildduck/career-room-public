"""Disposable public demo: real files, connections and existing data stay untouched."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from demo import DEMO_FOLDER, DEMO_IMPORT_FILES, DemoApp, DemoHandler, seed
from server import LocalServer
from career import Career


class PublicDemoTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / 'demo-data'
        seed(self.directory)
        self.app = DemoApp(self.directory)
        self.server = LocalServer(0, self.app)
        self.server.RequestHandlerClass = DemoHandler
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.app.close()
        self.temp.cleanup()

    def request(self, path, data=None, raw=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        try:
            body = raw if raw is not None else json.dumps(data or {}).encode()
            connection.request('POST', path, body=body, headers={
                'Content-Type': 'application/octet-stream' if raw is not None else 'application/json',
                'X-Career-Token': self.app.token})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_seed_refuses_existing_data_and_leaves_it_unchanged(self):
        original = self.directory / 'original.txt'
        original.write_bytes(b'unchanged source')
        with self.assertRaisesRegex(ValueError, 'existing data'):
            seed(self.directory)
        self.assertEqual(original.read_bytes(), b'unchanged source')

    def test_seeded_results_are_structured_and_explicitly_synthetic(self):
        state = self.app.state()
        self.assertTrue(state['demo']['synthetic'])
        self.assertFalse(state['demo']['ai_executed'])
        self.assertTrue(state['demo']['prewritten_outputs'])
        self.assertEqual(state['demo']['import_mode'], 'synthetic_samples')
        self.assertEqual(state['product_mode'], 'career')
        self.assertEqual(state['materials']['counts'], {'active': 3, 'shared': 2, 'personal': 1, 'superseded': 1})
        self.assertEqual(len(state['materials']['documents']), 4)
        corrected = next(d for d in state['materials']['documents'] if d.get('supersedes'))
        self.assertEqual(corrected['status'], 'active')
        self.assertTrue(any(d['id'] == corrected['supersedes'] and d['status'] == 'superseded'
                            for d in state['materials']['documents']))
        self.assertFalse(state['workspace']['confirmed'])
        self.assertNotIn(str(self.directory), state['workspace']['path'])
        self.assertEqual(len(state['applications']), 4)
        self.assertEqual(len(state['jobs']), 6)
        for item in self.app.store.list('applications'):
            self.assertEqual([a['number'] for a in item['answers']], [1, 2])
            self.assertTrue(item['company'].startswith('가상 '))
            self.assertIn('가상', item['analysis'])

    def test_special_binary_and_json_routes_cannot_import_real_data(self):
        with patch.object(self.app, 'import_file', side_effect=AssertionError('must not import')), \
             patch.object(self.app, 'restore_backup', side_effect=AssertionError('must not restore')), \
             patch.object(self.app, 'scan_import_folder', side_effect=AssertionError('must not scan')):
            for path in ('/api/import-file', '/api/backup/restore'):
                with self.subTest(path=path):
                    status, result = self.request(path, raw=b'not a real document')
                    self.assertEqual(status, 403)
                    self.assertEqual(result['code'], 'DEMO_ONLY')
            self.assertEqual(self.request('/api/import/scan', {'folder': '/should-not-read'})[0], 403)
            self.assertEqual(self.request('/api/credentials', {'saramin_key': 'never-store'})[0], 403)
        self.assertFalse((self.directory / 'credentials.json').exists())

    def test_sample_import_saves_only_synthetic_documents_without_reading_source_files(self):
        original_memories = self.app.store.list('memories')
        original_profile = self.app.store.profile()
        with patch.object(self.app, 'scan_import_folder', side_effect=AssertionError('no filesystem scan')), \
             patch.object(self.app, 'import_documents', side_effect=AssertionError('no personal file import')):
            status, picked = self.request('/api/pick-folder')
            self.assertEqual(status, 200)
            self.assertEqual(picked['folder'], DEMO_FOLDER)
            status, scanned = self.request('/api/import/scan', {'folder': picked['folder']})
            self.assertEqual(status, 200)
            self.assertEqual(scanned['ready'], len(DEMO_IMPORT_FILES))
            paths = list(DEMO_IMPORT_FILES)
            status, imported = self.request('/api/import/documents', {'paths': paths, 'scope': 'personal'})
            self.assertEqual(status, 200)
            self.assertEqual(imported['saved'], len(paths))
            self.assertTrue(imported['synthetic'])
            self.assertEqual(self.app.state()['materials']['counts']['personal'], 3)
            # A duplicate request cannot silently expand personal material into shared scope.
            status, duplicate = self.request('/api/import/documents', {'paths': paths, 'scope': 'shared'})
            self.assertEqual(status, 200)
            self.assertEqual(duplicate['saved'], 0)
            self.assertEqual(duplicate['already'], len(paths))
            self.assertEqual(self.app.state()['materials']['counts']['personal'], 3)
        self.assertEqual(self.app.store.list('memories'), original_memories)
        self.assertEqual(self.app.store.profile(), original_profile)
        for row in self.app.store.list('career_documents'):
            self.assertEqual(row['source']['folder'], DEMO_FOLDER)
            self.assertIn('가상', row['text'])

    def test_invalid_demo_selection_cannot_partially_import_or_read_personal_paths(self):
        self.request('/api/import/scan', {'folder': DEMO_FOLDER})
        before = self.app.store.list('career_documents')
        valid = next(iter(DEMO_IMPORT_FILES))
        for payload in ({'paths': [valid, '/personal/document.md'], 'scope': 'shared'},
                        {'paths': [valid], 'scope': 'invalid'}, {'paths': [valid, {}], 'scope': 'shared'}):
            self.assertEqual(self.request('/api/import/documents', payload)[0], 403)
            self.assertEqual(self.app.store.list('career_documents'), before)

    def test_codex_open_is_guidance_only_and_ai_requests_are_blocked(self):
        with patch.object(self.app.workspace, 'open', side_effect=AssertionError('must not open Codex')):
            status, result = self.request('/api/workspace/open')
            self.assertEqual(status, 200)
            self.assertFalse(result['opened'])
        self.assertEqual(self.request('/api/assistant', {'message': 'sample'})[0], 403)
        self.assertEqual(self.request('/api/jobs/evaluate')[0], 403)

    def test_memory_correction_preserves_scope_and_original(self):
        old = next(m for m in self.app.store.active_memories() if m['scope'] == 'personal')
        status, new = self.request('/api/memories', {
            'kind': old['kind'], 'scope': 'personal', 'content': '[가상] 핵심어 두 개로 연습한다.',
            'supersedes': old['id'], 'source': '가상 데모 정정'})
        self.assertEqual(status, 201)
        self.assertEqual(new['scope'], 'personal')
        previous = self.app.store.get('memories', old['id'])
        self.assertEqual(previous['content'], old['content'])
        job = self.app.store.list('jobs')[0]
        context = Career(self.app.store).context(job_id=job['id'], query='면접 핵심어')
        self.assertNotIn(new['content'], json.dumps(context, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()
