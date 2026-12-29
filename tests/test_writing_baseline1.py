"""Baseline1 regressions. Reviewer reports below are declared synthetic fixtures.

They test storage/contracts, not the truth or quality of a model's judgments.
"""
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_writing as unit
import test_writing_flow as flow
from career import Career
from interviews import ConflictError
from writing import Writing
from workspace import call_tool
from experience_catalog import ExperienceCatalog


class CrossReviewRegressions(unittest.TestCase):
    """Declared fixture judgments; these assert current access and source rules."""
    def setUp(self):
        self.f = flow.WritingFlowTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.store, self.api, self.job = self.f.store, self.f.api, self.f.job
        self.counter = 0

    def rid(self):
        self.counter += 1
        return 'cross-review-' + str(self.counter)

    def original(self, body, purpose='personal'):
        doc = self.store.create('career_documents', text=body, scope='shared', status='active',
            source_type='user_document', sha256=hashlib.sha256(body.encode()).hexdigest())
        self.api.source_classify(self.rid(), doc['id'], purpose,
            'official' if purpose == 'company' else 'user_claim', '합성 발행자', body, '원문의 주체 확인',
            company=self.job['company'] if purpose == 'company' else '')
        return doc

    def linked_memory(self, doc, content, quote):
        return self.store.save_memory(dict(content=content, kind='experience', scope='shared',
            source_document_id=doc['id'], source_sha256=doc['sha256'], source_quote=quote,
            source_text_sha256=hashlib.sha256(doc['text'].encode()).hexdigest(),
            evidence=[dict(document_id=doc['id'], sha256=doc['sha256'],
                text_sha256=hashlib.sha256(doc['text'].encode()).hexdigest(), quote=quote)]))

    def application(self, answer, field=None, sid=None, quote=None, support='supported'):
        ctx = self.api.context(job_id=self.job['id']); refs = []
        if sid:
            eid = next(k for k, ev in ctx['evidence_catalog'].items() if ev.get(field) == sid)
            refs = [dict(evidence_id=eid, quote=quote)]
        q = dict(number=1, question='본인이 직접 한 일을 설명하세요.')
        spec = dict(questions=[dict(number=1, requirements=['본인 행동'], intent='행동 확인',
            frame='행동과 이유', key_message='직접 한 일', gaps=[],
            episodes=[dict(experience_id='', episode='업무 처리', reason='행동 근거', evidence_refs=refs)] if refs else [])])
        plan = self.api.writing_plan(action='record', request_id=self.rid(), context_id=ctx['context_id'],
            questions=[q], spec=spec)['writing_plan_id']
        answers = [dict(q, text=answer)]
        prepared = self.api.content_review(action='prepare', request_id=self.rid(), writing_plan_id=plan, answers=answers)
        report = dict(claims=[dict(number=1, quote=answer, refs=refs, claim_type='personal', support=support,
            reason='원문을 대조한 합성 판단' if refs else '직접 근거가 없어 확인 필요')],
            coverage=[dict(number=1, requirements=[dict(requirement='본인 행동', status='covered', quote=answer,
                reason='해당 요구에 대한 합성 판단')])], issues=[],
            quality_checks=[dict(number=1, checks=[dict(criterion=k,
                status='pass' if k in ('question_fit','korean_clarity','source_scope') else 'not_applicable',
                quote=answer if k in ('question_fit','korean_clarity','source_scope') else '',
                reason='본문 전체에 대한 합성 판단') for k in __import__('writing').QUALITY_CRITERIA])])
        review = self.api.content_review(action='record', request_id=self.rid(), writing_plan_id=plan,
            answers=answers, review_id=prepared['review_id'], review=report)
        with self.store.write_transaction() as db:
            fields = Writing(self.store, self.api).attach(db, {}, answers, answers, self.job,
                writing_plan_id=plan, content_review_id=review['content_review_id'], context_id=ctx['context_id'])
        return dict(fields, job_id=self.job['id'], answers=answers), ctx

    @staticmethod
    def clipped(app):
        result = copy.deepcopy(app)
        for entry in result['writing_quality_by_question'].values():
            entry.update(status='stale', claims=[], episodes=[], gaps=[], issues=[], quality_checks=[], context_notes=[], coverage=[])
        return result

    def test_partially_overlapping_correction_stales_and_cannot_recover(self):
        body = '저는 안내 문서를 작성했고 문의 유형을 분류했습니다.'
        doc = self.original(body)
        memory = self.linked_memory(doc, '안내 문서를 작성했습니다.', '저는 안내 문서를 작성했고')
        chosen = '안내 문서를 작성했고 문의 유형을 분류했습니다.'
        app, _ = self.application(chosen, 'document_id', doc['id'], chosen)
        self.store.save_memory(dict(content='문서 작성은 팀원이 했고 저는 문의 유형만 분류했습니다.',
            kind='experience', scope='shared', supersedes=memory['id']))
        writer = Writing(self.store, self.api)
        self.assertEqual(writer.summary(app)['status'], 'stale')
        self.assertEqual(writer.details(self.clipped(app))['1']['claims'], [])

    def test_nonoverlapping_correction_in_same_file_keeps_review(self):
        chosen = '문의 유형을 분류했습니다.'
        doc = self.original('안내 문서를 작성했습니다.\n' + chosen)
        memory = self.linked_memory(doc, '안내 문서를 작성했습니다.', '안내 문서를 작성했습니다.')
        app, _ = self.application(chosen, 'document_id', doc['id'], chosen)
        self.store.save_memory(dict(content='문서 작성은 팀원이 했습니다.', kind='experience', scope='shared', supersedes=memory['id']))
        self.assertEqual(Writing(self.store, self.api).summary(app)['status'], 'ready')

    def test_late_linked_correction_invalidates_old_review_and_cannot_recover(self):
        body = '저는 안내 문서를 작성했고 문의 유형을 분류했습니다.'
        doc = self.original(body)
        app, ctx = self.application(body, 'document_id', doc['id'], body)
        before = copy.deepcopy(app)
        memory = self.linked_memory(doc, body, body)
        correction = self.store.save_memory(dict(content='안내 문서는 팀원이 작성했고 저는 문의 유형만 분류했습니다.',
            kind='experience', scope='shared', supersedes=memory['id']))
        self.assertNotIn(memory['id'], {m['id'] for m in self.store.get('career_contexts', ctx['context_id'])['memories_snapshot']})
        for record in (app, self.clipped(app)):
            writer = Writing(self.store, self.api)
            self.assertEqual(writer.summary(record)['status'], 'stale')
            self.assertEqual(writer.details(record)['1']['claims'], [])
        self.assertEqual(app, before)
        self.assertEqual(self.store.get('career_documents', doc['id'])['text'], body)
        # A new context can review the user's corrected claim normally; no
        # permanent source ban or automatic rewriting of previous prose.
        new, _ = self.application(correction['content'], 'memory_id', correction['id'], correction['content'])
        self.assertEqual(Writing(self.store, self.api).summary(new)['status'], 'ready')

    def test_late_summary_and_nonoverlapping_correction_do_not_invalidate(self):
        chosen = '문의 유형을 분류했습니다.'
        doc = self.original('안내 문서를 작성했습니다.\n' + chosen)
        app, _ = self.application(chosen, 'document_id', doc['id'], chosen)
        self.linked_memory(doc, '문의 내용의 유형을 정리했습니다.', chosen)
        self.assertEqual(Writing(self.store, self.api).summary(app)['status'], 'ready')
        memory = self.linked_memory(doc, '안내 문서를 작성했습니다.', '안내 문서를 작성했습니다.')
        self.store.save_memory(dict(content='안내 문서는 팀원이 작성했습니다.', kind='experience', scope='shared', supersedes=memory['id']))
        self.assertEqual(Writing(self.store, self.api).summary(app)['status'], 'ready')

    def test_late_legacy_copy_correction_also_invalidates(self):
        body = '저는 안내 문서를 작성했습니다.'
        doc = self.original(body)
        app, _ = self.application(body, 'document_id', doc['id'], body)
        memory = self.store.save_memory(dict(content=body, kind='experience', scope='shared'))
        self.store.save_memory(dict(content='문서는 팀원이 작성했습니다.', kind='experience', scope='shared', supersedes=memory['id']))
        self.assertEqual(Writing(self.store, self.api).summary(app)['status'], 'stale')

    def test_previous_file_version_corrections_do_not_block_new_original(self):
        original = '문서를 작성했습니다. 처음 기록입니다.'
        doc = self.original(original)
        memory = self.linked_memory(doc, '문서를 작성했습니다.', '문서를 작성했습니다.')
        self.store.save_memory(dict(content='기존 문서는 팀원이 작성했습니다.', kind='experience', scope='shared', supersedes=memory['id']))
        revised = '문서를 작성했습니다. 새 활동에서 작성한 별도 문서입니다.'
        self.store.update('career_documents', doc['id'], text=revised, sha256=hashlib.sha256(revised.encode()).hexdigest())
        self.api.source_classify(self.rid(), doc['id'], 'personal', 'user_claim', '합성 발행자', revised, '바뀐 원문을 확인')
        app, _ = self.application(revised, 'document_id', doc['id'], revised)
        self.assertEqual(Writing(self.store, self.api).summary(app)['status'], 'ready')

    def test_company_memory_cannot_launder_company_achievement(self):
        body = self.job['company'] + '은 예약 API 서버를 직접 운영했습니다.'
        doc = self.original(body, 'company'); memory = self.linked_memory(doc, body, body)
        ctx = self.api.context(job_id=self.job['id'])
        ev = next(v for v in ctx['evidence_catalog'].values() if v.get('memory_id') == memory['id'])
        self.assertEqual(ev['source_purpose'], 'company')
        self.assertNotIn('basis_quote', json.dumps(ev['linked_document_sources']))
        with self.assertRaisesRegex(ValueError, '회사·공고 자료로 개인'):
            self.application('저는 예약 API 서버를 직접 운영했습니다.', 'memory_id', memory['id'], body)

    def test_reclassified_linked_source_invalidates_its_memory_review(self):
        body = '저는 안내 문서를 작성했습니다.'
        doc = self.original(body); memory = self.linked_memory(doc, body, body)
        app, _ = self.application(body, 'memory_id', memory['id'], body)
        self.api.source_classify(self.rid(), doc['id'], 'company', 'official', '합성 회사', body,
            '실제로는 회사 안내문임을 정정', company=self.job['company'])
        self.assertEqual(Writing(self.store, self.api).summary(app)['status'], 'stale')

    def test_uncited_excluded_answer_stays_redacted_during_recovery(self):
        body = '안내 문서를 작성했다.'
        memory = self.store.save_memory(dict(content=body, kind='experience', scope='shared'))
        app, _ = self.application(body, support='unsupported')
        catalog = ExperienceCatalog(self.store)
        exp = next(e for e in catalog.context()['items'] if memory['id'] in e['claim_ids'])
        catalog.mutate('update', catalog.list()['revision'], self.rid(), id=exp['id'], changes=dict(use_for_applications=False))
        for record in (app, self.clipped(app)):
            writer = Writing(self.store, self.api)
            self.assertEqual(writer.summary(record)['status'], 'stale')
            details = writer.details(record)
            self.assertEqual(details['1']['claims'], [])
            self.assertNotIn(body, json.dumps(details, ensure_ascii=False))

    def test_context_search_pagination_reuses_query_and_explicit_search_is_repeatable(self):
        for n in range(50):
            self.store.create('career_documents', text=f'자료 {n} 원문 '+('TAIL_NEEDLE' if n == 49 else ''), scope='shared', status='active')
        ctx = self.api.context(job_id=self.job['id'], query='TAIL_NEEDLE')
        seen = list(ctx['evidence_catalog']); offset = ctx['evidence_index']['next_offset']
        while offset is not None:
            page = self.api.evidence_index(ctx['context_id'], offset=offset)
            self.assertEqual(page['query'], 'TAIL_NEEDLE')
            seen.extend(page['evidence_catalog']); offset = page['next_offset']
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(seen), ctx['evidence_index']['total'])
        explicit = self.api.evidence_index(ctx['context_id'], query='자료 0')
        tail = self.api.evidence_index(ctx['context_id'], query=explicit['query'], offset=explicit['next_offset'])
        self.assertTrue(set(explicit['evidence_catalog']).isdisjoint(tail['evidence_catalog']))


