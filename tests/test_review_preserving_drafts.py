"""Per-question attachment and title-format regressions; synthetic temporary DBs only."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_reader_review_audit as reader_fixture
import test_writing_audit as writing_fixture
from interviews import ConflictError
from reader_review import summary as reader_summary
from writing import Writing


def exact_hash(value):
    """Persisted pre-normalization hash, independent of the production helper."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


class ReaderAttachmentPreservingDraftsTests(unittest.TestCase):
    def setUp(self):
        self.f = reader_fixture.ReaderReviewAuditTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_original_q2_can_attach_after_q1_successor_without_overwriting_q1_findings(self):
        f = self.f
        first, child, saved = f.chain(child_answers=f.answers[:1])
        newer = f.save(child['review_id'], answers=f.answers[:1],
                       application_id=saved['application_id'], revision=f.app(saved)['revision'])
        before = f.app(newer)
        result = f.save(first['review_id'], answers=f.answers[1:],
                        application_id=before['id'], revision=before['revision'])
        after = f.app(result)
        self.assertEqual(after['answers'], before['answers'])
        self.assertEqual(after['reader_review_by_question']['1'], before['reader_review_by_question']['1'])
        self.assertEqual(after['reader_review_by_question']['1']['review_id'], child['review_id'])
        self.assertEqual(after['reader_review_by_question']['2'], before['reader_review_by_question']['2'])
        self.assertEqual(result['reader_review']['issues'], [f.issue()])
        self.assertEqual([q['status'] for q in result['reader_review']['questions']],
                         ['needs_confirmation', 'reviewed'])
        snapshot = f.snapshot()
        with self.assertRaises(ConflictError) as rejected:
            f.save(first['review_id'], answers=f.answers[:1],
                   application_id=after['id'], revision=after['revision'])
        self.assertEqual(rejected.exception.current_state['latest_review_id'], child['review_id'])
        self.assertEqual(f.snapshot(), snapshot)

    def test_combined_review_can_save_only_q2_before_q1_is_saved(self):
        f = self.f
        first = f.prepare()
        f.record(first)
        result = f.save(first['review_id'], answers=f.answers[1:])
        app = f.app(result)
        self.assertEqual(app['answers'], f.answers[1:])
        self.assertEqual(set(app['reader_review_by_question']), {'2'})
        self.assertEqual(result['reader_review']['status'], 'reviewed')

    def test_q2_attachment_preserves_changed_unreviewed_q1(self):
        f = self.f
        first = f.prepare()
        f.record(first)
        saved = f.save(first['review_id'])
        changed = [dict(f.answers[0], text=f.answers[0]['text'] + '\n')]
        draft = f.save(answers=changed, application_id=saved['application_id'], revision=1)
        before = f.app(draft)
        result = f.save(first['review_id'], answers=f.answers[1:],
                        application_id=before['id'], revision=before['revision'])
        app = f.app(result)
        self.assertEqual(app['answers'], changed + f.answers[1:])
        self.assertEqual(app['reader_review_by_question']['1'], before['reader_review_by_question']['1'])
        self.assertEqual([q['status'] for q in result['reader_review']['questions']], ['stale', 'reviewed'])

    def test_pending_q1_child_does_not_block_q2_or_replace_its_review(self):
        f = self.f
        first, child, saved = f.chain(child_answers=f.answers[:1], complete=False)
        before = f.app(saved)
        result = f.save(first['review_id'], answers=f.answers[1:],
                        application_id=before['id'], revision=before['revision'])
        self.assertEqual(f.app(result)['reader_review_by_question'], before['reader_review_by_question'])
        snapshot = f.snapshot()
        with self.assertRaisesRegex(ValueError, '먼저 완료'):
            f.save(child['review_id'], answers=f.answers[:1],
                   application_id=before['id'], revision=f.app(result)['revision'])
        self.assertEqual(f.snapshot(), snapshot)

    def test_incoming_body_question_limits_and_role_still_require_matching_review(self):
        f = self.f
        first = f.prepare()
        f.record(first)
        saved = f.save(first['review_id'])
        original_questions = f.questions
        for answer, raw in (
                (dict(f.answers[1], text=f.answers[1]['text'] + '\n'), original_questions),
                (dict(f.answers[1], question='앞으로의 계획'), original_questions),
                (f.answers[1], original_questions.replace('확인한 결과', '앞으로의 계획')),
                (f.answers[1], original_questions.replace('500자', '501자')),
                (f.answers[1], original_questions.replace('500자', '500바이트'))):
            with self.subTest(answer=answer, raw=raw):
                f.questions = raw
                snapshot = f.snapshot()
                with self.assertRaises((ValueError, ConflictError)):
                    f.save(first['review_id'], answers=[answer], application_id=saved['application_id'], revision=1)
                self.assertEqual(f.snapshot(), snapshot)
        f.questions = original_questions
        f.store.update('jobs', f.job['id'], title='다른 직무')
        self.assertEqual(reader_summary(f.app(saved), role='다른 직무', store=f.store)['status'], 'stale')
        with self.assertRaises(ValueError):
            f.save(first['review_id'], answers=f.answers[1:], application_id=saved['application_id'], revision=1)


