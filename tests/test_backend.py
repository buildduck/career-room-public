import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import CareerApp, LocalServer, MAX_BODY
from sources import board_api, fetch_jobs, match_job, NoRedirect
from store import Store
from career import Career
from interviews import ConflictError


class Bridge:
    def __init__(self):
        self.connected = False
        self.fail = False
        self.closed = False
    def status(self):
        return {'connected': self.connected}
    def connect(self):
        self.connected = True
        return self.status()
    def login(self):
        return {'authUrl': 'https://auth.openai.com/example'}
    def generate(self, profile, job, questions, model):
        if self.fail:
            raise RuntimeError('Generation failed')
        return '# ' + profile['name'] + '\n' + job['title'] + '\n' + questions
    def close(self):
        self.closed = True


class BackendTest(unittest.TestCase):
    def setUp(self):
        self.fetch_patch = patch('server.fetch_jobs', return_value=[])
        self.fetch_patch.start()
        self.addCleanup(self.fetch_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.static = self.root / 'static'
        self.static.mkdir()
        (self.static / 'index.html').write_text('<h1>Career</h1>')
        self.bridge = Bridge()
        self.app = CareerApp(self.root / 'data', self.bridge, self.static)
        self.server = LocalServer(0, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.app.close()
        self.temp.cleanup()

    def request(self, method, path, data=None, headers=None, token=True):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        hdr = {'Content-Type': 'application/json'}
        if token:
            hdr['X-Career-Token'] = self.app.token
        hdr.update(headers or {})
        connection.request(method, path, body=json.dumps(data, ensure_ascii=False).encode('utf-8') if data is not None else None, headers=hdr)
        response = connection.getresponse()
        body = response.read()
        result = json.loads(body) if response.getheader('Content-Type', '').startswith('application/json') else body.decode()
        status = response.status
        connection.close()
        return status, result

    def wait(self, collection, identifier):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            result = self.app.store.get(collection, identifier)
            if result['status'] in ('done', 'error'):
                return result
            time.sleep(.01)
        self.fail('Task did not finish')

    def job(self):
        status, result = self.request('POST', '/api/jobs', {'title': 'Python Engineer', 'company': 'Example', 'description': 'Python backend', 'location': 'Seoul'})
        self.assertEqual(status, 201)
        return result

    def test_empty_state_session_static_and_bound_host(self):
        code, state = self.request('GET', '/api/state')
        self.assertEqual(code, 200)
        self.assertEqual(state['jobs'], [])
        self.assertEqual(state['applications'], [])
        self.assertEqual(state['profile']['revision'], 0)
        self.assertEqual(self.request('GET', '/api/session')[1]['token'], self.app.token)
        self.assertIn('Career', self.request('GET', '/')[1])
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.assertEqual(self.request('GET', '/server.py')[0], 404)
        self.assertEqual(self.request('GET', '/%2e%2e/data/career.sqlite3')[0], 403)

    def test_csrf_origin_host_and_limits(self):
        self.assertEqual(self.request('POST', '/api/profile', {}, token=False)[0], 403)
        for headers in ({'Host': 'evil.example'}, {'Origin': 'https://evil.example'}, {'Origin': 'null'}, {'Sec-Fetch-Site': 'cross-site'}):
            self.assertEqual(self.request('GET', '/api/session', headers=headers)[0], 403)
            self.assertEqual(self.request('POST', '/api/profile', {}, headers=headers)[0], 403)
        self.assertEqual(self.request('POST', '/api/profile', None, {'Content-Length': str(MAX_BODY + 1)})[0], 413)
        self.assertEqual(self.request('POST', '/api/profile', {}, {'Content-Type': 'text/plain'})[0], 415)

    def test_script_and_stylesheet_types_ignore_local_mime_associations(self):
        assets = {'career-keywords.js':('window.CareerKeywords = {}; // 한글', 'text/javascript'),
                  'workspace.css':('body { color: blue; }', 'text/css')}
        with patch('mimetypes.guess_type', return_value=('text/plain', None)):
            for name, (body, expected_type) in assets.items():
                with self.subTest(asset=name):
                    (self.static / name).write_text(body, encoding='utf-8')
                    connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
                    try:
                        connection.request('GET', '/' + name)
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.getheader('Content-Type'), expected_type + '; charset=utf-8')
                        self.assertEqual(response.getheader('X-Content-Type-Options'), 'nosniff')
                        self.assertEqual(response.read().decode('utf-8'), body)
                    finally:
                        connection.close()

    def test_update_routes_require_same_auth_and_fixed_source(self):
        code,state=self.request('GET','/api/updates')
        self.assertEqual(code,200)
        self.assertEqual(state['installed']['kind'],'app')
        self.assertFalse(state['enabled'])  # This test runs a source checkout.
        for operation in ('check','prepare','download','apply','recover'):
            path='/api/updates/'+operation
            self.assertEqual(self.request('POST',path,{},token=False)[0],403)
            self.assertEqual(self.request('POST',path,{},headers={'Origin':'https://evil.example'})[0],403)
        self.assertEqual(self.request('POST','/api/updates/check',{'url':'https://example.org/unsafe'})[0],400)
        self.assertEqual(self.request('POST','/api/updates/download',{'url':'https://example.org/unsafe'})[0],400)
        self.assertEqual(self.request('POST','/api/updates/prepare',{'path':'/arbitrary/file.zip'})[0],400)
        self.assertEqual(self.request('POST','/api/updates/apply',{'transaction_id':'bad-id'})[0],400)
        self.assertIsNone(self.app.updates.current())
        self.assertEqual(self.request('POST', '/api/profile', [1])[0], 400)
        self.assertEqual(self.request('POST', '/api/profile', {'role': 123})[0], 400)
        self.assertEqual(self.request('POST', '/api/profile', {}, {'Origin': f'http://127.0.0.1:{self.port}'})[0], 200)

    def test_korean_resume_within_character_limit(self):
        body = '가' * 200000
        code, saved = self.request('POST', '/api/profile', {'resume': body})
        self.assertEqual(code, 200)
        self.assertEqual(saved['resume'], body)

    def test_draft_snapshots_revisions_download_and_restart(self):
        self.request('POST','/api/profile',{'name':'Before','resume':'Built a Python tool','role':'Python','location':'Seoul','preferences':'remote'})
        job=self.job()
        state=self.request('GET','/api/state')[1]
        self.assertEqual(state['jobs'][0]['match']['matched_keywords'],['python','seoul'])
        self.assertEqual(state['jobs'][0]['match']['missing_keywords'],['remote'])
        code,result=self.request('POST','/api/applications',{'job_id':job['id'],'questions':'Why?'})
        self.assertEqual((code,result['code']),(410,'CODEX_ONLY'))
        api=Career(self.app.store)
        context=api.call('career_context',dict(job_id=job['id'],query='Why?'))
        receipt=api.call('career_application_save',dict(job_id=job['id'],request_id='native-draft',
            context_id=context['context_id'],answers=[dict(number=1,question='Why?',text='Before: Built a Python tool')]))
        frozen=api.call('career_submitted_version',dict(application_id=receipt['application_id'],request_id='submit'))
        original=self.app.store.get('applications',receipt['application_id'])
        self.request('POST','/api/profile',{'name':'After'})
        self.assertEqual(original['status'],'done')
        self.assertEqual(original['profile_snapshot']['name'],'Before')
        self.assertEqual(self.app.store.get('career_contexts',context['context_id'])['profile_revision'],1)
        self.assertEqual(len(self.app.store.list('profile_revisions')),2)
        revised=api.call('career_application_save',dict(job_id=job['id'],application_id=receipt['application_id'],
            revision=receipt['revision'],request_id='native-revised',answers=[dict(number=1,question='Why?',text='After: revised draft')]))
        listed=self.request('GET','/api/state')[1]['applications'][0]
        self.assertIn('After: revised draft',listed['text'])
        self.assertIn('After: revised draft',self.request('GET','/api/applications/'+receipt['application_id']+'/download')[1])
        self.assertEqual(Path(receipt['path']).read_text(encoding='utf-8'),original['markdown'])
        self.assertIn('Before',Path(frozen['path']).read_text(encoding='utf-8'))
        other=Store(self.root/'data',recover=False)
        try:
            self.assertEqual(other.profile()['name'],'After')
            self.assertEqual(other.get('applications',receipt['application_id'])['revision'],revised['revision'])
            self.assertEqual(other.get('application_versions',frozen['id'])['markdown'],original['markdown'])
        finally:other.close()

    def test_generation_error_and_queue_limits(self):
        self.request('POST','/api/profile',{'resume':'Built a tool'})
        job=self.job()
        self.assertEqual(self.request('POST','/api/applications',{'job_id':job['id']})[0],410)
        api=Career(self.app.store)
        args=dict(job_id=job['id'],request_id='failed-write',answers=[dict(number=1,question='Why?',text='Preserve this source answer')])
        with patch.object(api,'_write',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):api.call('career_application_save',args)
        self.assertEqual(self.app.store.list('applications'),[])
        preserved=self.app.store.list('career_inputs')[0]
        self.assertEqual(preserved['status'],'pending')
        self.assertEqual(preserved['payload']['answers'][0]['text'],'Preserve this source answer')
        receipt=api.call('career_application_save',args)
        self.assertEqual(receipt['revision'],1)
        self.assertEqual(api.call('career_application_save',args)['application_id'],receipt['application_id'])
        # Capacity still bounds retained local background work, while retired AI APIs stay 410.
        acquired=0
        while self.app.slots.acquire(False):acquired+=1
        try:
            with self.assertRaises(OverflowError):self.app.submit('sync',lambda:None)
            self.assertEqual(self.request('POST','/api/codex/reconnect',{})[0],410)
        finally:
            for _ in range(acquired):self.app.slots.release()

    def test_sources_sync_updates_no_duplicate_and_manual(self):
        code,source=self.request('POST','/api/sources',{'name':'Example','kind':'greenhouse','url':'https://job-boards.greenhouse.io/example'})
        self.assertEqual(code,201);self.assertNotIn('task_id',source)
        self.assertEqual(self.request('POST','/api/sources/'+source['id']+'/sync',{})[0],410)
        api=Career(self.app.store)
        job=dict(external_id='123',source_id=source['id'],title='Developer',company='Example',description='',active=True)
        with patch('career.fetch_jobs',return_value=[job]):
            first=api.call('career_refresh',{'source_id':source['id']})
            initial=self.app.store.list('jobs')[0]
            second=api.call('career_refresh',{'source_id':source['id']})
        self.assertEqual([first['sources'][0]['status'],second['sources'][0]['status']],['done','done'])
        self.assertEqual(len(self.app.store.list('jobs')),1)
        self.assertEqual(self.app.store.list('jobs')[0]['id'],initial['id'])
        with patch('career.fetch_jobs',return_value=[dict(job,title='Updated')]):
            api.call('career_refresh',{'source_id':source['id']})
        self.assertEqual(self.app.store.list('jobs')[0]['title'],'Updated')
        self.assertEqual(self.app.store.list('jobs')[0]['id'],initial['id'])
        with patch('career.fetch_jobs',side_effect=ValueError('Feed unavailable')):
            report=api.call('career_refresh',{'source_id':source['id']})
        self.assertEqual(report['sources'][0]['status'],'error')
        self.assertIn('Feed unavailable',self.app.store.get('sources',source['id'])['error'])
        self.assertTrue(self.app.store.list('jobs')[0]['active'])  # Failed refresh must not hide existing postings.
        _,manual=self.request('POST','/api/sources',{'name':'Manual','kind':'manual','url':'https://example.org'})
        self.assertEqual(self.request('POST','/api/sources/'+manual['id']+'/sync',{})[0],410)
        with patch('career.fetch_jobs') as fetch:
            self.assertEqual(api.call('career_refresh',{'source_id':manual['id']})['sources'][0]['status'],'manual')
            fetch.assert_not_called()
        self.assertEqual(self.request('POST','/api/sources',{'name':'Bad','kind':'lever','url':'http://127.0.0.1'})[0],400)
        with patch('career.fetch_jobs',return_value=[]):
            api.call('career_refresh',{'source_id':source['id']})
        self.assertFalse(self.app.store.get('jobs',initial['id'])['active'])
        self.assertEqual(self.request('GET','/api/state')[1]['jobs'],[])
        saved_source=next(s for s in self.request('GET','/api/state')[1]['sources'] if s['id']==source['id'])
        self.assertTrue(saved_source['last_sync'])
        self.assertEqual(saved_source['error'],'')

    def test_jobs_sort_by_keyword_count_without_score(self):
        self.request('POST', '/api/profile', {'resume': 'Python SQL'})
        self.job()
        self.request('POST', '/api/jobs', {'title': 'Other', 'company': 'Example', 'description': 'Unrelated'})
        jobs = self.request('GET', '/api/state')[1]['jobs']
        self.assertEqual(jobs[0]['title'], 'Python Engineer')
        self.assertNotIn('score', jobs[0])
        self.assertNotIn('_rank', jobs[0]['match'])

    def test_empty_resume_rejected(self):
        job=self.job()
        self.assertEqual(self.request('POST','/api/applications',{'job_id':job['id']})[0],410)
        self.assertEqual(self.app.store.list('applications'),[])
        context=Career(self.app.store).call('career_context',{'job_id':job['id'],'query':'경험'})
        self.assertEqual(context['profile']['name'],'')
        self.assertFalse(any(e['source_type']=='resume' for e in context['evidence_catalog'].values()))
        # Native work may begin without a resume, but absent personal claims cannot be cited as evidence.
        with self.assertRaises(ValueError):Career(self.app.store).call('career_application_save',dict(job_id=job['id'],request_id='missing-personal-evidence',
            context_id=context['context_id'],answers=[dict(number=1,question='경험',text='확인 필요')],
            evidence_refs=[dict(evidence_id='missing-resume',quote='Built a tool')]))
        self.assertEqual(self.app.store.list('applications'),[])

    def test_bridge_login_reconnect(self):
        self.assertEqual(self.app.store.list('tasks'),[])
        identifier='0'*32
        retired=('/api/connect','/api/login','/api/codex/connect','/api/codex/login','/api/codex/reconnect',
                 '/api/assistant','/api/applications','/api/jobs/evaluate','/api/cross-check','/api/import/read','/api/import/propose',
                 f'/api/applications/{identifier}/fit',f'/api/applications/{identifier}/followup',
                 f'/api/applications/{identifier}/interview',f'/api/applications/{identifier}/edit',
                 f'/api/conversations/{identifier}/memory-retry',f'/api/sources/{identifier}/sync')
        for path in retired:
            with self.subTest(path=path):
                code,result=self.request('POST',path,{})
                self.assertEqual((code,result['code']),(410,'CODEX_ONLY'))
        self.assertFalse(self.bridge.connected)
        self.assertEqual(self.app.store.list('tasks'),[])


class UnitTest(unittest.TestCase):
    def test_shutdown_disconnects_generation_before_join(self):
        class BlockingBridge(Bridge):
            def __init__(self):
                super().__init__();self.started=threading.Event();self.stopped=threading.Event()
            def generate(self,*args):
                self.started.set()
                if not self.stopped.wait(3):raise RuntimeError('Shutdown failed to disconnect bridge')
                raise RuntimeError('Disconnected')
            def close(self):self.stopped.set()
        with tempfile.TemporaryDirectory() as directory:
            bridge=BlockingBridge();app=CareerApp(directory,bridge)
            try:
                self.assertEqual(app.post('/api/applications',{'job_id':'0'*32})[0],410)
                self.assertFalse(bridge.started.is_set())
                # Retained internal task teardown must still release a bridge already in flight.
                turn=app.store.create('applications',status='queued',markdown='',job_id='0'*32)
                task=app.submit('application',lambda:app.bridge_call('generate',{}, {},'', ''),application_id=turn['id'])
                self.assertTrue(bridge.started.wait(2))
                start=time.monotonic();app.close()
                self.assertLess(time.monotonic()-start,1)
                store=Store(directory,recover=False)
                try:
                    self.assertEqual(store.get('applications',turn['id'])['status'],'error')
                    self.assertEqual(store.get('tasks',task['id'])['status'],'error')
                finally:store.close()
            finally:
                if not app.closing.is_set():app.close()

    def test_allowlist_and_redirect_block(self):
        self.assertEqual(board_api('greenhouse', 'https://boards.greenhouse.io/acme'), 'https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true')
        self.assertEqual(board_api('lever', 'https://jobs.eu.lever.co/acme'), 'https://api.eu.lever.co/v0/postings/acme?mode=json')
        for value in ['http://jobs.lever.co/acme', 'https://jobs.lever.co.evil/acme', 'https://localhost/acme', 'https://jobs.lever.co:123/acme', 'https://jobs.lever.co/%2e%2e', 'https://user@jobs.lever.co/acme']:
            with self.assertRaises(ValueError):
                board_api('lever', value)
        with self.assertRaises(ValueError):
            NoRedirect().redirect_request(None, None, 302, '', {}, 'http://127.0.0.1')

    def test_adapter_normalization(self):
        class Response:
            def __init__(self, payload):
                self.raw = json.dumps(payload).encode()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self, size):
                result, self.raw = self.raw[:size], self.raw[size:]
                return result
        with patch('sources.build_opener') as opener:
            opener.return_value.open.return_value = Response({'jobs': [{'id': 1, 'title': 'Engineer', 'location': {'name': 'Seoul'}, 'content': '&lt;b&gt;Python&lt;/b&gt;', 'absolute_url': 'https://boards.greenhouse.io/acme/jobs/1'}]})
            rows = fetch_jobs({'id': 's', 'kind': 'greenhouse', 'name': 'Acme', 'url': 'https://boards.greenhouse.io/acme'})
            self.assertEqual(rows[0]['external_id'], '1')
            self.assertIn('Python', rows[0]['description'])
            url = opener.return_value.open.call_args[0][0].full_url
            self.assertTrue(url.startswith('https://boards-api.greenhouse.io/'))
        with patch('sources.build_opener') as opener:
            opener.return_value.open.return_value = Response([{'id': 'a', 'text': 'Developer', 'categories': {'location': 'Remote'}, 'lists': [{'text': 'Requirements', 'content': '<li>SQL</li>'}], 'hostedUrl': 'https://jobs.lever.co/acme/a'}])
            rows = fetch_jobs({'id': 's', 'kind': 'lever', 'name': 'Acme', 'url': 'https://jobs.lever.co/acme'})
            self.assertIn('SQL', rows[0]['description'])

    def test_restart_interrupted_and_concurrent_revisions(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            task = store.create('tasks', status='running')
            threads = [threading.Thread(target=store.save_profile, args=({'name': str(i)},)) for i in range(20)]
            for t in threads: t.start()
            for t in threads: t.join()
            self.assertEqual(store.profile()['revision'], 20)
            self.assertEqual(len(store.list('profile_revisions')), 20)
            store.close()
            store = Store(directory)
            self.assertEqual(store.get('tasks', task['id'])['status'], 'error')
            store.close()

    def test_resume_skills_are_literal_and_conservative(self):
        result = match_job({'resume': 'Python SQL Excel 마케팅. I have never used React.'}, {'description': 'Python SQL 마케팅 AWS JavaScript'})
        self.assertEqual(result['resume_keywords'], ['python', 'sql', '마케팅'])
        self.assertEqual(result['_rank'], 3)
        self.assertTrue(all('이력과 공고 공통 키워드' in x for x in result['reasons']))

    def test_matching_deterministic_no_probability(self):
        profile = {'role': 'Java Python', 'preferences': 'Remote'}
        result = match_job(profile, {'title': 'JavaScript Python', 'location': 'Remote'})
        self.assertEqual(result['matched_keywords'], ['python', 'remote'])
        self.assertEqual(result['missing_keywords'], ['java'])
        self.assertNotIn('score', result)
        self.assertEqual(result, match_job(profile, {'title': 'JavaScript Python', 'location': 'Remote'}))


if __name__ == '__main__':
    unittest.main()
