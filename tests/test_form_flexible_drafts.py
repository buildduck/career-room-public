"""Flexible form parsing with synthetic text; no live data, model or server."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forms import check_answer, check_answers, parse_questions
from reader_review import limits_for


class FormFlexibleDraftTests(unittest.TestCase):
    guide = ('작성 안내:\n1. 본인의 경험만 작성하세요.\n'
             '2. 개인정보는 기재하지 마세요.')
    nested = ('1. 협업 경험\n'
              '  1) 당시 상황 (200자 이내)\n'
              '  2) 본인 행동 (500자 이내)\n'
              '이 문항의 전체 답변은 1000자 이내.\n'
              '2. 지원동기를 작성하세요.')
    answers = [dict(number=1, question='지원동기', text='합성 초안'),
               dict(number=2, question='협업 경험', text='짧은 초안')]

    def test_same_style_guidelines_end_before_question_numbering_restarts(self):
        for marker in ('{}.', '{})', '({})', '[{}]'):
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(marker=marker, newline=newline):
                    guide = newline.join(['작성 안내:',
                        marker.format(1) + ' 본인의 경험만 작성하세요.',
                        marker.format(2) + ' 개인정보는 기재하지 마세요.'])
                    raw = newline.join([guide, '', marker.format(1) + ' 지원동기 (500자 이내)',
                                        marker.format(2) + ' 협업 경험 (700자 이내)'])
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual([q['text'] for q in questions],
                        [guide + newline * 2 + '지원동기 (500자 이내)', '협업 경험 (700자 이내)'])
                    self.assertEqual([q['limit']['value'] for q in questions], [500, 700])
                    self.assertEqual([v['value'] for v in limits_for(self.answers, raw).values()], [500, 700])
                    self.assertEqual(check_answer('', questions[0])['state'], 'ok')

    def test_numbered_common_guidance_and_meaningful_text_are_preserved(self):
        guide = ('작성 안내:\n1. 본인의 경험만 작성하세요.\n'
                 '2. 모든 문항은 공백 제외 800자 이내로 작성하세요.')
        raw = guide + '\n\n1. 지원동기\n2. 협업 경험 (700자 이내)'
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertEqual(questions[0]['text'], guide + '\n\n지원동기')
        self.assertEqual([q['limit'] for q in questions],
            [dict(value=n, unit='chars', without_spaces=True) for n in (800, 700)])
        rows = check_answers('## 문항 1. 동기\n짧음\n## 문항 2. 경험\n짧음', questions)
        self.assertEqual([r['state'] for r in rows], ['ok', 'ok'])

    def test_changed_marker_guidance_still_needs_no_blank_separator(self):
        guide = self.guide.replace('1.', '1)').replace('2.', '2)')
        questions = parse_questions(guide + '\n1. 지원동기\n2. 협업 경험')
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertEqual(questions[0]['text'], guide + '\n지원동기')
        self.assertEqual([q['limit'] for q in questions], [None, None])

    def test_real_duplicates_after_guidelines_still_raise(self):
        raw = self.guide + '\n\n1. 지원동기\n1. 협업 경험\n2. 포부'
        self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 1, 2])
        with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
            limits_for(self.answers, raw)

    def test_question_prompts_and_wrapped_bounds_are_not_discarded_as_rules(self):
        for first in ('지원동기를 작성하세요.',
                      '본인의 경험만 작성하세요.\n(500자 이내)',
                      '500자 이내로 본인의 경험만 작성하세요.'):
            with self.subTest(first=first):
                raw = '작성 안내:\n1. ' + first + '\n\n1. 협업 경험\n2. 포부'
                self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 1, 2])
                with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                    limits_for(self.answers, raw)

    def test_a_title_or_blank_line_alone_does_not_declare_numbered_guidance(self):
        for intro in ('', '자기소개서\n'):
            with self.subTest(intro=intro):
                raw = intro + self.guide.split('\n', 1)[1] + '\n\n1. 협업 경험\n2. 포부'
                self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 2, 1, 2])
                with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                    limits_for(self.answers, raw)

    def test_same_style_nested_questions_are_not_a_new_preface(self):
        for parent in ('협업 경험', '본인의 경험만 작성하세요.'):
            with self.subTest(parent=parent):
                raw = ('작성 안내:\n1. ' + parent + '\n\n'
                       '  1. 당시 상황 (200자 이내)\n  2. 본인 행동 (500자 이내)\n2. 지원동기')
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertIn('  1. 당시 상황 (200자 이내)\n  2. 본인 행동 (500자 이내)', questions[0]['text'])
                self.assertIsNone(questions[0]['limit'])
                self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [200, 500])

    def test_this_question_total_does_not_leak_to_an_unbounded_sibling(self):
        for newline in ('\n', '\r\n', '\r'):
            for indent in ('', '  ', '    '):
                with self.subTest(newline=newline, indent=indent):
                    raw = self.nested.replace('이 문항의', indent + '이 문항의').replace('\n', newline)
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual(questions[0]['text'], raw[3:].split(newline + '2. ')[0])
                    self.assertEqual(questions[0]['limit'], dict(value=1000, unit='chars', without_spaces=False))
                    self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [200, 500])
                    self.assertIsNone(questions[1]['limit'])
                    self.assertIsNone(limits_for(self.answers, raw)['2'])
                    self.assertEqual(check_answer('나' * 1001, questions[1])['state'], 'no_limit')

    def test_explicit_local_total_variants_and_wrapped_bounds_stay_local(self):
        for subject in ('이 문항의', '이 질문의', '해당 문항의', '본 문항의'):
            for total in ('전체 답변은 1000자 이내.', '전체 답변은\n  1000자 이내.'):
                with self.subTest(subject=subject, total=total):
                    raw = self.nested.replace('이 문항의 전체 답변은 1000자 이내.', '  ' + subject + ' ' + total)
                    questions = parse_questions(raw)
                    self.assertEqual(questions[0]['limit']['value'], 1000)
                    self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [200, 500])
                    self.assertIsNone(questions[1]['limit'])

    def test_parent_child_overflow_and_unstructured_drafts_keep_their_own_states(self):
        question = parse_questions(self.nested)[0]
        for body, state, child_states in (
            ('상황: 짧은 상황\n행동: 짧은 행동', 'ok', ['ok', 'ok']),
            ('상황: ' + '가' * 201 + '\n행동: 합성 행동', 'over', ['over', 'ok']),
            ('가' * 1001 + '\n상황: 합성 상황\n행동: 합성 행동', 'over', ['ok', 'ok']),
            ('구조를 아직 나누지 않은 합성 초안', 'ambiguous', ['ambiguous', 'ambiguous']),
        ):
            with self.subTest(state=state, child_states=child_states):
                row = check_answer(body, question)
                self.assertEqual(row['state'], state)
                self.assertEqual([s['state'] for s in row['sub_limits']], child_states)
                self.assertEqual(row['limit']['value'], 1000)

    def test_real_common_prefaces_and_footers_still_apply_around_a_local_total(self):
        for scope in ('모든 문항', '각 질문', '전체 답변'):
            common = scope + '은 공백 제외 최소 100자, 최대 1500자.'
            for raw in (common + '\n' + self.nested, self.nested + '\n※ ' + common,
                        self.nested.replace('이 문항의', common + '\n이 문항의')):
                with self.subTest(raw=raw):
                    questions = parse_questions(raw)
                    self.assertEqual([q['limit'] for q in questions],
                        [dict(value=n, minimum=100, unit='chars', without_spaces=True) for n in (1000, 1500)])
                    self.assertEqual([s['limit'] for s in questions[0]['sub_limits']],
                        [dict(value=n, unit='chars', without_spaces=True) for n in (200, 500)])

    def test_true_local_and_common_contradictions_are_still_ambiguous(self):
        for before, after in (('1000자 이내', '최소 1200자, 최대 1000자'),
                              ('1000자 이내', '1000자 이내, 최대 800자'),
                              ('200자 이내', '최소 300자, 최대 200자')):
            with self.subTest(after=after):
                questions = parse_questions(self.nested.replace(before, after))
                self.assertEqual(check_answer('상황: 합성 상황\n행동: 합성 행동', questions[0])['state'], 'ambiguous')
                self.assertIsNone(questions[1]['limit'])
        common = '모든 문항은 최소 1600자, 최대 1500자.\n'
        questions = parse_questions(common + self.nested)
        self.assertTrue(all(q['limit']['ambiguous'] for q in questions))


if __name__ == '__main__':
    unittest.main()
