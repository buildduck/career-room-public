"""Explicit guide boundaries and per-question limits; synthetic, isolated inputs only."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from forms import check_answer, parse_questions
from reader_review import limits_for


GUIDE = ('작성 안내:\n1. 사실에 근거하여 작성해 주세요.\n'
         '2. 개인정보는 기재하지 마세요.')
BODY = '  합성 지원동기 초안입니다.\r\n끝 공백😀  '


class FormGuideBoundaryTests(unittest.TestCase):
    def test_per_question_scopes_enforce_common_bounds_on_every_question(self):
        for scope in ('문항당', '질문당', '답변당', '항목당', '문항별', '질문마다'):
            for footer in (False, True):
                with self.subTest(scope=scope, footer=footer):
                    rule = '작성 안내: ' + scope + ' 공백 포함 100자 이내로 작성하세요.'
                    prompts = '1. 지원동기\n2. 협업 경험'
                    raw = prompts + '\n' + rule if footer else rule + '\n' + prompts
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual([q['limit'] for q in questions],
                                     [dict(value=100, unit='chars', without_spaces=False)] * 2)
                    self.assertEqual([check_answer('가' * 121, q)['state'] for q in questions], ['over', 'over'])
                    self.assertEqual([check_answer('가' * 100, q)['state'] for q in questions], ['ok', 'ok'])

    def test_wrapped_per_question_rule_preserves_counting_and_local_override(self):
        rule = '작성 안내: 문항당\n공백 제외\n100자 이내로 작성하세요.'
        questions = parse_questions(rule + '\n1. 지원동기\n2. 협업 경험 (120자 이내)')
        self.assertEqual([q['limit'] for q in questions],
                         [dict(value=n, unit='chars', without_spaces=True) for n in (100, 120)])
        self.assertEqual(questions[0]['text'], rule + '\n지원동기')
        self.assertEqual(check_answer('가 ' * 100, questions[0])['state'], 'ok')
        self.assertEqual(check_answer('가 ' * 121, questions[1])['state'], 'over')

    def test_per_item_rules_stay_inside_their_divided_question(self):
        for scope in ('항목당', '부분당', '항목별', '부분마다'):
            with self.subTest(scope=scope):
                raw = ('1. 강점을 두 가지 항목으로 나누어 작성하세요.\n'
                       + scope + ' 100자 이내로 작성하세요.\n2. 지원동기')
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual([q['limit'] for q in questions], [None, None])
                self.assertEqual(questions[0]['sub_limits'][0]['limit']['value'], 100)
                self.assertEqual(questions[0]['sub_limits'][0]['expected_count'], 2)
                row = check_answer('1) ' + '가' * 101 + '\n2) 합성 강점', questions[0])
                self.assertEqual(row['state'], 'over')
                self.assertEqual([s['state'] for s in row['sub_limits']], ['over', 'ok'])
                self.assertEqual(check_answer('나' * 121, questions[1])['state'], 'no_limit')

    def test_numbered_local_rules_and_unrelated_per_words_are_not_common(self):
        for scope in ('문항당', '질문별', '답변마다', '경험당', '개인당', '문항당사자'):
            with self.subTest(scope=scope):
                questions = parse_questions('1. ' + scope + ' 100자 이내로 작성하세요.\n2. 협업 경험')
                self.assertEqual(questions[0]['limit']['value'], 100)
                self.assertIsNone(questions[1]['limit'])

    def test_polite_guides_end_at_the_restarted_questions_and_preserve_raw_text(self):
        for marker in ('{}.', '{})', '({})', '[{}]', '문항 {}.'):
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(marker=marker, newline=newline):
                    guide = newline.join(['작성 안내:', marker.format(1) + ' 사실에 근거하여 작성해 주세요.',
                                          marker.format(2) + ' 개인정보는 기재하지 마세요.'])
                    raw = newline.join([guide, marker.format(1) + ' 지원동기를 작성해 주세요. (500자 이내)',
                                        marker.format(2) + ' 협업 경험 (700자 이내)'])
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual(questions[0]['text'], guide + newline + '지원동기를 작성해 주세요. (500자 이내)')
                    self.assertEqual(questions[0]['prompt_text'], '지원동기를 작성해 주세요. (500자 이내)')
                    self.assertEqual([q['limit']['value'] for q in questions], [500, 700])

    def test_polite_guidance_also_allows_a_changed_question_marker(self):
        questions = parse_questions(GUIDE + '\n[문항 1] 지원동기를 작성해 주세요.\n[문항 2] 협업 경험')
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertEqual(questions[0]['text'], GUIDE + '\n지원동기를 작성해 주세요.')
        self.assertEqual(questions[0]['prompt_text'], '지원동기를 작성해 주세요.')

    def test_unnumbered_question_after_a_guide_block_has_one_correct_prompt(self):
        for guide in (GUIDE, GUIDE.replace('사실에 근거하여 작성해 주세요.', '본인의 경험만 작성하세요.')):
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(guide=guide, newline=newline):
                    raw_guide = guide.replace('\n', newline)
                    prompt = '지원동기를 자유롭게 작성하세요. (500자 이내)'
                    raw = raw_guide + newline * 2 + prompt + newline + '본인이 판단한 이유도 포함하세요.'
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1])
                    self.assertEqual(questions[0]['text'], raw)
                    self.assertEqual(questions[0]['prompt_text'], prompt + newline + '본인이 판단한 이유도 포함하세요.')
                    self.assertEqual(questions[0]['limit']['value'], 500)
                    self.assertEqual(check_answer('가' * 501, questions[0])['state'], 'over')

    def test_unnumbered_question_inherits_guidance_without_inventing_its_limit(self):
        prompt = '지원동기를 자유롭게 작성해 주세요.'
        questions = parse_questions(GUIDE + '\n\n' + prompt)
        self.assertEqual([q['number'] for q in questions], [1])
        self.assertEqual(questions[0]['text'], GUIDE + '\n\n' + prompt)
        self.assertEqual(questions[0]['prompt_text'], prompt)
        self.assertIsNone(questions[0]['limit'])

    def test_blank_wrapped_length_is_not_mistaken_for_an_unnumbered_prompt(self):
        raw = GUIDE + '\n\n(300자 이내)\n1. 지원동기\n2. 협업 경험'
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [1, 2, 1, 2])
        self.assertIn('(300자 이내)', questions[1]['text'])
        with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
            limits_for([dict(number=1, question='지원동기', text=BODY)], raw)

    def test_positive_directives_and_actual_duplicate_questions_are_not_hidden(self):
        for prompt in ('지원동기를 작성해 주세요.', '본인의 경험을 작성하세요.',
                       '사실에 근거하여 작성해 주세요.', '본인의 경험만 작성해 주세요.'):
            for prefix in ('작성 안내:\n', GUIDE + '\n'):
                with self.subTest(prompt=prompt, prefix=prefix):
                    raw = prefix + '1. ' + prompt + '\n1. 협업 경험\n2. 포부'
                    self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 1, 2])
                    with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                        limits_for([dict(number=1, question=prompt, text=BODY)], raw)

    def test_a_document_title_does_not_declare_a_guidance_block(self):
        for title in ('', '자기소개서\n'):
            for first in ('1. 지원동기', '[문항 1] 지원동기'):
                with self.subTest(title=title, first=first):
                    raw = title + GUIDE.split('\n', 1)[1] + '\n' + first + '\n2. 협업 경험'
                    self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 2, 1, 2])


class FormGuideBoundarySaveTests(unittest.TestCase):
    def setUp(self):
        import test_writing_flow as fixtures
        self.f = fixtures.WritingFlowTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.assertTrue(Path(self.f.tmp.name).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))

    def protected(self):
        return (self.f.store.snapshot(('career_documents', 'memories', 'representative_experiences',
                                       'experience_links', 'experience_labels')),
                copy.deepcopy(self.f.store.get('settings', 'user-custom-style')))

    def test_polite_guidance_partial_saves_preserve_bodies_versions_importance_and_settings(self):
        raw = GUIDE + '\n1. 지원동기 (500자 이내)\n2. 협업 경험 (700자 이내)'
        protected = self.protected()
        first = self.f.api.application_save('polite-first', self.f.job['id'],
            [dict(number=1, question='지원동기', text=BODY)], questions=raw)
        original_bytes = Path(first['path']).read_bytes()
        version = copy.deepcopy(self.f.store.get('application_versions', first['version_id']))
        second_body = '  두 번째 합성 초안\r\n  '
        second = self.f.api.application_save('polite-second', self.f.job['id'],
            [dict(number=2, question='협업 경험', text=second_body)], questions=raw,
            application_id=first['application_id'], revision=first['revision'])
        self.assertEqual([a['question'] for a in second['answers']], ['지원동기', '협업 경험'])
        self.assertEqual([a['text'].encode() for a in second['answers']], [BODY.encode(), second_body.encode()])
        self.assertEqual(second['missing_questions'], [])
        self.assertEqual(self.f.store.get('applications', first['application_id'])['questions'], raw)
        self.assertEqual(Path(first['path']).read_bytes(), original_bytes)
        self.assertEqual(self.f.store.get('application_versions', first['version_id']), version)
        self.assertEqual(self.protected(), protected)

    def test_unnumbered_save_has_the_actual_title_and_no_phantom_question(self):
        raw = GUIDE + '\n\n지원동기를 자유롭게 작성하세요. (500자 이내)'
        protected = self.protected()
        result = self.f.api.application_save('unnumbered-guide', self.f.job['id'],
            [dict(number=1, question='지원동기를 자유롭게 작성하세요.', text=BODY)], questions=raw)
        self.assertEqual([a['question'] for a in result['answers']], ['지원동기를 자유롭게 작성하세요.'])
        self.assertEqual(result['answers'][0]['text'].encode(), BODY.encode())
        self.assertEqual(result['missing_questions'], [])
        self.assertEqual(self.f.store.get('applications', result['application_id'])['questions'], raw)
        self.assertEqual(self.protected(), protected)

    def test_reviewed_121_character_second_answer_cannot_be_ready_with_a_100_limit(self):
        from writing import Writing
        first, second = self.f.questions
        original = first['question']
        preface = '작성 안내: 문항당 공백 포함 100자 이내로 작성하세요.'
        first.update(question=preface + '\n' + original, limit=100)
        self.f.answers[0]['question'] = first['question']
        second.pop('limit'); second.pop('unit')
        self.f.answers[1]['text'] = self.f.source
        self.f.raw = preface + '\n1. ' + original + '\n2. ' + second['question']
        protected = self.protected()
        ctx, plan, evidence = self.f.plan()
        review = self.f.review(plan, evidence, self.f.answers)
        saved = self.f.save('per-question-reviewed', ctx, plan, review,
                            reader_review_id=self.f.reader(self.f.answers))
        self.assertEqual(len(self.f.answers[1]['text']), 121)
        self.assertEqual(check_answer(self.f.answers[1]['text'], parse_questions(self.f.raw)[1])['state'], 'over')
        self.assertFalse(saved['writing_quality']['ready_to_use'])
        app = self.f.store.get('applications', saved['application_id'])
        self.assertFalse(Writing(self.f.store, self.f.api).summary(app)['ready_to_use'])
        self.assertEqual([a['text'] for a in saved['answers']], [a['text'] for a in self.f.answers])
        self.assertEqual(self.protected(), protected)

    def test_actual_duplicates_still_fail_without_losing_the_exact_input(self):
        raw = GUIDE + '\n1. 지원동기를 작성해 주세요.\n1. 협업 경험'
        answers = [dict(number=1, question='지원동기를 작성해 주세요.', text=BODY)]
        protected = self.protected()
        with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
            self.f.api.application_save('actual-duplicates', self.f.job['id'], answers, questions=raw)
        self.assertEqual(self.f.store.list('applications'), [])
        pending = self.f.store.list('career_inputs')[0]
        self.assertEqual(pending['payload']['questions'], raw)
        self.assertEqual(pending['payload']['answers'], answers)
        self.assertEqual(self.protected(), protected)


if __name__ == '__main__':
    unittest.main()
