"""Reader audit regressions use synthetic records and a temporary, isolated store."""
import copy
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career import Career
from interviews import ConflictError
from reader_review import limits_for, question_texts_for, summary
from store import Store
from update_guard import isolated_self_test
from writing import QUALITY_CRITERIA, Writing


class ReaderReviewAuditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='reader-audit-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        isolation = isolated_self_test(self.root)
        isolation.__enter__()
        self.addCleanup(isolation.__exit__, None, None, None)
        self.store = Store(self.root / 'data', recover=False)
        self.addCleanup(self.store.close)
        self.api = Career(self.store)
        self.job = self.store.create('jobs', company='합성 회사', title='신입 운영', description='안내 업무')
        self.answers = [dict(number=1, question='직접 한 일', text='팀 안내 문서를 작성했습니다.'),
                        dict(number=2, question='확인한 결과', text='담당자와 안내 문구를 확인했습니다.')]
        self.questions = '[문항 1] 직접 한 일 (500자 이내)\n[문항 2] 확인한 결과 (500자 이내)'
        self.counter = 0

    def request(self):
        self.counter += 1
        return 'reader-audit-' + str(self.counter)

    def prepare(self, answers=None, **kwargs):
        return self.api.reader_review(action='prepare', request_id=kwargs.pop('request_id', self.request()),
            job_id=self.job['id'], answers=copy.deepcopy(self.answers if answers is None else answers),
            questions=self.questions, **kwargs)

    def test_reader_prompt_supplies_the_same_allowed_categories_as_the_record_contract(self):
        packet=self.prepare()
        from reader_review import CATEGORIES
        for category in CATEGORIES:
            self.assertIn(category,packet['instructions'])
        self.assertNotIn('claims',packet['reviewer_input'])
        with self.assertRaises(ValueError):
            self.record(packet,[dict(self.issue(),category='missing_result')])
        issue=dict(self.issue(),quote='안내 문구를 확인했습니다.',number=2,category='unclear_result')
        self.assertEqual(self.record(packet,[issue])['status'],'needs_confirmation')

    def record(self, review, issues=None, request_id=None):
        return self.api.reader_review(action='record', request_id=request_id or self.request(),
            review_id=review['review_id'], mode='self', issues=[] if issues is None else issues)

    def save(self, review_id='', **kwargs):
        return self.api.application_save(kwargs.pop('request_id', self.request()), self.job['id'],
            kwargs.pop('answers', copy.deepcopy(self.answers)), questions=self.questions,
            reader_review_id=review_id, **kwargs)

    def issue(self):
        return dict(number=1, quote='팀 안내 문서', category='missing_context',
                    reason='어떤 안내를 위한 문서인지 본문에서 알 수 없습니다.',
                    suggestion='확인된 안내 목적을 짧게 설명하세요.')

    def chain(self, child_answers=None, child_issues=None, complete=True, **kwargs):
        first = self.prepare(**kwargs)
        self.record(first, request_id='ancestor-record')
        saved = self.save(first['review_id'])
        child = self.prepare(child_answers, parent_review_id=first['review_id'], **kwargs)
        if complete:
            self.record(child, self.issue_list() if child_issues is None else child_issues)
        return first, child, saved

    def issue_list(self):
        return [self.issue()]

    def app(self, saved):
        return self.store.get('applications', saved['application_id'])

    def snapshot(self):
        return self.store.snapshot(('application_reader_reviews', 'applications',
                                    'application_versions', 'interview_mutations'))

    def plan(self, job=None):
        # A real server-side plan record; its private spec must never reach a reader.
        return self.store.create('writing_plans', job_id=(job or self.job)['id'],
                                 plan_hash='synthetic-plan-' + self.request(),
                                 spec={'private': 'PLAN-SOURCE-CANARY'})

    def test_duplicate_raw_numbers_are_rejected_before_dictionary_conversion_or_writes(self):
        before = self.snapshot()
        for extra in ('[문항 1] 다른 질문 (800자 이내)', '[문항 1] 직접 한 일 (500자 이내)'):
            raw = self.questions + '\n' + extra
            with self.subTest(raw=raw):
                for helper in (limits_for, question_texts_for):
                    with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                        helper(self.answers, raw)
                with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                    self.api.reader_review(action='prepare', request_id=self.request(), job_id=self.job['id'],
                        answers=self.answers, questions=raw)
                self.assertEqual(self.snapshot(), before)

    def test_duplicate_raw_numbers_outside_selected_answers_do_not_consume_child_slot(self):
        first = self.prepare([self.answers[0]])
        self.record(first)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
            self.api.reader_review(action='prepare', request_id=self.request(), job_id=self.job['id'],
                answers=[self.answers[0]], parent_review_id=first['review_id'],
                questions=self.questions + '\n[문항 2] 다른 결과 (800자 이내)')
        self.assertEqual(self.snapshot(), before)
        second = self.prepare([self.answers[0]], parent_review_id=first['review_id'])
        self.assertEqual(second['round'], 2)

    def test_legacy_duplicate_questions_are_stale_and_readable_without_db_rewrites(self):
        first = self.prepare()
        self.record(first)
        saved = self.save(first['review_id'])
        self.store.update('applications', saved['application_id'],
            questions=self.questions + '\n[문항 1] 직접 한 일 (500자 이내)')
        before = self.snapshot()
        app = self.app(saved)
        for store in (None, self.store):
            with self.subTest(store_available=store is not None):
                result = summary(app, store=store)
                self.assertEqual(result['status'], 'stale')
                self.assertTrue(all(q['status'] == 'stale' for q in result['questions']))
                self.assertIn('원문 문항 번호가 중복', result['note'])
        self.assertFalse(Writing(self.store, self.api).summary(app)['ready_to_use'])
        self.assertEqual(self.api.context(application_id=app['id'])['application']['reader_review']['status'], 'stale')
        self.assertEqual(self.snapshot(), before)

    def test_legacy_duplicate_questions_without_coverage_remain_unreviewed(self):
        raw = self.questions + '\n[문항 1] 다른 질문 (800자 이내)'
        for answers in (self.answers, []):
            app = dict(title=self.job['title'], questions=raw, answers=copy.deepcopy(answers))
            original = copy.deepcopy(app)
            result = summary(app, store=self.store)
            self.assertEqual(result['status'], 'unreviewed')
            self.assertTrue(all(q['status'] == 'unreviewed' for q in result['questions']))
            self.assertIn('원문 문항 번호가 중복', result['note'])
            self.assertEqual(app, original)

    def test_completed_same_body_child_blocks_explicit_ancestor_attach(self):
        first, child, saved = self.chain()
        before = self.app(saved)
        with self.assertRaises(ConflictError) as rejected:
            self.save(first['review_id'], application_id=saved['application_id'], revision=1)
        self.assertEqual(rejected.exception.current_state['latest_review_id'], child['review_id'])
        self.assertEqual(self.app(saved), before)
        latest = self.save(child['review_id'], application_id=saved['application_id'], revision=1)
        self.assertEqual(latest['reader_review']['status'], 'needs_confirmation')
        self.assertEqual(latest['reader_review']['issues'], [self.issue()])

    def test_summary_exposes_latest_findings_without_rewriting_history(self):
        first, child, saved = self.chain()
        before = self.snapshot()
        result = summary(self.app(saved), store=self.store)
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['review_id'], first['review_id'])
        self.assertEqual(result['rounds'], 2)
        self.assertTrue(all(q['latest_review_id'] == child['review_id'] for q in result['questions']))
        self.assertEqual([q['latest_status'] for q in result['questions']], ['needs_confirmation', 'reviewed'])
        self.assertEqual(result['issues'], [self.issue()])
        self.assertIn('최신 검토', result['note'])
        self.assertEqual(self.snapshot(), before)
        # Legacy callers remain compatible, but cannot inspect later records without a store.
        self.assertEqual(summary(self.app(saved))['status'], 'reviewed')

    def test_implicit_attach_also_requires_latest_review(self):
        _, child, saved = self.chain()
        result = self.save(application_id=saved['application_id'], revision=1)
        self.assertEqual(result['reader_review']['status'], 'stale')
        self.assertEqual(result['reader_review']['questions'][0]['latest_review_id'], child['review_id'])
        self.assertFalse(result['writing_quality']['ready_to_use'])

    def test_record_replay_reports_current_successor_and_preserves_original_receipt(self):
        first, child, _ = self.chain()
        before = self.snapshot()
        replay = self.record(first, request_id='ancestor-record')
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['status'], 'stale')
        self.assertEqual(replay['review_id'], first['review_id'])
        self.assertEqual(replay['latest_review_id'], child['review_id'])
        self.assertEqual(replay['latest_status'], 'needs_confirmation')
        self.assertEqual(replay['latest_issues'], [self.issue()])
        self.assertEqual(replay['remaining_reviews'], 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.store.get('interview_mutations', 'ancestor-record')['receipt']['status'], 'reviewed')

    def test_prepared_same_body_child_does_not_invalidate_saved_review(self):
        first, _, saved = self.chain(complete=False)
        self.assertEqual(summary(self.app(saved), store=self.store)['status'], 'reviewed')
        self.assertEqual(self.record(first, request_id='ancestor-record')['status'], 'reviewed')
        self.assertEqual(self.save(first['review_id'])['reader_review']['status'], 'reviewed')

    def test_completed_changed_single_body_child_preserves_original_saved_body(self):
        self.answers = [self.answers[0]]
        self.questions = '[문항 1] 직접 한 일 (500자 이내)'
        changed = copy.deepcopy(self.answers)
        changed[0]['text'] = '공간 이용자를 위한 팀 안내 문서를 작성했습니다.'
        first, _, saved = self.chain(changed, child_issues=[])
        self.assertEqual(summary(self.app(saved), store=self.store)['status'], 'reviewed')
        self.assertEqual(self.record(first, request_id='ancestor-record')['status'], 'reviewed')
        self.assertEqual(self.save(first['review_id'])['reader_review']['status'], 'reviewed')
        changed_app = dict(self.app(saved), answers=changed)
        statuses = [q['status'] for q in summary(changed_app, store=self.store)['questions']]
        self.assertEqual(statuses, ['stale'])

    def test_two_question_child_supersedes_only_unchanged_question(self):
        first = self.prepare()
        self.record(first, request_id='ancestor-record')
        saved = self.save(first['review_id'])
        changed = copy.deepcopy(self.answers)
        changed[1]['text'] = '공간 담당자와 안내 문구를 확인한 뒤 수정 내용을 전달했습니다.'
        child = self.prepare(changed, parent_review_id=first['review_id'])
        self.assertEqual(summary(self.app(saved), store=self.store)['status'], 'reviewed')
        self.record(child, [self.issue()])
        before = self.snapshot()
        result = summary(self.app(saved), store=self.store)
        self.assertEqual([q['status'] for q in result['questions']], ['stale', 'reviewed'])
        self.assertEqual(result['questions'][0]['latest_review_id'], child['review_id'])
        self.assertEqual(result['questions'][0]['latest_status'], 'needs_confirmation')
        self.assertNotIn('latest_review_id', result['questions'][1])
        self.assertEqual(result['issues'], [self.issue()])
        replay = self.record(first, request_id='ancestor-record')
        self.assertEqual(replay['status'], 'stale')
        self.assertEqual(replay['latest_review_id'], child['review_id'])
        self.assertEqual(self.snapshot(), before)
        # Even a partial incoming save cannot attach the old multi-question review.
        with self.assertRaises(ConflictError):
            self.save(first['review_id'], answers=[self.answers[0]],
                      application_id=saved['application_id'], revision=1)
        latest = self.save(child['review_id'], answers=changed,
                           application_id=saved['application_id'], revision=1)
        self.assertEqual([q['status'] for q in latest['reader_review']['questions']],
                         ['needs_confirmation', 'reviewed'])
        self.assertFalse(latest['writing_quality']['ready_to_use'])

    def test_even_clean_completed_successor_requires_explicit_latest_id(self):
        first, child, saved = self.chain(child_issues=[])
        with self.assertRaises(ConflictError):
            self.save(first['review_id'])
        result = summary(self.app(saved), store=self.store)
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['questions'][0]['latest_status'], 'reviewed')
        self.assertEqual(self.save(child['review_id'])['reader_review']['status'], 'reviewed')

    def test_review_identity_includes_job_role_answer_question_limit_and_source_question(self):
        first, child, saved = self.chain()
        row = self.store.get('application_reader_reviews', child['review_id'])
        variants = [dict(job_id='different-job'), dict(role='다른 직무'),
                    dict(answers=[dict(row['answers'][0], question='다른 짧은 제목'), row['answers'][1]]),
                    dict(limits=dict(row['limits'], **{'1': {'value': 600, 'unit': 'with_spaces'}})),
                    dict(question_texts=dict(row['question_texts'], **{'1': '다른 원문 문항 (500자 이내)'}))]
        for fields in variants:
            with self.subTest(fields=fields):
                # Synthetic persisted boundaries that prepare normally rejects itself.
                self.store.put('application_reader_reviews', dict(row, **fields))
                statuses = [q['status'] for q in summary(self.app(saved), store=self.store)['questions']]
                if 'job_id' in fields or 'role' in fields:
                    self.assertEqual(statuses, ['reviewed', 'reviewed'])
                    self.assertEqual(self.save(first['review_id'])['reader_review']['status'], 'reviewed')
                else:
                    self.assertEqual(statuses, ['reviewed', 'stale'])
                    with self.assertRaises(ConflictError):
                        self.save(first['review_id'])
        self.store.put('application_reader_reviews', row)
        self.assertEqual(summary(self.app(saved), store=self.store)['status'], 'stale')

    def test_answer_order_does_not_hide_same_body_successor(self):
        first, child, saved = self.chain(list(reversed(self.answers)))
        with self.assertRaises(ConflictError):
            self.save(first['review_id'])
        self.assertEqual(summary(self.app(saved), store=self.store)['questions'][0]['latest_review_id'], child['review_id'])

    def test_unrelated_legacy_root_is_not_a_descendant(self):
        first = self.prepare()
        self.record(first)
        saved = self.save(first['review_id'])
        unrelated = self.prepare()
        self.record(unrelated, [self.issue()])
        self.assertEqual(summary(self.app(saved), store=self.store)['status'], 'reviewed')

    def test_plan_bound_root_cannot_be_recreated_even_with_changed_body(self):
        plan = self.plan()
        first = self.prepare(writing_plan_id=plan['id'], request_id='bound-prepare')
        self.assertEqual(self.prepare(writing_plan_id=plan['id'], request_id='bound-prepare'), dict(first, replay=True))
        changed = copy.deepcopy(self.answers)
        changed[0]['text'] += ' 담당자에게 전달했습니다.'
        with self.assertRaises(ConflictError) as rejected:
            self.prepare(changed, writing_plan_id=plan['id'])
        self.assertEqual(rejected.exception.current_state,
                         dict(review_id=first['review_id'], status='prepared', round=1))
        self.record(first)
        second = self.prepare(changed, writing_plan_id=plan['id'], parent_review_id=first['review_id'])
        self.record(second)
        with self.assertRaises(ConflictError) as rejected:
            self.prepare(writing_plan_id=plan['id'])
        self.assertEqual(rejected.exception.current_state['review_id'], second['review_id'])
        with self.assertRaises(ValueError):
            self.prepare(changed, writing_plan_id=plan['id'], parent_review_id=second['review_id'])
        with self.assertRaises(ConflictError):
            self.prepare(changed, writing_plan_id=plan['id'], parent_review_id=first['review_id'])

    def test_exhausted_combined_review_blocks_subset_and_overlapping_superset_roots(self):
        plan = self.plan()
        first = self.prepare(writing_plan_id=plan['id'])
        self.record(first)
        changed = copy.deepcopy(self.answers)
        changed[0]['text'] += ' 담당자에게 전달했습니다.'
        second = self.prepare(changed, writing_plan_id=plan['id'], parent_review_id=first['review_id'])
        self.record(second)
        third = dict(changed[0], text=changed[0]['text'] + ' 수정 사항도 전달했습니다.')
        extra = dict(number=3, question='다음에 할 일', text='안내 문서를 다시 확인하겠습니다.')
        before = self.snapshot()
        for answers in ([third], [changed[1]], [third, changed[1], extra], [changed[1], extra]):
            with self.subTest(numbers=[a['number'] for a in answers]):
                with self.assertRaises(ConflictError) as rejected:
                    self.prepare(answers, writing_plan_id=plan['id'])
                self.assertEqual(rejected.exception.current_state,
                                 dict(review_id=second['review_id'], status='done', round=2))
                self.assertEqual(self.snapshot(), before)

    def test_overlapping_root_is_blocked_even_before_first_review_is_completed(self):
        extra = dict(number=3, question='다음에 할 일', text='안내 문서를 다시 확인하겠습니다.')
        cases = [(self.answers[:1], self.answers), (self.answers, self.answers[1:]),
                 (self.answers, [self.answers[1], extra])]
        for original, incoming in cases:
            with self.subTest(original=original, incoming=incoming):
                plan = self.plan()
                first = self.prepare(original, writing_plan_id=plan['id'])
                for status in ('prepared', 'done'):
                    if status == 'done':
                        self.record(first)
                    before = self.snapshot()
                    with self.assertRaises(ConflictError) as rejected:
                        self.prepare(incoming, writing_plan_id=plan['id'])
                    self.assertEqual(rejected.exception.current_state,
                                     dict(review_id=first['review_id'], status=status, round=1))
                    self.assertEqual(self.snapshot(), before)

    def test_subset_second_review_preserves_other_answer_and_its_saved_review(self):
        plan = self.plan()
        first = self.prepare(writing_plan_id=plan['id'])
        other_issue = dict(self.issue(), number=2, quote='담당자', reason='담당자의 역할을 알 수 없습니다.')
        self.record(first, [other_issue])
        saved = self.save(first['review_id'])
        original = self.app(saved)
        changed = [dict(self.answers[0], text='공간 이용자를 위한 팀 안내 문서를 작성했습니다.')]
        second = self.prepare(changed, writing_plan_id=plan['id'], parent_review_id=first['review_id'])
        self.assertEqual(second['round'], 2)
        self.assertEqual([a['number'] for a in second['reviewer_input']['answers']], [1])
        row = self.store.get('application_reader_reviews', second['review_id'])
        self.assertEqual((row['parent_review_id'], row['root_review_id'], row['revisions']),
                         (first['review_id'], first['review_id'], 1))
        self.assertEqual(self.store.get('application_reader_reviews', first['review_id'])['answers'], self.answers)
        self.assertEqual(self.record(second)['remaining_reviews'], 0)
        latest = self.save(second['review_id'], answers=changed,
                           application_id=saved['application_id'], revision=1)
        app = self.app(latest)
        self.assertEqual(app['answers'], changed + self.answers[1:])
        self.assertEqual(app['reader_review_by_question']['2'], original['reader_review_by_question']['2'])
        self.assertEqual([q['rounds'] for q in latest['reader_review']['questions']], [2, 1])
        self.assertEqual([q['status'] for q in latest['reader_review']['questions']],
                         ['reviewed', 'needs_confirmation'])
        self.assertEqual(latest['reader_review']['issues'], [other_issue])

    def test_unchanged_subset_second_review_is_not_a_revision_and_only_supersedes_that_question(self):
        plan = self.plan()
        first = self.prepare(writing_plan_id=plan['id'])
        self.record(first)
        saved = self.save(first['review_id'])
        second = self.prepare(self.answers[:1], writing_plan_id=plan['id'], parent_review_id=first['review_id'])
        self.assertEqual(self.store.get('application_reader_reviews', second['review_id'])['revisions'], 0)
        self.record(second, [self.issue()])
        result = summary(self.app(saved), store=self.store)
        self.assertEqual([q['status'] for q in result['questions']], ['stale', 'reviewed'])
        self.assertEqual(result['questions'][0]['latest_review_id'], second['review_id'])
        self.assertNotIn('latest_review_id', result['questions'][1])
        latest = self.save(second['review_id'], answers=self.answers[:1],
                           application_id=saved['application_id'], revision=1)
        self.assertEqual([q['status'] for q in latest['reader_review']['questions']],
                         ['needs_confirmation', 'reviewed'])

    def test_subset_prepare_and_record_retries_remain_stable_after_budget_is_exhausted(self):
        plan = self.plan()
        first = self.prepare(writing_plan_id=plan['id'], request_id='overlap-first')
        self.record(first)
        changed = [dict(self.answers[0], text='공간 이용자를 위한 팀 안내 문서를 작성했습니다.')]
        second = self.prepare(changed, writing_plan_id=plan['id'], parent_review_id=first['review_id'],
                              request_id='overlap-second')
        receipt = self.record(second, request_id='overlap-record')
        before = self.snapshot()
        self.assertEqual(self.prepare(writing_plan_id=plan['id'], request_id='overlap-first'), dict(first, replay=True))
        self.assertEqual(self.prepare(changed, writing_plan_id=plan['id'], parent_review_id=first['review_id'],
                                     request_id='overlap-second'), dict(second, replay=True))
        self.assertEqual(self.record(second, request_id='overlap-record'), dict(receipt, replay=True))
        with self.assertRaises(ConflictError):
            self.prepare(self.answers[1:], writing_plan_id=plan['id'], parent_review_id=first['review_id'],
                         request_id='overlap-second')
        self.assertEqual(self.snapshot(), before)

    def test_subset_parent_checks_still_reject_unfinished_error_and_exhausted_reviews(self):
        for status in ('prepared', 'error'):
            with self.subTest(status=status):
                plan = self.plan()
                first = self.prepare(writing_plan_id=plan['id'])
                if status == 'error':
                    self.store.update('application_reader_reviews', first['review_id'], status='error')
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    self.prepare(self.answers[:1], writing_plan_id=plan['id'], parent_review_id=first['review_id'])
                with self.assertRaises(ConflictError) as rejected:
                    self.prepare(self.answers[:1], writing_plan_id=plan['id'])
                self.assertEqual(rejected.exception.current_state['review_id'], first['review_id'])
                self.assertEqual(self.snapshot(), before)
        plan = self.plan()
        first = self.prepare(writing_plan_id=plan['id'])
        self.record(first)
        second = self.prepare(self.answers[:1], writing_plan_id=plan['id'], parent_review_id=first['review_id'])
        for status in ('prepared', 'error', 'done'):
            with self.subTest(child_status=status):
                self.store.update('application_reader_reviews', second['review_id'], status=status)
                before = self.snapshot()
                with self.assertRaises(ConflictError):
                    self.prepare(self.answers[:1], writing_plan_id=plan['id'], parent_review_id=first['review_id'])
                with self.assertRaises(ValueError):
                    self.prepare(self.answers[:1], writing_plan_id=plan['id'], parent_review_id=second['review_id'])
                with self.assertRaises(ConflictError) as rejected:
                    self.prepare(self.answers[:1], writing_plan_id=plan['id'])
                self.assertEqual(rejected.exception.current_state,
                                 dict(review_id=second['review_id'], status=status, round=2))
                self.assertEqual(self.snapshot(), before)

    def test_partial_child_checks_selected_question_identity_and_cannot_expand_its_parent(self):
        plan = self.plan()
        first = self.prepare(self.answers[:1], writing_plan_id=plan['id'])
        self.record(first)
        before = self.snapshot()
        for incoming in (self.answers, self.answers[1:]):
            with self.subTest(numbers=[a['number'] for a in incoming]), self.assertRaises(ValueError):
                self.prepare(incoming, writing_plan_id=plan['id'], parent_review_id=first['review_id'])
        with self.assertRaises(ValueError):
            self.prepare([dict(self.answers[0], question='다른 짧은 제목')], writing_plan_id=plan['id'],
                         parent_review_id=first['review_id'])
        for questions in (self.questions.replace('500', '600', 1),
                          self.questions.replace('직접 한 일', '직접 한 다른 일', 1)):
            with self.subTest(questions=questions), self.assertRaises(ValueError):
                self.api.reader_review(action='prepare', request_id=self.request(), job_id=self.job['id'],
                    answers=self.answers[:1], questions=questions, writing_plan_id=plan['id'],
                    parent_review_id=first['review_id'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.prepare(self.answers[:1], writing_plan_id=plan['id'],
                                     parent_review_id=first['review_id'])['round'], 2)

    def test_plan_is_real_same_job_and_private_metadata_only(self):
        with self.assertRaises(KeyError):
            self.prepare(writing_plan_id='nonexistent-plan')
        other = self.store.create('jobs', company='다른 합성 회사', title='운영')
        with self.assertRaises(ValueError):
            self.prepare(writing_plan_id=self.plan(other)['id'])
        plan = self.plan()
        result = self.prepare(writing_plan_id=plan['id'])
        row = self.store.get('application_reader_reviews', result['review_id'])
        self.assertEqual((row['writing_plan_id'], row['plan_hash']), (plan['id'], plan['plan_hash']))
        self.assertEqual(set(result['reviewer_input']), {'role', 'answers'})
        self.assertEqual(set(result['reviewer_input']['answers'][0]), {'number', 'question', 'limit', 'text'})
        for private in (plan['id'], plan['plan_hash'], 'PLAN-SOURCE-CANARY'):
            self.assertNotIn(private, str(result['reviewer_input']))

    def test_concurrent_plan_bound_roots_share_one_budget(self):
        plan = self.plan()
        other = Store(self.store.directory, recover=False)
        self.addCleanup(other.close)
        barrier, outcomes = threading.Barrier(2), []

        def prepare(store, request_id):
            barrier.wait(timeout=5)
            try:
                result = Career(store).reader_review(action='prepare', request_id=request_id,
                    job_id=self.job['id'], answers=self.answers, questions=self.questions,
                    writing_plan_id=plan['id'])
                outcomes.append(('created', result['review_id']))
            except ConflictError as conflict:
                outcomes.append(('conflict', conflict.current_state['review_id']))
            except Exception as error:
                outcomes.append(('error', repr(error)))

        threads = [threading.Thread(target=prepare, args=(store, request_id))
                   for store, request_id in ((self.store, 'parallel-root-a'), (other, 'parallel-root-b'))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertCountEqual([kind for kind, _ in outcomes], ['created', 'conflict'])
        self.assertEqual(len({review_id for _, review_id in outcomes}), 1)
        self.assertEqual(len(self.store.list('application_reader_reviews')), 1)

    def test_parent_cannot_switch_or_drop_plan_or_upgrade_legacy_chain(self):
        plan, other = self.plan(), self.plan()
        first = self.prepare(writing_plan_id=plan['id'])
        self.record(first)
        for kwargs in ({}, {'writing_plan_id': other['id']}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.prepare(parent_review_id=first['review_id'], **kwargs)
        legacy = self.prepare()
        self.record(legacy)
        with self.assertRaises(ValueError):
            self.prepare(parent_review_id=legacy['review_id'], writing_plan_id=plan['id'])

    def test_changed_plan_hash_blocks_parent_continuation_and_prepare_replay(self):
        plan = self.plan()
        first = self.prepare(writing_plan_id=plan['id'], request_id='plan-hash-prepare')
        self.record(first)
        self.store.update('writing_plans', plan['id'], plan_hash='changed-hash')
        with self.assertRaises(ConflictError):
            self.prepare(writing_plan_id=plan['id'], parent_review_id=first['review_id'])
        with self.assertRaises(ConflictError):
            self.prepare(writing_plan_id=plan['id'], request_id='plan-hash-prepare')

    def test_distinct_plan_or_disjoint_questions_have_distinct_budgets_legacy_note_is_honest(self):
        plan = self.plan()
        for answer in self.answers:
            first = self.prepare([answer], writing_plan_id=plan['id'])
            self.record(first)
            second = self.prepare([dict(answer, text=answer['text'] + ' 수정 내용을 전달했습니다.')],
                                  writing_plan_id=plan['id'], parent_review_id=first['review_id'])
            self.assertEqual(second['round'], 2)
            self.assertEqual(self.record(second)['remaining_reviews'], 0)
        self.assertEqual(self.prepare(writing_plan_id=self.plan()['id'])['round'], 1)
        legacy = self.prepare()
        self.assertIn('체인 안에서만', legacy['note'])
        self.assertIn('새 루트 생성을 막지는 않습니다', legacy['note'])

    def test_application_replay_and_writing_ready_reflect_child_without_db_changes(self):
        # These explicit synthetic judgments exercise status plumbing, not model quality.
        memories = [self.store.save_memory(dict(content=a['text'], kind='experience', scope='shared'))
                    for a in self.answers]
        ctx = self.api.context(job_id=self.job['id'])
        refs = [dict(evidence_id=next(k for k, ev in ctx['evidence_catalog'].items()
                                     if ev.get('memory_id') == memory['id']), quote=memory['content'])
                for memory in memories]
        qs = [dict(number=a['number'], question=a['question'], limit=500, unit='with_spaces')
              for a in self.answers]
        spec = dict(questions=[dict(number=a['number'], requirements=['직접 행동'], intent='행동 확인',
            frame='행동과 확인 결과', key_message=a['text'], episodes=[dict(experience_id='', episode=a['text'],
                reason='직접 행동에 해당하는 합성 원문입니다.', evidence_refs=[ref])], gaps=[])
            for a, ref in zip(self.answers, refs)])
        plan = self.api.writing_plan(action='record', request_id=self.request(), context_id=ctx['context_id'],
                                     questions=qs, spec=spec)['writing_plan_id']
        review = dict(claims=[dict(number=a['number'], quote=a['text'], refs=[ref], support='supported',
                                  reason='합성 시험에서 직접 제공한 행동 원문입니다.')
                             for a, ref in zip(self.answers, refs)],
            coverage=[dict(number=a['number'], requirements=[dict(requirement='직접 행동', status='covered',
                quote=a['text'], reason='직접 행동을 기재한 합성 답변입니다.')]) for a in self.answers], issues=[],
            quality_checks=[dict(number=a['number'], checks=[dict(criterion=criterion,
                status='not_applicable' if criterion == 'company_role_fit' else 'pass',
                quote='' if criterion == 'company_role_fit' else a['text'],
                reason='합성 행동 문항이므로 회사 동기를 요구하지 않습니다.' if criterion == 'company_role_fit'
                    else '해당 기준을 충족한다고 명시한 합성 검토 결과입니다.')
                for criterion in QUALITY_CRITERIA]) for a in self.answers])
        self.api.content_review(action='prepare', writing_plan_id=plan, answers=self.answers)
        content = self.api.content_review(action='record', request_id=self.request(), writing_plan_id=plan,
            answers=self.answers, review=review)['content_review_id']
        first = self.prepare(writing_plan_id=plan)
        self.record(first)
        saved = self.save(first['review_id'], request_id='ready-save', context_id=ctx['context_id'],
                          writing_plan_id=plan, content_review_id=content)
        self.assertTrue(saved['writing_quality']['ready_to_use'], saved['writing_quality'])
        changed = copy.deepcopy(self.answers)
        changed[1]['text'] += ' 수정 내용을 담당자에게 전달했습니다.'
        child = self.prepare(changed, parent_review_id=first['review_id'], writing_plan_id=plan)
        self.record(child, [self.issue()])
        before, file_before = self.snapshot(), Path(saved['path']).read_bytes()
        self.assertFalse(Writing(self.store, self.api).summary(self.app(saved))['ready_to_use'])
        replay = self.save(first['review_id'], request_id='ready-save', context_id=ctx['context_id'],
                           writing_plan_id=plan, content_review_id=content)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['reader_review']['status'], 'stale')
        self.assertEqual([q['status'] for q in replay['reader_review']['questions']], ['stale', 'reviewed'])
        self.assertFalse(replay['writing_quality']['ready_to_use'])
        self.assertEqual(replay['answers'], saved['answers'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(Path(saved['path']).read_bytes(), file_before)


if __name__ == '__main__':
    unittest.main()
