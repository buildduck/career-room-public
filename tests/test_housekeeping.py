import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import CareerApp
from career import Career
from interviews import ConflictError


class Bridge:
    def status(self):
        return {'connected': True, 'models': []}
    def connect(self):
        return self.status()
    def close(self):
        pass


class HousekeepingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.app = CareerApp(self.temp.name, Bridge()); self.addCleanup(self.app.close)

    def application(self):
        job = self.app.store.create('jobs', title='마케터', company='예시', description='캠페인 ' * 1000, active=True, source_id=None)
        return job, self.app.store.create('applications', job_id=job['id'], title='마케터', company='예시', profile_snapshot={'resume': '비밀 이력' * 100},
                                          job_snapshot=job, questions='1. 동기 (공백 포함 50자 이내)', status='done', error='',
                                          markdown='# 조사\n내용\n## 문항 1. 동기\n원래 답변\n# 제출 전 확인사항\n- x', review={'checklist': {}, 'labels': {}})

    def test_state_is_slim_and_hide_restore(self):
        job, app = self.application()
        state = self.app.state()
        listed = state['jobs'][0]
        self.assertEqual(len(listed['description']), 600)
        self.assertTrue(listed['description_truncated'])
        self.assertNotIn('profile_snapshot', state['applications'][0])
        self.assertNotIn('비밀 이력', json.dumps(state['applications'], ensure_ascii=False))
        self.app.post(f'/api/jobs/{job["id"]}/hide', {})
        self.app.post(f'/api/applications/{app["id"]}/hide', {})
        state = self.app.state()
        self.assertEqual((state['jobs'], state['applications']), ([], []))
        self.assertEqual(len(self.app.store.list('jobs')), 1)
        self.app.post(f'/api/jobs/{job["id"]}/restore', {})
        self.app.post(f'/api/applications/{app["id"]}/restore', {})
        self.assertEqual(len(self.app.state()['applications']), 1)

    def test_edit_answer_keeps_history_and_updates_length_check(self):
        job,app=self.application();api=Career(self.app.store)
        self.assertEqual(self.app.post(f'/api/applications/{app["id"]}/edit',{'number':1,'body':'가'*60})[0],410)
        # First capture legacy content as a native version before revising its answer.
        first=api.call('career_application_save',dict(request_id='legacy-version',job_id=job['id'],application_id=app['id'],revision=0,
            answers=[dict(number=1,question='동기',text='원래 답변')],analysis='제출 전 확인사항: x'))
        submitted=api.call('career_submitted_version',dict(application_id=app['id'],request_id='freeze-before-edit'))
        before=self.app.store.get('applications',app['id'])['markdown']
        changed=api.call('career_application_save',dict(request_id='edit-answer',job_id=job['id'],application_id=app['id'],revision=1,
            answers=[dict(number=1,question='동기',text='가'*60)]))
        saved=self.app.store.get('applications',app['id'])
        self.assertIn('가'*60,saved['markdown'])
        self.assertEqual(saved['analysis'],'제출 전 확인사항: x')
        self.assertEqual(Path(first['path']).read_text(encoding='utf-8'),before)
        self.assertEqual(self.app.store.get('application_versions',submitted['id'])['markdown'],before)
        self.assertEqual(changed['answers'][0]['counts']['with_spaces'],60)
        self.assertEqual(self.app.state()['applications'][0]['answer_checks'][0]['state'],'over')
        with self.assertRaises(ValueError):api.call('career_application_save',dict(request_id='invalid-number',job_id=job['id'],
            application_id=app['id'],revision=2,questions=saved['questions'],answers=[dict(number=9,question='없는 문항',text='x')]))
        with self.assertRaises(ConflictError):api.call('career_application_save',dict(request_id='stale-edit',job_id=job['id'],
            application_id=app['id'],revision=1,answers=[dict(number=1,question='동기',text='stale')]))
        self.assertEqual(self.app.store.get('applications',app['id'])['markdown'],saved['markdown'])

    def test_clear_finished_tasks_and_queue(self):
        done = self.app.store.create('tasks', kind='sync', status='done')
        running = self.app.store.create('tasks', kind='application', status='running', label='지원서 초안 작성', detail='예시')
        self.app.store.create('tasks', kind='evaluate', status='queued')
        state = self.app.with_readiness(self.app.state())
        self.assertEqual(state['queue'], {'running': {'label': '지원서 초안 작성', 'detail': '예시'}, 'waiting': 1})
        self.assertGreaterEqual(self.app.post('/api/tasks/clear', {})[1]['removed'], 1)
        ids = {t['id'] for t in self.app.store.list('tasks')}
        self.assertNotIn(done['id'], ids)
        self.assertIn(running['id'], ids)

    def test_state_speed_with_many_jobs(self):
        self.app.store.save_profile({'resume': '파이썬 SQL 마케팅 ' * 300, 'role': '마케팅 데이터', 'preferences': '서울 원격'})
        for i in range(400):
            self.app.store.create('jobs', title=f'마케터 {i}', company=f'회사{i}', description='파이썬 SQL 캠페인 ' * 200, active=True, source_id=None)
        self.app.state()
        start = time.monotonic(); self.app.state()
        self.assertLess(time.monotonic() - start, 0.5)


if __name__ == '__main__':
    unittest.main()
