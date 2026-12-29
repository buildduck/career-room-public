"""Synthetic reader identities and incomplete drafts; temporary stores only."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_writing_flow as flow
from interviews import ConflictError
from reader_review import ReaderReviews, answer_hash, limits_for, question_texts_for, summary
from writing import _question_text


def legacy_hash(answer, role, limit, question_text):
    """The persisted pre-normalization format, independent of production helpers."""
    payload = dict(number=answer['number'], question=answer['question'], text=answer['text'],
                   role=role, limit=limit, question_text=question_text)
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


class ReaderIdentityTests(unittest.TestCase):
    def test_question_identity_matches_writing_without_normalizing_body_or_limits(self):
        answer = dict(number=1, question='프로젝트 목적과 역할을 설명하세요.', text='본문 그대로.\n')
        question = answer['question'] + ' (300자 이내)'
        limit = dict(value=300, unit='chars', without_spaces=False)
        digest = answer_hash(answer, '직무', limit, question)
        for title in ('  프로젝트\n목적과\t역할을 설명하세요.  ',
                      answer['question'] + ' (300 자 이내)'):
            with self.subTest(title=title):
                self.assertEqual(_question_text(title), _question_text(answer['question']))
                self.assertEqual(answer_hash(dict(answer, question=title), '직무', limit,
                    question.replace('프로젝트 목적과', '프로젝트\n목적과')), digest)
        for revised, role, bound, raw in (
                (dict(answer, text=answer['text'].rstrip()), '직무', limit, question),
                (dict(answer, text='실제로 수정한 본문.'), '직무', limit, question),
                (dict(answer, question='프로젝트 결과를 설명하세요.'), '직무', limit, question),
                (dict(answer, number=2), '직무', limit, question),
                (answer, '다른 직무', limit, question),
                (answer, '직무', dict(limit, value=301), question),
                (answer, '직무', dict(limit, unit='bytes'), question),
                (answer, '직무', dict(limit, without_spaces=True), question),
                (answer, '직무', limit, question.replace('목적과', '성과와')),
                (answer, '직무', limit, question + ' 회사명은 쓰지 마세요.'),
                (answer, '직무', limit, question + ' 300자 권장')):
            with self.subTest(answer=revised, role=role, limit=bound, raw=raw):
                self.assertNotEqual(answer_hash(revised, role, bound, raw), digest)


class ReaderFlexibleDraftTests(unittest.TestCase):
    def setUp(self):
        self.f = flow.WritingFlowTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.store, self.api, self.job = self.f.store, self.f.api, self.f.job
        self.counter = 0

    def request(self):
        self.counter += 1
        return 'reader-flexible-' + str(self.counter)

    def original(self, legacy=False, bound=False, record_request_id=None):
        f = self.f
        ctx, plan, evidence = f.plan()
        answers = copy.deepcopy(f.answers[:1])
        content = f.review(plan, evidence, answers)
        prepared = self.prepare(answers, writing_plan_id=plan if bound else '')
        self.record(prepared['review_id'], request_id=record_request_id)
        saved = f.save(self.request(), ctx, plan, content, answers,
                       reader_review_id=prepared['review_id'])
        app = self.store.get('applications', saved['application_id'])
        if legacy:
            coverage = copy.deepcopy(app['reader_review_by_question'])
            coverage['1']['answer_hash'] = legacy_hash(answers[0], self.job['title'],
                limits_for(answers, f.raw)['1'], question_texts_for(answers, f.raw)['1'])
            app = self.store.update('applications', app['id'], reader_review_by_question=coverage)
        return app, prepared['review_id'], ctx, plan, content, evidence

    def prepare(self, answers=None, **kwargs):
        return self.api.reader_review(action='prepare', request_id=self.request(), job_id=self.job['id'],
            answers=copy.deepcopy(self.f.answers[:1] if answers is None else answers),
            questions=self.f.raw, **kwargs)

    def record(self, identifier, issues=None, request_id=None):
        return self.api.reader_review(action='record', request_id=request_id or self.request(),
            review_id=identifier, mode='self', issues=[] if issues is None else issues)

    def snapshot(self):
        return self.store.snapshot(('applications', 'application_versions', 'application_reader_reviews',
                                    'interview_mutations'))

    def formatted(self):
        return self.f.raw.replace('프로젝트 목적과', '프로젝트\n목적과')

    def attach(self, app, review_id, answers, raw=None):
        with self.api.domain.transaction() as db:
            return ReaderReviews(self.store, self.api.domain).attach(db, app, answers, answers,
                self.job, review_id, self.f.raw if raw is None else raw)

    def test_saved_partial_review_survives_raw_newline_without_rewriting_history(self):
        app, _, _, _, _, _ = self.original()
        self.assertEqual(len(app['answers']), 1)
        self.assertEqual(summary(app)['status'], 'reviewed')
        self.assertFalse(app['writing_quality']['ready_to_use'])
        self.store.update('applications', app['id'], questions=self.formatted())
        before = self.snapshot()
        updated = self.store.get('applications', app['id'])
        for store in (None, self.store):
            with self.subTest(store_available=store is not None):
                self.assertEqual(summary(updated, store=store)['status'], 'reviewed')
        self.assertEqual(self.snapshot(), before)

    def test_saved_legacy_hash_is_verified_from_original_review_after_formatting(self):
        app, identifier, _, _, _, _ = self.original(legacy=True)
        original = copy.deepcopy(app)
        self.assertEqual(summary(app)['status'], 'reviewed')
        self.assertEqual(summary(app, store=self.store)['status'], 'reviewed')
        app['questions'] = self.formatted()
        app['answers'][0]['question'] = '  ' + app['answers'][0]['question'].replace(' 목적과', '\n목적과') + '  '
        before = self.snapshot()
        self.assertEqual(summary(app, store=self.store)['status'], 'reviewed')
        # A hash alone cannot reconstruct the old formatting without its source record.
        self.assertEqual(summary(app)['status'], 'stale')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.store.get('applications', app['id']), original)
        self.assertEqual(self.store.get('application_reader_reviews', identifier)['answers'], original['answers'])

    def test_legacy_fallback_does_not_trust_missing_wrong_or_unfinished_review(self):
        app, identifier, _, _, _, _ = self.original(legacy=True)
        app['questions'] = self.formatted()
        row = self.store.get('application_reader_reviews', identifier)
        variants = [dict(status='prepared'), dict(job_id='different-job'), dict(role='다른 직무'),
                    dict(answers=[dict(row['answers'][0], text=row['answers'][0]['text'] + '\n')]),
                    dict(answers=[dict(row['answers'][0], question='다른 문항')]),
                    dict(limits=dict(row['limits'], **{'1': dict(row['limits']['1'], unit='bytes')})),
                    dict(question_texts={'1': '목적 대신 성과를 설명하세요. (300자 이내)'})]
        for fields in variants:
            with self.subTest(fields=fields):
                self.store.put('application_reader_reviews', dict(row, **fields))
                before = self.snapshot()
                self.assertEqual(summary(app, store=self.store)['status'], 'stale')
                self.assertEqual(self.snapshot(), before)
        self.store.put('application_reader_reviews', row)
        self.assertEqual(summary(app, store=self.store)['status'], 'reviewed')
        for coverage in (dict(app['reader_review_by_question']['1'], answer_hash='unverified'),
                         dict(app['reader_review_by_question']['1'], review_id='missing')):
            with self.subTest(coverage=coverage):
                altered = dict(app, reader_review_by_question={'1': coverage})
                self.assertEqual(summary(altered, store=self.store)['status'], 'stale')

    def test_existing_review_attaches_after_title_and_form_formatting(self):
        app, identifier, _, _, _, _ = self.original()
        answers = [dict(app['answers'][0], question=' \t' +
            app['answers'][0]['question'].replace(' 목적과', '\n목적과') + ' (300 자 이내)  ')]
        self.f.raw = self.formatted().replace('(300자 이내)', '(300 자 이내)')
        row = self.store.get('application_reader_reviews', identifier)
        self.f.questions[0]['question'] = answers[0]['question']
        ctx, plan, evidence = self.f.plan(self.request(), app['id'])
        content = self.f.review(plan, evidence, answers, rid=self.request())
        saved = self.f.save(self.request(), ctx, plan, content, answers,
            application_id=app['id'], revision=app['revision'], reader_review_id=identifier)
        self.assertEqual(saved['reader_review']['status'], 'reviewed')
        self.assertEqual(self.store.get('applications', app['id'])['answers'], answers)
        self.assertEqual(self.store.get('application_reader_reviews', identifier), row)

    def test_formatted_continuation_tracks_latest_findings_and_cannot_reset_budget(self):
        app, identifier, ctx, plan, content, _ = self.original(legacy=True, bound=True)
        self.f.raw = self.formatted()
        answers = [dict(app['answers'][0], question=app['answers'][0]['question'].replace(' 목적과', '\n목적과'))]
        child = self.prepare(answers, parent_review_id=identifier, writing_plan_id=plan)
        self.assertEqual(child['round'], 2)
        row = self.store.get('application_reader_reviews', child['review_id'])
        self.assertEqual(row['revisions'], 0)
        self.assertEqual(row['answers'], answers)
        self.assertEqual(summary(dict(app, questions=self.f.raw), store=self.store)['status'], 'reviewed')
        issue = dict(number=1, quote='API와 테스트', category='unclear_role',
                     reason='합성 검토의 역할 확인 요청입니다.', suggestion='담당 범위를 확인하세요.')
        receipt = self.record(child['review_id'], [issue])
        self.assertEqual(receipt['remaining_reviews'], 0)
        before = self.snapshot()
        result = summary(dict(app, questions=self.f.raw), store=self.store)
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['questions'][0]['latest_review_id'], child['review_id'])
        self.assertEqual(result['issues'], [issue])
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(ConflictError):
            self.attach(app, identifier, app['answers'])
        replay_id = self.store.get('application_reader_reviews', identifier)
        self.assertEqual(replay_id['answers'], app['answers'])
        for parent in (identifier, child['review_id']):
            with self.subTest(parent=parent):
                with self.assertRaises((ValueError, ConflictError)):
                    self.prepare(answers, parent_review_id=parent, writing_plan_id=plan)
        with self.assertRaises(ConflictError):
            self.prepare(answers, writing_plan_id=plan)
        self.f.questions[0]['question'] = answers[0]['question']
        ctx, plan, evidence = self.f.plan(self.request(), app['id'])
        content = self.f.review(plan, evidence, answers, rid=self.request())
        saved = self.f.save(self.request(), ctx, plan, content, answers,
            application_id=app['id'], revision=app['revision'], reader_review_id=child['review_id'])
        self.assertEqual(saved['reader_review']['status'], 'needs_confirmation')

    def test_completed_formatted_descendant_is_reported_by_ancestor_record_replay(self):
        app, identifier, _, _, _, _ = self.original(record_request_id='reader-flexible-record')
        self.f.raw = self.formatted()
        child = self.prepare(parent_review_id=identifier)
        self.record(child['review_id'])
        before = self.snapshot()
        replay = self.record(identifier, request_id='reader-flexible-record')
        self.assertEqual(replay['status'], 'stale')
        self.assertEqual(replay['latest_review_id'], child['review_id'])
        self.assertEqual(replay['remaining_reviews'], 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(summary(app, store=self.store)['questions'][0]['latest_review_id'], child['review_id'])

    def test_adding_missing_answer_reuses_legacy_coverage_for_unchanged_question(self):
        app, _, _, _, _, _ = self.original(legacy=True)
        coverage = copy.deepcopy(app['reader_review_by_question']['1'])
        version = self.store.get('application_versions', self.store.list('application_versions')[0]['id'])
        self.f.raw = self.formatted()
        answers = self.f.answers[1:]
        ctx, plan, evidence = self.f.plan(self.request(), app['id'])
        content = self.f.review(plan, evidence, answers, rid=self.request())
        reader = self.f.reader(answers, rid=self.request())
        saved = self.f.save(self.request(), ctx, plan, content, answers,
            application_id=app['id'], revision=app['revision'], reader_review_id=reader)
        final = self.store.get('applications', app['id'])
        self.assertEqual(final['reader_review_by_question']['1'], coverage)
        self.assertEqual(final['answers'], self.f.answers)
        self.assertEqual([q['status'] for q in saved['reader_review']['questions']], ['reviewed', 'reviewed'])
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        self.assertEqual(self.store.get('application_versions', version['id']), version)

    def test_real_question_and_constraint_changes_still_invalidate_without_consuming_child(self):
        app, identifier, _, _, _, _ = self.original(legacy=True)
        title = app['answers'][0]
        cases = [([dict(title, question='프로젝트의 성과를 설명하세요.')], self.f.raw),
                 (app['answers'], self.f.raw.replace('목적과', '성과와')),
                 (app['answers'], self.f.raw.replace('300자', '301자')),
                 (app['answers'], self.f.raw.replace('300자', '300바이트')),
                 (app['answers'], self.f.raw.replace('300자 이내', '300자 이내 공백 제외')),
                 (app['answers'], self.f.raw.replace('300자 이내', '최소 100자, 최대 300자'))]
        original_raw = self.f.raw
        before = self.snapshot()
        for answers, raw in cases:
            with self.subTest(answers=answers, raw=raw):
                candidate = dict(app, questions=raw, answers=answers)
                self.assertEqual(summary(candidate, store=self.store)['status'], 'stale')
                with self.assertRaises(ValueError):
                    self.attach(app, identifier, answers, raw)
                self.f.raw = raw
                with self.assertRaises(ValueError):
                    self.prepare(answers, parent_review_id=identifier)
                self.assertEqual(self.snapshot(), before)
        self.f.raw = original_raw
        self.assertEqual(self.prepare(parent_review_id=identifier)['round'], 2)

    def test_answer_body_whitespace_is_an_exact_revision_and_not_a_matching_descendant(self):
        app, identifier, _, _, _, _ = self.original(legacy=True)
        self.f.raw = self.formatted()
        answers = [dict(app['answers'][0], text=app['answers'][0]['text'] + '\n')]
        self.assertEqual(summary(dict(app, answers=answers), store=self.store)['status'], 'stale')
        with self.assertRaises(ValueError):
            self.attach(app, identifier, answers)
        child = self.prepare(answers, parent_review_id=identifier)
        self.assertEqual(self.store.get('application_reader_reviews', child['review_id'])['revisions'], 1)
        self.record(child['review_id'])
        result = summary(dict(app, questions=self.f.raw), store=self.store)
        self.assertEqual(result['status'], 'reviewed')
        self.assertNotIn('latest_review_id', result['questions'][0])
        self.assertEqual(self.attach(app, child['review_id'], answers)['reader_review']['status'], 'reviewed')

    def test_role_change_still_stales_coverage_and_rejects_attach_and_continuation(self):
        app, identifier, _, _, _, _ = self.original(legacy=True)
        self.assertEqual(summary(app, role='다른 직무', store=self.store)['status'], 'stale')
        self.job = self.store.update('jobs', self.job['id'], title='다른 직무')
        with self.assertRaises(ValueError):
            self.attach(app, identifier, app['answers'])
        with self.assertRaises(ValueError):
            self.prepare(parent_review_id=identifier)

    def test_child_limit_changes_are_bound_but_formatting_keeps_current_and_legacy_reviews(self):
        self.f.raw = ('1. 협업 경험\n  1) 당시 상황 (200자 이내)\n'
                      '  2) 본인 행동 (500자 이내)\n이 문항의 전체 답변은 1000자 이내.')
        answers = [dict(number=1, question='협업 경험', text='1) 상황 설명\n2) 직접 한 행동 설명')]
        prepared = self.prepare(answers)
        identifier = prepared['review_id']
        self.record(identifier)
        attached = self.attach({}, identifier, answers)
        original_raw = self.f.raw
        base = dict(job_id=self.job['id'], title=self.job['title'], questions=original_raw,
                    answers=answers, **attached)
        snapshot = self.snapshot()
        for legacy in (False, True):
            app = copy.deepcopy(base)
            if legacy:
                app['reader_review_by_question']['1']['answer_hash'] = legacy_hash(
                    answers[0], self.job['title'], limits_for(answers, original_raw)['1'],
                    question_texts_for(answers, original_raw)['1'])
            self.assertEqual(summary(app, store=self.store)['status'], 'reviewed')
            formatted = original_raw.replace('200자', '200 자').replace('협업 경험', '협업\n경험')
            self.assertEqual(summary(dict(app, questions=formatted), store=self.store)['status'], 'reviewed')
            self.assertEqual(self.attach(app, identifier, answers, formatted)['reader_review']['status'], 'reviewed')
            for raw in (original_raw.replace('200자', '201자'),
                        original_raw.replace('200자', '200바이트'),
                        original_raw.replace('200자 이내', '200자 이내 공백 제외'),
                        original_raw.replace('(200자 이내)', ''),
                        original_raw.replace('200자', '500자').replace('본인 행동 (500자', '본인 행동 (200자')):
                with self.subTest(legacy=legacy, raw=raw):
                    self.assertEqual(summary(dict(app, questions=raw), store=self.store)['status'], 'stale')
                    with self.assertRaises(ValueError):
                        self.attach(app, identifier, answers, raw)
                    self.f.raw = raw
                    with self.assertRaises(ValueError):
                        self.prepare(answers, parent_review_id=identifier)
                    self.assertEqual(self.snapshot(), snapshot)
        self.f.raw = original_raw
        self.assertEqual(self.prepare(answers, parent_review_id=identifier)['round'], 2)


if __name__ == '__main__':
    unittest.main()
