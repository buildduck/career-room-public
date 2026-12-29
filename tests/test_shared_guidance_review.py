"""Shared form instructions are review dependencies, never answer text or child bounds."""
import copy
from pathlib import Path
import unittest

from experience_catalog import ExperienceCatalog
from forms import check_answer, parse_questions, question_review_text
from reader_review import (answer_hash, limits_for, question_texts_for, summary as reader_summary,
                           _child_limit_identity)
from writing import Writing
import test_writing_flow as fixtures


GUIDE = '작성 안내:\n1. 본인의 경험만 작성하세요.\n2. 개인정보는 기재하지 마세요.\n'
CHANGED = GUIDE.replace('본인의 경험만 작성하세요.', '모든 문항에는 본인이 판단한 이유도 포함하세요.')


class SharedGuidanceProjectionTests(unittest.TestCase):
    def test_each_review_gets_shared_rules_without_changing_raw_prompts_or_limits(self):
        prompts = ('[문항 1] 판단과 행동 (300자 이내)\n'
                   '  1) 판단 (40자 이내)\n  2) 행동 (60자 이내)\n[문항 2] 결과')
        guide = GUIDE.replace('본인의 경험만 작성하세요.', '모든 문항은 900자 이내로 작성하세요.')
        raw = '자기소개서\n' + guide + prompts
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertEqual([q['limit']['value'] for q in questions], [300, 900])
        self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [40, 60])
        self.assertNotIn('sub_limits', questions[1])
        self.assertEqual(questions[0]['prompt_text'], prompts.split('[문항 2]')[0][len('[문항 1] '):].strip())
        self.assertIn(guide.strip(), questions[0]['text'])
        self.assertEqual(questions[1]['text'], '결과')
        for q in questions:
            projected = question_review_text(q)
            self.assertIn('개인정보는 기재하지 마세요.', projected)
            self.assertNotIn('900', projected)
            self.assertNotIn('자기소개서', projected)
        self.assertEqual(_child_limit_identity(question_review_text(questions[0])),
                         _child_limit_identity(questions[0]['prompt_text']))
        self.assertIsNone(_child_limit_identity(question_review_text(questions[1])))
        answers = [dict(number=q['number'], question=q.get('prompt_text') or q['text'], text='합성 본문') for q in questions]
        self.assertEqual([limits_for(answers, raw)[str(n)]['value'] for n in (1, 2)], [300, 900])
        self.assertEqual(check_answer('가' * 901, questions[1])['state'], 'over')

    def test_explicit_shared_footer_has_the_same_scope_for_both_questions(self):
        raw = '[문항 1] 지원동기\n[문항 2] 협업 경험\n모든 문항에는 판단 이유도 포함하세요.'
        texts = question_texts_for([dict(number=n, question='문항', text='합성 본문') for n in (1, 2)], raw)
        for text in texts.values():
            self.assertIn('모든 문항에는 판단 이유도 포함하세요.', text)
        self.assertEqual(texts['2'].count('모든 문항에는 판단 이유도 포함하세요.'), 1)


