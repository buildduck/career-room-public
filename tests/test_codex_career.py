import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from career import Career
from store import Store
from interviews import ConflictError
from workspace import capture
from importers import export_backup,read_backup

class NativeCareerTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.store=Store(self.root);self.api=Career(self.store)
        self.store.save_profile(dict(name='가상',role='개발',resume='API 테스트를 담당했다.'))
        self.job=self.store.create('jobs',company='가상A',title='신입',description='Python 테스트',active=True)
    def tearDown(self):self.store.close()
    def save(self,**kwargs):
        return self.api.application_save(kwargs.pop('request_id','initial'),self.job['id'],[dict(number=1,question='동기',text='답변1\n\n다음 문단'),dict(number=2,question='경험',text='**직접 한 행동**을 설명한다.')],**kwargs)
    def test_partial_revision_preserves_other_answers_and_copy_body(self):
        first=self.save();app=self.store.get('applications',first['application_id']);initial=app['markdown']
        revised=self.api.application_save('edit',self.job['id'],[dict(number=2,question='경험',text='바꾼 본문\n다음 줄')],application_id=app['id'],revision=1)
        self.assertEqual(revised['answers'][0]['text'],'답변1\n\n다음 문단')
        self.assertEqual(revised['answers'][1]['text'],'바꾼 본문\n다음 줄')
        self.assertIn('```text\n바꾼 본문\n다음 줄\n```',revised['copy_ready_markdown'])
        self.assertNotIn('답변1',revised['copy_ready_markdown'])
        self.assertNotIn('문항',revised['answers'][1]['text'])
        self.assertEqual(Path(revised['path']).read_text(encoding='utf-8'),self.store.get('applications',app['id'])['markdown'])
        self.assertEqual(Path(first['path']).read_text(encoding='utf-8'),initial)
    def evidence_ref(self,context,source_type):
        eid=next(k for k,e in context['evidence_catalog'].items() if e['source_type']==source_type)
        return dict(evidence_id=eid,quote=context['evidence_catalog'][eid]['text'][:10])
    def test_saved_results_follow_registered_career_project_and_preserve_legacy(self):
        from workspace import Workspace
        legacy=self.store.directory/'나의 비서';legacy.mkdir()
        original=legacy/'기존자료.md';original.write_text('원본 보존',encoding='utf-8')
        project=self.store.directory/'선택한 커리어룸'
        Workspace(self.store.directory,product='career',project_path=project).ensure()
        first=self.save()
        self.assertEqual(Path(first['path']).parent.parent,(project/'지원기록').resolve())
        self.assertEqual(original.read_text(encoding='utf-8'),'원본 보존')
        self.assertFalse((legacy/'지원기록').exists())
    def edit_second(self,first,request_id='edit-evidence',**kwargs):
        return self.api.application_save(request_id,self.job['id'],
            [dict(number=2,question='경험',text='수정한 두 번째 답변')],
            application_id=first['application_id'],revision=first['revision'],**kwargs)
    def test_partial_revision_rebinds_document_evidence_and_preserves_versions(self):
        self.store.create('career_documents',text='합성 문서에서 API 테스트를 담당했다.',
                          scope='shared',status='active',sha256='synthetic-document-hash',source={'name':'합성'})
        context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'user_document')
        first=self.save(context_id=context['context_id'],evidence_refs=[ref])
        frozen=self.store.get('application_versions',first['version_id']);original=Path(first['path']).read_bytes()
        fresh=self.api.context(application_id=first['application_id']);current=self.evidence_ref(fresh,'user_document')
        self.assertNotEqual(ref['evidence_id'],current['evidence_id'])
        edited=self.edit_second(first,context_id=fresh['context_id'])
        app=self.store.get('applications',first['application_id'])
        self.assertEqual(app['evidence_refs'],[current]);self.assertEqual(app['context_id'],fresh['context_id'])
        self.assertEqual(edited['answers'][0]['text'],first['answers'][0]['text'])
        self.assertEqual(self.store.get('application_versions',edited['version_id'])['evidence_refs'],[current])
        self.assertEqual(self.store.get('application_versions',first['version_id']),frozen)
        self.assertEqual(Path(first['path']).read_bytes(),original)
        self.assertTrue(self.edit_second(first,context_id=fresh['context_id'])['replay'])
        with self.assertRaises(ConflictError):self.edit_second(first,context_id=fresh['context_id'],evidence_refs=[])
    def test_evidence_addition_retains_valid_refs_and_deduplicates(self):
        context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'resume')
        first=self.save(context_id=context['context_id'],evidence_refs=[ref,ref])
        self.assertEqual(self.store.get('applications',first['application_id'])['evidence_refs'],[ref])
        same=self.edit_second(first,context_id=context['context_id'])
        self.assertEqual(self.store.get('applications',first['application_id'])['evidence_refs'],[ref])
        fresh=self.api.context(application_id=first['application_id'])
        resume=self.evidence_ref(fresh,'resume');job=self.evidence_ref(fresh,'job')
        saved=self.edit_second(same,request_id='add-evidence',context_id=fresh['context_id'],evidence_refs=[job,resume,job])
        self.assertEqual(self.store.get('applications',saved['application_id'])['evidence_refs'],[resume,job])
    def test_explicit_empty_refs_clear_without_context_and_remain_distinct_from_omission(self):
        context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'resume')
        first=self.save(context_id=context['context_id'],evidence_refs=[ref])
        frozen=self.store.get('application_versions',first['version_id'])
        cleared=self.edit_second(first,evidence_refs=[])
        self.assertEqual(self.store.get('applications',first['application_id'])['evidence_refs'],[])
        self.assertEqual(self.store.get('application_versions',first['version_id']),frozen)
        self.assertTrue(self.edit_second(first,evidence_refs=[])['replay'])
        with self.assertRaises(ConflictError):self.edit_second(first)
        self.edit_second(cleared,request_id='after-clear')
    def test_missing_context_or_previous_context_requires_evidence_review(self):
        for missing in ('current','previous'):
            with self.subTest(missing=missing):
                context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'resume')
                first=self.save(request_id='initial-'+missing,context_id=context['context_id'],evidence_refs=[ref])
                old=self.store.get('applications',first['application_id'])
                kwargs={}
                if missing=='previous':
                    fresh=self.api.context(application_id=first['application_id']);kwargs['context_id']=fresh['context_id']
                    with self.store.write_transaction():
                        self.store.db.execute('DELETE FROM records WHERE kind=? AND id=?',('career_contexts',context['context_id']))
                with self.assertRaises(ConflictError) as caught:
                    self.edit_second(first,request_id='edit-'+missing,**kwargs)
                self.assertTrue(caught.exception.current_state['evidence_review_required'])
                self.assertEqual(self.store.get('applications',first['application_id']),old)
    def test_changed_corrected_or_private_sources_are_not_revalidated(self):
        for change in ('document_text','document_hash','document_private','memory_correction','memory_private','profile'):
            with self.subTest(change=change):
                if change.startswith('document'):
                    source=self.store.create('career_documents',text='동일 인용문. 원문 전체.',scope='shared',status='active',sha256='before')
                    source_type='user_document'
                elif change.startswith('memory'):
                    source=self.store.save_memory(dict(content='동일 인용문. 원문 전체.',scope='shared',kind='fact'))
                    source_type='memory'
                else:source_type='resume'
                context=self.api.context(job_id=self.job['id'])
                if source_type=='user_document':
                    eid=next(k for k,e in context['evidence_catalog'].items() if e.get('document_id')==source['id'])
                    ref=dict(evidence_id=eid,quote='동일 인용문.')
                elif source_type=='memory':
                    eid=next(k for k,e in context['evidence_catalog'].items() if e.get('memory_id')==source['id'])
                    ref=dict(evidence_id=eid,quote='동일 인용문.')
                else:ref=self.evidence_ref(context,source_type)
                first=self.save(request_id='initial-'+change,context_id=context['context_id'],evidence_refs=[ref])
                old=self.store.get('applications',first['application_id']);frozen=self.store.get('application_versions',first['version_id'])
                if change=='document_text':self.store.update('career_documents',source['id'],text='동일 인용문. 정정한 나머지 원문.')
                elif change=='document_hash':self.store.update('career_documents',source['id'],sha256='changed')
                elif change=='document_private':self.store.update('career_documents',source['id'],scope='personal')
                elif change=='memory_correction':self.store.save_memory(dict(content=source['content'],scope='shared',kind='fact',supersedes=source['id']))
                elif change=='memory_private':self.store.update('memories',source['id'],scope='personal')
                else:self.store.save_profile(dict(resume='API 테스트를 담당했다. 정정된 전체 원문.'))
                fresh=self.api.context(application_id=first['application_id'])
                with self.assertRaises(ConflictError) as caught:
                    self.edit_second(first,request_id='edit-'+change,context_id=fresh['context_id'])
                self.assertNotIn(ref['quote'],json.dumps(caught.exception.current_state,ensure_ascii=False))
                self.assertEqual(self.store.get('applications',first['application_id']),old)
                self.assertEqual(self.store.get('application_versions',first['version_id']),frozen)
                pending=self.store.get('career_inputs',hashlib.sha256(('edit-'+change).encode()).hexdigest()[:32])
                self.assertEqual(pending['payload']['evidence_refs'],[])
                self.assertEqual(pending['status'],'pending')
    def test_new_evidence_still_requires_context_and_exact_quote(self):
        context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'resume')
        with self.assertRaises(ValueError):self.save(evidence_refs=[ref])
        with self.assertRaises(ValueError):self.save(request_id='false-quote',context_id=context['context_id'],evidence_refs=[dict(ref,quote='없는 인용문')])
        for invalid in ('',{},False):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):self.save(request_id='invalid-type',evidence_refs=invalid)
    def test_completed_pre_fix_request_replays_without_applying_new_preserve_semantics(self):
        context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'resume')
        first=self.save(context_id=context['context_id'],evidence_refs=[ref])
        saved=self.edit_second(first,evidence_refs=[])
        # Model a completed pre-fix update: omitted refs and [] had the same hash.
        input_id=hashlib.sha256(b'edit-evidence').hexdigest()[:32]
        prior=self.store.get('career_inputs',input_id)
        prior['payload'].pop('evidence_refs_mode')
        prior['payload'].pop('analysis_mode')
        prior['payload_hash']=self.api.domain._canonical_hash(prior['payload'])
        self.store.put('career_inputs',prior)
        mutation=self.store.get('interview_mutations','edit-evidence')
        mutation['payload_hash']=prior['payload_hash'];self.store.put('interview_mutations',mutation)
        versions=self.store.list('application_versions')
        replay=self.edit_second(first)
        self.assertTrue(replay['replay']);self.assertEqual(replay['version_id'],saved['version_id'])
        self.assertEqual(self.store.list('application_versions'),versions)
        self.assertEqual(self.store.get('applications',first['application_id'])['evidence_refs'],[])
    def test_failed_preserve_request_retries_but_cannot_be_reused_to_clear(self):
        context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'resume')
        first=self.save(context_id=context['context_id'],evidence_refs=[ref])
        fresh=self.api.context(application_id=first['application_id'])
        with patch.object(self.api,'_write',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.edit_second(first,context_id=fresh['context_id'])
        with self.assertRaises(ConflictError):self.edit_second(first,context_id=fresh['context_id'],evidence_refs=[])
        saved=self.edit_second(first,context_id=fresh['context_id'])
        self.assertEqual(saved['revision'],2)
        self.assertEqual(self.store.get('applications',first['application_id'])['evidence_refs'],[self.evidence_ref(fresh,'resume')])
    def test_pre_fix_pending_request_requires_new_request_id(self):
        context=self.api.context(job_id=self.job['id']);ref=self.evidence_ref(context,'resume')
        first=self.save(context_id=context['context_id'],evidence_refs=[ref])
        with patch.object(self.api,'_write',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.edit_second(first,evidence_refs=[])
        input_id=hashlib.sha256(b'edit-evidence').hexdigest()[:32]
        prior=self.store.get('career_inputs',input_id);prior['payload'].pop('evidence_refs_mode')
        prior['payload_hash']=self.api.domain._canonical_hash(prior['payload']);self.store.put('career_inputs',prior)
        with self.assertRaises(ConflictError):self.edit_second(first)
        self.assertEqual(self.store.get('career_inputs',input_id),prior)
        self.assertEqual(self.store.get('applications',first['application_id'])['revision'],1)
        fresh=self.api.context(application_id=first['application_id'])
        saved=self.edit_second(first,request_id='new-preserve-request',context_id=fresh['context_id'])
        self.assertEqual(saved['revision'],2)
    def test_duplicate_and_conflicting_request(self):
        first=self.save();again=self.save();self.assertTrue(again['replay']);self.assertEqual(first['path'],again['path'])
        with self.assertRaises(ConflictError):self.api.application_save('initial',self.job['id'],[dict(number=1,question='동기',text='다른 입력')])
        self.assertEqual(len(self.store.list('applications')),1)
    def test_unanswered_questions_preserve_partial_draft_without_ready_claim(self):
        first=self.api.application_save('missing',self.job['id'],[dict(number=1,question='동기',text='원문')],questions='[문항 1] 동기\n[문항 2] 경험')
        self.assertEqual(first['answers'][0]['text'],'원문')
        self.assertEqual([q['number'] for q in first['missing_questions']],[2])
        self.assertFalse(first['writing_quality']['ready_to_use'])
        self.assertEqual(self.store.list('career_inputs')[0]['status'],'done')
        self.assertEqual(self.store.get('application_versions',first['version_id'])['missing_questions'],first['missing_questions'])
    def test_file_failure_no_false_completed_and_retry(self):
        with patch.object(self.api,'_write',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.save()
        self.assertEqual(self.store.list('applications'),[])
        self.assertEqual(self.store.list('career_inputs')[0]['status'],'pending')
        self.assertEqual(self.save()['revision'],1)
    def test_two_connections_concurrent_update_one_conflicts(self):
        appid=self.save()['application_id'];other=Store(self.root,recover=False);barrier=threading.Barrier(2);results=[]
        def work(store,rid):
            barrier.wait()
            try:Career(store).application_save(rid,self.job['id'],[dict(number=1,question='동기',text=rid)],application_id=appid,revision=1);results.append('ok')
            except ConflictError:results.append('conflict')
        ts=[threading.Thread(target=work,args=(s,rid)) for s,rid in [(self.store,'a'),(other,'b')]]
        for t in ts:t.start()
        for t in ts:t.join()
        other.close();self.assertCountEqual(results,['ok','conflict'])
    def test_shared_only_unrelated_addition_allowed_selected_correction_rejected(self):
        self.store.save_memory(dict(content='개인 사생활',kind='context',scope='personal'))
        ctx=self.api.context(job_id=self.job['id']);self.assertNotIn('개인 사생활',json.dumps(ctx,ensure_ascii=False))
        self.store.save_memory(dict(content='이번 답변과 무관한 새 기록',kind='fact',scope='shared'))
        self.assertEqual(self.save(context_id=ctx['context_id'])['revision'],1)
        selected=self.store.save_memory(dict(content='API 요청을 재현했습니다.',kind='experience',scope='shared'))
        fresh=self.api.context(job_id=self.job['id'])
        eid=next(k for k,e in fresh['evidence_catalog'].items() if e.get('memory_id')==selected['id'])
        self.store.save_memory(dict(content='API 요청을 재현하지 않고 문서만 읽었습니다.',kind='experience',scope='shared',supersedes=selected['id']))
        with self.assertRaises((ValueError,ConflictError)):
            self.save(request_id='selected-correction',context_id=fresh['context_id'],evidence_refs=[dict(evidence_id=eid,quote=selected['content'])])
    def test_cross_company_and_fake_evidence_rejected(self):
        other=self.store.create('jobs',company='가상B',title='다른직무',description='다른조건')
        ctx=self.api.context(job_id=other['id'])
        with self.assertRaises(ValueError):self.save(context_id=ctx['context_id'])
        ctx=self.api.context(job_id=self.job['id']);eid=next(iter(ctx['evidence_catalog']))
        with self.assertRaises(ValueError):self.save(request_id='bad-quote',context_id=ctx['context_id'],evidence_refs=[dict(evidence_id=eid,quote='없는 성과 수치')])
    def test_long_tail_required_and_retrievable(self):
        self.store.save_profile({'resume':'앞자료 '*10000+'끝의 중요한 사실'})
        ctx=self.api.context(job_id=self.job['id']);eid=next(k for k,e in ctx['evidence_catalog'].items() if e['source_type']=='resume')
        self.assertIsNone(ctx['evidence_catalog'][eid]['text'])
        # Unused long originals do not block drafts. Selected originals still
        # require every chunk, including the tail, before evidence attachment.
        self.assertEqual(self.save(request_id='unused-long',context_id=ctx['context_id'])['revision'],1)
        ref=dict(evidence_id=eid,quote='끝의 중요한 사실')
        with self.assertRaises(ValueError):self.save(context_id=ctx['context_id'],evidence_refs=[ref])
        chunks=[self.api.evidence_chunk(ctx['context_id'],eid,i)['text'] for i in range(ctx['evidence_catalog'][eid]['chunk_count'])]
        self.assertIn('끝의 중요한 사실',''.join(chunks))
        self.assertEqual(self.save(context_id=ctx['context_id'],evidence_refs=[ref])['revision'],1)
    def test_submitted_immutable_draft_revision_does_not_confirm(self):
        first=self.save();appid=first['application_id']
        self.api.application_status(appid,'applied','status')
        self.assertFalse(any(v['kind']=='submitted' for v in self.store.list('application_versions')))
        submitted=self.api.submitted_version(appid,'submit');frozen=self.store.get('application_versions',submitted['id'])['markdown']
        self.api.application_save('revision',self.job['id'],[dict(number=1,question='동기',text='새 초안')],application_id=appid,revision=1)
        ctx=self.api.interview_prepare(appid)
        self.assertEqual(ctx['basis_type'],'submitted')
        self.assertEqual(self.store.get('application_versions',submitted['id'])['markdown'],frozen)
    def test_practice_raw_excluded_confirmation_only_and_normal_resume(self):
        appid=self.save()['application_id'];start=capture(self.store,'면접 연습하자','native-test','start')
        self.api.practice(start['id'],'start','start-practice',appid)
        answer=capture(self.store,'가상 답변: 나는 매출 10억원을 냈다.','native-test','answer');answer=self.api.classify(answer)
        self.assertEqual(answer['memory_status'],'excluded')
        with self.assertRaises(ValueError):self.store.apply_extraction(answer['id'],[])
        with self.assertRaises(ValueError):self.api.confirm_experience(answer['id'],'AI가 지어낸 다른 문장','bad',True)
        with self.assertRaises(ValueError):self.api.confirm_experience(answer['id'],'나는 매출 10억원을 냈다.','not-confirmed')
        result=self.api.confirm_experience(answer['id'],'나는 매출 10억원을 냈다.','confirmed',True)
        self.assertEqual(self.store.get('memories',result['memory_ids'][0])['scope'],'personal')
        replay=self.api.confirm_experience(answer['id'],'나는 매출 10억원을 냈다.','confirmed',True)
        self.assertTrue(replay['replay']);self.assertEqual(result['memory_ids'],replay['memory_ids'])
        spool=self.root/'codex-inbox';spool.mkdir()
        (spool/'late.json').write_text(json.dumps(dict(prompt='지연 수집된 가상 성과',session_id='native-test',turn_id='late')))
        self.api.practice(answer['id'],'finish','finish-practice')
        late=next(r for r in self.store.list('conversations') if r.get('turn_id')=='late')
        self.assertEqual(late['purpose'],'interview_practice');self.assertEqual(late['memory_status'],'excluded')
        normal=self.api.classify(capture(self.store,'실제 일반 목표','native-test','after'))
        self.assertEqual(normal['memory_status'],'pending');self.assertNotIn('purpose',normal)
    def plan(self, context):
        eid=next(iter(context['evidence_catalog']))
        quote=context['evidence_catalog'][eid]['text'][:10]
        refs=[dict(evidence_id=eid,quote=quote)]
        return dict(short_brief='가상 자료 기반 준비',core_answers={k:dict(target_30s='확인된 경험 소개',target_60s='경험과 본인 역할 설명',target_90s='경험, 행동, 한계 설명',keywords=['행동'],source_refs=refs) for k in ('self_intro','motivation','experience')},questions=[dict(question=f'질문 {i}',reason='본인 행동 확인',competencies=['구체성'],source_refs=refs,followups=['그 선택의 이유는?']) for i in range(8)],story_cards=[],difficult_questions=[],reverse_questions=['코드 리뷰는?', '신입 피드백은?', '협업 방식은?'],needs_confirmation=['실제 성과 수치는 확인 필요'])
    def test_interview_strict_evidence_and_changed_submission(self):
        appid=self.save()['application_id'];ctx=self.api.interview_prepare(appid);plan=self.plan(ctx)
        broken=json.loads(json.dumps(plan));broken['questions'][0]['source_refs'][0]['quote']='원문에 없는 주장'
        with self.assertRaises(ValueError):self.api.interview_save(appid,'fake-plan',ctx['context_id'],broken)
        first=self.api.interview_save(appid,'valid-plan',ctx['context_id'],plan)
        self.assertTrue(Path(first['path']).exists());self.assertTrue(self.api.interview_save(appid,'valid-plan',ctx['context_id'],plan)['replay'])
        self.api.submitted_version(appid,'new-submitted')
        with self.assertRaises(ConflictError):self.api.interview_save(appid,'outdated-plan',ctx['context_id'],plan)
        fresh=self.api.interview_prepare(appid);updated=self.api.interview_save(appid,'fresh-plan',fresh['context_id'],self.plan(fresh))
        self.assertEqual(updated['basis_type'],'submitted')
        self.assertEqual(len(self.store.list('interview_plans')),2)
    def test_offline_first_save_then_web_workspace_bootstrap(self):
        first=self.save()
        from workspace import Workspace
        Workspace(self.root).ensure()
        self.assertTrue((self.root/'커리어룸'/'.personal-assistant-workspace').exists())
        self.assertEqual(Path(first['path']).read_text(encoding='utf-8'),self.store.get('applications',first['application_id'])['markdown'])
    def test_refresh_deactivates_removed_and_invalidates_changed_review(self):
        source=self.store.create('sources',kind='greenhouse',url='https://boards.greenhouse.io/example',name='sample')
        row=dict(source_id=source['id'],external_id='a',title='개발',company='가상',location='서울',description='원본',deadline='',active=True)
        with patch('career.fetch_jobs',return_value=[row]):self.api.refresh(source['id'])
        job=self.store.list('jobs')[0];self.store.update('jobs',job['id'],ai={'fit':'high'})
        with patch('career.fetch_jobs',return_value=[dict(row,description='변경')]):self.api.refresh(source['id'])
        self.assertNotIn('ai',self.store.get('jobs',job['id']))
        with patch('career.fetch_jobs',return_value=[]):self.api.refresh(source['id'])
        self.assertFalse(self.store.get('jobs',job['id'])['active'])
        with patch('career.fetch_jobs',side_effect=ValueError('network unavailable')):report=self.api.refresh(source['id'])
        self.assertEqual(report['sources'][0]['status'],'error');self.assertEqual(len([j for j in self.store.list('jobs') if j.get('source_id')==source['id']]),1)
    def test_confirmation_failed_registration_retry_payload_must_match(self):
        appid=self.save()['application_id'];row=capture(self.store,'실제 프로젝트 행동','native-test','start')
        self.api.practice(row['id'],'start','start-practice',appid)
        with patch.object(self.store,'apply_extraction',side_effect=RuntimeError('interruption')):
            with self.assertRaises(RuntimeError):self.api.confirm_experience(row['id'],'실제 프로젝트 행동','confirm-interrupted',True)
        with self.assertRaises(ConflictError):self.api.confirm_experience(row['id'],'실제 프로젝트 행동','confirm-interrupted',True,scope='shared')
        result=self.api.confirm_experience(row['id'],'실제 프로젝트 행동','confirm-interrupted',True)
        self.assertEqual(self.store.get('memories',result['memory_ids'][0])['scope'],'personal')
    def test_backup_v2_roundtrip_and_old_format(self):
        self.save();raw,manifest=export_backup(self.store,'0.11.0');m,rows=read_backup(raw)
        self.assertEqual(m['format'],'career-room-backup/3');self.assertTrue(rows['application_versions'])
        self.assertNotIn('career_practice_bindings',rows)
        import io,zipfile
        for format_name in ('career-room-backup/1','career-room-backup/2'):
            with self.subTest(format=format_name):
                out=io.BytesIO()
                with zipfile.ZipFile(out,'w') as z:
                    z.writestr('manifest.json',json.dumps(dict(format=format_name,sha256={})))
                legacy,legacy_rows=read_backup(out.getvalue())
                self.assertEqual(legacy['format'],format_name)
                self.assertEqual(legacy_rows,{})
    def test_backup_remains_consistent_during_another_connection_save(self):
        first=self.save();appid=first['application_id']
        writer=Store(self.root,recover=False);self.addCleanup(writer.close)
        original_loads=json.loads;changed=[];errors=[]
        def save_revision():
            try:
                Career(writer).application_save('during-backup',self.job['id'],
                    [dict(number=1,question='동기',text='백업 도중 저장한 새 답변')],
                    application_id=appid,revision=1)
            except BaseException as exc:errors.append(exc)
        def decode_and_save(raw,*args,**kwargs):
            value=original_loads(raw,*args,**kwargs)
            if isinstance(value,dict) and value.get('id')==appid and not changed:
                changed.append(True)
                thread=threading.Thread(target=save_revision);thread.start();thread.join(10)
                if thread.is_alive():raise AssertionError('Concurrent save did not complete')
                if errors:raise errors[0]
            return value
        with patch('store.json.loads',side_effect=decode_and_save):
            raw,_=export_backup(self.store,'0.11.1')
        self.assertTrue(changed)
        _,rows=read_backup(raw)
        app=rows['applications'][0]
        versions=[v for v in rows['application_versions'] if v['application_id']==appid]
        self.assertEqual(app['revision'],1)
        self.assertEqual([v['revision'] for v in versions],[1])
        self.assertEqual(self.store.get('applications',appid)['revision'],2)
        from server import CareerApp
        restored=CareerApp(self.root/'restored');self.addCleanup(restored.close)
        restored.restore_backup(raw)
        replay=Career(restored.store).application_save('initial',self.job['id'],
            [dict(number=1,question='동기',text='답변1\n\n다음 문단'),
             dict(number=2,question='경험',text='**직접 한 행동**을 설명한다.')])
        self.assertTrue(replay['replay'])
        self.assertEqual(restored.store.get('applications',replay['application_id'])['revision'],1)
    def test_backup_declared_missing_review_is_rejected_before_restore(self):
        import io,zipfile
        answers=[dict(number=1,question='동기',text='가상 팀의 API 검증을 담당했습니다.')]
        review=self.api.reader_review(action='prepare',request_id='review-prepare',
            job_id=self.job['id'],answers=answers,questions='동기를 쓰세요.')
        self.api.reader_review(action='record',request_id='review-record',
            review_id=review['review_id'],mode='self',issues=[])
        self.api.application_save('reviewed-save',self.job['id'],answers,
            questions='동기를 쓰세요.',reader_review_id=review['review_id'])
        raw,_=export_backup(self.store,'0.11.1')
        from server import CareerApp
        target=CareerApp(self.root/'missing-restored');self.addCleanup(target.close)
        target.store.save_profile(dict(resume='이 기기의 원래 자료'))
        before=target.store.profile()
        for format_name in ('career-room-backup/1','career-room-backup/2'):
            damaged=io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(raw)) as source,zipfile.ZipFile(damaged,'w') as output:
                for name in source.namelist():
                    if name=='application_reader_reviews.json':continue
                    payload=source.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(payload);manifest['format']=format_name
                        payload=json.dumps(manifest).encode('utf-8')
                    output.writestr(name,payload)
            with self.subTest(format=format_name):
                with self.assertRaisesRegex(ValueError,'누락'):
                    target.restore_backup(damaged.getvalue())
                self.assertEqual(target.store.list('applications'),[])
                self.assertEqual(target.store.profile(),before)
    def test_crlf_save_and_submitted_retries_preserve_exact_bytes(self):
        answers=[dict(number=1,question='동기',text='첫 문단\r\n\r\n다음 문단\r\n')]
        saved=self.api.application_save('crlf-save',self.job['id'],answers)
        original=Path(saved['path']).read_bytes()
        self.assertIn(b'\r\n',original)
        replay=self.api.application_save('crlf-save',self.job['id'],answers)
        self.assertTrue(replay['replay'])
        self.assertEqual(Path(replay['path']).read_bytes(),original)
        submitted=self.api.submitted_version(saved['application_id'],'crlf-submit')
        frozen=Path(submitted['path']).read_bytes()
        retried=self.api.submitted_version(saved['application_id'],'crlf-submit')
        self.assertEqual(submitted['id'],retried['id'])
        self.assertEqual(Path(retried['path']).read_bytes(),frozen)
        self.assertEqual(len(self.store.list('application_versions')),2)
        altered=original.replace(b'\r\n',b'\n')
        Path(saved['path']).write_bytes(altered)
        with self.assertRaises(ConflictError):
            self.api.application_save('crlf-save',self.job['id'],answers)
        self.assertEqual(Path(saved['path']).read_bytes(),altered)
    def test_no_ai_calls_on_tool_path(self):
        with patch('codex_bridge.CodexBridge',side_effect=AssertionError('No AI process')):
            result=self.api.call('career_context',dict(job_id=self.job['id']))
            self.assertIn('context_id',result);self.save()

if __name__=='__main__':unittest.main()
