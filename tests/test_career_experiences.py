"""Synthetic originals, native/GUI shared receipts, correction and privacy regressions."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from career_experiences import CareerExperiences
from career_keywords import CareerKeywords
from interviews import ConflictError
from materials import Materials
from materials_map import MaterialsMap
from store import Store
from workspace import call_tool
from importers import export_backup
from backups import restore_data

BODY='4인 팀으로 도서관 좌석 예약 서비스를 개발했습니다. 저는 중복 예약 테스트와 안내 문서 작성을 담당했습니다. 팀 전체 이용자는 50명이었으며 개인 성과 수치는 측정하지 않았습니다.'


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'data',recover=False);self.addCleanup(self.store.close)
        self.api=CareerExperiences(self.store)

    def doc(self,body=BODY,**fields):
        return self.store.create('career_documents',**(dict(text=body,sha256='original-hash',title='가상_프로젝트.md',
            source={'path':'가상_프로젝트.md'},scope='shared',status='active',source_type='user_document')|fields))

    def candidate(self,quote=BODY):
        return dict(content='4인 팀의 도서관 좌석 예약 서비스에서 중복 예약 테스트와 안내 문서 작성을 담당했습니다.',
                    quote=quote,uncertainty='개인 성과 수치는 측정하지 않았습니다.')

    def prepare(self,doc):
        return self.api.prepare([doc['id']])['prepared_ids'][0]

    def fill(self,doc):
        jid=self.prepare(doc);self.api.record(jid,0,[self.candidate()]);return jid

    def test_native_import_prepares_semantic_work_without_model_or_web(self):
        folder=Path(self.tmp.name)/'files';folder.mkdir();(folder/'경험.md').write_text(BODY, encoding='utf-8')
        scan=call_tool(self.store,'career_materials',dict(action='scan',folder=str(folder)),observe_connection=False)
        result=call_tool(self.store,'career_materials',dict(action='import',scan_id=scan['scan_id'],paths=['경험.md'],scope='shared'),observe_connection=False)
        jid=result['experiences']['prepared_ids'][0]
        chunk=call_tool(self.store,'career_experiences',dict(action='chunk',job_id=jid,index=0),observe_connection=False)
        self.assertEqual(chunk['text'],BODY)
        self.assertFalse(self.store.list('memories'))
        self.assertIn('역할',chunk['instructions'])
        self.api.record(jid,0,[self.candidate()])
        self.assertEqual(self.api.status()['completed'],1)

    def test_auto_experience_quote_and_map_original_link(self):
        doc=self.doc();self.fill(doc)
        memory=self.store.active_memories(True)[0]
        self.assertEqual(memory['verification'],'source_derived')
        self.assertEqual(memory['source_quote'],BODY)
        self.assertEqual(memory['evidence'][0]['document_id'],doc['id'])
        graph=MaterialsMap(self.store).read()
        self.assertTrue(any(e['source']=='memory:'+memory['id'] and e['target']=='document:'+doc['id'] and e['origin']=='document' for e in graph['edges']))

    def test_reimport_and_native_resume_do_not_duplicate_or_resurrect_correction(self):
        doc=self.doc();jid=self.prepare(doc)
        self.assertEqual(self.api.prepare([doc['id']])['prepared_ids'],[jid])
        self.api.record(jid,0,[self.candidate()])
        original=self.store.active_memories()[0]
        corrected=self.store.save_memory(dict(content='저는 안내 문서 작성만 맡았습니다.',kind='experience',scope='shared',source='사용자 정정',supersedes=original['id']))
        self.assertEqual(corrected['source_quote'],BODY)
        self.assertEqual(corrected['verification'],'user_corrected')
        self.assertEqual(self.api.prepare([doc['id']],native=False)['prepared_ids'],[])
        self.assertTrue(self.api.record(jid,0,[self.candidate()])['already'])
        self.assertEqual(len(self.store.active_memories()),1)
        self.assertEqual(self.store.get('career_documents',doc['id'])['text'],BODY)
        with self.assertRaises(ConflictError):self.api.record(jid,0,[dict(self.candidate(),content='다른 경험 요약입니다.')])

    def test_all_chunks_processed_no_tail_loss_and_partial_retry(self):
        doc=self.doc('배경 기록입니다. '*4000+'\n\n'+BODY);jid=self.prepare(doc)
        count=self.api.chunk(jid,0)['total'];self.assertGreater(count,1)
        self.api.record(jid,0,[]);self.api.fail(jid,'합성 연결 오류')
        self.assertEqual(self.api.status()['completed'],0)
        self.assertEqual(self.api.prepare([doc['id']])['prepared_ids'],[jid])
        for index in range(1,count):
            chunk=self.api.chunk(jid,index)
            self.api.record(jid,index,[self.candidate()] if BODY in chunk['text'] else [])
        self.assertEqual(self.api.status()['completed'],1)
        self.assertEqual(len(self.store.active_memories()),1)

    def test_invalid_quote_is_atomic_and_not_fake_success(self):
        jid=self.prepare(self.doc())
        with self.assertRaises(ValueError): self.api.record(jid,0,[self.candidate(),self.candidate('원문에 없는 가짜 성과를 주장했습니다.')])
        self.assertEqual(self.store.list('memories'),[])
        self.assertFalse(self.api.chunk(jid,0)['already_recorded'])

    def test_new_original_version_retains_user_correction_precedence(self):
        original=self.doc();self.fill(original)
        memory=self.store.active_memories()[0]
        corrected=self.store.save_memory(dict(content='저는 안내 문서만 작성했습니다.',kind='experience',scope='shared',supersedes=memory['id']))
        self.store.update('career_documents',original['id'],status='superseded')
        doc=self.doc(BODY+'\n자료의 부록만 변경했습니다.',supersedes=original['id'])
        jid=self.prepare(doc);chunk=self.api.chunk(jid,0)
        self.assertEqual(chunk['corrections'][0]['content'],corrected['content'])
        self.api.record(jid,0,[self.candidate()])
        self.assertEqual(len(self.store.list('memories')),3)
        self.assertEqual(self.store.active_memories()[0]['content'],corrected['content'])
        self.assertEqual(self.store.active_memories()[0]['source_document_id'],doc['id'])

    def test_default_excludes_private_posting_ai_and_practice(self):
        self.doc(scope='personal');self.doc(doc_type='posting');self.doc(source_type='ai_generated');self.doc(source_type='interview_practice')
        self.assertEqual(self.api.prepare()['prepared_ids'],[])
        private=self.doc(scope='personal');self.fill(private)
        self.assertEqual(self.store.active_memories(True),[])
        with self.assertRaises(ValueError):
            self.store.save_memory(dict(content='개인 자료를 공유하려는 정정',scope='shared',kind='experience',supersedes=self.store.active_memories()[0]['id']))

    def test_explicit_private_import_has_visible_progress_and_retry_without_scanning_other_private_files(self):
        selected=self.doc(scope='personal');unselected=self.doc('선택하지 않은 개인 자료입니다.',scope='personal')
        jid=self.api.prepare([selected['id']],native=False)['prepared_ids'][0]
        self.assertEqual(self.api.status()['active'],1)
        self.assertEqual(self.api.status()['documents'],1)
        self.api.fail(jid,'합성 오류')
        self.assertEqual(self.api.status()['errors'],1)
        self.assertEqual(self.api.prepare(native=False)['prepared_ids'],[jid])
        self.assertNotIn(unselected['id'],str(self.api.status()))

    def test_scope_or_source_change_revokes_derived_memory_keyword_and_map(self):
        doc=self.doc();self.fill(doc)
        self.store.update('career_documents',doc['id'],scope='personal')
        self.assertEqual(self.store.active_memories(True),[])
        self.assertEqual(self.store.memory_records()[0]['status'],'source_stale')
        self.assertFalse(any(s[0].startswith('memory:') for s in CareerKeywords(self.store)._sources()[0]))
        from interviews import Interviews
        self.assertEqual(Interviews(self.store)._active_memories_raw(self.store.db),[])
        self.assertFalse(any(n['kind']=='experience' for n in MaterialsMap(self.store).read()['nodes']))
        self.store.update('career_documents',doc['id'],scope='shared',text='변경된 원문입니다.')
        self.assertEqual(self.store.active_memories(True),[])
        self.store.update('career_documents',doc['id'],text=BODY,source_type='ai_generated')
        self.assertEqual(self.store.active_memories(True),[])
        self.assertFalse(any(n['kind']=='experience' for n in MaterialsMap(self.store).read()['nodes']))

    def test_two_connections_store_one_copy_with_same_receipt(self):
        doc=self.doc();jid=self.prepare(doc)
        other=Store(self.store.directory,recover=False);self.addCleanup(other.close)
        barrier=threading.Barrier(2)
        def save(store):
            barrier.wait();return CareerExperiences(store).record(jid,0,[self.candidate()])
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(save,[self.store,other]))
        self.assertEqual(sum(r['saved'] for r in results),1)
        self.assertEqual(len(self.store.active_memories()),1)

    def test_runner_reads_korean_codex_config_as_utf8_under_cp949_default(self):
        from unittest.mock import patch
        config_dir=Path(self.tmp.name)/'synthetic-codex';config_dir.mkdir()
        config=config_dir/'config.toml'
        config.write_text('# 사용자 설정: 한글 주석과 경로\nmodel = "gpt-6.1-sol"\n',encoding='utf-8')
        with self.assertRaises(UnicodeDecodeError): config.read_bytes().decode('cp949')
        jid=self.api.prepare([self.doc()['id']],native=False)['prepared_ids'][0]
        candidate=self.candidate()
        class Bridge:
            def connect(self,**kw):return {'connected':True}
            def experience_suggestions(self,chunk,model,**kw):
                self.model=model
                return {'candidates':[candidate]}
            def close(self):self.closed=True
        original=Path.read_text
        def windows_read(path,*args,**kwargs):
            if path==config and not args and 'encoding' not in kwargs:
                kwargs['encoding']='cp949'
            return original(path,*args,**kwargs)
        bridge=Bridge()
        with patch.dict('os.environ',{'CODEX_HOME':str(config_dir)}), patch.object(Path,'read_text',windows_read):
            result=self.api.run([jid],bridge)
        self.assertEqual(result['completed'],1)
        self.assertEqual(result['errors'],0)
        self.assertEqual(bridge.model,'gpt-6.1-sol')
        self.assertTrue(bridge.closed)
        self.assertEqual(self.store.active_memories()[0]['source_quote'],BODY)

    def test_runner_retries_bad_format_once_then_reports_error(self):
        doc=self.doc();jid=self.api.prepare([doc['id']],native=False)['prepared_ids'][0]
        class Bridge:
            calls=0
            def connect(self,**kw):return {'connected':True}
            def experience_suggestions(self,*a,**kw):self.calls+=1;return {'candidates':[dict(content='가짜 근거 문장',quote='원문에 없으며 가짜인 인용입니다.',uncertainty='')]}
            def close(self):self.closed=True
        bridge=Bridge();result=self.api.run([jid],bridge)
        self.assertEqual(bridge.calls,2);self.assertEqual(result['errors'],1)
        self.assertEqual(self.store.active_memories(),[]);self.assertTrue(bridge.closed)

    def test_backup_preserves_experience_and_pauses_unfinished_jobs(self):
        self.fill(self.doc());other=self.doc(BODY+'추가 활동 기록입니다.');self.api.prepare([other['id']],native=False)
        target=Store(Path(self.tmp.name)/'restored',recover=False);self.addCleanup(target.close)
        restore_data(target,export_backup(self.store,'0.12.0')[0])
        self.assertEqual(len(target.active_memories()),1)
        jobs=CareerExperiences(target)._jobs()
        self.assertEqual(sorted(j['status'] for j in jobs),['done','error'])

    def test_restart_does_not_silently_repeat_model_calls(self):
        doc=self.doc();jid=self.api.prepare([doc['id']],native=False)['prepared_ids'][0]
        self.api.recover();self.assertEqual(self.store.get('settings',jid)['status'],'error')
        self.assertEqual(self.api.status()['errors'],1)

    def test_stale_execution_cannot_commit_or_fail_new_owner(self):
        jid=self.prepare(self.doc());self.store.update('settings',jid,status='running',owner='new')
        with self.assertRaises(ConflictError):self.api.record(jid,0,[self.candidate()],owner='old')
        self.api.fail(jid,'이전 오류',owner='old')
        self.assertEqual(self.store.get('settings',jid)['status'],'running')
        self.assertEqual(self.store.active_memories(),[])

    def test_web_import_starts_once_status_polls_do_not_start_models_and_failure_keeps_original(self):
        from server import CareerApp
        app=CareerApp.__new__(CareerApp);app.store=self.store
        queued=[]
        app.submit=lambda kind,function,**kw:queued.append((kind,function))
        data=dict(text=BODY,title='프로젝트 경험.md',scope='shared',request_id='import-once')
        code,result=app.post('/api/materials/text',data)
        self.assertEqual(code,201);self.assertEqual(result['experiences']['active'],1)
        app.post('/api/materials/text',data)
        app.post('/api/career-experiences',{'action':'status'})
        app.post('/api/career-experiences',{'action':'analyze'})
        self.assertEqual(len(queued),1)
        doc=self.store.get('career_documents',result['document_ids'][0])
        self.assertEqual(doc['text'],BODY)
        def unavailable(*args,**kwargs): raise OverflowError('합성 대기열 오류')
        app.submit=unavailable
        from career_pipeline import CareerPipeline
        CareerPipeline(self.store).fail('합성 첫 작업 중단')
        data=dict(data,request_id='import-two',text=BODY+'두 번째 활동입니다.')
        code,result=app.post('/api/materials/text',data)
        self.assertEqual(code,201);self.assertEqual(result['saved'],1)
        self.assertGreaterEqual(result['experiences']['errors'],1)
        self.assertEqual(result['experiences']['pipeline']['status'],'error')

    def test_demo_status_does_not_execute_models(self):
        from demo import DemoApp
        app=DemoApp.__new__(DemoApp);app.store=self.store
        self.doc()
        code,state=app.post('/api/career-experiences',{'action':'status'})
        self.assertEqual(code,200);self.assertTrue(state['read_only'])
        self.assertEqual(app.post('/api/career-experiences',{'action':'analyze'})[0],403)
        self.assertEqual(self.store.list('memories'),[])


if __name__=='__main__':unittest.main()
