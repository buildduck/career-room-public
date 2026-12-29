"""Synthetic review-input races and source boundaries, through actual local tools.

Semantic judgments are declared fixtures, not a model quality benchmark.
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import test_writing_flow as fixtures
from experience_catalog import ExperienceCatalog
from interviews import ConflictError
from writing import Writing


class WritingEdgeCaseTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.WritingFlowTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        ctx, plan, eid = self.f.plan()
        review = self.f.review(plan, eid, self.f.answers)
        self.template = copy.deepcopy(self.f.store.get('writing_content_reviews', review)['review'])
        self.first = self.f.save('initial', ctx, plan, review, reader_review_id=self.f.reader(self.f.answers))
        self.appid = self.first['application_id']
        self.counter = 0
        self.prepare_ids = {}

    def request(self):
        self.counter += 1
        return 'edge-' + str(self.counter)

    def prepare_partial(self, application_id=None):
        ctx, plan, eid = self.f.plan(self.request(), application_id or self.appid)
        answers = copy.deepcopy(self.f.answers[1:])
        prepare_id = self.request()
        prepared = self.f.api.content_review(action='prepare', request_id=prepare_id,
            writing_plan_id=plan, answers=answers)
        self.prepare_ids[prepared['review_id']] = prepare_id
        return ctx, plan, eid, answers, prepared

    def report(self, eid, answers, claim_type='personal'):
        result = copy.deepcopy(self.template)
        bodies = {a['number']: a['text'] for a in answers}
        for key in ('claims', 'coverage', 'quality_checks'):
            result[key] = [r for r in result[key] if r['number'] in bodies]
        for claim in result['claims']:
            claim.update(quote=bodies[claim['number']], claim_type=claim_type,
                         refs=[dict(evidence_id=eid, quote=self.f.source)])
        for q in result['coverage']:
            for requirement in q['requirements']:
                requirement['quote'] = bodies[q['number']]
        for q in result['quality_checks']:
            for check in q['checks']:
                if check['quote']:
                    check['quote'] = bodies[q['number']]
        return result

    def record(self, plan, eid, answers, prepared, request_id=None, report=None):
        return self.f.api.content_review(action='record', request_id=request_id or self.request(),
            writing_plan_id=plan, answers=answers, review_id=prepared['review_id'],
            review=self.report(eid, answers) if report is None else report)

    def change_other(self, text=None):
        answer = dict(self.f.answers[0], text=text or '공간 예약 서비스에서 중복 요청을 재현하고 예약 저장 순서를 수정했습니다.')
        return self.f.api.application_save(self.request(), self.f.job['id'], [answer],
            application_id=self.appid, revision=self.f.store.get('applications', self.appid)['revision'],
            questions=self.f.raw, evidence_refs=[])

    def test_comparison_change_before_record_does_not_complete_old_judgment(self):
        _, plan, eid, answers, prepared = self.prepare_partial()
        original = copy.deepcopy(self.f.store.get('writing_content_reviews', prepared['review_id']))
        self.change_other()
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.record(plan, eid, answers, prepared)
        self.assertEqual(self.f.store.get('writing_content_reviews', prepared['review_id']), original)
        self.assertEqual(self.f.store.get('applications', self.appid)['answers'][1], self.f.answers[1])

    def test_comparison_change_after_record_blocks_attachment_and_keeps_versions(self):
        ctx, plan, eid, answers, prepared = self.prepare_partial()
        review = self.record(plan, eid, answers, prepared)['content_review_id']
        submitted = self.f.api.submitted_version(self.appid, self.request())
        frozen = copy.deepcopy(self.f.store.get('application_versions', submitted['id']))
        self.change_other()
        current = copy.deepcopy(self.f.store.get('applications', self.appid))
        versions = self.f.store.list('application_versions')
        original_file = Path(current['output_path']).read_bytes()
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.f.save('stale-attachment', ctx, plan, review, answers,
                application_id=self.appid, revision=current['revision'], evidence_refs=[])
        self.assertEqual(self.f.store.get('applications', self.appid), current)
        self.assertEqual(self.f.store.list('application_versions'), versions)
        self.assertEqual(Path(current['output_path']).read_bytes(), original_file)
        self.assertEqual(self.f.store.get('application_versions', submitted['id']), frozen)
        self.assertTrue(any(r['status'] == 'pending' and r['payload']['answers'] == answers
                            for r in self.f.store.list('career_inputs')))

    def test_prepare_and_record_replays_do_not_reopen_stale_packet(self):
        _, plan, eid, answers, prepared = self.prepare_partial()
        record_id = self.request()
        self.record(plan, eid, answers, prepared, record_id)
        self.change_other()
        prepare_id = self.prepare_ids[prepared['review_id']]
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.f.api.content_review(action='prepare', request_id=prepare_id, writing_plan_id=plan, answers=answers)
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.record(plan, eid, answers, prepared, record_id)

    def test_identical_other_body_revision_is_allowed_and_fresh_plan_recovers(self):
        ctx, plan, eid, answers, prepared = self.prepare_partial()
        self.change_other(self.f.answers[0]['text'])
        review = self.record(plan, eid, answers, prepared)['content_review_id']
        saved = self.f.save(self.request(), ctx, plan, review, answers,
            application_id=self.appid, revision=2, evidence_refs=[])
        self.assertEqual(saved['answers'][0]['text'], self.f.answers[0]['text'])
        self.assertEqual(saved['writing_quality_by_question']['2']['status'], 'ready')
        self.change_other()
        ctx, plan, eid, answers, prepared = self.prepare_partial()
        review = self.record(plan, eid, answers, prepared)['content_review_id']
        saved = self.f.save(self.request(), ctx, plan, review, answers,
            application_id=self.appid, revision=4, evidence_refs=[])
        self.assertEqual(saved['writing_quality_by_question']['2']['status'], 'ready')

    def test_relevant_feedback_changes_input_but_other_question_feedback_does_not(self):
        _, plan, eid, answers, prepared = self.prepare_partial()
        # Declared synthetic confirmed feedback rows, isolated from user data.
        row = self.f.store.create('writing_feedback', active=True, scope='question',
            application_id=self.appid, number=1, reason='다른 문항만의 선호', before='이전', after='이후')
        self.record(plan, eid, answers, prepared)
        _, plan, eid, answers, prepared = self.prepare_partial()
        self.f.store.update('writing_feedback', row['id'], scope='style')
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            self.record(plan, eid, answers, prepared)

    def test_partial_review_needs_this_application_comparison_not_job_only(self):
        ctx, plan, eid = self.f.plan(self.request())
        answers = self.f.answers[1:]
        review = self.f.review(plan, eid, answers, self.request())
        before = copy.deepcopy(self.f.store.get('applications', self.appid))
        with self.assertRaisesRegex(ConflictError, '특정 문항 수정'):
            self.f.save(self.request(), ctx, plan, review, answers,
                application_id=self.appid, revision=1, evidence_refs=[])
        self.assertEqual(self.f.store.get('applications', self.appid), before)

    def test_other_application_review_cannot_attach_even_for_same_job_and_text(self):
        other = self.f.api.application_save(self.request(), self.f.job['id'], self.f.answers, questions=self.f.raw)
        ctx, plan, eid, answers, prepared = self.prepare_partial(other['application_id'])
        review = self.record(plan, eid, answers, prepared)['content_review_id']
        with self.assertRaisesRegex(ConflictError, '다른 지원서'):
            self.f.save(self.request(), ctx, plan, review, answers,
                application_id=self.appid, revision=1, evidence_refs=[])

    def test_company_claim_cannot_be_supported_by_personal_material(self):
        for support in ('supported', 'partial'):
            ctx, plan, eid = self.f.plan(self.request())
            answers = [dict(self.f.answers[0], text='이 회사는 예약 오류 재현을 중시합니다.')]
            prepared = self.f.api.content_review(action='prepare', writing_plan_id=plan, answers=answers)
            report = self.report(eid, answers, 'company'); report['claims'][0]['support'] = support
            with self.assertRaisesRegex(ValueError, '개인 자료로 회사'):
                self.record(plan, eid, answers, prepared, report=report)
            self.assertEqual(self.f.store.get('writing_content_reviews', prepared['review_id'])['status'], 'prepared')

    def test_legacy_company_claim_is_flagged_read_only_not_kept_ready(self):
        # Simulate an already saved result accepted under the former contract.
        app = self.f.store.get('applications', self.appid)
        app['writing_quality_by_question']['1']['claims'][0]['claim_type'] = 'company'
        self.f.store.put('applications', app)
        before = self.f.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        writer = Writing(self.f.store, self.f.api)
        status = writer.summary(app)
        self.assertEqual([q['status'] for q in status['questions']], ['needs_confirmation', 'ready'])
        self.assertFalse(status['ready_to_use'])
        self.assertTrue(any('개인 자료로 회사' in i['reason'] for i in writer.details(app)['1']['issues']))
        self.assertEqual(self.f.store.snapshot(tuple(before)), before)

    def test_old_prepared_input_without_binding_is_preserved_for_fresh_review(self):
        _, plan, eid, answers, prepared = self.prepare_partial()
        row = self.f.store.get('writing_content_reviews', prepared['review_id'])
        row.pop('review_input_hash', None)
        self.f.store.put('writing_content_reviews', row)
        with self.assertRaisesRegex(ConflictError, '검토 입력을 확인할 수 없습니다'):
            self.record(plan, eid, answers, prepared)
        self.assertEqual(self.f.store.get('writing_content_reviews', prepared['review_id']), row)

    def test_company_claim_uses_actual_job_and_not_mixed_personal_refs(self):
        ctx, original, eid = self.f.plan(self.request())
        job_id, job_ev = next((k, v) for k, v in ctx['evidence_catalog'].items() if v['source_type'] == 'job')
        spec = copy.deepcopy(self.f.store.get('writing_plans', original)['spec'])
        company_ref = dict(evidence_id=job_id, quote=self.f.job['description'])
        spec['questions'][0]['company_refs'] = [company_ref]
        plan = self.f.api.writing_plan(action='record', request_id=self.request(), context_id=ctx['context_id'],
            questions=self.f.questions, spec=spec)['writing_plan_id']
        answers = [dict(self.f.answers[0], text='이 직무는 예약 API와 오류 재현 업무를 포함합니다.')]
        prepared = self.f.api.content_review(action='prepare', writing_plan_id=plan, answers=answers)
        report = self.report(eid, answers, 'company'); report['claims'][0]['refs'] = [company_ref]
        mixed = copy.deepcopy(report)
        mixed['claims'][0]['refs'].append(dict(evidence_id=eid, quote=self.f.source))
        with self.assertRaisesRegex(ValueError, '개인 자료로 회사'):
            self.record(plan, eid, answers, prepared, report=mixed)
        result = self.record(plan, eid, answers, prepared, report=report)
        self.assertEqual(result['status'], 'ready')

    def exclude_first_answer(self):
        memory = self.f.store.save_memory(dict(content=self.f.answers[0]['text'], kind='experience', scope='shared'))
        catalog = ExperienceCatalog(self.f.store); catalog.migrate()
        item = next(r for r in catalog.context()['items'] if memory['id'] in r['claim_ids'])
        catalog.mutate('update', catalog.list()['revision'], self.request(), id=item['id'],
                       changes=dict(use_for_applications=False))

    def test_partial_save_cannot_republish_excluded_untouched_answer(self):
        self.exclude_first_answer()
        before = self.f.store.snapshot(('applications', 'application_versions', 'representative_experiences'))
        with self.assertRaisesRegex(ValueError, '작성에서 제외'):
            self.f.api.application_save('excluded-retained', self.f.job['id'], self.f.answers[1:],
                application_id=self.appid, revision=1, questions=self.f.raw, evidence_refs=[])
        self.assertEqual(self.f.store.snapshot(tuple(before)), before)
        self.assertTrue(any(r['status'] == 'pending' and r['payload']['answers'] == self.f.answers[1:]
                            for r in self.f.store.list('career_inputs')))

    def test_excluded_other_answer_does_not_enter_new_reviewer_packet(self):
        self.exclude_first_answer()
        ctx, plan, eid = self.f.plan(self.request(), self.appid)
        before = self.f.store.list('writing_content_reviews')
        with self.assertRaisesRegex(ValueError, '작성에서 제외'):
            self.f.api.content_review(action='prepare', writing_plan_id=plan, answers=self.f.answers[1:])
        self.assertEqual(self.f.store.list('writing_content_reviews'), before)


if __name__ == '__main__':
    unittest.main()
