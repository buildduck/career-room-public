"""Synthetic interest editing, privacy, concurrency and portable/native use."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import subprocess
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career_keywords import CareerKeywords, MAX_CANDIDATES_PER_CHUNK, SEMANTIC_SCHEMA, validate_candidates
from store import Store
from sources import match_job
from interviews import ConflictError
from workspace import call_tool, CAREER_TOOLS
from importers import export_backup
from backups import restore_data


class KeywordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name)/'source', recover=False)
        self.addCleanup(self.store.close)
        self.api = CareerKeywords(self.store)

    def document(self, text, **fields):
        return self.store.create('career_documents', text=text, **dict(
            dict(scope='shared', status='active', source={'path':'synthetic.md'}), **fields))

    def test_complete_materials_are_prepared_not_literal_suggestions_or_facts(self):
        body='학생들에게 매주 다른 방법으로 설명하고 이해하지 못한 부분을 다시 설명했습니다.'
        self.document(body)
        tail='긴 원문. '*7000 + '\n끝 문항에서는 반복 문의를 분류하고 안내 순서를 바꾼 일을 기록했습니다.'
        self.document(tail)
        self.store.save_memory(dict(content='회계 업무를 기록했어요.',scope='shared',kind='experience'))
        before=self.store.snapshot(('memories','profile','career_documents'))
        plan=self.api.extract()
        self.assertEqual(plan['status'],'prepared')
        self.assertNotIn('candidates',plan)
        chunks=[self.api.chunk(plan['analysis_id'],i) for i in range(plan['progress']['total'])]
        text=''.join(s['text'] for c in chunks for s in c['sources'])
        self.assertIn(tail,text)
        self.assertIn(body,text)
        self.assertEqual(plan['stats']['documents'],2)
        self.assertEqual(plan['stats']['memories'],1)
        self.assertEqual(before,self.store.snapshot(('memories','profile','career_documents')))
        self.assertEqual(self.api.get()['items'],[])

    def test_private_old_posting_practice_and_duplicate_materials_are_not_sent_to_codex(self):
        self.document('고객 문의를 분류하고 안내 절차를 바꾸었습니다.')
        self.document('고객 문의를 분류하고 안내 절차를 바꾸었습니다.')
        self.document('PRIVATE',scope='personal')
        self.document('OLD',status='superseded')
        self.document('POSTING',doc_type='posting')
        self.document('PRACTICE',source_type='interview_practice')
        self.store.create('memories',content='PRACTICE-MEMORY',scope='shared',status='active',purpose='interview_practice')
        result=self.api.extract()
        sources=self.api.chunk(result['analysis_id'],0)['sources']
        self.assertEqual(len(sources),1)
        self.assertEqual(result['stats']['duplicate_documents'],1)
        self.assertNotIn('PRIVATE',json.dumps(sources))

    def proposal(self,source,term='업무 프로세스 개선',category='strength'):
        return dict(term=term,category=category,reason='반복되는 문의를 분류하고 절차를 바꾼 행동에 근거한 제안입니다.',
                    evidence=[dict(source_id=source['source_id'],quote=source['text'][:100])])

    def test_semantic_phrase_absent_from_text_is_accepted_with_exact_evidence(self):
        self.document('반복되는 문의를 유형별로 분류하고 팀 안내 절차를 바꾸었습니다.')
        result=self.api.extract(); aid=result['analysis_id']
        source=self.api.chunk(aid,0)['sources'][0]
        candidate=self.proposal(source)
        self.assertNotIn(candidate['term'],source['text'])
        ready=self.api.record(aid,0,[candidate])
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['candidates'][0]['term'],'업무 프로세스 개선')
        self.assertEqual(ready['candidates'][0]['evidence'][0]['title'],'synthetic.md')
        self.assertEqual(self.api.call()['last_analysis']['candidates'],ready['candidates'])
        self.assertEqual(self.api.get()['items'],[])
        self.assertEqual(self.store.list('memories'),[])
        self.assertEqual(self.api.record(aid,0,[candidate]),ready)

    def test_invented_evidence_and_unprocessed_chunks_cannot_be_reported_complete(self):
        self.document('반복 문의를 분류하고 절차를 개선한 기록입니다. '*2200)
        plan=self.api.extract();aid=plan['analysis_id']
        source=self.api.chunk(aid,0)['sources'][0]
        candidate=self.proposal(source)
        self.assertGreater(plan['progress']['total'],1)
        wrong=dict(candidate,evidence=[dict(source_id=source['source_id'],quote='존재하지 않는 가짜 성과를 새롭게 만들었습니다.')])
        with self.assertRaises(ValueError): self.api.record(aid,0,[wrong])
        state=self.api.record(aid,0,[candidate])
        self.assertNotEqual(state['status'],'ready')
        self.assertEqual(state['progress']['completed'],1)
        with self.assertRaises(ConflictError):self.api.record(aid,0,[dict(candidate,term='다른 제안')])

    def test_scope_revocation_and_corrections_invalidate_cached_analysis(self):
        doc=self.document('반복 문의를 분류하고 안내 절차를 개선했습니다.')
        p=self.api.extract();aid=p['analysis_id'];src=self.api.chunk(aid,0)['sources'][0]
        self.api.record(aid,0,[self.proposal(src)])
        self.store.update('career_documents',doc['id'],scope='personal')
        cached=self.api.analysis(aid)
        self.assertEqual(cached['status'],'error')
        self.assertEqual(cached['candidates'],[])
        with self.assertRaises(ValueError):self.api.chunk(aid,0)

    def test_empty_materials_and_backup_do_not_claim_ai_or_resume_calls(self):
        empty,launch=self.api.begin('empty-analysis')
        self.assertFalse(launch);self.assertEqual(empty['status'],'ready')
        self.assertEqual(empty['candidates'],[])
        self.document('반복 문의를 분류하고 안내 절차를 개선했습니다.')
        plan,_=self.api.begin('backup-pending')
        data,_=export_backup(self.store,'0.12.0')
        target=Store(Path(self.tmp.name)/'backup-target',recover=False)
        self.addCleanup(target.close)
        restore_data(target,data)
        result=CareerKeywords(target).analysis(plan['analysis_id'])
        self.assertEqual(result['status'],'error')
        self.assertIn('백업',result['error'])

    def test_native_mcp_can_read_and_record_derived_keyword_without_server(self):
        self.document('반복 문의를 분류하고 안내 절차를 개선했습니다.')
        plan=call_tool(self.store,'career_keywords',dict(action='extract'),observe_connection=False)
        aid=plan['analysis_id']
        chunk=call_tool(self.store,'career_keywords',dict(action='chunk',analysis_id=aid,index=0),observe_connection=False)
        ready=call_tool(self.store,'career_keywords',dict(action='record',analysis_id=aid,index=0,
                        candidates=[self.proposal(chunk['sources'][0])]),observe_connection=False)
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['candidates'][0]['category'],'strength')

    def test_gui_runner_uses_codex_schema_repair_and_keeps_user_choices(self):
        self.document('반복 문의를 분류하고 안내 절차를 개선했습니다.')
        self.api.save(0,[dict(term='회계',priority='excluded')],'choice')
        plan,launch=self.api.begin('semantic-job');self.assertTrue(launch)
        owner=self
        class Bridge:
            def __init__(self,*a):self.calls=0
            def connect(self,allow_web_search=True):
                owner.assertFalse(allow_web_search);return dict(connected=True)
            def keyword_suggestions(self,sources,model,repair_hint=''):
                self.calls+=1
                if self.calls==1:return {'candidates':[dict(owner.proposal(sources[0]),evidence=[])]}
                owner.assertTrue(repair_hint)
                return {'candidates':[owner.proposal(sources[0])]}
            def close(self):pass
        result=self.api.run_analysis(plan['analysis_id'],Bridge)
        self.assertEqual(result['status'],'ready')
        self.assertEqual(result['items'],[dict(term='회계',priority='excluded')])
        repeated,launched=self.api.begin('semantic-job')
        self.assertFalse(launched);self.assertEqual(repeated['analysis_id'],plan['analysis_id'])

    def test_revoked_material_is_not_resent_for_a_model_repair(self):
        doc=self.document('반복 문의를 분류하고 안내 절차를 개선했습니다.')
        plan,_=self.api.begin('revoked-during-call');owner=self;calls=[]
        class Bridge:
            def __init__(self,*a):pass
            def connect(self,**kw):return dict(connected=True)
            def keyword_suggestions(self,sources,model,repair_hint=''):
                calls.append(sources)
                owner.store.update('career_documents',doc['id'],scope='personal')
                return {'candidates':[owner.proposal(sources[0])]}
            def close(self):pass
        with self.assertRaises(ValueError):self.api.run_analysis(plan['analysis_id'],Bridge)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.api.analysis(plan['analysis_id'])['status'],'error')

    def test_failed_codex_never_falls_back_to_literal_candidates_and_restart_is_retryable(self):
        self.document('Python으로 문의 안내 절차를 바꾸었습니다.')
        p,_=self.api.begin('failed-analysis')
        class Bridge:
            def __init__(self,*a):pass
            def connect(self,**kw):return dict(connected=False,error='로그인 필요')
            def close(self):pass
        with self.assertRaises(RuntimeError):self.api.run_analysis(p['analysis_id'],Bridge)
        result=self.api.analysis(p['analysis_id'])
        self.assertEqual(result['status'],'error');self.assertNotIn('candidates',result)
        new,launch=self.api.begin('restart-analysis');self.assertTrue(launch)
        duplicate,launch=self.api.begin('duplicate-click');self.assertFalse(launch)
        self.assertEqual(new['analysis_id'],duplicate['analysis_id'])
        self.api.recover()
        self.assertEqual(self.api.analysis(new['analysis_id'])['status'],'error')

    def test_thirteen_valid_proposals_are_preserved_instead_of_failing_the_whole_chunk(self):
        self.document('반복 문의를 분류하고 안내 문서와 테스트 절차를 개선했습니다.')
        plan=self.api.extract();aid=plan['analysis_id'];chunk=self.api.chunk(aid,0)
        candidates=[self.proposal(chunk['sources'][0],term='가상 강점 '+str(i)) for i in range(13)]
        result=call_tool(self.store,'career_keywords',dict(action='record',analysis_id=aid,index=0,candidates=candidates),observe_connection=False)
        self.assertEqual(result['status'],'ready')
        self.assertEqual(len(result['candidates']),13)
        self.assertEqual({c['term'] for c in result['candidates']},{c['term'] for c in candidates})
        self.assertEqual(self.api.get()['items'],[])
        self.assertEqual(self.store.list('memories'),[])

    def test_schema_and_validator_share_bounds_and_still_require_exact_evidence(self):
        self.document('반복 문의를 분류하고 안내 문서와 테스트 절차를 개선했습니다.')
        plan=self.api.extract();source=self.api.chunk(plan['analysis_id'],0)['sources'][0]
        schema=SEMANTIC_SCHEMA['properties']['candidates']
        self.assertEqual(schema['maxItems'],MAX_CANDIDATES_PER_CHUNK)
        tool=next(t for t in CAREER_TOOLS if t['name']=='career_keywords')
        self.assertEqual(tool['inputSchema']['properties']['candidates']['maxItems'],MAX_CANDIDATES_PER_CHUNK)
        self.assertEqual(schema['items']['properties']['evidence']['maxItems'],3)
        candidates=[self.proposal(source,term='가상 강점 '+str(i)) for i in range(MAX_CANDIDATES_PER_CHUNK)]
        self.assertEqual(len(validate_candidates(candidates,[source])),MAX_CANDIDATES_PER_CHUNK)
        with self.assertRaisesRegex(ValueError,'최대 '+str(MAX_CANDIDATES_PER_CHUNK)):
            validate_candidates(candidates+[self.proposal(source,term='너무 많은 제안')],[source])
        with self.assertRaisesRegex(ValueError,'배열'):
            validate_candidates({'not':'an array'},[source])
        candidates[-1]['evidence'][0]['quote']='실제 원문에 존재하지 않는 허위 해결 성과입니다.'
        with self.assertRaisesRegex(ValueError,'원문에 없어요'):
            validate_candidates(candidates,[source])
        self.assertEqual(self.api.analysis(plan['analysis_id'])['progress']['completed'],0)

    def test_over_limit_model_response_gets_one_repair_without_discarding_valid_results(self):
        self.document('반복 문의를 분류하고 안내 문서와 테스트 절차를 개선했습니다.')
        plan,_=self.api.begin('overflow-repair');owner=self;hints=[]
        class Bridge:
            def __init__(self,*a):pass
            def connect(self,**kw):return dict(connected=True)
            def keyword_suggestions(self,sources,model,repair_hint=''):
                hints.append(repair_hint)
                count=MAX_CANDIDATES_PER_CHUNK+1 if len(hints)==1 else 13
                return {'candidates':[owner.proposal(sources[0],term='가상 강점 '+str(i)) for i in range(count)]}
            def close(self):pass
        result=self.api.run_analysis(plan['analysis_id'],Bridge)
        self.assertEqual(result['status'],'ready');self.assertEqual(len(result['candidates']),13)
        self.assertEqual(len(hints),2);self.assertIn(str(MAX_CANDIDATES_PER_CHUNK),hints[1])

    def test_retry_reuses_completed_chunks_and_preserves_manual_choices(self):
        self.document('반복 문의를 분류하고 절차를 개선한 기록입니다. '*2400)
        chosen=self.api.save(0,[dict(term='회계',priority='excluded'),dict(term='문서 작성',priority='high')],'priorities')
        first,_=self.api.begin('partial-first');aid=first['analysis_id']
        total=first['progress']['total'];self.assertGreater(total,1)
        source=self.api.chunk(aid,0)['sources'][0]
        self.api.record(aid,0,[self.proposal(source,term='완료한 제안')])
        self.api.fail(aid,'조각당 후보는 최대 12개예요.')
        next_,launch=self.api.begin('partial-retry');self.assertTrue(launch)
        self.assertNotEqual(next_['analysis_id'],aid)
        self.assertEqual(next_['progress'],dict(completed=1,total=total))
        self.assertEqual(next_['stats']['resumed_chunks'],1)
        owner=self;calls=[]
        class Bridge:
            def __init__(self,*a):pass
            def connect(self,**kw):return dict(connected=True)
            def keyword_suggestions(self,sources,model,repair_hint=''):
                calls.append(sources)
                return {'candidates':[owner.proposal(sources[0],term='남은 제안 '+str(len(calls)))]}
            def close(self):pass
        done=self.api.run_analysis(next_['analysis_id'],Bridge)
        self.assertEqual(done['status'],'ready');self.assertEqual(len(calls),total-1)
        self.assertIn('완료한 제안',[c['term'] for c in done['candidates']])
        self.assertEqual(self.api.get()['items'],chosen['items'])
        self.assertEqual(self.api.get()['revision'],chosen['revision'])
        self.assertEqual(self.api.analysis(aid)['status'],'error')

    def test_changed_or_revoked_sources_prevent_reusing_partial_quotations(self):
        doc=self.document('반복 문의를 분류하고 절차를 개선한 기록입니다. '*2400)
        first,_=self.api.begin('before-revocation');aid=first['analysis_id']
        source=self.api.chunk(aid,0)['sources'][0]
        self.api.record(aid,0,[self.proposal(source)])
        self.api.fail(aid,'이전 분석 중단')
        self.store.update('career_documents',doc['id'],scope='personal')
        self.document('새로운 공개 자료의 문의 내용을 정리하고 설명 문서를 작성했습니다.')
        retry,_=self.api.begin('after-revocation')
        self.assertEqual(retry['stats']['resumed_chunks'],0)
        self.assertEqual(retry['progress']['completed'],0)
        for i in range(retry['progress']['total']):
            self.assertNotIn(source['source_id'],[s['source_id'] for s in self.api.chunk(retry['analysis_id'],i)['sources']])

    def test_native_codex_retry_receives_completed_indices_and_skips_existing_records(self):
        self.document('반복 문의를 분류하고 절차를 개선한 기록입니다. '*2400)
        plan=self.api.extract();aid=plan['analysis_id']
        source=self.api.chunk(aid,0)['sources'][0]
        self.api.record(aid,0,[self.proposal(source,term='이전 완료 제안')]);self.api.fail(aid,'이전 오류')
        retry=call_tool(self.store,'career_keywords',dict(action='extract'),observe_connection=False)
        self.assertEqual(retry['completed_indices'],[0]);self.assertIn('completed_indices',retry['next_step'])
        completed=self.api.chunk(retry['analysis_id'],0)
        self.assertTrue(completed['completed']);self.assertIn('다시 분석하거나 record하지 말고',completed['instructions'])
        for i in range(retry['progress']['total']):
            if i in retry['completed_indices']:continue
            chunk=self.api.chunk(retry['analysis_id'],i);self.assertFalse(chunk['completed'])
            result=call_tool(self.store,'career_keywords',dict(action='record',analysis_id=retry['analysis_id'],index=i,
                candidates=[self.proposal(chunk['sources'][0],term='새 제안 '+str(i))]),observe_connection=False)
        self.assertEqual(result['status'],'ready');self.assertIn('이전 완료 제안',[c['term'] for c in result['candidates']])

    def test_152_documents_and_280_experiences_complete_without_twelve_candidate_failure(self):
        for i in range(152):
            self.document(f'가상 자료 {i}에서 문의 내용을 유형별로 분류하고 안내 절차를 검토했습니다. '*4)
        for i in range(280):
            self.store.create('memories',content=f'가상 경험 {i}에서는 사용자 안내 문서를 작성하고 테스트 항목을 검토했습니다.',
                              scope='shared',status='active',kind='experience',origin='user')
        originals=self.store.snapshot(('career_documents','memories'))
        choices=self.api.save(0,[dict(term='회계',priority='excluded'),dict(term='문서 작성',priority='high')],'large-choices')
        plan,_=self.api.begin('large-semantic-analysis');seen=set();owner=self
        self.assertEqual(plan['stats']['documents'],152);self.assertEqual(plan['stats']['memories'],280)
        self.assertGreater(plan['progress']['total'],1)
        class Bridge:
            def __init__(self,*a):pass
            def connect(self,**kw):return dict(connected=True)
            def keyword_suggestions(self,sources,model,repair_hint=''):
                seen.update(s['source_id'] for s in sources)
                return {'candidates':[owner.proposal(sources[i%len(sources)],term='가상 분석 제안 '+str(i)) for i in range(20)]}
            def close(self):pass
        done=self.api.run_analysis(plan['analysis_id'],Bridge)
        self.assertEqual(done['status'],'ready');self.assertEqual(done['progress']['completed'],done['progress']['total'])
        self.assertEqual(len(seen),432);self.assertEqual(len(done['candidates']),20)
        for result in self.api._row(plan['analysis_id'])['results'].values():self.assertEqual(len(result),20)
        merged=self.api.merge(plan['analysis_id'],'large-merge')
        self.assertEqual(next(i['priority'] for i in merged['items'] if i['term']=='회계'),'excluded')
        self.assertEqual(next(i['priority'] for i in merged['items'] if i['term']=='문서 작성'),'high')
        self.assertEqual(merged['added'],20)
        self.assertEqual(originals,self.store.snapshot(('career_documents','memories')))

    def test_exclusions_manual_priorities_replay_and_revision_conflict(self):
        choices=[dict(term='엑셀',priority='excluded'),dict(term='신약 연구',priority='high')]
        saved=self.api.save(0,choices,'save-one')
        self.assertEqual(saved['items'][0],dict(term='Excel',priority='excluded'))
        self.assertTrue(self.api.save(0,choices,'save-one')['replay'])
        self.document('Excel과 SQL을 기록')
        extracted=self.api.extract()
        self.assertEqual(extracted['items'],saved['items'])
        self.assertIn('SQL',str(self.api.chunk(extracted['analysis_id'],0)['sources']))
        with self.assertRaises(ConflictError):self.api.save(0,[],'stale')
        with self.assertRaises(ConflictError):self.api.save(1,[],'save-one')
        self.assertEqual(self.api.get()['items'],saved['items'])

    def test_two_connections_cannot_overwrite_a_saved_selection(self):
        other=Store(self.store.directory,recover=False)
        self.addCleanup(other.close)
        barrier=threading.Barrier(2)
        results=[]
        def attempt(store,term):
            barrier.wait()
            try:results.append(CareerKeywords(store).save(0,[dict(term=term,priority='high')],term))
            except ConflictError:results.append('conflict')
        threads=[threading.Thread(target=attempt,args=(self.store,'Python')),
                 threading.Thread(target=attempt,args=(other,'회계'))]
        for t in threads:t.start()
        for t in threads:t.join(5);self.assertFalse(t.is_alive())
        self.assertEqual(results.count('conflict'),1)
        self.assertEqual(self.api.get()['revision'],1)

    def test_priority_affects_ranking_excluded_term_is_not_a_job_filter(self):
        profile=dict(role='Python SQL',resume='Python SQL',preferences='',location='')
        job=dict(title='Python SQL React 개발',description='회계')
        base=match_job(profile,job)
        preferences=dict(items=[dict(term='python',priority='excluded'),dict(term='React',priority='high')])
        result=match_job(profile,job,preferences)
        self.assertNotIn('python',result['matched_keywords'])
        self.assertNotIn('python',result['resume_keywords'])
        self.assertEqual(result['_rank'],4)
        self.assertEqual(match_job(profile,job)['_rank'],base['_rank'])
        normal=match_job(profile,job,dict(items=[dict(term='React',priority='normal')]))
        high=match_job(profile,job,dict(items=[dict(term='React',priority='high')]))
        self.assertGreater(high['_rank'],normal['_rank'])

    def test_mcp_and_backup_work_without_web_and_keep_existing_preferences(self):
        self.document('Python과 물류 업무')
        extracted=call_tool(self.store,'career_keywords',{'action':'extract'},observe_connection=False)
        self.assertEqual(extracted['status'],'prepared')
        saved=call_tool(self.store,'career_keywords',dict(action='save',revision=0,
            items=[dict(term='물류',priority='high')],request_id='native'),observe_connection=False)
        data,_=export_backup(self.store,'0.12.0')
        target=Store(Path(self.tmp.name)/'target',recover=False)
        self.addCleanup(target.close)
        restore_data(target,data)
        self.assertEqual(CareerKeywords(target).get()['items'],saved['items'])
        CareerKeywords(target).save(1,[],'clear')
        restore_data(target,data)
        self.assertEqual(CareerKeywords(target).get()['items'],[])
        self.assertEqual(self.store.list('memories'),[])

    def test_native_stdio_transport_can_extract_save_and_read_without_web(self):
        from workspace import command
        self.document('Python과 물류 업무')
        arguments=[{'action':'extract'},dict(action='save',revision=0,
            items=[dict(term='물류',priority='high')],request_id='stdio-keywords'),{'action':'get'}]
        requests=[dict(jsonrpc='2.0',id=i,method='tools/call',params={
            'name':'career_keywords','arguments':args}) for i,args in enumerate(arguments,1)]
        result=subprocess.run(command(self.store.directory,'--mcp'),
            input='\n'.join(json.dumps(r,ensure_ascii=False) for r in requests)+'\n',
            text=True,encoding='utf-8',capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        responses=[json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(responses),3)
        values=[]
        for response in responses:
            self.assertNotIn('error',response)
            self.assertFalse(response['result'].get('isError',False),response)
            values.append(json.loads(response['result']['content'][0]['text']))
        self.assertEqual(values[0]['status'],'prepared')
        self.assertTrue(values[1]['saved'])
        self.assertEqual(values[2]['items'],[dict(term='물류',priority='high')])
        self.assertEqual(values[2]['revision'],1)

    def test_invalid_items_and_duplicate_aliases_leave_existing_data(self):
        with self.assertRaises(ValueError):self.api.call(action='save',items=[])
        for items in ([dict(term='Python\nSQL',priority='high')],
                      [dict(term='Python',priority='wrong')],
                      [dict(term='Excel',priority='normal'),dict(term='엑셀',priority='high')],
                      [dict(term='x'*51,priority='high')],
                      [dict(term='a',priority='normal',source_id='made-up')]):
            with self.subTest(items=items),self.assertRaises(ValueError):
                self.api.save(0,items,'invalid')
        self.assertEqual(self.api.get()['revision'],0)

    def test_web_analysis_deduplicates_jobs_and_keeps_full_evidence_out_of_state(self):
        from server import CareerApp
        class Bridge:
            def status(self):return {'connected':False}
            def close(self):pass
        app=CareerApp(Path(self.tmp.name)/'queue-web',Bridge());self.addCleanup(app.close)
        app.store.create('career_documents',text='반복 문의를 분류하고 안내 절차를 개선했습니다.',scope='shared',status='active')
        with patch.object(app,'submit',return_value={'id':'queued'}) as submit:
            code,first=app.post('/api/career-keywords',dict(action='analyze',request_id='first'))
            code2,second=app.post('/api/career-keywords',dict(action='analyze',request_id='second'))
        self.assertEqual((code,code2),(202,200))
        self.assertEqual(first['analysis_id'],second['analysis_id'])
        self.assertEqual(submit.call_count,1)
        self.assertNotIn('sources',first)
        with self.assertRaises(ValueError):app.post('/api/career-keywords',dict(action='analyze',request_id='bad',model='other'))
        with patch.object(CareerKeywords,'_sources',side_effect=AssertionError('state must not read materials')):
            app.state()

    def test_web_and_native_see_same_saved_keywords_without_reextracting_on_state(self):
        from server import CareerApp
        from career import Career
        class Bridge:
            def status(self):return {'connected':False}
            def close(self):pass
        app=CareerApp(Path(self.tmp.name)/'web',Bridge())
        self.addCleanup(app.close)
        status,empty=app.post('/api/career-keywords',{'action':'get'})
        self.assertEqual((status,empty['revision']),(200,0))
        app.store.create('career_documents',text='Python과 회계',scope='shared',status='active')
        status,found=app.post('/api/career-keywords',{'action':'extract'})
        self.assertEqual(found['status'],'prepared')
        choices=[dict(term='회계',priority='high')]
        status,saved=app.post('/api/career-keywords',dict(action='save',revision=0,items=choices,request_id='web-save'))
        self.assertTrue(saved['saved'])
        first=app.store.create('jobs',company='합성회계회사',title='회계 담당',description='회계 업무',active=True)
        app.store.create('jobs',company='합성개발회사',title='Python 개발',description='Python 업무',active=True)
        with patch.object(CareerKeywords,'extract',side_effect=AssertionError('state must not extract')):
            state=app.state()
        self.assertEqual(state['keyword_preferences']['items'],choices)
        self.assertEqual(state['jobs'][0]['id'],first['id'])
        context=Career(app.store).context(job_id=first['id'])
        self.assertEqual(context['keyword_preferences']['items'],choices)
        self.assertEqual(app.store.list('memories'),[])
        native=call_tool(app.store,'career_keywords',{'action':'get'},observe_connection=False)
        self.assertEqual(native['revision'],saved['revision'])


if __name__=='__main__':unittest.main()
