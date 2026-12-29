"""Whole-chain synthetic regressions: same native/web data, no real user DB."""
import copy
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from store import Store
from career_pipeline import CareerPipeline, KEY
from career_keywords import CareerKeywords
from career_experiences import CareerExperiences
from career_discovery import CareerDiscovery
from career_fit import CareerFit, empty_requirements
from interviews import ConflictError
from workspace import call_tool
from importers import export_backup
from backups import restore_data

BODY='4인 팀의 도서관 예약 서비스를 만들며 저는 중복 예약 테스트와 이용 안내 문서 작성을 담당했습니다. 개인 성과 수치는 측정하지 않았습니다.'


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'data',recover=False);self.addCleanup(self.store.close)
        self.pipeline=CareerPipeline(self.store);self.kw=CareerKeywords(self.store)
        self.events=[];self.on_keywords=None;self.on_experience=None;self.on_discover=None
        self.job_results=[]

    def doc(self,body=BODY,**fields):
        return self.store.create('career_documents',**(dict(text=body,sha256='sha',title='가상경험.md',source={'path':'가상경험.md'},
            scope='shared',status='active',source_type='user_document')|fields))

    def candidate(self,source,term='문서 작성'):
        return dict(term=term,category='skill',reason='이용 안내 문서를 작성한 본인 행동에 기반한 제안입니다.',
                    evidence=[dict(source_id=source['source_id'],quote=source['text'][:100])])

    def bridge(self):
        test=self
        class Bridge:
            def connect(self,**kw):return dict(connected=True)
            def close(self):pass
            def experience_suggestions(self,chunk,model,**kw):
                test.events.append('experience')
                if test.on_experience:test.on_experience()
                return dict(candidates=[dict(content='도서관 예약 서비스의 중복 예약 테스트와 안내 문서 작성을 담당했습니다.',quote=chunk['text'][:200],uncertainty='')])
            def experience_grouping(self,chunk,model='',**kw):
                test.events.append('organize')
                return dict(groups=[dict(experience_id='',title='도서관 예약 서비스',
                    claim_ids=[c['id'] for c in chunk['claims']],labels=[],
                    facets={k:'' for k in ('project','organization','period_start','period_end','role')},uncertainty='')])
            def keyword_suggestions(self,sources,model,**kw):
                test.events.append('keywords')
                if test.on_keywords:test.on_keywords()
                return dict(candidates=[test.candidate(sources[0]),test.candidate(sources[0],'Python'),test.candidate(sources[0],'삭제한 표현')])
            def discover_jobs(self,context,model,opened):
                test.events.append('jobs');test.search_context=context
                if test.on_discover:test.on_discover()
                opened.extend(j['url'] for j in test.job_results)
                return dict(jobs=test.job_results,notes=['합성 원문 확인'])
        return Bridge()

    def finish_native_keywords(self,aid):
        for index in range(self.kw.analysis(aid)['progress']['total']):
            source=self.kw.chunk(aid,index)['sources'][0]
            self.kw.record(aid,index,[self.candidate(source)])

    def confirm(self):
        return CareerFit(self.store).save(request_id='confirm',revision=0,career_level='entry',experience_months=0,role='서비스 운영',location='서울')

    def test_web_chain_keeps_corrections_priorities_deleted_and_fit(self):
        self.kw.save(0,[dict(term='Python',priority='excluded'),dict(term='서비스 운영',priority='high'),dict(term='삭제한 표현',priority='normal')],'first')
        self.kw.save(1,[dict(term='Python',priority='excluded'),dict(term='서비스 운영',priority='high')],'delete')
        fit=CareerFit(self.store).save(request_id='fit',revision=0,career_level='entry',experience_months=0,role='서비스 운영',location='서울')
        doc=self.doc();jid=CareerExperiences(self.store).prepare([doc['id']])['prepared_ids'][0]
        CareerExperiences(self.store).record(jid,0,[dict(content='도서관 예약 서비스에서 테스트와 안내 문서를 작성했습니다.',quote=BODY,uncertainty='')])
        memory=self.store.active_memories()[0]
        corrected=self.store.save_memory(dict(content='저는 안내 문서 작성만 담당했습니다.',kind='experience',scope='shared',supersedes=memory['id']))
        state,launch=self.pipeline.enqueue([doc['id']]);self.assertTrue(launch)
        result=self.pipeline.run(self.bridge)
        self.assertEqual(result['status'],'ready');self.assertEqual(result['found_count'],0)
        self.assertEqual(self.kw.get()['items'],[dict(term='Python',priority='excluded'),dict(term='서비스 운영',priority='high'),dict(term='문서 작성',priority='normal')])
        self.assertEqual(self.store.active_memories()[0]['id'],corrected['id'])
        self.assertEqual(CareerFit(self.store).get()['revision'],fit['revision'])
        self.assertEqual(self.search_context['criteria']['role'],'서비스 운영')
        self.assertNotIn('Python',str(self.search_context));self.assertNotIn(BODY,str(self.search_context))
        self.assertEqual(self.pipeline.enqueue([doc['id']])[1],False)

    def test_native_serverless_import_to_jobs_uses_same_contracts(self):
        files=Path(self.tmp.name)/'files';files.mkdir();(files/'경험.md').write_text(BODY, encoding='utf-8')
        def call(name,**args):return call_tool(self.store,name,args,observe_connection=False)
        scan=call('career_materials',action='scan',folder=str(files))
        result=call('career_materials',action='import',scan_id=scan['scan_id'],paths=['경험.md'],scope='shared')
        gen=result['pipeline']['generation']
        step=call('career_pipeline',action='advance',generation=gen)
        self.assertEqual(step['tool'],'career_experiences')
        for jid in step['job_ids']:
            chunk=call('career_experiences',action='chunk',job_id=jid,index=0)
            call('career_experiences',action='record',job_id=jid,index=0,candidates=[dict(content='도서관 예약 서비스의 안내 문서를 작성했습니다.',quote=chunk['text'],uncertainty='')])
        step=call('career_pipeline',action='advance',generation=gen)
        self.assertEqual(step['tool'],'career_experience_catalog')
        organized=step['analysis']
        for index in range(organized['total']):
            chunk=call('career_experience_catalog',action='chunk',analysis_id=organized['analysis_id'],index=index)
            call('career_experience_catalog',action='record',analysis_id=organized['analysis_id'],index=index,
                groups=self.bridge().experience_grouping(chunk)['groups'])
        step=call('career_pipeline',action='advance',generation=gen)
        self.assertEqual(step['tool'],'career_keywords')
        self.finish_native_keywords(step['analysis']['analysis_id'])
        step=call('career_pipeline',action='advance',generation=gen)
        self.assertEqual(step['arguments']['action'],'preferences')
        self.confirm()
        step=call('career_pipeline',action='advance',generation=gen)
        self.assertEqual(step['tool'],'career_discover')
        did=step['discovery']['discovery_id']
        call('career_discover',action='record',discovery_id=did,jobs=[],notes=['합성 0건'],opened_urls=[])
        final=call('career_pipeline',action='advance',generation=gen)['pipeline']
        self.assertEqual(final['status'],'ready');self.assertEqual(final['found_count'],0)
        self.assertTrue(self.store.active_memories());self.assertEqual(self.kw.get()['items'][0]['term'],'문서 작성')

    def test_user_changes_during_keyword_analysis_win_and_merge_idempotent(self):
        doc=self.doc();self.pipeline.enqueue([doc['id']])
        def edit():
            self.on_keywords=None
            self.kw.save(0,[dict(term='문서 작성',priority='excluded')],'during-analysis')
        self.on_keywords=edit
        self.pipeline.run(self.bridge)
        self.assertEqual(self.kw.get()['items'][0]['priority'],'excluded')
        aid=self.pipeline._row()['analysis_id'];before=self.kw.get()
        self.kw.merge(aid,'other-merge');self.assertEqual(self.kw.get()['revision'],before['revision'])

    def test_batch_imports_coalesce_and_late_generation_cannot_commit(self):
        self.confirm()
        first=self.doc();state,_=self.pipeline.enqueue([first['id']])
        def add():
            self.on_experience=None
            second=self.doc(BODY+'두 번째 프로젝트의 추가 합성 자료입니다.')
            latest,launch=self.pipeline.enqueue([second['id']])
            self.assertFalse(launch);self.assertGreater(latest['generation'],state['generation'])
        self.on_experience=add
        final=self.pipeline.run(self.bridge)
        self.assertEqual(final['status'],'ready');self.assertEqual(CareerExperiences(self.store).status()['completed'],2)
        with self.assertRaises(ConflictError):self.pipeline.advance(state['generation'])
        self.assertEqual(self.events.count('jobs'),2) # Empty search expands once, never another pipeline worker.

    def test_failure_retry_and_restart_keep_originals_and_completed_experiences(self):
        doc=self.doc();self.pipeline.enqueue([doc['id']])
        def fail():raise RuntimeError('합성 키워드 오류')
        self.on_keywords=fail
        with self.assertRaises(RuntimeError):self.pipeline.run(self.bridge)
        self.assertEqual(self.pipeline.status()['phase'],'keywords');self.assertEqual(self.pipeline.status()['status'],'error')
        self.assertEqual(self.store.get('career_documents',doc['id'])['text'],BODY)
        self.assertEqual(CareerExperiences(self.store).status()['completed'],1)
        self.on_keywords=None;self.pipeline.enqueue(retry=True);self.pipeline.run(self.bridge)
        self.assertEqual(self.events.count('experience'),1)
        self.pipeline.enqueue(retry=True);self.pipeline.recover()
        self.assertEqual(self.pipeline.status()['status'],'error')
        self.assertIn('종료',self.pipeline.status()['error'])

    def test_retry_after_keyword_overflow_keeps_finished_experiences_and_only_analyzes_missing_chunks(self):
        doc=self.doc(body=BODY*650)
        self.kw.save(0,[dict(term='회계',priority='excluded'),dict(term='서비스 운영',priority='high')],'overflow-choices')
        original=self.store.get('career_documents',doc['id'])
        owner=self;calls=[];break_on_second=[True]
        base_factory=self.bridge
        def factory():
            bridge=base_factory()
            def keyword_suggestions(sources,model,**kw):
                index=len(calls);calls.append([s['text'] for s in sources])
                if break_on_second[0] and index in (1,2):
                    return {'candidates':[owner.candidate(sources[0],term='초과 제안 '+str(i)) for i in range(61)]}
                return {'candidates':[owner.candidate(sources[0],term='유효 제안 '+str(i)) for i in range(20)]}
            bridge.keyword_suggestions=keyword_suggestions
            return bridge
        self.pipeline.enqueue([doc['id']])
        with self.assertRaisesRegex(ValueError,'최대 60'):
            self.pipeline.run(factory)
        before_id=self.pipeline.status()['analysis_id']
        partial=self.kw.analysis(before_id);self.assertEqual(partial['progress']['completed'],1)
        self.assertEqual(self.pipeline.status()['phase'],'keywords')
        memories=self.store.snapshot(('memories',));experiences=self.events.count('experience')
        organized=self.events.count('organize')
        break_on_second[0]=False;self.pipeline.enqueue(retry=True)
        done=self.pipeline.run(factory)
        after=self.kw.analysis(done['analysis_id'])
        self.assertEqual(done['phase'],'preferences');self.assertEqual(done['status'],'waiting')
        self.assertEqual(after['status'],'ready');self.assertEqual(after['stats']['resumed_chunks'],1)
        self.assertEqual(self.events.count('experience'),experiences)
        self.assertEqual(self.events.count('organize'),organized)
        self.assertEqual(memories,self.store.snapshot(('memories',)))
        self.assertEqual(original,self.store.get('career_documents',doc['id']))
        self.assertEqual(len(calls),partial['progress']['total']+2) # First success + two failed calls, then remaining chunks.
        self.assertEqual(self.kw.get()['items'][:2],[dict(term='회계',priority='excluded'),dict(term='서비스 운영',priority='high')])

    def test_personal_import_does_not_leak_to_keywords_or_search(self):
        private=self.doc(scope='personal');self.pipeline.enqueue([private['id']])
        self.pipeline.run(self.bridge)
        self.assertEqual(self.pipeline.status()['status'],'ready');self.assertEqual(self.events,['experience'])
        self.assertEqual(self.kw.get()['items'],[]);self.assertEqual(self.store.active_memories(True),[])
        self.assertTrue(self.store.active_memories())

    def test_backup_pauses_pipeline_strips_owner_and_preserves_tombstones(self):
        self.kw.save(0,[dict(term='Python',priority='normal')],'add')
        self.kw.save(1,[],'remove')
        self.pipeline.enqueue([self.doc()['id']]);self.pipeline._save(status='running',owner='device-owner')
        data,_=export_backup(self.store,'0.12.0')
        target=Store(Path(self.tmp.name)/'restore',recover=False);self.addCleanup(target.close)
        restore_data(target,data)
        row=CareerPipeline(target)._row()
        self.assertEqual(row['status'],'error');self.assertNotIn('owner',row)
        self.assertIn('python',CareerKeywords(target).get()['dismissed_terms'])

    def test_keyword_merge_grows_past_eighty_preserves_selection_and_rejects_stale_analysis(self):
        self.kw.save(0,[dict(term='관심'+str(i),priority='high') for i in range(80)],'capacity')
        self.doc();plan=self.kw.extract();self.finish_native_keywords(plan['analysis_id'])
        result=self.kw.merge(plan['analysis_id'],'merge-full')
        self.assertEqual(result['added'],1);self.assertEqual(result['skipped'],0);self.assertEqual(len(result['items']),81)
        self.assertTrue(all(i['priority']=='high' for i in result['items'][:80]))
        self.doc(BODY+' 추가 자료를 넣었습니다.')
        with self.assertRaises(ValueError):self.kw.merge(plan['analysis_id'],'merge-stale')

    def test_changes_during_discovery_do_not_overwrite_jobs(self):
        self.confirm()
        self.pipeline.enqueue([self.doc()['id']])
        def edit():
            self.on_discover=None
            current=self.kw.get();self.kw.save(current['revision'],current['items']+[dict(term='새 관심',priority='normal')],'in-flight')
        self.on_discover=edit
        result=self.pipeline.run(self.bridge)
        self.assertEqual(self.store.list('jobs'),[])
        self.assertEqual(result['status'],'ready')
        self.assertEqual(self.events.count('experience'),1)
        self.assertEqual(self.events.count('keywords'),1)
        self.assertEqual(self.events.count('jobs'),3)
        self.assertIn('새 관심',str(self.search_context))

    def test_native_two_advances_create_one_keyword_analysis_and_one_discovery(self):
        self.confirm()
        doc=self.doc();self.pipeline.enqueue([doc['id']],native=True)
        jid=CareerExperiences(self.store).prepare([doc['id']])['prepared_ids'][0]
        CareerExperiences(self.store).record(jid,0,[])
        a=self.pipeline.advance(1);b=self.pipeline.advance(1)
        self.assertEqual(a['analysis']['analysis_id'],b['analysis']['analysis_id'])
        self.finish_native_keywords(a['analysis']['analysis_id'])
        a=self.pipeline.advance(1);b=self.pipeline.advance(1)
        self.assertEqual(a['discovery']['discovery_id'],b['discovery']['discovery_id'])

    def test_first_import_waits_for_confirmed_preferences_then_search_only_resumes(self):
        original=self.doc();self.pipeline.enqueue([original['id']])
        result=self.pipeline.run(self.bridge)
        self.assertEqual((result['status'],result['phase']),('waiting','preferences'))
        self.assertEqual(self.events,['experience','organize','keywords'])
        self.assertFalse(CareerFit(self.store).get()['confirmed'])
        self.assertFalse(self.pipeline.resume_search()[1])
        self.confirm()
        state,launch=self.pipeline.resume_search();self.assertTrue(launch)
        self.assertEqual(state['phase'],'jobs')
        result=self.pipeline.run(self.bridge)
        self.assertEqual(result['status'],'ready')
        self.assertEqual(self.events.count('experience'),1);self.assertEqual(self.events.count('keywords'),1)
        self.assertEqual(self.events.count('jobs'),2)
        self.assertEqual(self.store.get('career_documents',original['id'])['text'],BODY)
        self.assertFalse(self.pipeline.resume_search()[1])

    def test_inflight_preferences_change_restarts_search_with_latest_conditions_only(self):
        fit=self.confirm();self.pipeline.enqueue([self.doc()['id']])
        def edit():
            self.on_discover=None
            CareerFit(self.store).save(request_id='changed',revision=fit['revision'],career_level='entry',experience_months=0,role='고객지원',location='서울')
        self.on_discover=edit
        self.assertEqual(self.pipeline.run(self.bridge)['status'],'ready')
        self.assertEqual(self.search_context['criteria']['role'],'고객지원')
        self.assertEqual(self.events.count('experience'),1);self.assertEqual(self.events.count('keywords'),1)
        self.assertEqual(self.events.count('jobs'),3)

    def test_repeated_edits_pause_without_an_error_or_unbounded_model_calls(self):
        self.confirm();self.pipeline.enqueue([self.doc()['id']])
        def edit():
            current=self.kw.get()
            self.kw.save(current['revision'],current['items']+[dict(term='수정'+str(current['revision']),priority='normal')],str(current['revision']))
        self.on_discover=edit
        state=self.pipeline.run(self.bridge)
        self.assertEqual((state['status'],state['phase']),('waiting','jobs'))
        self.assertFalse(state.get('error'));self.assertEqual(self.events.count('jobs'),4)
        self.on_discover=None
        self.assertTrue(self.pipeline.resume_search()[1])
        self.assertEqual(self.pipeline.run(self.bridge)['status'],'ready')
        self.assertEqual(self.events.count('experience'),1);self.assertEqual(self.events.count('keywords'),1)

    def test_explicit_search_retry_clears_old_pipeline_error_and_updates_all_progress(self):
        self.confirm();self.pipeline.enqueue([self.doc()['id']])
        def fail():raise RuntimeError('검색 연결 실패')
        self.on_discover=fail
        with self.assertRaisesRegex(RuntimeError,'검색 연결 실패'):self.pipeline.run(self.bridge)
        self.assertEqual(self.pipeline.status()['status'],'error')
        self.on_discover=None
        discovery=CareerDiscovery(self.store)
        search,created=discovery.begin('manual-retry',self.kw.get()['revision'])
        self.assertTrue(created)
        self.assertEqual(self.pipeline.status()['status'],'queued')
        discovery.run(search['discovery_id'],self.bridge())
        state=self.pipeline.status()
        self.assertEqual((state['status'],state['phase']),('ready','done'))
        self.assertFalse(state.get('error'))
        self.assertEqual(self.events.count('experience'),1);self.assertEqual(self.events.count('keywords'),1)

    def test_native_prepared_can_be_explicitly_resumed_by_web(self):
        self.confirm()
        doc=self.doc();self.pipeline.enqueue([doc['id']],native=True)
        state,launch=self.pipeline.enqueue(retry=True,native=False)
        self.assertTrue(launch);self.assertEqual(state['status'],'queued')
        self.assertEqual(self.pipeline.run(self.bridge)['status'],'ready')

    def test_successful_public_job_is_saved_without_rewriting_manual_job_details(self):
        self.confirm()
        job=dict(company='합성 회사',title='서비스 운영',location='서울',url='https://careers.example.org/job/123',
            deadline='',excerpt='신입 또는 경력 무관으로 고객 문의를 분류하고 안내 문서를 작성합니다. 근무지는 서울입니다.',
            availability='open',reason='문의 분류와 안내 문서 작성 업무가 연결됩니다.',matched_terms=['문서 작성'],
            cautions=[],requirements=empty_requirements())
        self.job_results=[job]
        page=dict(status='readable',text=job['excerpt'],url=job['url'])
        self.pipeline.enqueue([self.doc()['id']])
        with patch('job_pages.check_candidate',return_value=page):result=self.pipeline.run(self.bridge)
        self.assertEqual(result['found_count'],1)
        stored=self.store.list('jobs')[0];self.store.update('jobs',stored['id'],title='사용자가 수정한 제목')
        self.pipeline.enqueue(retry=True)
        with patch('job_pages.check_candidate',return_value=page):self.pipeline.run(self.bridge)
        self.assertEqual(len(self.store.list('jobs')),1)
        self.assertEqual(self.store.list('jobs')[0]['title'],'사용자가 수정한 제목')

if __name__=='__main__':unittest.main()
