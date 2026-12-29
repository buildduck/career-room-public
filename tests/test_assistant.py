import sys
from pathlib import Path
import tempfile
import time
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import CareerApp
from store import Store
from career import Career
from workspace import call_tool, capture

class Bridge:
    fail = False
    def connect(self): return {}
    def status(self): return {}
    def close(self): pass
    def answer(self, *args):
        self.context = args
        if self.fail: raise RuntimeError('offline')
        return {'answer':'테스트 답변','memories':[]}
    def generate(self, *args):
        self.context = args
        return '테스트 지원서'

class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = Bridge()
        self.app = CareerApp(self.temp.name, self.bridge)
    def tearDown(self):
        self.app.close()
        self.temp.cleanup()
    def memory(self, text, scope='shared', supersedes=''):
        return self.app.post('/api/memories', dict(kind='fact', content=text, scope=scope, supersedes=supersedes))[1]
    def finish(self, collection, identifier):
        for _ in range(100):
            row = self.app.store.get(collection, identifier)
            if row['status'] in ('done','error'): return row
            time.sleep(.01)
        self.fail('task did not finish')
    def test_correction_preserves_history_and_is_atomic(self):
        first = self.memory('이전')
        new = self.memory('정정', supersedes=first['id'])
        self.assertEqual(self.app.store.get('memories',first['id'])['status'],'superseded')
        self.assertEqual(self.app.store.active_memories()[0]['id'],new['id'])
        with self.assertRaises(ValueError): self.memory('실패', supersedes=first['id'])
        with self.assertRaises(KeyError): self.memory('실패', supersedes='unknown')
        self.assertEqual(len(self.app.store.list('memories')),2)
    def test_career_uses_only_current_shared_memories(self):
        old=self.memory('old')
        shared=self.memory('shared',supersedes=old['id'])
        self.memory('private','personal')
        self.app.store.save_profile({'resume':'이력','name':'사용자'})
        job=self.app.store.create('jobs', title='직무',company='회사',description='공고')
        self.assertEqual(self.app.post('/api/applications',dict(job_id=job['id']))[0],410)
        context=Career(self.app.store).call('career_context',dict(job_id=job['id'],query='경험'))
        snapshot=self.app.store.get('career_contexts',context['context_id'])
        self.assertEqual([m['id'] for m in snapshot['memories_snapshot']],[shared['id']])
        self.assertNotIn('private',str(context))
        memory_evidence=[e for e in context['evidence_catalog'].values() if e['source_type']=='memory']
        self.assertEqual([e['memory_id'] for e in memory_evidence],[shared['id']])
        self.assertEqual(memory_evidence[0]['supersedes'],old['id'])
        receipt=Career(self.app.store).call('career_application_save',dict(request_id='shared-draft',job_id=job['id'],
            context_id=context['context_id'],answers=[dict(number=1,question='동기',text='테스트 지원서')]))
        self.assertEqual(self.app.store.get('applications',receipt['application_id'])['status'],'done')
        self.assertFalse(hasattr(self.bridge,'context'))

    def test_assistant_without_resume_persists_input_and_does_not_promote_output(self):
        self.memory('선호','personal')
        self.assertEqual(self.app.post('/api/assistant',{'message':'계획을 세워줘'})[0],410)
        turn=call_tool(self.app.store,'memory_capture',{'message':'계획을 세워줘'})
        context=call_tool(self.app.store,'memory_search',{'query':'선호'})
        self.assertEqual(context['memories'][0]['content'],'선호')
        self.app.store.update('conversations',turn['id'],text='AI의 테스트 답변')
        call_tool(self.app.store,'memory_commit',dict(conversation_id=turn['id'],candidates=[]))
        self.assertEqual(len(self.app.store.list('memories')),1)
        other=Store(self.temp.name,recover=False)
        try:
            self.assertEqual(other.get('conversations',turn['id'])['message'],'계획을 세워줘')
            self.assertEqual(other.get('conversations',turn['id'])['text'],'AI의 테스트 답변')
        finally:other.close()

    def test_failure_retains_user_input(self):
        self.assertEqual(self.app.post('/api/assistant',{'message':'보존할 원문'})[0],410)
        row=capture(self.app.store,'보존할 원문','native','failed')
        bad=dict(source_quote='원문에 없는 AI 답변',subject='self',kind='fact',scope='shared',supersedes='',duplicate_of='')
        with self.assertRaises(ValueError):call_tool(self.app.store,'memory_commit',dict(conversation_id=row['id'],candidates=[bad]))
        saved=self.app.store.get('conversations',row['id'])
        self.assertEqual(saved['message'],'보존할 원문')
        self.assertEqual(saved['text'],'')
        self.assertEqual(saved['memory_status'],'pending')
        self.assertIn(row['id'],[r['id'] for r in call_tool(self.app.store,'memory_pending',{})['conversations']])
        self.assertEqual(self.app.store.list('memories'),[])

    def test_restart_marks_interrupted_conversation(self):
        turn=self.app.store.create('conversations', message='원문', status='running')
        # A restart means the old process/lease ended. A second live reader is
        # covered separately and must preserve its peer's in-flight work.
        self.app.close()
        other=Store(self.temp.name)
        self.assertEqual(other.get('conversations',turn['id'])['status'],'error')
        other.close()