class ContentReviewBudgetTests(unittest.TestCase):
    """Subset edits keep the existing two-round budget, not a fresh root."""
    def setUp(self):
        self.f = unit.WritingTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)

    def test_combined_then_partial_review_preserves_unedited_question(self):
        f = self.f; plan = f.plan(); first = f.review(plan)
        original = f.attach(writing_plan_id=plan, content_review_id=first, context_id=f.context['context_id'])
        changed = [dict(f.answers[0], text='안내 문서를 작성했습니다.')]
        second = f.review(plan, changed, parent_review_id=first)
        self.assertEqual(f.store.get('writing_content_reviews', second)['round'], 2)
        final = changed + [f.answers[1]]
        attached = f.attach(old=original, final=final, incoming=changed, writing_plan_id=plan,
                            content_review_id=second, context_id=f.context['context_id'])
        self.assertEqual(attached['writing_quality_by_question']['2'], original['writing_quality_by_question']['2'])
        self.assertEqual(attached['writing_quality_by_question']['1']['content_review_id'], second)
        with self.assertRaises(ValueError):
            f.prepare(plan, changed, parent_review_id=second)
        for answers in (changed, f.answers):
            with self.assertRaises(ConflictError):
                f.prepare(plan, answers)

    def test_prepared_and_done_overlap_cannot_restart_but_disjoint_can(self):
        f = self.f; plan = f.plan(); prepared = f.prepare(plan, f.answers[:1])
        for answers in (f.answers[:1], f.answers):
            with self.assertRaises(ConflictError):
                f.prepare(plan, answers)
        other = f.prepare(plan, f.answers[1:])
        self.assertNotEqual(other['review_id'], prepared['review_id'])
        f.writing.call_review(action='record', request_id=f.request(), writing_plan_id=plan,
            answers=f.answers[:1], review_id=prepared['review_id'], review=f.review_body(f.answers[:1]))
        with self.assertRaises(ConflictError):
            f.prepare(plan, f.answers[:1])
        self.assertEqual(f.prepare(f.plan(), f.answers[:1])['round'], 1)

    def test_subset_parent_cannot_expand_and_replay_does_not_consume_round(self):
        f = self.f; plan = f.plan(); first = f.review(plan, f.answers[:1])
        with self.assertRaises(ValueError):
            f.prepare(plan, f.answers, parent_review_id=first)
        args = dict(action='prepare', request_id=f.request(), writing_plan_id=plan,
                    answers=f.answers[:1], parent_review_id=first)
        second = f.writing.call_review(**args)
        self.assertEqual(f.writing.call_review(**args)['review_id'], second['review_id'])
        self.assertEqual(len(f.store.list('writing_content_reviews')), 2)


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.f = unit.WritingTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)

    def test_unrelated_additions_and_priority_preserve_both_questions_and_details(self):
        f = self.f; app = f.ready(); old = copy.deepcopy(app['writing_quality_by_question'])
        f.store.create('career_documents', title='다른 취미', text='요리 봉사 활동 자료', scope='shared', status='active')
        f.store.save_memory(dict(content='사진 동아리에서 풍경 사진을 찍었다.', kind='experience', scope='shared'))
        group = f.context['experience_catalog']['items'][0]
        f.store.update('representative_experiences', group['id'], importance=1, importance_source='user', title='직접 고친 제목')
        w = Writing(f.store, f.career)
        self.assertEqual(w.summary(app)['status'], 'ready')
        self.assertEqual(w.details(app), old)
        self.assertEqual(f.store.get('representative_experiences', group['id'])['importance'], 1)

    def test_correction_only_invalidates_dependent_question_and_redacts_its_quotes(self):
        f = self.f; app = f.ready(); old = copy.deepcopy(app)
        f.store.save_memory(dict(content='문서를 직접 작성한 것이 아니라 검토를 보조했다.', kind='experience', scope='shared', supersedes=f.memory['id']))
        writer = Writing(f.store, f.career); summary = writer.summary(app); details = writer.details(app, summary)
        self.assertEqual([q['status'] for q in summary['questions']], ['stale', 'ready'])
        self.assertEqual(details['1']['claims'], [])
        self.assertEqual(details['2'], old['writing_quality_by_question']['2'])
        self.assertEqual(app, old)

    def test_privacy_revocation_and_exclusion_keep_other_question_usable(self):
        f = self.f; app = f.ready()
        f.store.update('memories', f.memory['id'], scope='personal')
        writer = Writing(f.store, f.career)
        self.assertEqual([q['status'] for q in writer.summary(app)['questions']], ['stale', 'ready'])
        self.assertNotIn(f.memory['content'], json.dumps(writer.details(app), ensure_ascii=False))

    def test_new_partial_plan_after_unrelated_addition_preserves_untouched_review(self):
        f = self.f; app = f.ready(); old = copy.deepcopy(app['writing_quality_by_question']['1'])
        f.store.create('career_documents', text='직무와 무관한 새로운 자료', scope='shared', status='active')
        fresh = f.career.context(job_id=f.job['id'])
        plan = f.plan(context_id=fresh['context_id'], spec=f.spec(fresh))
        review = f.review(plan=plan, answers=f.answers[1:], context=fresh)
        saved = f.attach(app, incoming=f.answers[1:], writing_plan_id=plan, content_review_id=review, context_id=fresh['context_id'])
        self.assertEqual(saved['writing_quality_by_question']['1'], old)
        self.assertEqual(saved['writing_quality']['status'], 'ready')

    def test_job_ranking_refresh_preserves_review_but_requirements_change_does_not(self):
        f=self.f;app=f.ready()
        f.store.update('jobs',f.job['id'],recommendation={'rank':2},updated_at='2026-10-19')
        self.assertEqual(Writing(f.store,f.career).summary(app)['status'],'ready')
        f.store.update('jobs',f.job['id'],description='직무와 자격이 변경됨')
        self.assertEqual(Writing(f.store,f.career).summary(app)['status'],'stale')

    def test_correction_to_legacy_duplicate_source_is_not_hidden_by_unchanged_file(self):
        f=flow.WritingFlowTests();f.setUp();self.addCleanup(f.doCleanups)
        ctx,plan,eid=f.plan();review=f.review(plan,eid,f.answers)
        saved=f.save('duplicate-original',ctx,plan,review)
        old=next(m for m in f.store.active_memories(True) if m['content']==f.source)
        f.store.save_memory(dict(content='이 프로젝트에서 저장 순서를 수정한 사람은 팀원입니다.',kind='experience',scope='shared',supersedes=old['id']))
        self.assertEqual(Writing(f.store,f.api).summary(f.store.get('applications',saved['application_id']))['status'],'stale')

    def test_old_global_invalidation_recovers_from_immutable_review_without_writes(self):
        f=self.f;app=f.ready();original=copy.deepcopy(app['writing_quality_by_question']['1'])
        clipped={k:original[k] for k in ('writing_plan_id','plan_hash','context_id','job_id','content_review_id','rounds','answer_hash')}
        clipped.update(status='stale',claims=[],episodes=[],gaps=[],issues=[],quality_checks=[],context_notes=[],coverage=[])
        app['writing_quality_by_question']['1']=clipped;before=copy.deepcopy(app)
        writer=Writing(f.store,f.career)
        self.assertEqual(writer.summary(app)['status'],'ready')
        self.assertEqual(writer.details(app)['1'],original)
        self.assertEqual(app,before)
        f.store.update('memories',f.memory['id'],scope='personal')
        writer=Writing(f.store,f.career)
        self.assertEqual(writer.summary(app)['questions'][0]['status'],'stale')
        self.assertEqual(writer.details(app)['1']['claims'],[])

    def test_recovery_does_not_trust_tampered_review_and_partial_save_keeps_recovered_entry(self):
        f=self.f;app=f.ready();original=copy.deepcopy(app['writing_quality_by_question']['1'])
        app['writing_quality_by_question']['1'].update(status='stale',claims=[],quality_checks=[],coverage=[],episodes=[])
        result=f.attach(app,incoming=f.answers[1:])
        self.assertEqual(result['writing_quality_by_question']['1'],original)
        review_id=original['content_review_id'];row=f.store.get('writing_content_reviews',review_id)
        forged=copy.deepcopy(row['review']);forged['issues']=[dict(number=1,quote=f.answers[0]['text'],severity='fact',reason='변조된 판정')]
        f.store.update('writing_content_reviews',review_id,review=forged)
        writer=Writing(f.store,f.career)
        self.assertEqual(writer.summary(app)['questions'][0]['status'],'stale')
        self.assertEqual(writer.details(app)['1']['claims'],[])

    def test_unrelated_profile_name_keeps_review_but_role_change_does_not(self):
        f = self.f; app = f.ready()
        f.store.save_profile(dict(name='표시 이름 변경'))
        self.assertEqual(Writing(f.store, f.career).summary(app)['status'], 'ready')
        f.store.save_profile(dict(role='다른 목표 직무'))
        self.assertEqual(Writing(f.store, f.career).summary(app)['status'], 'stale')


