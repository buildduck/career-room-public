"""Synthetic partial-writing contracts; no model/network or real user records."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from backups import export_backup, restore_data
from career import Career
from interviews import ConflictError
from store import Store
from writing import Writing
from workspace import call_tool
import test_writing_audit as audit_fixtures
import test_writing_flow as flow_fixtures


class ProgressiveDraftTests(unittest.TestCase):
    def fixture(self, kind=audit_fixtures.WritingAuditTests):
        f = kind()
        f.setUp()
        self.addCleanup(f.doCleanups)
        return f

    def seed(self, f):
        first = f.career.application_save(request_id=f.request(), job_id=f.job['id'],
            answers=f.answers[:1], questions=f.raw_questions(), context_id=f.context['context_id'])
        ctx = f.career.context(application_id=first['application_id'])
        plan = f.plan(context=ctx)
        prep = f.prepare(plan, f.answers[:1])
        args = dict(action='record', request_id=f.request(), writing_plan_id=plan,
                    review_id=prep['review_id'], answers=f.answers[:1], review=f.report(f.answers[:1], ctx))
        review = f.career.content_review(**args)
        saved = f.save(plan, review, answers=f.answers[:1], application_id=first['application_id'],
                       revision=first['revision'], context_id=ctx['context_id'])
        return f.store.get('applications', saved['application_id']), ctx, plan, args, review

    def append(self, f, old, reviewed=True):
        ctx = f.career.context(application_id=old['id'])
        spec = f.spec(ctx)
        spec['questions'] = spec['questions'][1:]
        plan = f.writer.call_plan(action='record', request_id=f.request(), context_id=ctx['context_id'],
                                 questions=f.questions[1:], spec=spec)['writing_plan_id']
        review = f.record(plan, f.prepare(plan, f.answers[1:]), f.report(f.answers[1:], ctx), f.answers[1:]) if reviewed else {}
        args = dict(request_id=f.request(), job_id=f.job['id'], answers=f.answers[1:],
                    application_id=old['id'], revision=old['revision'], context_id=ctx['context_id'],
                    questions=f.raw_questions(), writing_plan_id=plan)
        if reviewed:
            args['content_review_id'] = review['content_review_id']
        saved = f.career.application_save(**args)
        return f.store.get('applications', saved['application_id']), saved

    def test_new_question_only_plan_preserves_unchanged_answer_and_its_review(self):
        for reviewed in (False, True):
            with self.subTest(reviewed=reviewed):
                f = self.fixture()
                old, *_ = self.seed(f)
                frozen = copy.deepcopy(old['writing_quality_by_question']['1'])
                current, receipt = self.append(f, old, reviewed)
                self.assertEqual(current['answers'], f.answers)
                self.assertEqual(current['writing_quality_by_question']['1'], frozen)
                self.assertEqual([q['status'] for q in receipt['writing_quality']['questions']],
                                 ['ready', 'ready' if reviewed else 'unreviewed'])
                self.assertEqual(Writing(f.store, f.career).summary(current)['questions'][0]['status'], 'ready')

    def test_subset_plan_cannot_smuggle_unplanned_changed_or_new_answers(self):
        f = self.fixture()
        old, *_ = self.seed(f)
        ctx = f.career.context(application_id=old['id'])
        spec = f.spec(ctx); spec['questions'] = spec['questions'][1:]
        plan = f.writer.call_plan(action='record', request_id=f.request(), context_id=ctx['context_id'],
                                 questions=f.questions[1:], spec=spec)['writing_plan_id']
        for first in (dict(f.answers[0], text='기존 답변을 몰래 교체했습니다.'), dict(f.answers[0], number=99)):
            with self.subTest(first=first), f.store.write_transaction() as db, self.assertRaises(ValueError):
                Writing(f.store, f.career).attach(db, old, [first, f.answers[1]], f.answers[1:], f.job,
                    writing_plan_id=plan, context_id=ctx['context_id'], questions=f.raw_questions())
        self.assertEqual(f.store.get('applications', old['id']), old)

    def test_completed_review_replay_and_reattachment_survive_appended_question(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                f = self.fixture()
                old, ctx, plan, record, review = self.seed(f)
                if legacy:
                    row = f.store.get('writing_content_reviews', review['review_id'])
                    row.pop('review_input_core_hash')
                    row.pop('review_preference_ids')
                    row.pop('review_preferences_hashes')
                    f.store.put('writing_content_reviews', row)
                current, _ = self.append(f, old)
                records = f.store.snapshot(('writing_content_reviews', 'writing_plans'))
                self.assertTrue(f.career.content_review(**record)['replay'])
                saved = f.save(plan, review, answers=f.answers[:1], application_id=old['id'],
                               revision=current['revision'], context_id=ctx['context_id'])
                self.assertEqual([q['status'] for q in saved['writing_quality']['questions']], ['ready', 'ready'])
                self.assertEqual(f.store.get('applications', old['id'])['answers'], f.answers)
                self.assertEqual(f.store.snapshot(tuple(records)), records)

    def test_pending_review_still_rejects_new_comparison_answer(self):
        f = self.fixture()
        old, *_ = self.seed(f)
        ctx = f.career.context(application_id=old['id']); plan = f.plan(context=ctx)
        prepared = f.prepare(plan, f.answers[:1])
        f.career.application_save(request_id=f.request(), job_id=f.job['id'], answers=f.answers[1:],
            application_id=old['id'], revision=old['revision'], context_id=ctx['context_id'], questions=f.raw_questions())
        with self.assertRaisesRegex(ConflictError, '검토 준비 이후'):
            f.record(plan, prepared, f.report(f.answers[:1], ctx), f.answers[:1])
        self.assertEqual(f.store.get('writing_content_reviews', prepared['review_id'])['status'], 'prepared')

    def test_completed_replay_still_checks_actual_selected_source_revocation(self):
        f = self.fixture()
        old, _, _, record, _ = self.seed(f)
        self.append(f, old)
        f.store.update('memories', f.memories[0]['id'], scope='personal')
        with self.assertRaises((ConflictError, ValueError)):
            f.career.content_review(**record)

    def test_limited_subset_plan_keeps_reviewed_first_question_ready(self):
        f = self.fixture(flow_fixtures.WritingFlowTests)
        f.raw = '작성 안내:\n1. 본인의 경험만 작성하세요.\n2. 개인정보는 기재하지 마세요.\n\n' + f.raw
        ctx, p1, eid = f.plan()
        first = f.save('flex-first', ctx, p1, f.review(p1, eid, f.answers[:1]),
                       f.answers[:1], reader_review_id=f.reader(f.answers[:1]))
        old = f.store.get('applications', first['application_id'])
        self.assertEqual(first['writing_quality']['answered_status'], 'ready')
        self.assertFalse(first['writing_quality']['ready_to_use'])
        ctx2, full, eid2 = f.plan('flex-new-context', old['id'])
        spec = copy.deepcopy(f.store.get('writing_plans', full)['spec'])
        spec['questions'] = spec['questions'][1:]
        p2 = f.api.writing_plan(action='record', request_id='flex-subset-plan', context_id=ctx2['context_id'],
                               questions=f.questions[1:], spec=spec)['writing_plan_id']
        second = f.save('flex-second', ctx2, p2, f.review(p2, eid2, f.answers[1:], 'flex-second-review'),
            f.answers[1:], application_id=old['id'], revision=old['revision'],
            reader_review_id=f.reader(f.answers[1:], 'flex-second-reader'))
        current = f.store.get('applications', old['id'])
        self.assertEqual(current['writing_quality_by_question']['1'], old['writing_quality_by_question']['1'])
        self.assertEqual([q['status'] for q in second['writing_quality']['questions']], ['ready', 'ready'])
        self.assertEqual(second['missing_questions'], [])
        self.assertTrue(second['writing_quality']['ready_to_use'])
        self.assertTrue(Writing(f.store, f.api).summary(current)['ready_to_use'])

    def test_partial_draft_uses_actual_question_title_without_changing_body(self):
        f = self.fixture(flow_fixtures.WritingFlowTests)
        incoming = [dict(f.answers[1], question='전혀 다른 갈등 해결 문항', text='  그대로인 본문😀\r\n\r\n두 번째 문단  ')]
        original = copy.deepcopy(incoming)
        args = dict(request_id='flex-canonical-title', job_id=f.job['id'], context_id=f.api.context(job_id=f.job['id'])['context_id'],
                    answers=incoming, questions=f.raw)
        saved = call_tool(f.store, 'career_application_save', args)
        answer = saved['answers'][0]
        self.assertEqual(answer['question'], f.answers[1]['question'])
        self.assertEqual(answer['text'], incoming[0]['text'])
        self.assertEqual(incoming, original)
        self.assertIn(answer['question'], saved['copy_ready_markdown'])
        self.assertNotIn(incoming[0]['question'], saved['copy_ready_markdown'])
        self.assertEqual(saved['question_title_corrections'][0]['provided_question'], incoming[0]['question'])
        pending = f.store.get('career_inputs', hashlib.sha256(args['request_id'].encode()).hexdigest()[:32])
        self.assertEqual(pending['payload']['answers'], incoming)
        self.assertIn(answer['text'], Path(saved['path']).read_bytes().decode('utf-8'))
        self.assertFalse(saved['writing_quality']['ready_to_use'])
        self.assertTrue(call_tool(f.store, 'career_application_save', args)['replay'])

    def test_analysis_omission_preserves_and_explicit_empty_clears_notes_and_file(self):
        f = self.fixture(flow_fixtures.WritingFlowTests)
        ctx = f.api.context(job_id=f.job['id'])
        first = f.api.application_save(request_id='flex-note-first', job_id=f.job['id'], answers=f.answers[:1],
            questions=f.raw, analysis='문항 1은 확인이 필요합니다.', context_id=ctx['context_id'])
        original = Path(first['path']).read_bytes()
        old_version = copy.deepcopy(f.store.get('application_versions', first['version_id']))
        ctx = f.api.context(application_id=first['application_id'])
        second = f.api.application_save(request_id='flex-note-preserve', job_id=f.job['id'], answers=f.answers[1:],
            application_id=first['application_id'], revision=first['revision'], context_id=ctx['context_id'])
        self.assertEqual(f.store.get('applications', first['application_id'])['analysis'], '문항 1은 확인이 필요합니다.')
        ctx = f.api.context(application_id=first['application_id'])
        args = dict(request_id='flex-note-clear', job_id=f.job['id'], answers=f.answers[:1],
            application_id=first['application_id'], revision=second['revision'], analysis='', context_id=ctx['context_id'])
        cleared = call_tool(f.store, 'career_application_save', args)
        self.assertEqual(f.store.get('applications', first['application_id'])['analysis'], '')
        self.assertNotIn('문항 1은 확인이 필요합니다.', Path(cleared['path']).read_text(encoding='utf-8'))
        self.assertEqual(Path(first['path']).read_bytes(), original)
        self.assertEqual(f.store.get('application_versions', first['version_id']), old_version)
        self.assertTrue(call_tool(f.store, 'career_application_save', args)['replay'])
        with self.assertRaises(ConflictError):
            call_tool(f.store, 'career_application_save', {k:v for k,v in args.items() if k != 'analysis'})

    def test_clear_note_file_failure_keeps_original_and_allows_same_request_retry(self):
        f = self.fixture(flow_fixtures.WritingFlowTests)
        ctx = f.api.context(job_id=f.job['id'])
        first = f.api.application_save(request_id='flex-error-first', job_id=f.job['id'], answers=f.answers[:1],
            questions=f.raw, analysis='원래 메모', context_id=ctx['context_id'])
        old = copy.deepcopy(f.store.get('applications', first['application_id']))
        ctx = f.api.context(application_id=first['application_id'])
        args = dict(request_id='flex-error-clear', job_id=f.job['id'], answers=f.answers[:1], analysis='',
                    application_id=old['id'], revision=old['revision'], context_id=ctx['context_id'])
        with patch.object(Career, '_write', side_effect=OSError('synthetic disk full')), self.assertRaises(OSError):
            f.api.application_save(**args)
        self.assertEqual(f.store.get('applications', old['id']), old)
        self.assertIn('원래 메모', Path(first['path']).read_text(encoding='utf-8'))
        f.api.application_save(**args)
        self.assertEqual(f.store.get('applications', old['id'])['analysis'], '')

    def test_native_progressive_journey_keeps_user_data_versions_interview_and_backup(self):
        f = self.fixture(flow_fixtures.WritingFlowTests)
        f.questions.append(dict(number=3, question='활동에서 확인한 한계를 설명하세요.', limit=400, unit='with_spaces'))
        f.answers.append(dict(number=3, question=f.questions[2]['question'], text='실제 출시와 성능 수치는 확인하지 않았습니다.'))
        f.answers[1]['text']='  '+f.answers[1]['text'].replace('. ','.\r\n\r\n',1)+'  '
        f.raw = '자기소개서\n' + '\n'.join(f"{q['number']}. {q['question']} ({q['limit']}자 이내)" for q in f.questions)
        source = f.store.snapshot(('career_documents', 'memories', 'representative_experiences', 'experience_links', 'experience_labels'))
        profile = copy.deepcopy(f.store.profile())
        setting = copy.deepcopy(f.store.get('settings', 'user-custom-style'))
        ctx = call_tool(f.store, 'career_context', dict(job_id=f.job['id'], query='예약 서비스 경험'))
        first = call_tool(f.store, 'career_application_save', dict(request_id='flex-journey-first',
            job_id=f.job['id'], answers=f.answers[1:2], questions=f.raw,
            context_id=ctx['context_id'], analysis='추가 확인 메모'))
        self.assertEqual([a['number'] for a in first['answers']], [2])
        self.assertEqual([q['number'] for q in first['missing_questions']], [1, 3])
        appid = first['application_id']
        first_bytes = Path(first['path']).read_bytes()
        for number, rid in ((1, 'one'), (3, 'three'), (2, 'edit-two')):
            before = f.store.get('applications', appid)
            ctx = call_tool(f.store, 'career_context', dict(application_id=appid, query='예약 서비스 경험'))
            eid = next(k for k,v in ctx['evidence_catalog'].items() if v.get('document_id') == f.document['id'])
            selected = [copy.deepcopy(f.answers[number - 1])]
            if number == 2:
                selected[0]['text'] = selected[0]['text'].replace('정하고', '정한 뒤')
            q = f.questions[number - 1]
            spec = dict(questions=[dict(number=number, requirements=['문항의 모든 요구'],
                intent='확인한 본인의 행동과 결과', frame='질문에 필요한 판단과 행동',
                key_message='실제 행동과 확인 범위', episodes=[dict(experience_id='', episode='예약 서비스에서 확인한 행동',
                    reason='이 질문에 관련된 실제 원문을 사용합니다.', evidence_refs=[dict(evidence_id=eid,quote=f.source)])], gaps=[])])
            plan = call_tool(f.store, 'career_writing_plan', dict(action='record', request_id='flex-journey-plan-'+rid,
                context_id=ctx['context_id'], questions=[q], spec=spec))['writing_plan_id']
            # Declared synthetic reports exercise the real save/merge contracts.
            review = f.review(plan, eid, selected, 'flex-journey-review-'+rid)
            reader = f.reader(selected, 'flex-journey-reader-'+rid)
            args = dict(request_id='flex-journey-save-'+rid, job_id=f.job['id'], answers=selected,
                questions=f.raw, context_id=ctx['context_id'], application_id=appid, revision=before['revision'],
                writing_plan_id=plan, content_review_id=review, reader_review_id=reader)
            if number == 2:
                args['analysis'] = ''
            saved = call_tool(f.store, 'career_application_save', args)
            current = f.store.get('applications', appid)
            for answer in before['answers']:
                if answer['number'] != number:
                    self.assertIn(answer, current['answers'])
                    for key in ('writing_quality_by_question', 'reader_review_by_question'):
                        self.assertEqual(current[key].get(str(answer['number'])), before[key].get(str(answer['number'])))
            self.assertIn(selected[0]['text'], saved['copy_ready_markdown'])
            self.assertEqual(Path(saved['path']).read_bytes().decode('utf-8'), current['markdown'])
            self.assertTrue(call_tool(f.store, 'career_application_save', args)['replay'])
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        self.assertEqual(current['analysis'], '')
        submitted = call_tool(f.store, 'career_submitted_version', dict(application_id=appid, request_id='flex-journey-submitted'))
        frozen = copy.deepcopy(f.store.get('application_versions', submitted['id']))
        ctx = call_tool(f.store, 'career_context', dict(application_id=appid, query='예약 서비스 경험'))
        changed = dict(f.answers[0], text=f.answers[0]['text'].replace('맡았습니다.', '담당했습니다.'))
        updated = call_tool(f.store, 'career_application_save', dict(request_id='flex-journey-edit-one',
            job_id=f.job['id'], application_id=appid, revision=current['revision'], context_id=ctx['context_id'],
            answers=[changed], questions=f.raw))
        self.assertFalse(updated['writing_quality']['ready_to_use'])
        statuses = {q['number']:q['status'] for q in updated['writing_quality']['questions']}
        self.assertEqual(statuses[2], 'ready'); self.assertEqual(statuses[3], 'ready')
        interview = call_tool(f.store, 'career_interview_prepare', dict(application_id=appid))
        self.assertEqual(interview['basis_version_id'], submitted['id'])
        self.assertEqual(f.store.get('application_versions', submitted['id']), frozen)
        self.assertEqual(Path(first['path']).read_bytes(), first_bytes)
        self.assertEqual(f.store.snapshot(tuple(source)), source)
        self.assertEqual(f.store.profile(), profile)
        self.assertEqual(f.store.get('settings', 'user-custom-style'), setting)
        archive, _ = export_backup(f.store, 'synthetic-flexible-drafts')
        restored = Store(Path(f.tmp.name)/'restored', recover=False)
        self.addCleanup(restored.close)
        restore_data(restored, archive)
        self.assertEqual(restored.get('applications', appid)['answers'], f.store.get('applications', appid)['answers'])
        self.assertEqual(restored.get('application_versions', submitted['id']), frozen)
        for kind, rows in source.items():
            self.assertEqual({r['id']:r for r in restored.list(kind)}, {r['id']:r for r in rows})
        self.assertEqual(restored.get('settings', 'user-custom-style'), setting)


if __name__ == '__main__':
    unittest.main()
