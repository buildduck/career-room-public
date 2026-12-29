"""Question-local freshness and partial drafts, using declared synthetic reviews.

Only temporary stores are used; the reports are fixtures, not AI assessments.
"""
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_writing_six_fixes as prior
from interviews import ConflictError
from writing import Writing


class WritingSevenFixesTests(unittest.TestCase):
    def setUp(self):
        self.fixture = prior.WritingSixFixesTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture.f
        self.store, self.api = self.f.store, self.f.career

    def statuses(self, app):
        return [q['status'] for q in Writing(self.store, self.api).summary(app)['questions']]

    def style(self, app):
        return self.api.writing_feedback(action='record', request_id=self.f.request(),
            application_id=app['id'], number=1, scope='style', before='나누고', after='나누고,',
            reason='나누고 뒤에는 쉼표를 유지해 주세요.', confirmed=True)

    def saved(self):
        plan, review = self.f.complete()
        saved = self.f.save(plan, review, reader_review_id=self.f.reader())
        return self.store.get('applications', saved['application_id']), plan, review

    def partial(self, app, spec=None):
        f = self.f
        ctx = self.api.context(application_id=app['id'])
        plan = f.plan(spec=spec(ctx) if spec else None, context=ctx)
        f.answers[0]['text'] = f.answers[0]['text'].replace('나누고 ', '나누고, ')
        answers = f.answers[:1]
        review = f.record(plan, f.prepare(plan, answers), f.report(answers, ctx), answers)
        return f.save(plan, review, answers=answers, application_id=app['id'],
            revision=app['revision'], context_id=ctx['context_id'], reader_review_id=f.reader(answers))

    def test_incorporated_global_confirmation_preserves_summary_completed_replay_and_versions(self):
        app, _, record = self.fixture.feedback_application()
        feedback = self.style(app)
        frozen = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews',
                                      'writing_feedback', 'interview_mutations'))
        writer = Writing(self.store, self.api)
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        self.assertTrue(writer.summary(app)['ready_to_use'])
        self.assertEqual(writer.details(app), app['writing_quality_by_question'])
        self.assertTrue(self.api.content_review(**record)['replay'])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)

        args = dict(application_id=app['id'], revision=app['revision'],
            context_id=self.store.get('writing_plans', record['writing_plan_id'])['context_id'],
            request_id='seven-incorporated-style-save')
        result = dict(content_review_id=record['review_id'])
        saved = self.f.save(record['writing_plan_id'], result, **args)
        version = self.store.get('application_versions', saved['version_id'])
        current = self.store.get('applications', app['id'])
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        self.assertEqual(current['answers'], app['answers'])
        self.assertEqual(version['writing_quality'], current['writing_quality'])
        self.assertEqual(Writing(self.store, self.api).summary(version), Writing(self.store, self.api).summary(current))
        snapshot = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        replay = self.f.save(record['writing_plan_id'], result, **args)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['writing_quality'], saved['writing_quality'])
        self.assertEqual(self.store.snapshot(tuple(snapshot)), snapshot)
        self.assertIn(feedback['feedback_id'], [r['id'] for r in writer.preferences()['items']])

    def test_future_review_still_receives_style_and_undo_invalidates_its_consumers(self):
        app, _, _ = self.fixture.feedback_application()
        feedback = self.style(app)
        ctx = self.api.context(application_id=app['id'])
        plan = self.f.plan(context=ctx)
        prepared = self.f.prepare(plan)
        self.assertIn(feedback['feedback_id'], [r['id'] for r in prepared['reviewer_input']['preferences']['items']])
        review = self.f.record(plan, prepared, self.f.report(context=ctx))
        saved = self.f.save(plan, review, application_id=app['id'], revision=app['revision'], context_id=ctx['context_id'])
        current = self.store.get('applications', saved['application_id'])
        self.assertEqual(self.statuses(current), ['ready', 'ready'])
        self.api.writing_feedback(action='undo', request_id=self.f.request(), feedback_id=feedback['feedback_id'])
        self.assertEqual(self.statuses(current), ['stale', 'stale'])
        self.assertEqual(self.statuses(app), ['ready', 'ready'])

    def test_style_only_invalidates_other_answer_with_unapplied_before_passage(self):
        text = '공급사 문의 유형을 나누고 심사를 보조했습니다.'
        self.f.memories[1] = self.store.update('memories', self.f.memories[1]['id'], content=text)
        self.f.answers[1]['text'] = text
        self.f.context = self.api.context(job_id=self.f.job['id'])
        app, _, record = self.fixture.feedback_application()
        self.style(app)
        self.assertEqual(self.statuses(app), ['ready', 'stale'])
        details = Writing(self.store, self.api).details(app)
        self.assertEqual(details['1'], app['writing_quality_by_question']['1'])
        self.assertEqual(details['2']['claims'], [])
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.api.content_review(**record)

    def test_partial_rereview_does_not_make_unrelated_answer_consume_new_style(self):
        app, _, _ = self.fixture.feedback_application()
        feedback = self.style(app)
        saved = self.partial(app)
        current = self.store.get('applications', saved['application_id'])
        self.assertEqual(self.statuses(current), ['ready', 'ready'])
        self.assertEqual(current['writing_quality_by_question']['2'], app['writing_quality_by_question']['2'])
        self.api.writing_feedback(action='undo', request_id=self.f.request(), feedback_id=feedback['feedback_id'])
        self.assertEqual(self.statuses(current), ['stale', 'ready'])

    def test_pending_review_does_not_silently_drop_new_style(self):
        app, _, _ = self.fixture.feedback_application()
        ctx = self.api.context(application_id=app['id'])
        plan = self.f.plan(context=ctx)
        prepared = self.f.prepare(plan, self.f.answers[:1])
        self.style(app)
        frozen = self.store.snapshot(('writing_content_reviews', 'interview_mutations'))
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.f.record(plan, prepared, self.f.report(self.f.answers[:1], ctx), self.f.answers[:1])
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)

    def test_other_application_local_feedback_stays_local_but_global_preference_is_bound(self):
        app, before, record = self.fixture.feedback_application()
        other = self.fixture.other_application(app, before)
        self.fixture.feedback(other, before)
        self.assertEqual(self.statuses(app), ['ready', 'ready'])
        feedback = self.fixture.feedback(other, before, scope='style')
        self.assertEqual(self.statuses(app), ['stale', 'stale'])
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.api.content_review(**record)
        self.assertIn(feedback['feedback_id'], [r['id'] for r in Writing(self.store, self.api).preferences()['items']])

    def test_incorporated_style_does_not_override_revoked_source_permissions(self):
        app, _, record = self.fixture.feedback_application()
        self.style(app)
        self.store.update('memories', self.f.memories[0]['id'], scope='personal')
        self.assertEqual(self.statuses(app), ['stale', 'ready'])
        self.assertEqual(Writing(self.store, self.api).details(app)['1']['claims'], [])
        with self.assertRaises((ValueError, ConflictError)):
            self.api.content_review(**record)

    def test_unrelated_additions_display_name_and_importance_allow_existing_plan_and_pending_review(self):
        f = self.f
        plan = f.plan()
        prepared = f.prepare(plan)
        self.store.save_profile(dict(name='수정한 합성 표시 이름'))
        self.store.save_memory(dict(content='사용하지 않은 별도 합성 경험입니다.', kind='experience', scope='shared'))
        self.store.create('career_documents', text='선택하지 않은 별도 합성 원문입니다.', scope='shared', status='active')
        group = f.context['experience_catalog']['items'][0]
        self.store.update('representative_experiences', group['id'], importance=5, importance_source='user')
        self.assertEqual(f.writer.call_plan(action='get', plan_id=plan)['writing_plan_id'], plan)
        self.assertEqual(f.record(plan, prepared)['status'], 'ready')
        self.store.save_profile(dict(preferences='모든 답변에서 본인의 판단부터 설명합니다.'))
        with self.assertRaises(ConflictError):
            f.writer.call_plan(action='get', plan_id=plan)

    def test_selected_full_original_change_rejects_existing_plan_even_with_unchanged_allowed_quote(self):
        app, original, _, evidence, _ = self.fixture.mixed_application()
        self.store.update('career_documents', original['id'],
                          text=original['text'].replace('별도 원문', '수정한 별도 원문'))
        self.assertIn(evidence['text'], self.store.get('career_documents', original['id'])['text'])
        self.assertEqual(self.statuses(app), ['stale', 'ready'])
        with self.assertRaises(ConflictError):
            self.f.writer.call_plan(action='get', plan_id=app['writing_plan_id'])

    def test_replanning_explanatory_whitespace_preserves_untouched_question_and_original_plan(self):
        app, _, _ = self.saved()
        def formatted(ctx):
            spec = self.f.spec(ctx)
            spec['questions'][1]['episodes'][0]['reason'] += ' \n\t'
            return spec
        frozen = self.store.snapshot(('writing_plans',))
        saved = self.partial(app, formatted)
        current = self.store.get('applications', saved['application_id'])
        self.assertEqual(self.statuses(current), ['ready', 'ready'])
        self.assertEqual(current['answers'][1], app['answers'][1])
        self.assertEqual(current['writing_quality_by_question']['2'], app['writing_quality_by_question']['2'])
        for old in frozen['writing_plans']:
            self.assertEqual(self.store.get('writing_plans', old['id']), old)
        new = self.store.get('writing_plans', saved['writing_quality']['writing_plan_id'])
        self.assertTrue(new['spec']['questions'][1]['episodes'][0]['reason'].endswith(' \n\t'))
        version = self.store.get('application_versions', saved['version_id'])
        self.assertEqual(Writing(self.store, self.api).summary(version), saved['writing_quality'])

    def test_plan_prose_formatting_is_inert_but_real_intent_requirements_and_content_changes_are_not(self):
        app, _, _ = self.saved()
        ctx = self.api.context(application_id=app['id'])
        variants = [('reason whitespace', 'reason', ' \n', 'ready'),
                    ('selection reasoning', 'reason', ' 다른 선택 판단', 'stale'),
                    ('intent', 'intent', ' 및 결과 확인', 'stale'),
                    ('requirement', 'requirements', '추가 요구', 'stale'),
                    ('message', 'key_message', ' 결과 설명', 'stale'),
                    ('frame', 'frame', ' 결과 우선', 'stale'),
                    ('episode', 'episode', ' 다른 장면', 'stale')]
        for label, field, suffix, expected in variants:
            with self.subTest(change=label):
                spec = self.f.spec(ctx)
                question = spec['questions'][1]
                if field in ('reason', 'episode'):
                    question['episodes'][0][field] += suffix
                elif field == 'requirements':
                    question[field].append(suffix)
                else:
                    question[field] += suffix
                plan = self.f.plan(spec=spec, context=ctx)
                self.assertEqual(self.statuses(dict(app, writing_plan_id=plan)), ['ready', expected])

    def test_selected_evidence_change_stales_only_its_question(self):
        app, _, _ = self.saved()
        ctx = self.api.context(application_id=app['id'])
        spec = self.f.spec(ctx)
        ep = spec['questions'][1]['episodes'][0]
        ep['evidence_refs'][0]['quote'] = '심사를 주도한 경험은 없습니다.'
        plan = self.f.plan(spec=spec, context=ctx)
        self.assertEqual(self.statuses(dict(app, writing_plan_id=plan)), ['ready', 'stale'])
        self.store.update('memories', self.f.memories[1]['id'], content='공급사 심사에는 참여하지 않았습니다.')
        self.assertEqual(self.statuses(app), ['ready', 'stale'])

    def test_real_raw_question_change_remains_stale(self):
        app, _, _ = self.saved()
        changed = dict(app, questions=app['questions'].replace(self.f.questions[1]['question'], '회사 지원 동기를 설명하세요.'))
        self.assertEqual(self.statuses(changed), ['ready', 'stale'])

    def test_plan_subset_attach_preserves_answered_review_and_reports_missing_without_placeholders(self):
        f = self.f
        answers = f.answers[:1]
        plan, review = f.complete(answers=answers)
        frozen = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        with self.store.write_transaction() as db:
            fields = Writing(self.store, self.api).attach(db, {}, answers, answers, f.job,
                writing_plan_id=plan, content_review_id=review['content_review_id'],
                context_id=f.context['context_id'], questions=f.raw_questions())
        quality = fields['writing_quality']
        self.assertEqual(quality['missing_questions'], [dict(number=2, question_text=f.questions[1]['question'], missing=True)])
        self.assertEqual([q['status'] for q in quality['questions']], ['ready'])
        self.assertEqual(quality['status'], 'unreviewed')
        self.assertFalse(quality['ready_to_use'])
        self.assertEqual(set(fields['writing_quality_by_question']), {'1'})
        self.assertEqual(self.store.snapshot(tuple(frozen)), frozen)

    def test_missing_question_numbers_come_from_form_and_stored_answers(self):
        app, _, _ = self.saved()
        appended = dict(app, questions=app['questions'] + '\n[문항 5] 다음 목표를 설명하세요.\n[문항 3] 선택 이유를 설명하세요.')
        quality = Writing(self.store, self.api).summary(appended)
        self.assertEqual([q['number'] for q in quality['missing_questions']], [3, 5])
        self.assertEqual([q['status'] for q in quality['questions']], ['ready', 'ready'])
        self.assertEqual(quality['status'], 'unreviewed')
        self.assertFalse(quality['ready_to_use'])
        self.assertEqual(Writing(self.store, self.api).summary(app)['missing_questions'], [])
        self.assertEqual([q['number'] for q in Writing(self.store, self.api).summary(dict(app, answers=[]))['missing_questions']], [1, 2])

    def test_partial_save_version_replay_and_legitimate_append_use_same_missing_contract(self):
        f = self.f
        first_answers = f.answers[:1]
        plan, review = f.complete(answers=first_answers)
        args = dict(request_id='seven-partial-save', answers=first_answers, reader_review_id=f.reader(first_answers))
        saved = f.save(plan, review, **args)
        app = self.store.get('applications', saved['application_id'])
        version = self.store.get('application_versions', saved['version_id'])
        expected = [dict(number=2, question_text=f.questions[1]['question'], missing=True)]
        self.assertEqual(app['answers'], first_answers)
        self.assertEqual(saved['missing_questions'], expected)
        self.assertEqual(saved['writing_quality']['missing_questions'], expected)
        self.assertEqual(Writing(self.store, self.api).summary(version), saved['writing_quality'])
        self.assertEqual(saved['writing_quality']['questions'][0]['status'], 'ready')
        self.assertFalse(saved['writing_quality']['ready_to_use'])
        replay = f.save(plan, review, **args)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['writing_quality'], saved['writing_quality'])

        ctx = self.api.context(application_id=app['id'])
        plan = f.plan(context=ctx)
        answers = f.answers[1:]
        review = f.record(plan, f.prepare(plan, answers), f.report(answers, ctx), answers)
        completed = f.save(plan, review, answers=answers, application_id=app['id'], revision=app['revision'],
            context_id=ctx['context_id'], reader_review_id=f.reader(answers))
        current = self.store.get('applications', app['id'])
        self.assertEqual(current['answers'], f.answers)
        self.assertEqual(completed['missing_questions'], [])
        self.assertTrue(completed['writing_quality']['ready_to_use'])
        self.assertEqual(self.store.get('application_versions', version['id']), version)
        self.assertEqual(current['writing_quality_by_question']['1'], app['writing_quality_by_question']['1'])

    def test_subset_attach_still_rejects_unknown_removed_and_changed_answered_questions(self):
        f = self.f
        plan, _ = f.complete(answers=f.answers[:1])
        for answers in ([dict(f.answers[0], number=99)], [dict(f.answers[0], question='다른 질문')]):
            with self.subTest(answers=answers), self.store.write_transaction() as db, self.assertRaises(ValueError):
                Writing(self.store, self.api).attach(db, {}, answers, answers, f.job,
                    writing_plan_id=plan, context_id=f.context['context_id'], questions=f.raw_questions())
        spec = f.spec(); spec['questions'] = spec['questions'][:1]
        reduced = f.writer.call_plan(action='record', request_id=f.request(), context_id=f.context['context_id'],
            questions=f.questions[:1], spec=spec)['writing_plan_id']
        with self.store.write_transaction() as db, self.assertRaises(ValueError):
            Writing(self.store, self.api).attach(db, {}, f.answers, f.answers[:1], f.job,
                writing_plan_id=reduced, context_id=f.context['context_id'], questions=f.raw_questions())


if __name__ == '__main__':
    unittest.main()
