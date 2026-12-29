import json
import sys
import tempfile
import time
import threading
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store
from server import CareerApp
from career import Career
from workspace import call_tool, capture
from test_bridge import ProtocolBridge

def candidate(quote, **fields):
    return dict(source_quote=quote, kind='goal', scope='shared', subject='self', supersedes='', duplicate_of='', **fields)

class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.store=Store(self.temp.name)
    def tearDown(self):
        self.store.close(); self.temp.cleanup()
    def turn(self,message):
        return self.store.create('conversations',message=message,status='done',memory_status='pending')
    def test_atomic_validation_and_retry(self):
        turn=self.turn('나는 PM을 목표로 한다.')
        with self.assertRaises(ValueError): self.store.apply_extraction(turn['id'],[candidate(turn['message']),candidate('없는 사실')])
        self.assertEqual(self.store.list('memories'),[])
        ids=self.store.apply_extraction(turn['id'],[candidate(turn['message'])])
        self.assertEqual(self.store.apply_extraction(turn['id'],[candidate('다시 생성해도 무시')]),ids)
        row=self.store.get('memories',ids[0]);self.assertEqual(row['source_quote'],turn['message']);self.assertEqual(row['conversation_id'],turn['id'])
    def test_duplicate_and_correction_keep_evidence(self):
        a=self.turn('나는 PM을 목표로 한다.');old=self.store.apply_extraction(a['id'],[candidate(a['message'])])[0]
        b=self.turn('나는 PM을 목표로 한다.');self.assertEqual(self.store.apply_extraction(b['id'],[candidate(b['message'])]),[old])
        self.assertEqual(len(self.store.get('memories',old)['evidence']),2)
        c=self.turn('정정할게. 나는 디자이너가 목표야.')
        item=candidate(c['message']);item['supersedes']=old
        new=self.store.apply_extraction(c['id'],[item])[0]
        self.assertEqual(self.store.get('memories',old)['status'],'superseded')
        self.assertEqual([r['id'] for r in self.store.retrieve_memories('목표')],[new])
    def test_private_boundary_cannot_be_widened_automatically(self):
        a=self.turn('내 건강 정보');item=candidate(a['message']);item['scope']='personal'
        old=self.store.apply_extraction(a['id'],[item])[0]
        b=self.turn('내 건강 정보 정정');item=candidate(b['message']);item['supersedes']=old
        self.store.apply_extraction(b['id'],[item]);self.assertEqual(self.store.active_memories(True),[])
    def test_stale_retry_cannot_overwrite_recent_fact(self):
        early=self.turn('옛 목표')
        later=self.turn('새 목표');old=self.store.apply_extraction(later['id'],[candidate(later['message'])])[0]
        item=candidate(early['message']);item['supersedes']=old
        with self.assertRaises(ValueError):self.store.apply_extraction(early['id'],[item])
        self.assertEqual(self.store.get('memories',old)['status'],'active')
    def test_other_subject_rejected(self):
        a=self.turn('친구가 PM이다.');item=candidate(a['message']);item['subject']='friend'
        with self.assertRaises(ValueError):self.store.apply_extraction(a['id'],[item])
    def test_old_memory_recall_and_budget(self):
        a=self.turn('나는 해양로봇 개발 프로젝트를 했다.');old=self.store.apply_extraction(a['id'],[candidate(a['message'])])[0]
        for i in range(150):self.store.save_memory(dict(content=f'일반 메모 {i}',kind='context',scope='shared',source='test'))
        got=self.store.retrieve_memories('해양로봇 프로젝트',limit=5,budget=4000)
        self.assertEqual(got[0]['id'],old);self.assertLessEqual(len(got),5)
        self.assertLessEqual(sum(len(json.dumps(r,ensure_ascii=False)) for r in got),4000)
    def test_restart_exposes_unprocessed_old_chats(self):
        a=self.turn('처리 전 입력');self.store.close();self.store=Store(self.temp.name)
        self.assertEqual(self.store.get('conversations',a['id'])['memory_status'],'error')
        self.assertEqual(self.store.get('conversations',a['id'])['message'],'처리 전 입력')
    def test_empty_extraction_receipt(self):
        a=self.turn('안녕');self.store.apply_extraction(a['id'],[])
        self.assertEqual(self.store.get('conversations',a['id'])['memory_status'],'done')

class StructuredBridgeTests(unittest.TestCase):
    def test_single_turn_answer_and_memories_schema(self):
        value={'answer':'답변','memories':[candidate('나는 PM 지망생이다.')]}
        b=ProtocolBridge(messages=[('final_answer',json.dumps(value,ensure_ascii=False))])
        self.assertEqual(b.answer({},[],[],'나는 PM 지망생이다.',''),value)
        self.assertIn('outputSchema',b.calls[1][1]);self.assertEqual(len(b.calls),2)
    def test_invalid_json_is_not_silently_promoted(self):
        b=ProtocolBridge(messages=[('final_answer','평문 답변')])
        with self.assertRaises(ValueError):b.answer({},[],[],'입력','')

class FakeBridge:
    def connect(self):return {}
    def status(self):return {}
    def close(self):pass
    def answer(self,profile,memories,history,message,model):
        self.history=history;self.memories=memories
        return {'answer':'답변', 'memories':[candidate('없는 원문')] if message=='실패 검증' else [candidate(message)]}
    def extract_memories(self,memories,message,model):return {'answer':'','memories':[candidate(message)]}

