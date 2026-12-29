import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import stat
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import CareerApp
from sources import fetch_jobs
from career import Career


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


class Bridge:
    def __init__(self):
        self.calls = []
    def status(self):
        return {'connected': True, 'models': []}
    def connect(self):
        return self.status()
    def close(self):
        pass
    def evaluate_jobs(self, profile, jobs, model=''):
        self.calls.append((profile, jobs))
        return {'evaluations': [{'job_id': j['job_id'], 'fit': 'high' if 'Python' in j['title'] else 'low',
                                 'reasons': ['Python 경험'], 'gaps': [], 'unverified': ['근무 형태']} for j in jobs]
                + [{'job_id': 'unknown-id', 'fit': 'high', 'reasons': [], 'gaps': [], 'unverified': []}]}


class AdapterTest(unittest.TestCase):
    def test_saramin_normalizes_and_hides_key_in_errors(self):
        payload = {'jobs': {'count': 1, 'job': [{'id': '77', 'url': 'https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx=77',
                   'expiration-timestamp': '1790000000', 'keyword': 'Python, Django',
                   'company': {'detail': {'name': '예시회사'}},
                   'position': {'title': '백엔드 개발자', 'location': {'name': '서울 &gt; 강남구'},
                                'experience-level': {'name': '신입'}, 'job-type': {'name': '정규직'}}}]}}
        with patch('sources.build_opener') as opener:
            opener.return_value.open.return_value = Response(payload)
            rows = fetch_jobs({'id': 's', 'kind': 'saramin', 'name': '사람인', 'query': '백엔드'}, {'saramin_key': 'SECRET'})
            request = opener.return_value.open.call_args[0][0]
        self.assertTrue(request.full_url.startswith('https://oapi.saramin.co.kr/job-search?'))
        self.assertIn('keywords=%EB%B0%B1%EC%97%94%EB%93%9C', request.full_url)
        self.assertEqual((rows[0]['company'], rows[0]['location'], rows[0]['deadline']), ('예시회사', '서울 > 강남구', '2026-09-21'))
        self.assertIn('경력: 신입', rows[0]['description'])
        with self.assertRaisesRegex(ValueError, 'API 키가 필요'):
            fetch_jobs({'id': 's', 'kind': 'saramin', 'name': '사람인'}, {})
        with patch('sources.build_opener') as opener:
            opener.return_value.open.side_effect = HTTPError('https://oapi.saramin.co.kr/job-search?access-key=SECRET', 401, 'x', {}, None)
            with self.assertRaises(ValueError) as caught:
                fetch_jobs({'id': 's', 'kind': 'saramin', 'name': '사람인'}, {'saramin_key': 'SECRET'})
        self.assertNotIn('SECRET', str(caught.exception))

    def test_wanted_uses_headers_and_filters_query(self):
        payload = {'data': [{'id': 1, 'name': 'Frontend Engineer', 'company': {'name': 'A'}, 'address': {'location': '서울'}, 'due_time': '2026-10-31'},
                            {'id': 2, 'name': 'Sales Manager', 'company': {'name': 'B'}}]}
        with patch('sources.build_opener') as opener:
            opener.return_value.open.return_value = Response(payload)
            rows = fetch_jobs({'id': 's', 'kind': 'wanted', 'name': '원티드', 'query': 'frontend'},
                              {'wanted_client_id': 'ID', 'wanted_client_secret': 'SEC'})
            request = opener.return_value.open.call_args[0][0]
        self.assertEqual(request.get_header('Wanted-client-id'), 'ID')
        self.assertEqual([r['external_id'] for r in rows], ['1'])
        self.assertEqual(rows[0]['url'], 'https://www.wanted.co.kr/wd/1')


class AppTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = Bridge()
        self.app = CareerApp(self.temp.name, self.bridge)

    def tearDown(self):
        self.app.close()
        self.temp.cleanup()

    def wait(self, task):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            row = self.app.store.get('tasks', task['id'])
            if row['status'] in ('done', 'error'):
                return row
            time.sleep(.01)
        self.fail('task timeout')

    def test_credentials_file_is_private_and_not_in_state(self):
        self.app.post('/api/credentials', {'saramin_key': 'TOPSECRET'})
        path = Path(self.temp.name) / 'credentials.json'
        if os.name != 'nt':  # Windows has no POSIX permission bits; the file lives under the user's profile.
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertNotIn('TOPSECRET', json.dumps(self.app.state(), ensure_ascii=False))
        self.assertTrue(self.app.state()['settings']['has_saramin'])
        self.app.post('/api/credentials', {'saramin_key': ''})
        self.assertTrue(self.app.state()['settings']['has_saramin'])
        self.app.post('/api/credentials', {'clear': ['saramin_key']})
        self.assertFalse(self.app.state()['settings']['has_saramin'])
        self.assertEqual(self.app.store.list('secrets'), [])

    def test_api_source_uses_role_and_auto_sync_respects_interval(self):
        self.app.post('/api/profile', {'role': '데이터 분석가'})
        with patch('career.fetch_jobs', return_value=[]) as fetch:
            code, source = self.app.post('/api/sources', {'name': '사람인', 'kind': 'saramin'})
            self.assertEqual(code,201)
            self.assertEqual(source['query'],'데이터 분석가')
            self.assertNotIn('task_id',source);fetch.assert_not_called()
            later=datetime.now(timezone.utc)+timedelta(days=7)
            self.assertEqual(self.app.sync_due(later),[])
            self.assertFalse(self.app.scheduler.is_alive())
            code,result=self.app.post('/api/sources/'+source['id']+'/sync',{})
            self.assertEqual((code,result['code']),(410,'CODEX_ONLY'));fetch.assert_not_called()
            result=Career(self.app.store).call('career_refresh',{'source_id':source['id']})
            self.assertEqual(result['sources'][0]['status'],'done');fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[0]['query'],'데이터 분석가')
            self.assertEqual(self.app.sync_due(later),[])
        self.assertEqual(self.app.post('/api/settings',{'auto_sync_minutes':0})[0],200)
        for fields in ({'auto_sync_minutes':180},{'auto_sync_minutes':5},{'auto_evaluate':True}):
            self.assertEqual(self.app.post('/api/settings',fields)[0],410)
        self.assertEqual(self.app.settings(),{'auto_sync_minutes':0,'auto_evaluate':False})

    def test_fit_evaluation_orders_and_goes_stale(self):
        self.app.post('/api/profile', {'resume': 'Python'})
        for title in ('Sales', 'Python Developer'):
            self.app.post('/api/jobs', {'title': title, 'company': 'X', 'description': 'desc'})
        self.assertEqual(self.app.state()['settings']['pending_evaluations'], 2)
        code, result = self.app.post('/api/jobs/evaluate', {})
        self.assertEqual((code,result['code']),(410,'CODEX_ONLY'))
        self.assertEqual(self.bridge.calls,[])
        # The retained result-validation core still rejects unknown IDs and detects stale context.
        self.assertEqual(self.app.evaluate_jobs(), {'evaluated': 2})
        jobs = self.app.state()['jobs']
        self.assertEqual([j['ai']['fit'] for j in jobs], ['high', 'low'])
        self.assertEqual(self.app.state()['settings']['pending_evaluations'], 0)
        self.app.post('/api/memories', {'kind': 'goal', 'content': '데이터 직무 희망', 'scope': 'shared'})
        self.assertTrue(all(j['ai']['stale'] for j in self.app.state()['jobs']))
        self.assertIn('personal_memory', self.bridge.calls[0][0])


if __name__ == '__main__':
    unittest.main()
