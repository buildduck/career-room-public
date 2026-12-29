"""Synthetic native-tool writing journey; no live data, model, network or web worker."""
import copy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from career import Career
from store import Store
from interviews import ConflictError
from backups import export_backup, restore_data
from workspace import call_tool, Workspace
from experience_catalog import ExperienceCatalog
from update_guard import isolated_self_test


class WritingFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='career-writing-flow-')
        self.addCleanup(self.tmp.cleanup)
        isolation=isolated_self_test(self.tmp.name)
        isolation.__enter__();self.addCleanup(isolation.__exit__,None,None,None)
        self.store=Store(Path(self.tmp.name)/'data',recover=False)
        self.addCleanup(self.store.close)
        self.api=Career(self.store)
        self.store.save_profile({'name':'합성 지원자','role':'신입 서버 개발','resume':'4인 예약 서비스 팀에서 API와 테스트를 담당했습니다.'})
        self.source='4인 팀으로 공간 예약 서비스를 개발했습니다. 저는 중복 요청을 재현하고 예약 저장 순서를 수정했습니다. 화면 담당자와 실패 상태를 정하고 안내 문구를 함께 확인했습니다. 실제 출시와 성능 수치는 확인하지 않았습니다.'
        self.document=self.store.create('career_documents',title='합성 예약 서비스',text=self.source,scope='shared',status='active',sha256='synthetic-only')
        self.api.source_classify('fixture-source',self.document['id'],'personal','user_claim','합성 지원자',self.source,'합성 이력 원문의 본인 행동 진술을 확인했습니다.')
        self.store.save_memory(dict(content=self.source,kind='experience',scope='shared'))
        self.store.save_memory(dict(content='PRIVATE-DO-NOT-USE',kind='experience',scope='personal'))
        catalog=ExperienceCatalog(self.store);catalog.migrate()
        item=catalog.context()['items'][0]
        catalog.mutate('update',catalog.list()['revision'],'user-importance',id=item['id'],changes={'importance':5,'title':'직접 수정한 경험 이름'})
        self.store.put('settings',{'id':'user-custom-style','value':'내가 직접 수정한 설정'})
        self.job=self.store.create('jobs',company='허구 예약 회사',title='신입 서버 개발',description='예약 API와 오류 재현, 화면 담당자 협업')
        self.questions=[dict(number=1,question='프로젝트 목적과 본인의 역할·행동을 설명하세요.',limit=300,unit='with_spaces'),dict(number=2,question='협업과 결과를 설명하세요.',limit=500,unit='with_spaces')]
        self.raw='\n'.join(f"[문항 {q['number']}] {q['question']} ({q['limit']}자 이내)" for q in self.questions)
        self.answers=[dict(number=1,question=self.questions[0]['question'],text='4인 팀으로 공간 예약 서비스를 개발하며 API와 테스트를 맡았습니다. 중복 요청을 재현하고 예약 저장 순서를 수정했습니다.'),dict(number=2,question=self.questions[1]['question'],text='화면 담당자와 실패 상태를 정하고 안내 문구를 함께 확인했습니다. 실제 출시와 성능 수치는 확인하지 않았습니다.')]

    def plan(self,rid='plan',application_id=''):
        ctx=self.api.context(application_id=application_id) if application_id else self.api.context(job_id=self.job['id'])
        refid=next(k for k,v in ctx['evidence_catalog'].items() if v.get('document_id')==self.document['id'])
        spec={'questions':[dict(number=q['number'],requirements=['문항의 모든 요구'],intent='본인의 실제 판단과 행동',frame='판단·행동·확인 결과',key_message='확인한 행동을 구체적으로 설명',episodes=[dict(experience_id='',episode='중복 요청 재현' if q['number']==1 else '실패 안내 협의',reason='해당 문항의 직접 행동을 보여 줍니다.',evidence_refs=[dict(evidence_id=refid,quote=self.source)])],gaps=[]) for q in self.questions]}
        prep=call_tool(self.store,'career_writing_plan',dict(action='prepare',context_id=ctx['context_id'],questions=self.questions))
        self.assertNotIn('PRIVATE-DO-NOT-USE',str(prep))
        result=call_tool(self.store,'career_writing_plan',dict(action='record',request_id=rid,context_id=ctx['context_id'],questions=self.questions,spec=spec))
        return ctx,result['writing_plan_id'],refid

    def review(self,plan,refid,answers,rid='content',support='supported'):
        self.api.content_review(action='prepare',writing_plan_id=plan,answers=answers)
        review=dict(claims=[dict(number=a['number'],quote=a['text'],refs=[dict(evidence_id=refid,quote=self.source)],support=support,reason='합성 시험에서 명시적으로 제공한 판단 결과입니다.') for a in answers],coverage=[dict(number=a['number'],requirements=[dict(requirement='문항의 모든 요구',status='covered',quote=a['text'],reason='문항별 행동을 설명합니다.')]) for a in answers],issues=[])
        # This is a declared synthetic reviewer fixture, with per-criterion
        # reasons. Tests below deliberately override support/status to exercise
        # failure handling; these reports are not real applicant assessments.
        review['quality_checks']=[dict(number=a['number'],checks=[
            dict(criterion=criterion,status=status,
                 quote=a['text'] if status=='pass' else '',reason=reason)
            for criterion,status,reason in (
                ('question_fit','pass','프로젝트 행동 또는 협업과 결과를 해당 문항에 배치했다.'),
                ('judgment_action','pass','재현·저장 순서 수정 또는 상태·문구 확인 행동을 구체화했다.'),
                ('role_boundary','pass','API 담당과 화면 담당자의 협업을 원문 범위에서 설명한다.'),
                ('result_scope','pass','실제 출시나 성능 수치로 확대하지 않았다.'),
                ('company_role_fit','not_applicable','이 합성 문항은 회사 지원동기를 요구하지 않는다.'),
                ('episode_distinction','pass','중복 요청 수정과 실패 안내 협의의 초점을 구분했다.'),
                ('korean_clarity','pass','공간 예약이라는 목적과 구체적인 행동을 한국어로 설명했다.'),
                ('source_scope','pass','공유 원문을 사용하고 개인 보관 문구를 넣지 않았다.'),
            )]) for a in answers]
        return self.api.content_review(action='record',request_id=rid,writing_plan_id=plan,answers=answers,review=review)['content_review_id']

    def reader(self,answers,rid='reader'):
        prepared=self.api.reader_review(action='prepare',request_id=rid+'-p',job_id=self.job['id'],answers=answers,questions=self.raw)
        self.api.reader_review(action='record',request_id=rid+'-r',review_id=prepared['review_id'],mode='self',issues=[])
        return prepared['review_id']

    def save(self,rid,ctx,plan,review,answers=None,**kwargs):
        return call_tool(self.store,'career_application_save',dict(request_id=rid,job_id=self.job['id'],answers=answers or self.answers,questions=self.raw,context_id=ctx['context_id'],writing_plan_id=plan,content_review_id=review,**kwargs))

    def test_multi_question_partial_revision_exact_copy_versions_submission_and_backup(self):
        ctx,plan,eid=self.plan();review=self.review(plan,eid,self.answers)
        first=self.save('first',ctx,plan,review,reader_review_id=self.reader(self.answers))
        self.assertTrue(first['writing_quality']['ready_to_use'])
        appid=first['application_id'];original=Path(first['path']).read_bytes()
        submitted=self.api.submitted_version(appid,'submitted');frozen=copy.deepcopy(self.store.get('application_versions',submitted['id']))
        before=self.store.snapshot(('career_documents','memories','representative_experiences','experience_links','experience_labels'))
        custom=copy.deepcopy(self.store.get('settings','user-custom-style'))
        changed=[dict(self.answers[1],text='화면 담당자와 실패 상태를 정한 뒤 안내 문구를 함께 확인했습니다. 실제 출시와 성능 수치는 미확인입니다.')]
        # A new context changes IDs, not source meaning or unmodified answer reviews.
        fresh,newplan,newid=self.plan('plan-edit',appid)
        newreview=self.review(newplan,newid,changed,'content-edit')
        second=self.save('edit',fresh,newplan,newreview,changed,application_id=appid,revision=1,reader_review_id=self.reader(changed,'reader-edit'))
        self.assertEqual(second['answers'][0]['text'],self.answers[0]['text'])
        self.assertEqual(second['answers'][1]['text'],changed[0]['text'])
        self.assertNotIn(self.answers[0]['text'],second['copy_ready_markdown'])
        self.assertIn('```text\n'+changed[0]['text']+'\n```',second['copy_ready_markdown'])
        self.assertEqual(Path(first['path']).read_bytes(),original)
        self.assertEqual(self.store.get('application_versions',submitted['id']),frozen)
        self.assertEqual(self.store.snapshot(tuple(before)),before)
        self.assertEqual(self.store.get('settings','user-custom-style'),custom)
        self.assertEqual(Path(second['path']).read_bytes(),self.store.get('applications',appid)['markdown'].encode('utf-8'))
        self.assertTrue(second['writing_quality']['ready_to_use'])
        interview=self.api.interview_prepare(appid)
        self.assertEqual(interview['basis_type'],'submitted')
        self.assertTrue(any(c['quote']==self.answers[1]['text'] for c in interview['saved_answer_claims']['2']))
        self.assertFalse(any(c['quote']==changed[0]['text'] for c in interview['saved_answer_claims']['2']))
        raw,manifest=export_backup(self.store,'test')
        for kind in ('writing_plans','writing_content_reviews'):
            self.assertGreater(manifest['counts'][kind],0)
        restored=Store(Path(self.tmp.name)/'restored',recover=False)
        self.addCleanup(restored.close);restore_data(restored,raw)
        self.assertEqual(restored.get('applications',appid)['answers'],self.store.get('applications',appid)['answers'])
        self.assertEqual({r['id']:r for r in restored.list('writing_content_reviews')},{r['id']:r for r in self.store.list('writing_content_reviews')})

    def test_unsupported_claim_is_saved_as_draft_and_stale_review_cannot_attach(self):
        ctx,plan,eid=self.plan();review=self.review(plan,eid,self.answers,support='unsupported')
        first=self.save('needs',ctx,plan,review)
        self.assertFalse(first['writing_quality']['ready_to_use'])
        self.assertEqual(first['writing_quality']['status'],'needs_confirmation')
        wrong=[dict(self.answers[0],text=self.answers[0]['text']+' 없는 성과입니다.')]
        with self.assertRaises((ConflictError,ValueError)):
            self.save('stale',ctx,plan,review,wrong,application_id=first['application_id'],revision=1)
        self.assertEqual(self.store.get('applications',first['application_id'])['revision'],1)
        # The submitted input survives the failed save without replacing any prior draft.
        self.assertTrue(any(r['payload']['answers']==wrong for r in self.store.list('career_inputs') if r['status']=='pending'))

    def test_file_failure_and_conflicting_save_preserve_original_and_pending_input(self):
        ctx,plan,eid=self.plan();review=self.review(plan,eid,self.answers)
        first=self.save('first',ctx,plan,review)
        original=Path(first['path']).read_bytes()
        with patch.object(Career,'_write',side_effect=OSError('synthetic disk full')):
            with self.assertRaises(OSError):self.save('disk-fail',ctx,plan,review,application_id=first['application_id'],revision=1)
        self.assertEqual(self.store.get('applications',first['application_id'])['revision'],1)
        self.assertEqual(Path(first['path']).read_bytes(),original)
        self.assertTrue(any(r['status']=='pending' for r in self.store.list('career_inputs')))
        retry=self.save('disk-fail',ctx,plan,review,application_id=first['application_id'],revision=1)
        self.assertEqual(retry['revision'],2)
        with self.assertRaises(ConflictError):self.save('racing-old',ctx,plan,review,application_id=first['application_id'],revision=1)
        replay=self.save('disk-fail',ctx,plan,review,application_id=first['application_id'],revision=1)
        self.assertEqual(replay['version_id'],retry['version_id'])

    def test_actual_form_limit_overrules_a_looser_plan_without_losing_draft(self):
        ctx,plan,eid=self.plan();review=self.review(plan,eid,self.answers)
        self.raw=self.raw.replace('(300자 이내)','(30자 이내)')
        saved=self.save('real-limit',ctx,plan,review)
        self.assertEqual(saved['writing_quality']['status'],'needs_confirmation')
        self.assertFalse(saved['writing_quality']['ready_to_use'])
        self.assertEqual(self.store.get('applications',saved['application_id'])['answers'][0]['text'],self.answers[0]['text'])

    def test_http_lazy_audit_is_guarded_and_revoked_quotes_do_not_reappear(self):
        from server import CareerApp, LocalServer
        ctx,plan,eid=self.plan();review=self.review(plan,eid,self.answers)
        saved=self.save('http-audit',ctx,plan,review)
        class Bridge:
            def status(self):return {'connected':False}
            def close(self):pass
        app=CareerApp(self.store.directory,Bridge());server=LocalServer(0,app)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def get(path,headers=None):
            client=http.client.HTTPConnection('127.0.0.1',server.server_address[1],timeout=5)
            client.request('GET',path,headers=headers or {});response=client.getresponse()
            result=(response.status,json.loads(response.read()));client.close();return result
        try:
            endpoint='/api/applications/'+saved['application_id']+'/writing-quality'
            self.assertEqual(get(endpoint,{'Origin':'https://external.invalid'})[0],403)
            code,detail=get(endpoint);self.assertEqual(code,200)
            self.assertEqual(detail['writing_quality']['status'],'ready')
            self.assertTrue(detail['writing_quality_by_question']['1']['claims'])
            self.assertEqual(len(detail['writing_quality_by_question']['1']['quality_checks']),8)
            self.assertEqual(detail['writing_quality']['reader_status'],'unreviewed')
            self.assertFalse(detail['writing_quality']['ready_to_use'])
            code,state=get('/api/state');self.assertEqual(code,200)
            self.assertNotIn('writing_quality_by_question',state['applications'][0])
            self.store.update('career_documents',self.document['id'],scope='personal')
            _,revoked=get(endpoint)
            self.assertEqual(revoked['writing_quality']['status'],'stale')
            self.assertFalse(revoked['writing_quality_by_question']['1']['claims'])
            for key in ('quality_checks','coverage','context_notes','episodes','gaps','issues'):
                self.assertEqual(revoked['writing_quality_by_question']['1'][key],[])
            self.assertNotIn(self.source,json.dumps(revoked,ensure_ascii=False))
        finally:
            server.shutdown();thread.join();server.server_close();app.close()

if __name__=='__main__':unittest.main()
