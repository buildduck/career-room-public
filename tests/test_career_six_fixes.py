"""Native saves with incidental job updates and selected interview evidence.

All data and reviewer reports are synthetic. No live Codex/model calls.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import test_codex_career as native_fixtures
import test_writing_flow as flow_fixtures
from interviews import ConflictError
from writing import Writing


class CareerSixFixesTests(unittest.TestCase):
    def setUp(self):
        self.f = flow_fixtures.WritingFlowTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def initial(self):
        f = self.f
        ctx, plan, eid = f.plan()
        review = f.review(plan, eid, f.answers)
        saved = f.save('six-initial', ctx, plan, review,
                       reader_review_id=f.reader(f.answers))
        return saved

    def interview_plan(self, ctx):
        return native_fixtures.NativeCareerTest.plan(self, ctx)

    def long_original(self):
        body = ('합성 독서 기록: 이 자료의 모든 내용이 지원 경험은 아닙니다.\n' * 1100)
        row = self.f.store.create('career_documents', title='합성 긴 원문', text=body,
            scope='shared', status='active', sha256=hashlib.sha256(body.encode()).hexdigest())
        return row

    def test_rank_and_refresh_changes_do_not_block_partial_save(self):
        f = self.f
        first = self.initial()
        submitted = f.api.submitted_version(first['application_id'], 'six-submitted')
        frozen = copy.deepcopy(f.store.get('application_versions', submitted['id']))
        original = Path(first['path']).read_bytes()
        ctx, plan, eid = f.plan('six-edit-plan', first['application_id'])
        changed = [dict(f.answers[1], text=f.answers[1]['text'] + ' 본인의 역할 범위로 설명합니다.')]
        review = f.review(plan, eid, changed, 'six-edit-review')
        reader = f.reader(changed, 'six-edit-reader')
        preserved = f.store.snapshot(('career_documents', 'memories',
            'representative_experiences', 'experience_links', 'experience_labels'))
        user_setting = copy.deepcopy(f.store.get('settings', 'user-custom-style'))
        f.store.update('jobs', f.job['id'], recommendation={'rank': 2}, match={'score': 9},
            _rank=20, fetched_at='2026-10-19T12:00:00Z', last_fetched_at='new', last_seen_at='new')
        self.assertEqual(Writing(f.store, f.api).summary(
            f.store.get('applications', first['application_id']))['status'], 'ready')
        args = dict(application_id=first['application_id'], revision=first['revision'], reader_review_id=reader)
        second = f.save('six-edit', ctx, plan, review, changed, **args)
        self.assertTrue(second['writing_quality']['ready_to_use'])
        self.assertEqual(second['answers'][0], first['answers'][0])
        self.assertEqual(second['answers'][1]['text'], changed[0]['text'])
        self.assertEqual(Path(second['path']).read_text(encoding='utf-8'),
                         f.store.get('applications', first['application_id'])['markdown'])
        self.assertEqual(Path(first['path']).read_bytes(), original)
        self.assertEqual(f.store.get('application_versions', submitted['id']), frozen)
        self.assertEqual(f.store.snapshot(tuple(preserved)), preserved)
        # Native tool use updates its last-connected receipt, not user settings.
        self.assertEqual(f.store.get('settings', 'user-custom-style'), user_setting)
        self.assertTrue(f.save('six-edit', ctx, plan, review, changed, **args)['replay'])

    def test_real_job_changes_still_reject_stale_save_and_preserve_input(self):
        f = self.f
        ctx, plan, eid = f.plan()
        review = f.review(plan, eid, f.answers)
        original = copy.deepcopy(f.store.get('jobs', f.job['id']))
        for field, value in (('company', '다른 합성 회사'), ('title', '다른 직무'),
                             ('description', '다른 필수 요건'), ('location', '다른 지역'),
                             ('deadline', '2099-01-01'), ('active', False)):
            with self.subTest(field=field):
                f.store.put('jobs', original)
                f.store.update('jobs', original['id'], **{field: value})
                rid = 'six-real-change-' + field
                with self.assertRaisesRegex(ConflictError, '공고가 변경'):
                    f.save(rid, ctx, plan, review)
                pending = f.store.get('career_inputs', hashlib.sha256(rid.encode()).hexdigest()[:32])
                self.assertEqual(pending['status'], 'pending')
                self.assertEqual(pending['payload']['answers'], f.answers)
                self.assertEqual(f.store.list('applications'), [])

    def test_interview_ignores_unselected_long_original(self):
        f = self.f
        first = self.initial()
        self.long_original()
        ctx = f.api.interview_prepare(first['application_id'])
        plan = self.interview_plan(ctx)
        app_before = copy.deepcopy(f.store.get('applications', first['application_id']))
        f.store.update('jobs', f.job['id'], recommendation={'rank': 3}, fetched_at='new')
        saved = f.api.interview_save(first['application_id'], 'six-unrelated-long', ctx['context_id'], plan)
        stored = f.store.get('interview_plans', saved['plan_id'])
        self.assertEqual(stored['questions'], plan['questions'])
        self.assertEqual(stored['basis_markdown'], app_before['markdown'])
        self.assertTrue(Path(saved['path']).exists())
        self.assertEqual(f.store.get('applications', first['application_id'])['answers'], app_before['answers'])
        self.assertTrue(f.api.interview_save(first['application_id'], 'six-unrelated-long', ctx['context_id'], plan)['replay'])

    def test_selected_long_original_is_checked_in_every_interview_group(self):
        f = self.f
        first = self.initial()
        original = self.long_original()
        ctx = f.api.interview_prepare(first['application_id'])
        eid = next(k for k, e in ctx['evidence_catalog'].items() if e.get('document_id') == original['id'])
        ref = dict(evidence_id=eid, quote=original['text'][:20])
        for group in ('core_answers', 'questions', 'story_cards', 'difficult_questions'):
            with self.subTest(group=group):
                plan = self.interview_plan(ctx)
                if group == 'core_answers':
                    plan[group]['self_intro']['source_refs'] = [ref]
                elif group == 'questions':
                    plan[group][0]['source_refs'] = [ref]
                elif group == 'story_cards':
                    plan[group] = [dict(situation='합성 상황', role='본인 역할', action='확인 행동',
                        choice_reason='판단 이유', result='확인 결과', learning='배운 점', source_refs=[ref])]
                else:
                    plan[group] = [dict(question='확인할 질문', reason='근거 확인',
                        suggested_direction='확인된 사실로 설명', source_refs=[ref])]
                before = copy.deepcopy(f.store.get('applications', first['application_id']))
                with self.assertRaisesRegex(ValueError, '선택한 긴 근거'):
                    f.api.interview_save(first['application_id'], 'six-selected-' + group, ctx['context_id'], plan)
                self.assertEqual(f.store.get('applications', first['application_id']), before)
                self.assertEqual(f.store.list('interview_plans'), [])

    def test_selected_long_original_partial_read_then_retry_after_all_chunks(self):
        f = self.f
        first = self.initial()
        original = self.long_original()
        ctx = f.api.interview_prepare(first['application_id'])
        eid = next(k for k, e in ctx['evidence_catalog'].items() if e.get('document_id') == original['id'])
        plan = self.interview_plan(ctx)
        plan['questions'][0]['source_refs'] = [dict(evidence_id=eid, quote=original['text'][:20])]
        self.assertGreater(ctx['evidence_catalog'][eid]['chunk_count'], 1)
        f.api.evidence_chunk(ctx['context_id'], eid, 0)
        with self.assertRaisesRegex(ValueError, '선택한 긴 근거'):
            f.api.interview_save(first['application_id'], 'six-read-retry', ctx['context_id'], plan)
        for index in range(1, ctx['evidence_catalog'][eid]['chunk_count']):
            f.api.evidence_chunk(ctx['context_id'], eid, index)
        saved = f.api.interview_save(first['application_id'], 'six-read-retry', ctx['context_id'], plan)
        self.assertEqual(len(f.store.list('interview_plans')), 1)
        self.assertEqual(f.store.get('career_documents', original['id'])['text'], original['text'])
        self.assertTrue(Path(saved['path']).exists())

    def test_interview_write_failure_rolls_back_and_retry_preserves_submission(self):
        f = self.f
        first = self.initial()
        submitted = f.api.submitted_version(first['application_id'], 'six-io-submission')
        frozen = copy.deepcopy(f.store.get('application_versions', submitted['id']))
        ctx = f.api.interview_prepare(first['application_id'])
        plan = self.interview_plan(ctx)
        before = copy.deepcopy(f.store.get('applications', first['application_id']))
        with patch.object(f.api, '_write', side_effect=OSError('synthetic disk full')):
            with self.assertRaises(OSError):
                f.api.interview_save(first['application_id'], 'six-io-retry', ctx['context_id'], plan)
        self.assertEqual(f.store.list('interview_plans'), [])
        self.assertEqual(f.store.get('applications', first['application_id']), before)
        saved = f.api.interview_save(first['application_id'], 'six-io-retry', ctx['context_id'], plan)
        self.assertEqual(saved['basis_type'], 'submitted')
        self.assertEqual(f.store.get('application_versions', submitted['id']), frozen)


if __name__ == '__main__':
    unittest.main()
