"""Multiselect demo requests stay synthetic, including the aggregate scan route."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo import DEMO_FOLDER, DEMO_IMPORT_FILES, SCENARIOS, DemoApp, DemoHandler, allowed_post, seed
from server import LocalServer


class DemoMaterialsPickerTest(unittest.TestCase):
    def setUp(self):
        run_patch = patch('server.subprocess.run', side_effect=AssertionError('no native dialogs in demo'))
        self.run = run_patch.start()
        self.addCleanup(run_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        directory = Path(self.temp.name) / 'synthetic-demo'
        seed(directory)
        self.app = DemoApp(directory)
        self.addCleanup(self.app.close)
        self.server = LocalServer(0, self.app)
        self.server.RequestHandlerClass = DemoHandler
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(5)
        self.server.server_close()
        self.run.assert_not_called()

    def request(self, path='/api/pick-materials', data=None, token=True, raw=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        hdr = {'Content-Type': 'application/json'}
        if token:
            hdr['X-Career-Token'] = self.app.token
        hdr.update(headers or {})
        try:
            connection.request('POST', path, body=raw if raw is not None else json.dumps(data or {}).encode(), headers=hdr)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_picker_uses_only_registered_synthetic_identifiers(self):
        with patch('server.native_pick_materials', side_effect=AssertionError('must not open dialog')):
            status, folders = self.request(data={'kind': 'folders'})
            self.assertEqual(status, 200)
            self.assertEqual(folders, {'kind': 'folders', 'paths': [DEMO_FOLDER]})
            status, files = self.request(data={'kind': 'files'})
            self.assertEqual(status, 200)
            self.assertEqual(files['kind'], 'files')
            self.assertEqual(files['paths'], ['demo://materials/' + name for name in DEMO_IMPORT_FILES])
            self.assertEqual(self.request('/api/pick-folder')[1]['folder'], DEMO_FOLDER)

    def test_home_can_read_and_adjust_keywords_without_enabling_demo_ai(self):
        with patch.object(self.app, 'submit', side_effect=AssertionError('demo cannot schedule AI')):
            status, keywords = self.request('/api/career-keywords', {'action':'get'})
            self.assertEqual(status, 200)
            items = [{'term':'Python','priority':'high'}, {'term':'SQL','priority':'excluded'}]
            status, saved = self.request('/api/career-keywords', {'action':'save',
                'revision':keywords['revision'], 'request_id':'demo-home-keywords', 'items':items})
            self.assertEqual(status, 200)
            self.assertEqual(saved['items'], items)
            self.assertEqual(self.request('/api/career-keywords', {'action':'get'})[1]['items'], items)
            for action in ('analyze','extract','merge'):
                status, blocked = self.request('/api/career-keywords', {'action':action})
                self.assertEqual(status, 403)
                self.assertEqual(blocked['code'], 'DEMO_ONLY')
            self.assertEqual(self.request('/api/career-keywords', {'action':'get'}, token=False)[0], 403)

    def test_representative_list_and_priority_edit_stay_in_sample_store(self):
        with patch.object(self.app, 'submit', side_effect=AssertionError('demo cannot schedule AI')):
            status, catalog = self.request('/api/experience-catalog', {'action':'list'})
            self.assertEqual(status, 200)
            self.assertTrue(catalog['items'])
            item = catalog['items'][0]
            status, saved = self.request('/api/experience-catalog', dict(action='update',
                id=item['id'], changes={'importance':5}, revision=catalog['revision'], request_id='demo-priority'))
            self.assertEqual(status, 200)
            status, detail = self.request('/api/experience-catalog', {'action':'detail', 'id':item['id']})
            self.assertEqual(status, 200)
            self.assertEqual(detail['item']['importance'], 5)
            for action in ('prepare','record','export'):
                self.assertEqual(self.request('/api/experience-catalog', {'action':action})[0], 403)
            self.assertEqual(self.request('/api/experience-catalog', {'action':'list'}, token=False)[0], 403)

    def test_saved_recommendation_reads_do_not_enable_search_or_preference_writes(self):
        with patch.object(self.app, 'submit', side_effect=AssertionError('demo cannot schedule AI')):
            for action in ('get','preferences'):
                self.assertEqual(self.request('/api/career-discovery', {'action':action})[0], 200)
            for action in ('start','save_preferences'):
                self.assertEqual(self.request('/api/career-discovery', {'action':action})[0], 403)

    def test_auth_and_valid_json_kind_still_required_in_demo(self):
        with patch.object(self.app, 'materials_picker', side_effect=AssertionError('must reject before picking')):
            self.assertEqual(self.request(data={'kind': 'folders'}, token=False)[0], 403)
            self.assertEqual(self.request(data={'kind': 'folders'}, headers={'Origin': 'https://evil.example'})[0], 403)
            self.assertEqual(self.request(raw=b'{')[0], 400)
            self.assertEqual(self.request(raw=b'[]')[0], 400)
            for kind in (None, 'folder', [], {}):
                self.assertEqual(self.request(data={'kind': kind})[0], 400)

    def test_aggregate_folder_scan_returns_unique_display_metadata_and_imports_samples(self):
        original_profile = self.app.store.profile()
        original_memories = self.app.store.list('memories')
        with patch.object(self.app, 'scan_import_sources', side_effect=AssertionError('no real aggregate scan')), \
             patch.object(self.app, 'scan_import_folder', side_effect=AssertionError('no real folder scan')), \
             patch.object(self.app, 'import_documents', side_effect=AssertionError('no real file reads')):
            picked = self.request(data={'kind': 'folders'})[1]
            status, scanned = self.request('/api/import/scan', {'folders': picked['paths'], 'files': []})
            self.assertEqual(status, 200)
            self.assertTrue(scanned['synthetic'])
            self.assertTrue(scanned['scan_id'])
            self.assertEqual(scanned['ready'], len(DEMO_IMPORT_FILES))
            self.assertEqual(scanned['roots'], [{'kind': 'folder', 'path': DEMO_FOLDER, 'name': DEMO_FOLDER}])
            self.assertEqual(len({row['path'] for row in scanned['files']}), len(DEMO_IMPORT_FILES))
            for row in scanned['files']:
                self.assertEqual(row['name'], row['path'])
                self.assertEqual(row['folder'], DEMO_FOLDER)
                self.assertIn(row['name'], DEMO_IMPORT_FILES)
            paths = [row['path'] for row in scanned['files']]
            status, imported = self.request('/api/import/documents', {
                'paths': paths, 'scope': 'personal', 'scan_id': scanned['scan_id']})
            self.assertEqual(status, 200)
            self.assertEqual(imported['saved'], len(paths))
            for row in self.app.store.list('career_documents'):
                self.assertEqual(row['source']['folder'], DEMO_FOLDER)
                self.assertIn('가상', row['text'])
            scanned_again = self.request('/api/import/scan', {'folders': [DEMO_FOLDER]})[1]
            self.assertEqual(scanned_again['ready'], 0)
            self.assertTrue(all(row['status'] == 'duplicate' for row in scanned_again['files']))
            self.assertNotEqual(scanned_again['scan_id'], scanned['scan_id'])
            self.assertEqual(self.request('/api/import/documents', {
                'paths': paths, 'scope': 'shared', 'scan_id': scanned['scan_id']})[0], 403)
        self.assertEqual(self.app.store.profile(), original_profile)
        self.assertEqual(self.app.store.list('memories'), original_memories)

    def test_arbitrary_aggregate_inputs_cannot_scan_or_change_state(self):
        synthetic_files = self.request(data={'kind': 'files'})[1]['paths']
        before = self.app.import_state()
        documents = self.app.store.list('career_documents')
        cases = [
            {'folders': ['/should-not-read'], 'files': []},
            {'folders': [DEMO_FOLDER, '/should-not-read']},
            {'folders': [DEMO_FOLDER, DEMO_FOLDER]},
            {'files': ['/should-not-read/file.md']},
            {'files': synthetic_files + ['/should-not-read/file.md']},
            {'folder': DEMO_FOLDER, 'files': ['/should-not-read/file.md']},
            {'folder': DEMO_FOLDER, 'folders': []},
            {'folders': DEMO_FOLDER}, {'folders': None}, {'folders': [{}]},
            {'folders': [DEMO_FOLDER], 'files': None}, {'folders': [DEMO_FOLDER], 'files': ''},
        ]
        with patch.object(self.app, 'scan_import_sources', side_effect=AssertionError('no real aggregate scan')), \
             patch.object(self.app, 'scan_import_folder', side_effect=AssertionError('no real folder scan')):
            for payload in cases:
                with self.subTest(payload=payload):
                    status, result = self.request('/api/import/scan', payload)
                    self.assertEqual(status, 403)
                    self.assertEqual(result['code'], 'DEMO_ONLY')
                    self.assertEqual(self.app.import_state(), before)
                    self.assertEqual(self.app.store.list('career_documents'), documents)

    def test_file_picker_results_can_be_scanned_and_saved_without_real_file_reads(self):
        picked = self.request(data={'kind': 'files'})[1]['paths']
        with patch.object(self.app, 'scan_import_sources', side_effect=AssertionError('no real files')):
            status, scanned = self.request('/api/import/scan', {'files': picked[:1]})
            self.assertEqual(status, 200)
            self.assertEqual(len(scanned['files']), 1)
            name = scanned['files'][0]['path']
            other = next(n for n in DEMO_IMPORT_FILES if n != name)
            self.assertEqual(self.request('/api/import/documents', {
                'paths': [other], 'scope': 'shared', 'scan_id': scanned['scan_id']})[0], 403)
            status, result = self.request('/api/import/documents', {
                'paths': [name], 'scope': 'shared', 'scan_id': scanned['scan_id']})
            self.assertEqual(status, 200)
            self.assertEqual(result['saved'], 1)

    def test_mixed_synthetic_sources_share_one_deduplicated_list(self):
        picked = self.request(data={'kind': 'files'})[1]['paths']
        status, scanned = self.request('/api/import/scan', {'folders': [DEMO_FOLDER], 'files': picked})
        self.assertEqual(status, 200)
        self.assertEqual(len(scanned['files']), len(DEMO_IMPORT_FILES))
        self.assertEqual(len({f['path'] for f in scanned['files']}), len(DEMO_IMPORT_FILES))

    def test_invalid_aggregate_import_cannot_partially_save_samples(self):
        scanned = self.request('/api/import/scan', {'folders': [DEMO_FOLDER]})[1]
        valid = scanned['files'][0]['path']
        before = self.app.store.list('career_documents')
        for paths in ([valid, '/should-not-read/file.md'], [valid, {}], ['demo://materials/' + valid]):
            status, result = self.request('/api/import/documents', {
                'paths': paths, 'scope': 'shared', 'scan_id': scanned['scan_id']})
            self.assertEqual(status, 403)
            self.assertEqual(result['code'], 'DEMO_ONLY')
            self.assertEqual(self.app.store.list('career_documents'), before)


class DemoScenariosWithoutServerTest(unittest.TestCase):
    """Exercise only disposable stores; never bind a port or contact the network."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-scenario-test-')
        self.addCleanup(self.temp.cleanup)

    def app(self, scenario):
        directory = Path(self.temp.name) / scenario
        seed(directory, scenario)
        app = DemoApp(directory, scenario=scenario)
        self.addCleanup(app.close)
        return app

    def test_onboarding_starts_empty_and_imports_only_the_synthetic_picker(self):
        app = self.app('onboarding')
        state = app.state()
        self.assertEqual(state['demo']['first_route'], '#home')
        self.assertFalse(state['demo']['recommendation_samples'])
        self.assertEqual(state['materials']['documents'], [])
        self.assertEqual(state['jobs'], [])
        self.assertEqual(state['applications'], [])
        with patch.object(app, 'scan_import_folder', side_effect=AssertionError('real scan')), \
             patch.object(app, 'import_documents', side_effect=AssertionError('real import')):
            status, scan = app.post('/api/import/scan', {'folder': DEMO_FOLDER})
            self.assertEqual(status, 200)
            path = scan['files'][0]['path']
            self.assertEqual(app.post('/api/import/scan', {'folder': '/user/path'})[0], 403)
            status, result = app.post('/api/import/documents', {'paths': [path],
                'scope': 'shared', 'scan_id': scan['scan_id']})
            self.assertEqual((status, result['saved']), (200, 1))

    def test_materials_representative_has_original_and_can_be_edited(self):
        app = self.app('materials')
        state = app.state()
        self.assertEqual(state['demo']['first_route'], '#profile?tab=keywords')
        _, catalog = app.post('/api/experience-catalog', {'action': 'list'})
        item = next(i for i in catalog['items'] if i.get('document_count'))
        _, detail = app.post('/api/experience-catalog', {'action': 'detail', 'id': item['id']})
        self.assertTrue(detail['item']['document_count'])
        _, saved = app.post('/api/experience-catalog', dict(action='update', id=item['id'],
            changes={'importance': 5}, revision=catalog['revision'], request_id='sample-edit'))
        self.assertEqual(saved['item']['importance'], 5)
        _, graph = app.post('/api/materials/map', {'action': 'read'})
        self.assertTrue(any(n.get('representative_id') == item['id'] for n in graph['nodes']))
        self.assertTrue(state['profile']['name'].startswith('지원자 A'))
        original = next(d for d in app.store.list('career_documents') if d.get('supersedes'))
        code, content = app.post('/api/materials/read', dict(document_id=original['id'],
            chunk_index=0, include_personal=False))
        self.assertEqual(code, 200)
        self.assertIn('가상 정정 원문', content['text'])
        self.assertEqual(app.post('/api/profile', {'role': '가상 데이터 분석가'})[1]['role'], '가상 데이터 분석가')

    def test_jobs_save_conditions_and_record_samples_without_network_or_ai(self):
        app = self.app('jobs')
        self.assertTrue(app.state()['demo']['recommendation_samples'])
        self.assertEqual(app.state()['demo']['first_route'], '#jobs')
        self.assertEqual(app.state()['jobs'], [])
        _, pref = app.post('/api/career-discovery', {'action': 'preferences'})
        self.assertFalse(pref['confirmed'])
        _, keywords = app.post('/api/career-keywords', {'action': 'get'})
        request = dict(action='start', request_id='sample-search', keyword_revision=keywords['revision'])
        with self.assertRaises(ValueError):
            app.post('/api/career-discovery', request)
        self.assertEqual(app.post('/api/career-discovery', dict(action='save_preferences',
            request_id='sample-conditions', revision=pref['revision'], career_level='entry',
            experience_months=0, role='백엔드 개발', location='서울'))[0], 200)
        with patch('socket.socket.connect', side_effect=AssertionError('network forbidden')), \
             patch.object(app, 'submit', side_effect=AssertionError('AI forbidden')):
            status, result = app.post('/api/career-discovery', request)
            replay = app.post('/api/career-discovery', request)[1]
        self.assertEqual((status, result['status'], result['found_count']), (200, 'ready', 3))
        self.assertEqual(result['discovery_id'], replay['discovery_id'])
        self.assertEqual(app.post('/api/career-discovery', {'action': 'get'})[1]['discovery']['found_count'], 3)
        jobs = [j for j in app.state()['jobs'] if j.get('source_kind') == 'synthetic_demo']
        self.assertEqual(len(jobs), 3)
        self.assertTrue(all(not j['url'] and j['recommendation']['verification'] == 'synthetic_demo'
                            and not j['recommendation']['codex_open_observed'] for j in jobs))
        _, changed = app.post('/api/career-keywords', dict(action='save', revision=keywords['revision'],
            request_id='sample-keywords-change', items=[dict(term='SQL', priority='high')]))
        self.assertTrue(app.post('/api/career-discovery', {'action': 'get'})[1]['discovery']['stale'])
        with patch('socket.socket.connect', side_effect=AssertionError('network forbidden')):
            _, refreshed = app.post('/api/career-discovery', dict(action='start', request_id='sample-search-2',
                keyword_revision=changed['revision']))
        self.assertEqual(refreshed['found_count'], 3)
        self.assertEqual(len(app.state()['jobs']), 3)  # Existing sample rows are reused.
        self.assertEqual(app.post('/api/jobs', {'raw': 'https://example.org/real'})[0], 403)
        for path in ('/api/login', '/api/connect', '/api/backup/restore', '/api/import-file', '/api/updates'):
            self.assertEqual(app.post(path, {})[0], 403)
        with self.assertRaises(ValueError):
            app.restore_backup(b'anything')

    def test_applications_have_partial_draft_submitted_version_and_interview(self):
        app = self.app('applications')
        self.assertEqual(app.state()['demo']['first_route'], '#applications')
        rows = app.store.list('applications')
        draft = next(a for a in rows if a['pipeline'] == 'drafted')
        self.assertEqual(len(draft['answers']), 1)
        submitted = next(a for a in rows if a['pipeline'] == 'applied')
        self.assertTrue(any(v['kind'] == 'submitted' and v['application_id'] == submitted['id']
                            for v in app.store.list('application_versions')))
        self.assertTrue(any(a.get('interview_markdown') for a in rows))
        target = next(a for a in rows if a['pipeline'] == 'interview')
        code, _ = app.post('/api/applications/' + target['id'] + '/status',
            dict(status='offer', request_id='sample-progress'))
        self.assertEqual(code, 200)
        self.assertEqual(app.store.get('applications', target['id'])['pipeline'], 'offer')
        code, version = app.post('/api/applications/' + target['id'] + '/submitted-version',
            dict(request_id='sample-version'))
        self.assertEqual((code, version['kind']), (201, 'submitted'))
        self.assertEqual(app.post('/api/applications/' + target['id'] + '/interview', {})[0], 403)

    def test_backup_serializes_only_the_sample_store_and_restore_is_blocked(self):
        from importers import export_backup, read_backup
        app = self.app('materials')
        raw, _ = export_backup(app.store, 'demo-test')
        _, records = read_backup(raw)
        self.assertEqual(len(records['career_documents']), 4)
        self.assertTrue(all(r.get('source_type') == 'synthetic_demo' for r in records['career_documents']))
        self.assertEqual(app.post('/api/backup/restore', {})[0], 403)
        with self.assertRaises(ValueError):
            app.restore_backup(raw)

    def test_default_contract_stays_read_only_for_discovery_and_unknown_scenarios_fail(self):
        app = self.app('default')
        state = app.state()
        self.assertFalse(state['demo']['recommendation_samples'])
        self.assertEqual((len(state['jobs']), len(state['applications']), len(state['materials']['documents'])), (6, 4, 4))
        self.assertEqual(app.post('/api/career-discovery', {'action': 'start'})[0], 403)
        self.assertEqual(app.post('/api/career-discovery', {'action': 'save_preferences'})[0], 403)
        self.assertFalse(allowed_post('/api/backup/restore'))
        self.assertFalse(allowed_post('/api/import-file'))
        self.assertEqual(set(SCENARIOS), {'default', 'onboarding', 'materials', 'jobs', 'applications'})
        with self.assertRaises(ValueError):
            seed(Path(self.temp.name) / 'unknown', 'unknown')

    def test_legacy_uninitialized_demo_still_blocks_direct_text_import(self):
        app = DemoApp.__new__(DemoApp)
        self.assertEqual(app.scenario, 'default')
        self.assertFalse(allowed_post('/api/materials/text'))
        self.assertEqual(app.post('/api/materials/text', {'text': '임의 입력'})[0], 403)


if __name__ == '__main__':
    unittest.main()