class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.bridge=FakeBridge();self.app=CareerApp(self.temp.name,self.bridge)
    def tearDown(self):self.app.close();self.temp.cleanup()
    def wait(self,id):
        for _ in range(200):
            r=self.app.store.get('conversations',id)
            if r.get('memory_status') in ('done','error'):return r
            time.sleep(.01)
        self.fail('timeout')
    def test_failure_keeps_answer_and_retry_is_idempotent(self):
        self.assertEqual(self.app.post('/api/assistant',{'message':'실패 검증'})[0],410)
        a=capture(self.app.store,'실패 검증','native','failure')
        self.app.store.update('conversations',a['id'],text='답변')
        with self.assertRaises(ValueError):call_tool(self.app.store,'memory_commit',dict(conversation_id=a['id'],candidates=[candidate('없는 원문')]))
        r=self.app.store.get('conversations',a['id'])
        self.assertEqual(r['text'],'답변');self.assertEqual(r['message'],'실패 검증')
        self.assertEqual(r['memory_status'],'pending')
        self.assertEqual(self.app.post('/api/conversations/'+a['id']+'/memory-retry',{})[0],410)
        receipt=call_tool(self.app.store,'memory_commit',dict(conversation_id=a['id'],candidates=[candidate(a['message'])]))
        self.assertEqual(call_tool(self.app.store,'memory_commit',dict(conversation_id=a['id'],candidates=[candidate(a['message'])])),receipt)
        self.assertEqual(self.app.store.get('conversations',a['id'])['memory_status'],'done')
        self.assertEqual(len(self.app.store.list('memories')),1)

    def test_career_can_use_chat_memory_without_resume(self):
        a=capture(self.app.store,'나는 데이터 프로젝트를 수행했다','native','experience')
        receipt=call_tool(self.app.store,'memory_commit',dict(conversation_id=a['id'],candidates=[candidate(a['message'])]))
        job=self.app.store.create('jobs',title='직무',company='회사',description='프로젝트')
        self.assertEqual(self.app.post('/api/applications',dict(job_id=job['id']))[0],410)
        context=Career(self.app.store).call('career_context',dict(job_id=job['id'],query='프로젝트'))
        self.assertEqual(self.app.store.profile()['resume'],'')
        evidence=next((eid,e) for eid,e in context['evidence_catalog'].items() if e['text'] and a['message'] in e['text'])
        saved=Career(self.app.store).call('career_application_save',dict(job_id=job['id'],request_id='memory-draft',
            context_id=context['context_id'],evidence_refs=[dict(evidence_id=evidence[0],quote=a['message'])],
            answers=[dict(number=1,question='경험',text='초안')]))
        self.assertEqual(self.app.store.get('applications',saved['application_id'])['evidence_refs'][0]['quote'],a['message'])
        self.assertEqual(self.app.store.get('memories',receipt['memory_ids'][0])['conversation_id'],a['id'])

    def test_queued_turn_uses_previous_committed_memory_and_answer(self):
        # Native capture preserves both turns; explicit commits make preceding memory available.
        a=capture(self.app.store,'나는 디자이너야','native','first')
        self.app.store.update('conversations',a['id'],text='이전 답변')
        b=capture(self.app.store,'나는 PM도 관심 있어','native','second')
        self.assertEqual({r['id'] for r in call_tool(self.app.store,'memory_pending',{})['conversations']},{a['id'],b['id']})
        call_tool(self.app.store,'memory_commit',dict(conversation_id=a['id'],candidates=[candidate(a['message'])]))
        recalled=call_tool(self.app.store,'memory_search',{'query':'디자이너'})
        self.assertTrue(any(m['content']==a['message'] for m in recalled['memories']))
        other=Store(self.temp.name,recover=False)
        try:
            self.assertEqual(other.get('conversations',a['id'])['text'],'이전 답변')
            call_tool(other,'memory_commit',dict(conversation_id=b['id'],candidates=[candidate(b['message'])]))
        finally:other.close()
        self.assertEqual(call_tool(self.app.store,'memory_pending',{})['conversations'],[])
        self.assertEqual({m['content'] for m in self.app.store.active_memories()},{a['message'],b['message']})

    def test_native_concurrent_commit_two_connections_records_once(self):
        row=capture(self.app.store,'동시 저장할 사용자 원문','native','concurrent')
        barrier=threading.Barrier(2);results=[];errors=[]
        def worker():
            store=Store(self.temp.name,recover=False)
            try:
                barrier.wait(timeout=5)
                results.append(call_tool(store,'memory_commit',dict(conversation_id=row['id'],candidates=[candidate(row['message'])])))
            except Exception as exc:errors.append(exc)
            finally:store.close()
        workers=[threading.Thread(target=worker) for _ in range(2)]
        for worker in workers:worker.start()
        for worker in workers:worker.join(timeout=10)
        self.assertFalse(any(worker.is_alive() for worker in workers))
        self.assertEqual(errors,[]);self.assertEqual(len(results),2)
        self.assertEqual(results[0],results[1])
        self.assertEqual(len(self.app.store.list('memories')),1)
        self.assertEqual(self.app.store.get('conversations',row['id'])['memory_status'],'done')