class SourceAndInventoryTests(unittest.TestCase):
    def setUp(self):
        self.f = flow.WritingFlowTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.counter = 0

    def rid(self):
        self.counter += 1
        return 'baseline-fix-' + str(self.counter)

    def classify(self, doc, purpose='company', kind='official', company=None):
        return call_tool(self.f.store, 'career_source_classify', dict(request_id=self.rid(), document_id=doc['id'],
            purpose=purpose, kind=kind, company=company or self.f.job['company'], issuer='합성 회사 채용팀' if purpose=='company' else '합성 지원자',
            basis_quote=doc['text'], reason='합성 본문에 명시된 발행 주체와 용도를 확인한 테스트 분류'))

    def run_report(self, text, refs=None, claim_type='company', inventory=None, source_ids=None, claims=True):
        f = self.f; ctx = f.api.context(job_id=f.job['id'])
        refs = refs or []
        selected = []
        for ref in refs:
            if isinstance(ref, tuple):
                doc, role = ref
                eid = next(k for k,v in ctx['evidence_catalog'].items() if v.get('document_id')==doc['id'])
                selected.append(dict(evidence_id=eid, quote=doc['text'], role=role))
            else:
                eid = next(k for k,v in ctx['evidence_catalog'].items() if v.get('source_type')=='web_research')
                selected.append(dict(evidence_id=eid,quote=ref))
        q = dict(number=1, question='지원 이유와 계획을 설명하세요.')
        spec = dict(questions=[dict(number=1,requirements=['지원 이유와 계획'],intent='계획과 근거',frame='계획',key_message='본문의 계획',
            episodes=[] if claim_type!='personal' else [dict(experience_id='', episode='개인 행동', reason='행동 근거', evidence_refs=selected)],
            company_refs=selected if claim_type!='personal' else [],gaps=[])])
        plan = f.api.writing_plan(action='record',request_id=self.rid(),context_id=ctx['context_id'],questions=[q],spec=spec)['writing_plan_id']
        answers=[dict(q,text=text)]
        prepared=f.api.content_review(action='prepare',request_id=self.rid(),writing_plan_id=plan,answers=answers)
        review=dict(claims=[dict(number=1,quote=text,refs=selected,claim_type=claim_type,support='supported',reason='원문 관계의 합성 판단')] if claims else [],
            coverage=[dict(number=1,requirements=[dict(requirement='지원 이유와 계획',status='covered',quote=text,reason='해당 요구에 대한 합성 판단')])],issues=[],
            quality_checks=[dict(number=1,checks=[dict(criterion=k,status='pass' if k in ('question_fit','korean_clarity','source_scope') else 'not_applicable',quote=text if k in ('question_fit','korean_clarity','source_scope') else '',reason='본문 전체를 읽은 합성 검토 판단') for k in __import__('writing').QUALITY_CRITERIA])])
        if inventory is not None: review['claim_inventory']=[dict(number=1,assessment=inventory,quote=text,reason='본문 전체가 미래의 실행 계획이며 수행 사실은 없다는 합성 검토 판단')]
        return f.api.content_review(action='record',request_id=self.rid(),writing_plan_id=plan,answers=answers,review_id=prepared['review_id'],review=review)

    def test_offline_official_company_material_can_support_company_claim(self):
        doc=self.f.store.create('career_documents',text='합성 회사 채용팀: 예약 API 개발자를 채용합니다.',scope='shared',status='active',source_type='user_document')
        self.classify(doc)
        result=self.run_report('예약 API 개발자를 채용하는 회사에서 일하고 싶습니다.', [(doc,'support')])
        self.assertEqual(result['status'],'ready')
        self.assertEqual(self.f.store.get('career_documents',doc['id'])['text'],doc['text'])

    def test_official_support_and_anecdote_context_are_not_all_rejected(self):
        official=self.f.store.create('career_documents',text='합성 회사 채용팀: 예약 API 개발 직무.',scope='shared',status='active')
        anecdote=self.f.store.create('career_documents',text='개인 후기: API 질문을 받았다고 썼다.',scope='shared',status='active')
        self.classify(official);self.classify(anecdote,kind='anecdote')
        result=self.run_report('이 회사는 예약 API 개발 직무를 채용합니다.',[(official,'support'),(anecdote,'context')])
        self.assertEqual(result['status'],'ready')

    def test_attributed_anecdote_is_distinct_from_confirmed_company_fact(self):
        doc=self.f.store.create('career_documents',text='개인 후기: API 질문을 받았다고 썼다.',scope='shared',status='active')
        self.classify(doc,kind='anecdote')
        with self.assertRaisesRegex(ValueError,'후기·미확인'):
            self.run_report('회사에서는 API 질문을 합니다.',[(doc,'support')])
        result=self.run_report('한 개인 후기에는 API 질문을 받았다는 내용이 있습니다.',[(doc,'support')],claim_type='source_report')
        self.assertEqual(result['status'],'ready')

    def test_company_import_is_not_personal_achievement_and_unknown_is_not_auto_trusted(self):
        doc=self.f.store.create('career_documents',text='합성 회사 채용팀: 대규모 서버를 운영합니다.',scope='shared',status='active')
        with self.assertRaisesRegex(ValueError,'미분류'):
            self.run_report('저는 대규모 서버를 운영했습니다.',[(doc,'support')],claim_type='personal')
        self.classify(doc)
        with self.assertRaisesRegex(ValueError,'회사·공고 자료로 개인'):
            self.run_report('저는 대규모 서버를 운영했습니다.',[(doc,'support')],claim_type='personal')

    def test_other_company_source_does_not_support_this_company(self):
        doc=self.f.store.create('career_documents',text='다른 회사 채용팀: API 담당자 채용.',scope='shared',status='active')
        self.classify(doc,company='다른 회사')
        with self.assertRaisesRegex(ValueError,'다른 회사'):
            self.run_report('이 회사는 API 담당자를 채용합니다.',[(doc,'support')])

    def test_pure_future_plan_can_finish_without_invented_past_claim(self):
        result=self.run_report('첫 달에는 업무 매뉴얼을 읽겠습니다. 둘째 달에는 문의 분류를 연습하고, 셋째 달에는 피드백을 반영하겠습니다.',inventory='no_factual_claims',claims=False)
        self.assertEqual(result['status'],'ready')
        self.assertEqual(result['writing_quality_by_question']['1']['claims'],[])

    def test_legacy_empty_claims_are_unreviewed_and_false_inventory_is_rejected(self):
        result=self.run_report('앞으로 매뉴얼을 읽겠습니다.',claims=False)
        self.assertEqual(result['status'],'unreviewed')
        with self.assertRaisesRegex(ValueError,'claims 목록'):
            self.run_report('이미 3년간 서버를 운영했습니다.',inventory='factual_claims',claims=False)

    def test_same_classification_and_note_only_update_do_not_stale_used_source(self):
        f=self.f;ctx,plan,eid=f.plan();review=f.review(plan,eid,f.answers)
        saved=f.save('source-note-first',ctx,plan,review, evidence_refs=[dict(evidence_id=eid,quote=f.source)])
        app=f.store.get('applications',saved['application_id'])
        original=copy.deepcopy(f.store.get('career_documents',f.document['id']))
        values=original['writing_source'];kwargs={k:values[k] for k in ('document_id','purpose','kind','issuer','basis_quote','reason','company')}
        result=f.api.source_classify(request_id='source-repeat',**kwargs)
        self.assertTrue(result['unchanged']);self.assertEqual(f.store.get('career_documents',f.document['id']),original)
        f.api.source_classify(request_id='source-note',**dict(kwargs,reason='같은 원문·용도를 다시 설명한 메모'))
        self.assertEqual(Writing(f.store,f.api).summary(app)['status'],'ready')
        fresh=f.api.context(application_id=app['id'])
        edited=dict(f.answers[1],text='화면 담당자와 실패 상태를 정하고 안내 문구를 함께 확인했습니다.')
        partial=f.api.application_save(request_id='source-note-partial',job_id=f.job['id'],answers=[edited],
            application_id=app['id'],revision=app['revision'],questions=f.raw,context_id=fresh['context_id'])
        updated=f.store.get('applications',app['id'])
        self.assertEqual(updated['answers'][0],app['answers'][0])
        self.assertEqual(updated['answers'][1]['text'],edited['text'])
        self.assertEqual(len(updated['evidence_refs']),1)
        self.assertEqual([a['text'] for a in partial['answers']], [app['answers'][0]['text'],edited['text']])
        self.assertIn(edited['text'],partial['copy_ready_markdown'])
        self.assertNotIn(app['answers'][0]['text'],partial['copy_ready_markdown'])
        self.assertEqual(f.store.get('career_documents',f.document['id'])['text'],original['text'])

    def test_real_imported_company_text_is_classifiable_without_changing_original(self):
        from materials import Materials
        body='합성 회사 채용팀 공식 채용 안내: 예약 API 개발 신입 모집.'
        imported=Materials(self.f.store).import_text(dict(text=body,title='공식안내.md',scope='shared',request_id='real-import-regression'))
        doc=self.f.store.get('career_documents',imported['document_ids'][0])
        original=copy.deepcopy(doc)
        self.classify(doc)
        classified=self.f.store.get('career_documents',doc['id'])
        self.assertEqual({k:classified[k] for k in original},original)
        self.assertEqual(classified['writing_source']['content_hash'],hashlib.sha256(body.encode()).hexdigest())
        self.assertEqual(self.run_report('예약 API 개발 신입을 모집하는 회사입니다.',[(doc,'support')])['status'],'ready')

    def test_context_only_refs_cannot_become_support_and_reclassification_replay_conflicts(self):
        doc=self.f.store.create('career_documents',text='합성 회사 채용팀 공식 안내: API 모집.',scope='shared',status='active')
        self.classify(doc)
        with self.assertRaisesRegex(ValueError,'직접 뒷받침'):
            self.run_report('이 회사는 API 개발자를 모집합니다.',[(doc,'context')])
        request='source-replay-check'
        kwargs=dict(request_id=request,document_id=doc['id'],purpose='company',kind='official',issuer='합성 회사 채용팀',basis_quote=doc['text'],reason='회사 안내문 확인',company=self.f.job['company'])
        self.f.api.source_classify(**kwargs)
        self.classify(doc,kind='unverified')
        with self.assertRaises(ConflictError):self.f.api.source_classify(**kwargs)

    def test_classification_is_hash_bound_and_cannot_read_private_original(self):
        doc=self.f.store.create('career_documents',text='합성 회사 채용팀: API 채용.',scope='shared',status='active')
        self.classify(doc)
        self.f.store.update('career_documents',doc['id'],text='수정된 다른 내용')
        ctx=self.f.api.context(job_id=self.f.job['id'])
        ev=next(v for v in ctx['evidence_catalog'].values() if v.get('document_id')==doc['id'])
        self.assertEqual(ev['source_purpose'],'unclassified')
        self.f.store.update('career_documents',doc['id'],scope='personal')
        with self.assertRaisesRegex(ValueError,'공유'):
            self.classify(self.f.store.get('career_documents',doc['id']))


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.f=flow.WritingFlowTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def test_150_sources_have_bounded_payload_complete_pagination_and_tail_recall(self):
        f=self.f; ids=set()
        for n in range(150):
            doc=f.store.create('career_documents',title=f'합성 자료 {n}',text=(f'자료{n}의 본문. '+ '무관한 내용 '*1500)+(' 뒤쪽-중요-근거' if n==149 else ''),scope='shared',status='active')
            ids.add(doc['id'])
        ctx=call_tool(f.store,'career_context',dict(job_id=f.job['id'],query='예약 API'))
        encoded=json.dumps(ctx,ensure_ascii=False)
        self.assertLess(len(encoded),120000)
        self.assertLessEqual(sum(len(ev.get('text') or '') for ev in ctx['evidence_catalog'].values()),8000)
        seen={};offset=0
        while True:
            page=call_tool(f.store,'career_evidence_index',dict(context_id=ctx['context_id'],offset=offset))
            self.assertTrue(all(ev['text'] is None for ev in page['evidence_catalog'].values()))
            seen.update(page['evidence_catalog'])
            if page['next_offset'] is None:break
            offset=page['next_offset']
        self.assertEqual({ev.get('document_id') for ev in seen.values() if ev.get('document_id')} & ids,ids)
        self.assertEqual(len(seen),ctx['evidence_index']['total'])
        last=next((eid,ev) for eid,ev in seen.items() if ev.get('document_id')==doc['id'])
        chunks=[f.api.evidence_chunk(ctx['context_id'],last[0],i)['text'] for i in range(last[1]['chunk_count'])]
        self.assertIn('뒤쪽-중요-근거',''.join(chunks))
        searched=f.api.evidence_index(ctx['context_id'],query='뒤쪽-중요-근거')
        self.assertIn(last[0],searched['evidence_catalog'])
        prepared=f.api.writing_plan(action='prepare',context_id=ctx['context_id'],questions=f.questions)
        self.assertLessEqual(len(prepared['evidence_index']),40)
        self.assertIsNotNone(prepared['evidence_pagination']['next_offset'])

    def test_text_free_index_does_not_smuggle_classification_quotes_or_reasons(self):
        f=self.f;ctx=f.api.context(job_id=f.job['id'])
        page=f.api.evidence_index(ctx['context_id'])
        ev=next(v for v in page['evidence_catalog'].values() if v.get('document_id')==f.document['id'])
        self.assertIsNone(ev['text'])
        self.assertEqual(ev['source_purpose'],'personal')
        self.assertNotIn('basis_quote',ev['provenance'])
        self.assertNotIn('reason',ev['provenance'])
        self.assertNotIn(f.source,json.dumps(page,ensure_ascii=False))

    def test_revoked_snapshot_cannot_be_read_through_pagination_or_chunks(self):
        f=self.f;ctx=f.api.context(job_id=f.job['id'])
        eid=next(k for k,v in ctx['evidence_catalog'].items() if v.get('document_id')==f.document['id'])
        f.store.update('career_documents',f.document['id'],scope='personal')
        with self.assertRaises(ConflictError): f.api.evidence_index(ctx['context_id'])
        with self.assertRaises(ConflictError): f.api.evidence_chunk(ctx['context_id'],eid)