class SharedGuidanceReviewTests(unittest.TestCase):
    def fixture(self, guide=GUIDE):
        f = fixtures.WritingFlowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.raw = guide + f.raw
        return f

    def seed(self, f):
        ctx, plan, eid = f.plan()
        content = f.review(plan, eid, f.answers)
        reader = f.reader(f.answers)
        saved = f.save('shared-initial', ctx, plan, content, reader_review_id=reader)
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        return saved, ctx, plan, content, reader

    def save_partial(self, f, saved, rid='shared-partial', **kwargs):
        return f.api.application_save(request_id=rid, job_id=f.job['id'],
            application_id=saved['application_id'], revision=saved['revision'],
            answers=f.answers[:1], questions=f.raw, **kwargs)

    def assert_stale_content(self, f, saved):
        app = f.store.get('applications', saved['application_id'])
        for quality in (saved['writing_quality'], Writing(f.store, f.api).summary(app)):
            self.assertEqual([q['status'] for q in quality['questions']], ['stale', 'stale'])
            self.assertFalse(quality['ready_to_use'])
        self.assertEqual([a['text'] for a in app['answers']], [a['text'] for a in f.answers])
        self.assertEqual(app['questions'], f.raw)

    def test_changed_guide_q1_reader_only_cannot_reuse_either_content_judgment(self):
        f = self.fixture()
        f.answers[0]['text'] = '  ' + f.answers[0]['text'] + '\r\n\r\n😀  '
        first, _, _, content, reader = self.seed(f)
        submitted = f.api.submitted_version(first['application_id'], 'shared-submitted')
        frozen_submitted = copy.deepcopy(f.store.get('application_versions', submitted['id']))
        versions = f.store.snapshot(('application_versions',))['application_versions']
        frozen_file = Path(first['path']).read_bytes()
        reviews = f.store.snapshot(('writing_content_reviews', 'application_reader_reviews'))
        protected = f.store.snapshot(('career_documents', 'memories', 'representative_experiences',
                                      'experience_links', 'experience_labels', 'settings'))
        f.raw = f.raw.replace(GUIDE, CHANGED)
        latest_reader = f.reader(f.answers[:1], 'shared-new-q1-reader')
        saved = self.save_partial(f, first, reader_review_id=latest_reader)
        self.assert_stale_content(f, saved)
        self.assertEqual([q['status'] for q in saved['reader_review']['questions']], ['reviewed', 'stale'])
        self.assertEqual(saved['reader_review']['questions'][1]['review_id'], reader)
        self.assertEqual({q['content_review_id'] for q in saved['writing_quality']['questions']}, {content})
        self.assertEqual(f.store.snapshot(('writing_content_reviews',))['writing_content_reviews'], reviews['writing_content_reviews'])
        for row in reviews['application_reader_reviews']:
            self.assertEqual(f.store.get('application_reader_reviews', row['id']), row)
        for row in versions:
            self.assertEqual(f.store.get('application_versions', row['id']), row)
        self.assertEqual(f.store.get('application_versions', submitted['id']), frozen_submitted)
        self.assertEqual(Path(first['path']).read_bytes(), frozen_file)
        self.assertEqual(f.store.snapshot(tuple(protected)), protected)

    def test_addition_and_removal_of_shared_rules_keep_draft_saving_available(self):
        for guide in ('', GUIDE):
            with self.subTest(guide=guide):
                f = self.fixture(guide)
                first, *_ = self.seed(f)
                f.raw = CHANGED + f.raw if not guide else f.raw[len(guide):]
                saved = self.save_partial(f, first)
                self.assert_stale_content(f, saved)
                self.assertEqual([q['status'] for q in saved['reader_review']['questions']], ['stale', 'stale'])

    def test_layout_document_title_unrelated_source_and_importance_are_reusable(self):
        f = self.fixture()
        first, *_ = self.seed(f)
        original_reviews = f.store.snapshot(('writing_content_reviews', 'application_reader_reviews'))
        guide = ('# 작성 안내:\r\n(1) 본인의\r\n경험만 작성하세요.\r\n'
                 '(2) 개인정보는 기재하지 마세요.\r\n')
        f.raw = '자기소개서\r\n' + f.raw.replace(GUIDE, guide).replace('(300자 이내)', '(300 자 이내)')
        f.store.create('career_documents', title='무관한 합성 참고자료', text='이 문항의 근거가 아닙니다.', scope='shared', status='active')
        catalog = ExperienceCatalog(f.store)
        item = catalog.list()['items'][0]
        catalog.mutate('update', catalog.list()['revision'], 'shared-importance-only',
                       id=item['id'], changes={'importance': 2})
        saved = self.save_partial(f, first)
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        self.assertTrue(Writing(f.store, f.api).summary(f.store.get('applications', first['application_id']))['ready_to_use'])
        self.assertEqual(f.store.snapshot(tuple(original_reviews)), original_reviews)

    def test_local_requirement_change_does_not_invalidate_the_other_question(self):
        f = self.fixture()
        first, *_ = self.seed(f)
        f.raw = f.raw.replace(f.questions[0]['question'], f.questions[0]['question'] + ' 판단의 이유도 설명하세요.')
        saved = self.save_partial(f, first)
        self.assertEqual([q['status'] for q in saved['writing_quality']['questions']], ['stale', 'ready'])
        self.assertEqual([q['status'] for q in saved['reader_review']['questions']], ['stale', 'reviewed'])
        self.assertFalse(saved['writing_quality']['ready_to_use'])

    def test_fresh_plan_projects_changed_guidance_to_both_content_review_inputs(self):
        f = self.fixture()
        first, *_ = self.seed(f)
        originals = f.store.snapshot(('writing_content_reviews', 'application_versions'))
        f.raw = f.raw.replace(GUIDE, CHANGED)
        draft = self.save_partial(f, first)
        self.assert_stale_content(f, draft)
        ctx, plan, eid = f.plan('shared-new-plan', first['application_id'])
        prepared = f.api.content_review(action='prepare', writing_plan_id=plan, answers=f.answers)
        for q in prepared['reviewer_input']['questions']:
            self.assertIn('모든 문항에는 본인이 판단한 이유도 포함하세요.', q['instructions'])
        self.assertEqual(prepared['round'], 1)
        content = f.review(plan, eid, f.answers, 'shared-new-content')
        saved = f.save('shared-reviewed-again', ctx, plan, content,
            application_id=first['application_id'], revision=draft['revision'],
            reader_review_id=f.reader(f.answers, 'shared-new-readers'))
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        for kind, rows in originals.items():
            for row in rows:
                self.assertEqual(f.store.get(kind, row['id']), row)

    def test_old_completed_review_cannot_be_relabelled_by_explicit_reattachment(self):
        f = self.fixture()
        first, ctx, plan, content, _ = self.seed(f)
        f.raw = f.raw.replace(GUIDE, CHANGED)
        reader = f.reader(f.answers, 'shared-new-both-reader')
        saved = f.save('shared-old-content-explicit', ctx, plan, content,
            application_id=first['application_id'], revision=first['revision'], reader_review_id=reader)
        self.assert_stale_content(f, saved)
        self.assertEqual(saved['reader_review']['status'], 'reviewed')

    def test_legacy_completed_packets_recover_original_shared_scope_read_only(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                f = self.fixture()
                first, _, _, content, reader = self.seed(f)
                # Model the pre-fix shape: only Q1 carried the original preface,
                # and content coverage had no shared-instruction binding.
                row = f.store.get('application_reader_reviews', reader)
                row['question_texts'] = {str(q['number']): q['text'] for q in parse_questions(f.raw)}
                f.store.put('application_reader_reviews', row)
                app = f.store.get('applications', first['application_id'])
                for answer in f.answers:
                    key = str(answer['number'])
                    app['reader_review_by_question'][key]['answer_hash'] = answer_hash(
                        answer, row['role'], row['limits'][key], row['question_texts'][key])
                    app['writing_quality_by_question'][key].pop('form_instructions')
                f.store.put('applications', app)
                for version in f.store.list('application_versions'):
                    version['reader_review_by_question'] = copy.deepcopy(app['reader_review_by_question'])
                    version['writing_quality_by_question'] = copy.deepcopy(app['writing_quality_by_question'])
                    f.store.put('application_versions', version)
                frozen = f.store.snapshot(('writing_content_reviews', 'application_reader_reviews', 'application_versions'))
                if changed:
                    app = dict(app, questions=f.raw[len(GUIDE):])
                quality = Writing(f.store, f.api).summary(app)
                reader_quality = reader_summary(app, store=f.store)
                self.assertEqual(quality['ready_to_use'], not changed)
                self.assertEqual([q['status'] for q in quality['questions']], ['stale' if changed else 'ready'] * 2)
                self.assertEqual([q['status'] for q in reader_quality['questions']], ['stale' if changed else 'reviewed'] * 2)
                self.assertEqual(f.store.snapshot(tuple(frozen)), frozen)
                self.assertEqual(len(f.store.list('writing_content_reviews')), 1)
                self.assertEqual(f.store.list('writing_content_reviews')[0]['id'], content)

    def test_legacy_guided_reader_reattachment_and_existing_followup_remain_available(self):
        f = self.fixture()
        first, _, _, _, reader = self.seed(f)
        row = f.store.get('application_reader_reviews', reader)
        row['question_texts'] = {str(q['number']): q['text'] for q in parse_questions(f.raw)}
        f.store.put('application_reader_reviews', row)
        app = f.store.get('applications', first['application_id'])
        for answer in f.answers:
            key = str(answer['number'])
            app['reader_review_by_question'][key]['answer_hash'] = answer_hash(
                answer, row['role'], row['limits'][key], row['question_texts'][key])
        f.store.put('applications', app)
        saved = self.save_partial(f, first, reader_review_id=reader)
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        prepared = f.api.reader_review(action='prepare', request_id='shared-legacy-child-p',
            job_id=f.job['id'], answers=f.answers[:1], questions=f.raw, parent_review_id=reader)
        self.assertEqual(prepared['round'], 2)
        f.api.reader_review(action='record', request_id='shared-legacy-child-r',
            review_id=prepared['review_id'], mode='self', issues=[])
        app = f.store.get('applications', first['application_id'])
        projected = reader_summary(app, store=f.store)
        self.assertEqual([q['status'] for q in projected['questions']], ['stale', 'reviewed'])
        self.assertEqual(projected['questions'][0]['latest_review_id'], prepared['review_id'])

    def test_list_batches_legacy_form_bindings_and_next_request_sees_new_versions(self):
        f = self.fixture()
        saved = []
        for index in range(2):
            ctx, plan, eid = f.plan(f'shared-batch-plan-{index}')
            content = f.review(plan, eid, f.answers, f'shared-batch-content-{index}')
            reader = f.reader(f.answers, f'shared-batch-reader-{index}')
            first = f.save(f'shared-batch-save-{index}', ctx, plan, content, reader_review_id=reader)
            saved.append(first)
            row = f.store.get('application_reader_reviews', reader)
            row['question_texts'] = {str(q['number']): q['text'] for q in parse_questions(f.raw)}
            f.store.put('application_reader_reviews', row)
            app = f.store.get('applications', first['application_id'])
            for answer in f.answers:
                key = str(answer['number'])
                app['reader_review_by_question'][key]['answer_hash'] = answer_hash(
                    answer, row['role'], row['limits'][key], row['question_texts'][key])
                app['writing_quality_by_question'][key].pop('form_instructions')
            f.store.put('applications', app)
            for version in f.store.list('application_versions'):
                if version.get('application_id') == app['id']:
                    version['reader_review_by_question'] = copy.deepcopy(app['reader_review_by_question'])
                    version['writing_quality_by_question'] = copy.deepcopy(app['writing_quality_by_question'])
                    f.store.put('application_versions', version)

        def listed():
            queries = []
            changes = f.store.db.total_changes
            f.store.db.set_trace_callback(lambda sql: queries.append(sql) if
                sql.lstrip().upper().startswith('SELECT') and "kind='application_versions'" in sql else None)
            try:
                items = f.api.list('applications')['items']
            finally:
                f.store.db.set_trace_callback(None)
            self.assertEqual(f.store.db.total_changes, changes)
            self.assertEqual(len(queries), 1)
            return {a['id']: a['writing_quality'] for a in items}

        self.assertTrue(all(q['ready_to_use'] for q in listed().values()))
        f.raw = f.raw.replace(GUIDE, CHANGED)
        self.save_partial(f, saved[0], 'shared-batch-changed')
        current = listed()
        self.assertEqual([q['status'] for q in current[saved[0]['application_id']]['questions']], ['stale'] * 2)
        self.assertFalse(current[saved[0]['application_id']]['ready_to_use'])
        self.assertTrue(current[saved[1]['application_id']]['ready_to_use'])


if __name__ == '__main__':
    unittest.main()
