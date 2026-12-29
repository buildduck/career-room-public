"""Question-scoped review reuse through real APIs and isolated synthetic stores."""
import copy
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_writing_audit as fixtures
from interviews import ConflictError
from writing import Writing


class WritingQuestionReuseTests(unittest.TestCase):
    def setUp(self):
        # The shared fixture uses isolated_self_test and Store(recover=False).
        self.f = fixtures.WritingAuditTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def snapshot(self):
        return self.f.store.snapshot(('applications', 'application_versions', 'writing_plans',
                                      'writing_content_reviews', 'interview_mutations'))

    def initial_app(self, answers):
        f = self.f
        saved = f.career.application_save(request_id=f.request(), job_id=f.job['id'],
            answers=answers, questions=f.raw_questions(), context_id=f.context['context_id'])
        f.context = f.career.context(application_id=saved['application_id'])
        return f.store.get('applications', saved['application_id'])

    def complete(self, plan, answers):
        f = self.f
        prepared = f.prepare(plan, answers)
        args = dict(action='record', request_id=f.request(), writing_plan_id=plan,
                    review_id=prepared['review_id'], answers=answers, review=f.report(answers))
        return args, f.career.content_review(**args)

    def save(self, app, plan, review, answers, context=None):
        f = self.f
        result = f.save(plan, review, answers=answers, application_id=app['id'],
            revision=app['revision'], context_id=(context or f.context)['context_id'])
        return f.store.get('applications', app['id']), result

    def bundled_partial(self, selected_number=1, saved=True):
        f = self.f
        memory = f.store.save_memory(dict(content='안내 문서를 다른 담당자와 함께 확인했습니다.',
                                         kind='experience', scope='shared'))
        f.memories.append(memory)
        f.questions.append(dict(number=3, question='다른 담당자와 함께 한 일을 설명하세요.'))
        f.answers.append(dict(f.questions[-1], text=memory['content']))
        selected = [f.answers[selected_number - 1]]
        app = self.initial_app(selected)
        old_context = f.context
        spec = f.spec(); spec['questions'] = spec['questions'][:2]
        plan = f.writer.call_plan(action='record', request_id=f.request(),
            context_id=f.context['context_id'], questions=f.questions[:2], spec=spec)['writing_plan_id']
        args, root = self.complete(plan, f.answers[:2])
        if saved:
            app, _ = self.save(app, plan, root, selected)
        f.context = f.career.context(application_id=app['id'])
        spec = f.spec(); spec['questions'] = spec['questions'][2:]
        plan3 = f.writer.call_plan(action='record', request_id=f.request(),
            context_id=f.context['context_id'], questions=f.questions[2:], spec=spec)['writing_plan_id']
        _, review3 = self.complete(plan3, f.answers[2:])
        app, _ = self.save(app, plan3, review3, f.answers[2:])
        return app, old_context, plan, args, root

    def feedback_undo(self, scope='question', complete=True):
        f = self.f
        previous = [dict(f.answers[0], text='이전 합성 안내 문장입니다.'), f.answers[1]]
        app = self.initial_app(previous)
        changed = f.career.application_save(request_id=f.request(), job_id=f.job['id'],
            answers=f.answers[:1], application_id=app['id'], revision=app['revision'],
            questions=f.raw_questions(), context_id=f.context['context_id'])
        app = f.store.get('applications', changed['application_id'])
        feedback = f.writer.call_feedback(action='record', request_id=f.request(),
            application_id=app['id'], number=1, scope=scope, before=previous[0]['text'],
            after=f.answers[0]['text'], reason='합성 자료의 문장 수정 선호입니다.', confirmed=True)
        f.context = f.career.context(application_id=app['id'])
        plan = f.plan()
        if complete:
            args, root = self.complete(plan, f.answers)
            app, _ = self.save(app, plan, root, f.answers)
        else:
            root = f.prepare(plan)
            args = dict(action='record', request_id=f.request(), writing_plan_id=plan,
                        review_id=root['review_id'], answers=f.answers, review=f.report())
        f.writer.call_feedback(action='undo', request_id=f.request(),
            application_id=app['id'], feedback_id=feedback['feedback_id'])
        return app, plan, args, root

    def test_record_replay_discloses_only_q1_successor_and_preserves_history(self):
        f = self.f
        app = self.initial_app(f.answers)
        plan = f.plan()
        args, root = self.complete(plan, f.answers)
        app, _ = self.save(app, plan, root, f.answers)
        prepared = f.prepare(plan, f.answers[:1], parent_review_id=root['review_id'])
        report = f.report(f.answers[:1])
        f.check(report, 'role_boundary').update(status='revise', reason='후속 합성 검토에서 권한 범위 확인이 필요합니다.')
        child = f.record(plan, prepared, report, f.answers[:1], parent_review_id=root['review_id'])
        before = self.snapshot()
        receipt = copy.deepcopy(f.store.get('interview_mutations', args['request_id'])['receipt'])
        replay = f.career.content_review(**args)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['status'], 'stale')
        q1 = replay['writing_quality_by_question']['1']
        self.assertEqual(q1['status'], 'stale')
        self.assertEqual(q1['latest_review_id'], child['review_id'])
        self.assertEqual(q1['latest_status'], 'needs_confirmation')
        self.assertEqual(q1['latest_round'], 2)
        self.assertEqual(replay['writing_quality_by_question']['2'], root['writing_quality_by_question']['2'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(f.store.get('interview_mutations', args['request_id'])['receipt'], receipt)
        self.assertEqual(receipt['status'], 'ready')
        self.assertEqual([q['status'] for q in Writing(f.store, f.career).summary(app)['questions']],
                         ['stale', 'ready'])
        with self.assertRaises(ConflictError):
            self.save(app, plan, root, f.answers[:1])
        self.assertEqual(self.snapshot(), before)

    def test_pending_or_changed_body_child_does_not_stale_original_replay(self):
        f = self.f
        app = self.initial_app(f.answers)
        plan = f.plan()
        args, root = self.complete(plan, f.answers)
        self.save(app, plan, root, f.answers)
        changed = [dict(f.answers[0], text=f.answers[0]['text'] + '\n')]
        prepared = f.prepare(plan, changed, parent_review_id=root['review_id'])
        for completed in (False, True):
            with self.subTest(completed=completed):
                if completed:
                    f.record(plan, prepared, f.report(changed), changed, parent_review_id=root['review_id'])
                before = self.snapshot()
                replay = f.career.content_review(**args)
                self.assertEqual(replay['status'], 'ready')
                self.assertEqual(replay['writing_quality_by_question'], root['writing_quality_by_question'])
                self.assertEqual(self.snapshot(), before)

    def test_saved_selected_question_can_reattach_after_appending_q3(self):
        for selected_number in (1, 2):
            with self.subTest(selected_number=selected_number):
                if selected_number == 2:
                    self.setUp()
                f = self.f
                app, ctx, plan, _, root = self.bundled_partial(selected_number)
                history = f.store.snapshot(('writing_content_reviews', 'writing_plans', 'application_versions'))
                after, receipt = self.save(app, plan, root, [f.answers[selected_number - 1]], ctx)
                self.assertEqual(after['answers'], app['answers'])
                self.assertEqual(after['writing_quality_by_question'], app['writing_quality_by_question'])
                self.assertEqual([q['status'] for q in receipt['writing_quality']['questions']], ['ready', 'ready'])
                for kind, records in history.items():
                    current = f.store.snapshot((kind,))[kind]
                    self.assertTrue(all(record in current for record in records))
                    if kind != 'application_versions':
                        self.assertEqual(current, records)

    def test_full_packet_replay_distinguishes_saved_and_unsaved_comparison_bindings(self):
        f = self.f
        app, _, _, args, root = self.bundled_partial()
        before = self.snapshot()
        replay = f.career.content_review(**args)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['status'], 'stale')
        self.assertEqual(replay['writing_quality_by_question']['1'], root['writing_quality_by_question']['1'])
        q2 = replay['writing_quality_by_question']['2']
        self.assertEqual(q2['status'], 'stale')
        self.assertTrue(q2['review_input_changed'])
        self.assertNotIn('latest_review_id', q2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual([q['status'] for q in Writing(f.store, f.career).summary(app)['questions']], ['ready', 'ready'])

    def test_unsaved_question_cannot_ignore_changed_comparisons(self):
        f = self.f
        app, ctx, plan, _, root = self.bundled_partial()
        before = self.snapshot()
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.save(app, plan, root, f.answers[1:2], ctx)
        self.assertEqual(self.snapshot(), before)

    def test_wholly_unsaved_review_replay_still_rejects_changed_comparisons(self):
        f = self.f
        _, _, _, args, _ = self.bundled_partial(saved=False)
        before = self.snapshot()
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            f.career.content_review(**args)
        self.assertEqual(self.snapshot(), before)

    def test_selected_saved_body_still_must_match_exactly(self):
        f = self.f
        app, ctx, plan, _, root = self.bundled_partial()
        before = self.snapshot()
        changed = [dict(f.answers[0], text=f.answers[0]['text'] + '\n')]
        with self.assertRaisesRegex(ConflictError, '본문'):
            self.save(app, plan, root, changed, ctx)
        self.assertEqual(self.snapshot(), before)

    def test_q1_feedback_undo_does_not_block_unchanged_q2_attachment(self):
        f = self.f
        app, plan, _, root = self.feedback_undo()
        self.assertEqual([q['status'] for q in Writing(f.store, f.career).summary(app)['questions']],
                         ['stale', 'ready'])
        history = f.store.snapshot(('writing_content_reviews', 'writing_plans', 'application_versions'))
        after, receipt = self.save(app, plan, root, f.answers[1:])
        self.assertEqual(after['answers'], app['answers'])
        self.assertEqual(after['writing_quality_by_question']['2'], app['writing_quality_by_question']['2'])
        self.assertEqual([q['status'] for q in receipt['writing_quality']['questions']], ['stale', 'ready'])
        self.assertEqual(after['writing_quality_by_question']['1']['content_review_id'], root['review_id'])
        for kind, records in history.items():
            current = f.store.snapshot((kind,))[kind]
            self.assertTrue(all(record in current for record in records))
            if kind != 'application_versions':
                self.assertEqual(current, records)

    def test_q1_feedback_undo_still_blocks_selected_q1(self):
        f = self.f
        app, plan, _, root = self.feedback_undo()
        before = self.snapshot()
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.save(app, plan, root, f.answers[:1])
        self.assertEqual(self.snapshot(), before)

    def test_pending_bundle_keeps_exact_feedback_binding(self):
        f = self.f
        _, _, args, root = self.feedback_undo(complete=False)
        before = self.snapshot()
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            f.career.content_review(**args)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(f.store.get('writing_content_reviews', root['review_id'])['status'], 'prepared')

    def test_style_feedback_undo_still_blocks_selected_q2(self):
        f = self.f
        app, plan, _, root = self.feedback_undo(scope='style')
        before = self.snapshot()
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.save(app, plan, root, f.answers[1:])
        self.assertEqual(self.snapshot(), before)

    def test_selected_source_revocation_still_blocks_replay_and_attachment(self):
        f = self.f
        app = self.initial_app(f.answers)
        plan = f.plan()
        args, root = self.complete(plan, f.answers)
        app, _ = self.save(app, plan, root, f.answers)
        f.store.update('memories', f.memories[1]['id'], scope='personal')
        before = self.snapshot()
        with self.assertRaises(ConflictError):
            f.career.content_review(**args)
        with self.assertRaises(ConflictError):
            self.save(app, plan, root, f.answers[1:])
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()
