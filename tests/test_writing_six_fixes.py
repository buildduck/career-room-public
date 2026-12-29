"""Synthetic source/feedback regressions; reviewer judgments are declared fixtures."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_writing_audit as fixtures
from experience_catalog import ExperienceCatalog
from experience_usage import ExperienceUsage
from interviews import ConflictError
from writing import Writing


class WritingSixFixesTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.WritingAuditTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.store, self.api = self.f.store, self.f.career

    def statuses(self, app):
        return [q['status'] for q in Writing(self.store, self.api).summary(app)['questions']]

    def linked(self, doc, content, quote):
        return self.store.save_memory(dict(content=content, kind='experience', scope='shared',
            source_document_id=doc['id'], source_sha256=doc['sha256'], source_quote=quote,
            source_text_sha256=hashlib.sha256(doc['text'].encode()).hexdigest(),
            evidence=[dict(document_id=doc['id'], quote=quote, sha256=doc['sha256'],
                text_sha256=hashlib.sha256(doc['text'].encode()).hexdigest())]))

    def mixed_application(self):
        f = self.f
        allowed = f.answers[0]['text']
        excluded = '제외할 합성 실험에서 매출 예측 프로그램을 개발했습니다.'
        body = allowed + '\n\n' + excluded + '\n\n아직 정리하지 않은 별도 원문입니다.'
        doc = self.store.create('career_documents', text=body, scope='shared', status='active',
            source_type='user_document', sha256=hashlib.sha256(body.encode()).hexdigest())
        # Legacy file-hash links keep the allowed projection stable when an
        # unquoted part is edited without updating the imported file's hash.
        link = dict(source_document_id=doc['id'], source_sha256=doc['sha256'], source_quote=allowed,
                    evidence=[dict(document_id=doc['id'], quote=allowed, sha256=doc['sha256'])])
        self.store.update('memories', f.memories[0]['id'], **link)
        denied = self.linked(doc, excluded, excluded)
        catalog = ExperienceCatalog(self.store)
        catalog.migrate()
        group = next(e for e in catalog.context_all(include_unused=True)['items']
                     if denied['id'] in e['claim_ids'])
        catalog.mutate('update', catalog.list()['revision'], f.request(), id=group['id'],
                       changes=dict(use_for_applications=False))
        self.api.source_classify(f.request(), doc['id'], 'personal', 'user_claim',
            '합성 지원자', allowed, '허용한 원문 구절의 개인 진술을 확인했습니다.')
        original = self.store.get('career_documents', doc['id'])
        f.context = self.api.context(job_id=f.job['id'])
        evidence = next(ev for ev in f.context['evidence_catalog'].values()
                        if ev.get('document_id') == doc['id'])
        self.assertEqual(evidence['text'], allowed)
        self.assertTrue(evidence['usage_restricted'])
        ref = dict(evidence_id=evidence['id'], quote=allowed)
        spec = f.spec()
        spec['questions'][0]['episodes'][0]['evidence_refs'] = [ref]
        plan = f.plan(spec=spec)
        prepared = f.prepare(plan)
        report = f.report()
        report['claims'][0]['refs'] = [ref]
        result = f.record(plan, prepared, report)
        self.assertEqual(result['status'], 'ready')
        saved = f.save(plan, result, reader_review_id=f.reader())
        return self.store.get('applications', saved['application_id']), original, denied, evidence, saved

    def feedback_application(self):
        f = self.f
        plan, result = f.complete()
        first = f.save(plan, result, reader_review_id=f.reader())
        before = copy.deepcopy(f.answers)
        f.answers[0]['text'] = f.answers[0]['text'].replace('나누고 ', '나누고, ')
        f.answers[1]['text'] = f.answers[1]['text'].replace('보조했지만, ', '보조했지만 ')
        ctx = self.api.context(application_id=first['application_id'])
        plan = f.plan(context=ctx)
        prepared = f.prepare(plan)
        args = dict(action='record', request_id=f.request(), writing_plan_id=plan,
            answers=f.answers, review_id=prepared['review_id'], review=f.report(context=ctx))
        result = self.api.content_review(**args)
        saved = f.save(plan, result, reader_review_id=f.reader(), application_id=first['application_id'],
                       revision=1, context_id=ctx['context_id'])
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        return self.store.get('applications', saved['application_id']), before, args

    def feedback(self, app, before, number=1, scope='question'):
        return self.api.writing_feedback(action='record', request_id=self.f.request(),
            application_id=app['id'], number=number, scope=scope, confirmed=True,
            before=before[number - 1]['text'], after=app['answers'][number - 1]['text'],
            reason='이 문항에서는 확인한 문장 부호와 표현을 유지해 주세요.')

    def other_application(self, app, before):
        other = self.store.create('applications', job_id=self.f.job['id'],
                                  answers=copy.deepcopy(app['answers']), revision=2)
        self.store.create('application_versions', application_id=other['id'], answers=before, revision=1)
        return other

    def test_mixed_original_allowed_quote_remains_ready_without_exposing_excluded_text(self):
        app, original, denied, evidence, saved = self.mixed_application()
        self.assertEqual(saved['writing_quality']['status'], 'ready')
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        before = self.store.snapshot(('career_documents', 'applications', 'application_versions',
                                      'writing_content_reviews', 'interview_mutations'))
        writer = Writing(self.store, self.api)
        self.assertTrue(writer.summary(app)['ready_to_use'])
        self.assertNotIn(denied['content'], json.dumps(writer.details(app), ensure_ascii=False))
        self.assertNotEqual(original['writing_source']['content_hash'],
                            hashlib.sha256(evidence['text'].encode()).hexdigest())
        self.assertEqual(self.store.get('career_documents', original['id']), original)
        self.assertEqual(self.store.snapshot(tuple(before)), before)

    def test_mixed_original_unquoted_full_body_mutation_invalidates_review(self):
        app, original, _, evidence, _ = self.mixed_application()
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        self.store.update('career_documents', original['id'],
                          text=original['text'].replace('별도 원문', '수정한 별도 원문'))
        allowed = ExperienceUsage(self.store).document(self.store.get('career_documents', original['id']))
        self.assertEqual(allowed['text'], evidence['text'])
        self.assertEqual(self.statuses(app), ['stale', 'ready'])

    def test_mixed_declaration_and_source_scope_changes_invalidate_only_its_question(self):
        app, original, denied, _, _ = self.mixed_application()
        variants = [dict(scope='personal'), dict(status='archived')]
        for field, value in [('content_hash', 'not-the-original-hash'),
                             ('basis_quote', denied['content']), ('issuer', '다른 발행 주체'),
                             ('purpose', 'company')]:
            variants.append(dict(writing_source=dict(original['writing_source'], **{field: value})))
        for fields in variants:
            with self.subTest(fields=fields):
                self.store.put('career_documents', dict(original, **fields))
                self.assertEqual(self.statuses(app), ['stale', 'ready'])
                self.store.put('career_documents', original)
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        catalog = ExperienceCatalog(self.store)
        group = next(e for e in catalog.context()['items'] if self.f.memories[0]['id'] in e['claim_ids'])
        catalog.mutate('update', catalog.list()['revision'], self.f.request(), id=group['id'],
                       changes=dict(use_for_applications=False))
        self.assertEqual(self.statuses(app), ['stale', 'ready'])

    def test_mixed_original_late_linked_correction_uses_full_source_hash(self):
        app, original, _, evidence, _ = self.mixed_application()
        late = self.linked(original, '원문에서 별도로 정리한 문의 분류와 안내 문서 작성 경험입니다.', evidence['text'])
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        self.store.save_memory(dict(content='안내 문서는 팀원이 작성했고 저는 문의 유형만 분류했습니다.',
                                    kind='experience', scope='shared', supersedes=late['id']))
        self.assertEqual(ExperienceUsage(self.store).document(original)['text'], evidence['text'])
        frozen = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        self.assertEqual(self.statuses(app), ['stale', 'ready'])
        self.assertEqual(Writing(self.store, self.api).details(app)['1']['claims'], [])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)
        self.assertEqual(self.store.get('career_documents', original['id']), original)

    def test_mixed_original_correction_of_excluded_other_claim_preserves_allowed_review(self):
        app, original, denied, _, _ = self.mixed_application()
        self.store.save_memory(dict(content='제외한 실험의 예측 프로그램은 동료가 개발했습니다.',
                                    kind='experience', scope='shared', supersedes=denied['id']))
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        self.assertEqual(self.store.get('career_documents', original['id']), original)

    def test_confirmed_feedback_already_in_reviewed_text_keeps_summary_replay_and_attach_ready(self):
        app, before, record = self.feedback_application()
        self.feedback(app, before)
        frozen = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews',
                                      'writing_feedback', 'interview_mutations'))
        writer = Writing(self.store, self.api)
        summary = writer.summary(app)
        self.assertEqual([q['status'] for q in summary['questions']], ['ready', 'ready'])
        self.assertTrue(summary['ready_to_use'])
        self.assertEqual(writer.details(app), app['writing_quality_by_question'])
        clipped = copy.deepcopy(app)
        for entry in clipped['writing_quality_by_question'].values():
            entry.update(status='stale', claims=[], episodes=[], gaps=[], issues=[],
                         quality_checks=[], context_notes=[], coverage=[])
        self.assertEqual(self.statuses(clipped), ['ready', 'ready'])
        self.assertTrue(self.api.content_review(**record)['replay'])
        with self.store.write_transaction() as db:
            attached = Writing(self.store, self.api).attach(db, app, app['answers'], app['answers'], self.f.job,
                writing_plan_id=record['writing_plan_id'], content_review_id=record['review_id'],
                context_id=self.store.get('writing_plans', record['writing_plan_id'])['context_id'], questions=app['questions'])
        self.assertTrue(attached['writing_quality']['ready_to_use'])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)
        saved = self.f.save(record['writing_plan_id'], dict(content_review_id=record['review_id']),
            application_id=app['id'], revision=app['revision'],
            context_id=self.store.get('writing_plans', record['writing_plan_id'])['context_id'])
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        self.assertEqual([{k: a[k] for k in ('number', 'question', 'text')} for a in saved['answers']], app['answers'])

    def test_local_confirmation_of_inserted_punctuation_does_not_need_another_review(self):
        app, _, record = self.feedback_application()
        self.api.writing_feedback(action='record', request_id=self.f.request(), application_id=app['id'],
            number=1, scope='question', before='나누고', after='나누고,',
            reason='이미 반영한 쉼표 삽입을 이 문항의 수정으로 확인합니다.', confirmed=True)
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        self.assertTrue(self.api.content_review(**record)['replay'])

    def test_feedback_with_before_passage_still_present_is_not_assumed_incorporated(self):
        app, _, record = self.feedback_application()
        self.api.writing_feedback(action='record', request_id=self.f.request(), application_id=app['id'],
            number=1, scope='question', before='문서를', after='문의 유형',
            reason='두 구절이 모두 남아 있어 이 수정의 반영 여부는 확인이 필요합니다.', confirmed=True)
        writer = Writing(self.store, self.api)
        self.assertEqual([q['status'] for q in writer.summary(app)['questions']], ['stale', 'ready'])
        self.assertEqual(writer.details(app)['1']['claims'], [])
        self.assertEqual(writer.details(app)['2'], app['writing_quality_by_question']['2'])
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.api.content_review(**record)

    def test_pending_review_keeps_exact_prepared_feedback_input(self):
        app, before, _ = self.feedback_application()
        ctx = self.api.context(application_id=app['id'])
        plan = self.f.plan(context=ctx)
        prepared = self.f.prepare(plan, self.f.answers[:1])
        self.feedback(app, before)
        frozen = self.store.snapshot(('writing_content_reviews', 'interview_mutations'))
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.f.record(plan, prepared, report=self.f.report(self.f.answers[:1], ctx), answers=self.f.answers[:1])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)

    def test_other_application_feedback_and_unrelated_global_setting_preserve_review(self):
        app, before, _ = self.feedback_application()
        other = self.other_application(app, before)
        self.feedback(other, before)
        self.store.put('settings', dict(id='synthetic-display-only', value='화면 표시 설정'))
        self.store.save_profile(dict(name='표시 이름만 수정'))
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        self.assertTrue(Writing(self.store, self.api).summary(app)['ready_to_use'])

    def test_global_style_feedback_applies_to_both_questions_and_undo_restores_input(self):
        app, before, _ = self.feedback_application()
        other = self.other_application(app, before)
        feedback = self.feedback(other, before, scope='style')
        self.assertEqual(self.statuses(app), ['stale', 'stale'])
        self.assertFalse(Writing(self.store, self.api).summary(app)['ready_to_use'])
        self.api.writing_feedback(action='undo', request_id=self.f.request(), feedback_id=feedback['feedback_id'])
        self.assertEqual(self.statuses(app), ['ready', 'ready'])

    def test_fresh_partial_review_consumes_feedback_without_invalidating_other_question(self):
        app, before, _ = self.feedback_application()
        feedback = self.feedback(app, before)
        ctx = self.api.context(application_id=app['id'])
        plan = self.f.plan(context=ctx)
        answers = self.f.answers[:1]
        prepared = self.f.prepare(plan, answers)
        result = self.f.record(plan, prepared, report=self.f.report(answers, ctx), answers=answers)
        saved = self.f.save(plan, result, answers=answers, application_id=app['id'], revision=app['revision'],
                            context_id=ctx['context_id'])
        current = self.store.get('applications', saved['application_id'])
        self.assertEqual(self.statuses(current), ['ready', 'ready'])
        self.assertEqual(current['writing_quality_by_question']['2'], app['writing_quality_by_question']['2'])
        self.api.writing_feedback(action='undo', request_id=self.f.request(), feedback_id=feedback['feedback_id'])
        self.assertEqual(self.statuses(current), ['stale', 'ready'])

    def test_existing_review_uses_immutable_prepare_receipt_without_rewriting_history(self):
        app, before, record = self.feedback_application()
        row = self.store.get('writing_content_reviews', record['review_id'])
        row.pop('review_preferences_hashes', None)
        row.pop('review_preference_ids', None)
        self.store.put('writing_content_reviews', row)
        self.feedback(app, before, number=2)
        frozen = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews',
                                      'interview_mutations'))
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        self.assertTrue(self.api.content_review(**record)['replay'])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)
        self.feedback(self.other_application(app, before), before, scope='style')
        self.assertEqual(self.statuses(app), ['stale', 'stale'])

    def test_saved_version_replay_uses_owning_application_feedback(self):
        app, before, _ = self.feedback_application()
        feedback = self.feedback(app, before)
        ctx = self.api.context(application_id=app['id'])
        plan = self.f.plan(context=ctx)
        answers = self.f.answers[:1]
        prepared = self.f.prepare(plan, answers)
        result = self.f.record(plan, prepared, report=self.f.report(answers, ctx), answers=answers)
        args = dict(answers=answers, application_id=app['id'], revision=app['revision'],
                    context_id=ctx['context_id'], request_id='six-feedback-version-replay')
        first = self.f.save(plan, result, **args)
        frozen = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        replay = self.f.save(plan, result, **args)
        self.assertTrue(first['writing_quality']['ready_to_use'])
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['writing_quality'], first['writing_quality'])
        self.assertEqual(replay['writing_quality_by_question'], first['writing_quality_by_question'])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)
        self.api.writing_feedback(action='undo', request_id=self.f.request(), feedback_id=feedback['feedback_id'])
        current = self.store.get('applications', app['id'])
        self.assertEqual(self.statuses(current), ['stale', 'ready'])
        replay = self.f.save(plan, result, **args)
        self.assertEqual([q['status'] for q in replay['writing_quality']['questions']], ['stale', 'ready'])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)


if __name__ == '__main__':
    unittest.main()