class WritingTitlePreservingDraftsTests(unittest.TestCase):
    def setUp(self):
        self.f = writing_fixture.WritingAuditTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def formatted(self):
        answers = copy.deepcopy(self.f.answers)
        answers[0]['question'] = answers[0]['question'].replace('직접  한', '직접 한').replace('직접 한', '직접\n한')
        return answers

    def snapshot(self):
        return self.f.store.snapshot(('applications', 'application_versions', 'writing_plans',
                                     'writing_content_reviews', 'application_reader_reviews', 'interview_mutations'))

    def test_save_same_raw_form_with_title_newline_keeps_both_reviews_and_exact_bodies(self):
        f = self.f
        plan, content = f.complete()
        reader = f.reader()
        saved = f.save(plan, content, reader_review_id=reader)
        history = f.store.snapshot(('writing_plans', 'writing_content_reviews', 'application_reader_reviews'))
        formatted = self.formatted()
        result = f.save(plan, content, answers=formatted, reader_review_id=reader,
                        application_id=saved['application_id'], revision=1)
        app = f.store.get('applications', result['application_id'])
        self.assertEqual(app['answers'], formatted)
        self.assertTrue(result['writing_quality']['ready_to_use'])
        self.assertEqual([q['status'] for q in result['writing_quality']['questions']], ['ready', 'ready'])
        self.assertEqual(f.store.snapshot(tuple(history)), history)

    def test_legacy_answer_hashes_survive_title_only_formatting_without_rewriting_rows(self):
        f = self.f
        # The old title must differ from its canonical title; otherwise its
        # legacy digest also happens to be a current digest, bypassing fallback.
        for question in (f.questions[0], f.answers[0]):
            question['question'] = question['question'].replace('직접 한', '직접  한')
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        for answer in f.answers:
            app['writing_quality_by_question'][str(answer['number'])]['answer_hash'] = exact_hash(answer)
        app['answers'] = self.formatted()
        original = copy.deepcopy(app)
        history = self.snapshot()
        writer = Writing(f.store, f.career)
        self.assertEqual(writer.summary(app)['status'], 'ready')
        self.assertTrue(writer.details(app)['1']['claims'])
        self.assertEqual(app, original)
        self.assertEqual(self.snapshot(), history)

    def test_new_root_accepts_title_formatting_and_overlap_still_uses_existing_budget(self):
        f = self.f
        plan = f.plan()
        formatted = self.formatted()
        prepared = f.prepare(plan, formatted)
        result = f.record(plan, prepared, answers=formatted)
        self.assertEqual(result['status'], 'ready')
        row = f.store.get('writing_content_reviews', result['content_review_id'])
        self.assertEqual(row['answers'], formatted)
        self.assertEqual(row['answers_hash'], exact_hash(formatted))
        self.assertEqual(result['writing_quality_by_question']['1']['answer_hash'], exact_hash(f.answers[0]))
        snapshot = self.snapshot()
        with self.assertRaises(ConflictError):
            f.prepare(plan)
        self.assertEqual(self.snapshot(), snapshot)

    def test_record_title_formatting_keeps_original_prepared_answers_and_hash(self):
        f = self.f
        plan = f.plan()
        prepared = f.prepare(plan)
        original = f.store.get('writing_content_reviews', prepared['review_id'])
        result = f.record(plan, prepared, answers=self.formatted())
        row = f.store.get('writing_content_reviews', prepared['review_id'])
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(row['answers'], original['answers'])
        self.assertEqual(row['answers_hash'], original['answers_hash'])

    def test_formatted_child_supersedes_original_title_but_pending_child_does_not(self):
        f = self.f
        plan, first = f.complete()
        saved = f.save(plan, first)
        app = f.store.get('applications', saved['application_id'])
        child = f.prepare(plan, self.formatted(), parent_review_id=first['content_review_id'])
        self.assertEqual(Writing(f.store, f.career).summary(app)['status'], 'ready')
        report = f.report()
        f.check(report, 'role_boundary').update(status='revise', reason='후속 합성 검토에서 역할 범위를 확인한다.')
        second = f.record(plan, child, report, self.formatted(), parent_review_id=first['content_review_id'])
        self.assertEqual(Writing(f.store, f.career).summary(app)['status'], 'stale')
        with self.assertRaises(ConflictError):
            f.save(plan, first, application_id=app['id'], revision=1)
        result = f.save(plan, second, application_id=app['id'], revision=1)
        self.assertEqual(result['writing_quality']['status'], 'needs_confirmation')
        self.assertEqual(f.store.get('applications', app['id'])['answers'], f.answers)

    def test_meaning_and_byte_exact_body_changes_still_stale_only_changed_question(self):
        f = self.f
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        for changed in (dict(f.answers[0], question='본인이 직접 하지 않은 일을 설명하세요.'),
                        dict(f.answers[0], question=f.answers[0]['question'] + ' (팀성과 제외)'),
                        dict(f.answers[0], text=f.answers[0]['text'] + '\n')):
            with self.subTest(changed=changed):
                derived = dict(app, answers=[changed, f.answers[1]])
                self.assertEqual([q['status'] for q in Writing(f.store, f.career).summary(derived)['questions']],
                                 ['stale', 'ready'])
                snapshot = self.snapshot()
                with self.assertRaises((ValueError, ConflictError)):
                    f.save(plan, content, answers=derived['answers'], application_id=app['id'], revision=1)
                self.assertEqual(self.snapshot(), snapshot)

    def test_legacy_hash_does_not_authenticate_forged_coverage_or_changed_body(self):
        f = self.f
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        for digest in ('unverified', exact_hash(dict(f.answers[0], text=f.answers[0]['text'] + '\n'))):
            derived = copy.deepcopy(app)
            derived['answers'] = self.formatted()
            derived['writing_quality_by_question']['1']['answer_hash'] = digest
            self.assertEqual(Writing(f.store, f.career).summary(derived)['questions'][0]['status'], 'stale')
        f.store.update('writing_content_reviews', content['content_review_id'],
                       answers=[dict(f.answers[0], text=f.answers[0]['text'] + '\n'), f.answers[1]])
        snapshot = self.snapshot()
        with self.assertRaises(ConflictError):
            f.save(plan, content, answers=self.formatted(), application_id=app['id'], revision=1)
        self.assertEqual(self.snapshot(), snapshot)

    def test_recognized_length_formatting_keeps_bound_but_actual_limit_change_does_not(self):
        f = self.f
        f.questions[0].update(limit=500, unit='with_spaces')
        plan, content = f.complete()
        raw = f.raw_questions().replace(f.questions[0]['question'], f.questions[0]['question'] + ' (500자 이내)')
        saved = f.save(plan, content, questions=raw)
        answers = self.formatted()
        answers[0]['question'] += ' (500 자 이내)'
        result = f.save(plan, content, answers=answers, questions=raw,
                        application_id=saved['application_id'], revision=1)
        self.assertEqual(result['writing_quality']['status'], 'ready')
        app = f.store.get('applications', result['application_id'])
        for raw_changed in (raw.replace('500자', '501자'), raw.replace('500자', '500바이트')):
            with self.subTest(raw=raw_changed):
                derived = dict(app, questions=raw_changed)
                self.assertEqual(Writing(f.store, f.career).summary(derived)['questions'][0]['status'], 'stale')

    def test_revoked_source_still_stales_formatted_answer(self):
        f = self.f
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        f.store.update('memories', f.memories[0]['id'], scope='personal')
        derived = dict(app, answers=self.formatted())
        writer = Writing(f.store, f.career)
        self.assertEqual([q['status'] for q in writer.summary(derived)['questions']], ['stale', 'ready'])
        self.assertEqual(writer.details(derived)['1']['claims'], [])
        snapshot = self.snapshot()
        with self.assertRaises(ConflictError):
            f.save(plan, content, answers=self.formatted(), application_id=app['id'], revision=1)
        self.assertEqual(self.snapshot(), snapshot)

    def test_replanning_title_formatting_preserves_original_question_fingerprint(self):
        f = self.f
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        f.questions[0]['question'] = self.formatted()[0]['question']
        new_plan = f.plan()
        original = copy.deepcopy(app)
        self.assertEqual(Writing(f.store, f.career).summary(dict(app, writing_plan_id=new_plan))['status'], 'ready')
        self.assertEqual(app, original)

    def test_recovery_of_legacy_stale_entry_uses_original_hash_and_exact_body(self):
        f = self.f
        for question in (f.questions[0], f.answers[0]):
            question['question'] = question['question'].replace('직접 한', '직접  한')
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        entry = app['writing_quality_by_question']['1']
        entry.update(status='stale', answer_hash=exact_hash(f.answers[0]), claims=[], episodes=[],
                     issues=[], quality_checks=[], context_notes=[], coverage=[])
        app['answers'] = self.formatted()
        original = copy.deepcopy(app)
        snapshot = self.snapshot()
        writer = Writing(f.store, f.career)
        self.assertEqual(writer.summary(app)['questions'][0]['status'], 'ready')
        self.assertTrue(writer.details(app)['1']['claims'])
        app['answers'][0]['text'] += '\n'
        self.assertEqual(Writing(f.store, f.career).summary(app)['questions'][0]['status'], 'stale')
        app['answers'][0]['text'] = original['answers'][0]['text']
        self.assertEqual(app, original)
        self.assertEqual(self.snapshot(), snapshot)

    def test_child_limits_are_semantic_in_title_form_and_followup_after_normalization(self):
        f = self.f
        f.questions[0]['question'] += '\n  1) 당시 상황 (200자 이내)\n  2) 본인 행동 (500자 이내)'
        f.answers[0]['question'] = f.questions[0]['question']
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        formatted_raw = f.raw_questions().replace('200자', '200 자')
        self.assertNotEqual(Writing(f.store, f.career).summary(dict(app, questions=formatted_raw))['questions'][0]['status'], 'stale')
        for changed in ('201자', '200바이트'):
            with self.subTest(changed=changed):
                answers = copy.deepcopy(f.answers)
                answers[0]['question'] = answers[0]['question'].replace('200자', changed)
                self.assertEqual(Writing(f.store, f.career).summary(dict(app, answers=answers))['questions'][0]['status'], 'stale')
                self.assertEqual(Writing(f.store, f.career).summary(dict(app, questions=f.raw_questions().replace('200자', changed)))['questions'][0]['status'], 'stale')
                snapshot = self.snapshot()
                with self.assertRaises((ValueError, ConflictError)):
                    f.prepare(plan, answers, parent_review_id=content['content_review_id'])
                self.assertEqual(self.snapshot(), snapshot)

    def test_changed_title_limit_cannot_be_hidden_as_formatting(self):
        f = self.f
        f.questions[0].update(limit=500, unit='with_spaces')
        plan, content = f.complete()
        saved = f.save(plan, content)
        app = f.store.get('applications', saved['application_id'])
        for annotation in ('(501자 이내)', '(500바이트 이내)'):
            with self.subTest(annotation=annotation):
                answers = self.formatted()
                answers[0]['question'] += ' ' + annotation
                self.assertEqual(Writing(f.store, f.career).summary(dict(app, answers=answers))['questions'][0]['status'], 'stale')
                snapshot = self.snapshot()
                with self.assertRaises((ValueError, ConflictError)):
                    f.save(plan, content, answers=answers, application_id=app['id'], revision=1)
                self.assertEqual(self.snapshot(), snapshot)

    def content_chain(self, changed_body=False, complete=True):
        f = self.f
        draft = f.career.application_save(request_id=f.request(), job_id=f.job['id'],
            answers=f.answers, questions=f.raw_questions())
        f.context = f.career.context(application_id=draft['application_id'])
        plan, first = f.complete()
        saved = f.save(plan, first, application_id=draft['application_id'], revision=1)
        selected = copy.deepcopy(f.answers[:1])
        if changed_body:
            selected[0]['text'] += '\n'
        child = f.prepare(plan, selected, parent_review_id=first['content_review_id'])
        if complete:
            report = f.report(selected)
            f.check(report, 'role_boundary').update(status='revise', reason='후속 합성 검토에서 Q1의 역할 범위를 확인한다.')
            child = f.record(plan, child, report, selected, parent_review_id=first['content_review_id'])
            saved = f.save(plan, child, answers=selected, application_id=saved['application_id'], revision=2)
        return plan, first, child, saved

    def test_content_q2_can_attach_original_review_preserving_newest_q1_and_its_issues(self):
        f = self.f
        plan, first, child, saved = self.content_chain()
        before = f.store.get('applications', saved['application_id'])
        result = f.save(plan, first, answers=f.answers[1:],
                        application_id=before['id'], revision=before['revision'])
        after = f.store.get('applications', before['id'])
        self.assertEqual(after['answers'], before['answers'])
        self.assertEqual(after['writing_quality_by_question'], before['writing_quality_by_question'])
        self.assertEqual(after['writing_quality_by_question']['1']['content_review_id'], child['content_review_id'])
        self.assertTrue(after['writing_quality_by_question']['1']['issues'])
        self.assertEqual([q['status'] for q in result['writing_quality']['questions']], ['needs_confirmation', 'ready'])
        snapshot = self.snapshot()
        with self.assertRaises(ConflictError):
            f.save(plan, first, answers=f.answers[:1], application_id=before['id'], revision=after['revision'])
        self.assertEqual(self.snapshot(), snapshot)

    def test_content_q2_can_attach_original_review_after_q1_body_revision(self):
        f = self.f
        plan, first, child, saved = self.content_chain(changed_body=True)
        before = f.store.get('applications', saved['application_id'])
        result = f.save(plan, first, answers=f.answers[1:],
                        application_id=before['id'], revision=before['revision'])
        after = f.store.get('applications', result['application_id'])
        self.assertEqual(after['answers'], before['answers'])
        self.assertTrue(after['answers'][0]['text'].endswith('\n'))
        self.assertEqual(after['writing_quality_by_question'], before['writing_quality_by_question'])
        self.assertEqual(after['writing_quality_by_question']['1']['content_review_id'], child['content_review_id'])

    def test_pending_content_child_does_not_block_original_q2(self):
        f = self.f
        plan, first, child, saved = self.content_chain(complete=False)
        before = f.store.get('applications', saved['application_id'])
        result = f.save(plan, first, answers=f.answers[1:],
                        application_id=before['id'], revision=before['revision'])
        self.assertEqual(result['writing_quality']['status'], 'ready')
        self.assertEqual(f.store.get('applications', before['id'])['writing_quality_by_question'], before['writing_quality_by_question'])
        snapshot = self.snapshot()
        with self.assertRaises(ConflictError):
            f.save(plan, child, answers=f.answers[:1], application_id=before['id'], revision=before['revision'] + 1)
        self.assertEqual(self.snapshot(), snapshot)


if __name__ == '__main__':
    unittest.main()
