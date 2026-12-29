"""Baseline-1 parser regressions using synthetic text only."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forms import (answer_sections, check_answers, count, limit_state,
                   parse_questions, replace_answer, strip_length_annotations)


class FormRegressionTests(unittest.TestCase):
    def test_explicit_questions_split_at_every_heading_depth(self):
        for first in range(1, 7):
            for second in range(1, 7):
                for newline in ('\n', '\r\n', '\r'):
                    with self.subTest(first=first, second=second, newline=newline):
                        prefix = '#' * first + ' 문항 1. 지원동기' + newline
                        suffix = '#' * second + ' 문항 2. 협업 경험' + newline + '둘째 본문  '
                        markdown = prefix + '첫 본문' + newline + suffix
                        self.assertEqual([s['body'] for s in answer_sections(markdown)], ['첫 본문', '둘째 본문'])
                        self.assertEqual(replace_answer(markdown, 1, '수정 본문'),
                                         prefix + newline + '수정 본문' + newline * 2 + suffix)
                        self.assertEqual([r['used'] for r in check_answers(markdown,
                            parse_questions('1. 동기 (4자 이내)\n2. 협업 (5자 이내)'))], [4, 5])

    def test_deeper_explicit_question_is_not_a_body_subheading(self):
        for marker in ('문항 77.', '질문 77.', 'Q77:'):
            with self.subTest(marker=marker):
                markdown = '## 문항 1. 경험\n첫 본문\n#### ' + marker + ' 새 문항\n다음 본문'
                self.assertEqual([s['number'] for s in answer_sections(markdown)], [1, 77])
                self.assertEqual([s['body'] for s in answer_sections(markdown)], ['첫 본문', '다음 본문'])

    def test_deeper_body_headings_and_fenced_questions_are_literal(self):
        for fence in ('```', '~~~~'):
            body = '\n'.join(['첫 본문  ', '### 판단과 행동', '  내용', '#### 77. 세부 항목',
                              fence + 'text', '###### 문항 77. 코드 예시', '# 문항 88. 코드 예시',
                              fence, '마지막 문장'])
            markdown = '# 문항 1. 동기\n' + body + '\n## Q2. 협업\n둘째\n# 작성 판단\n메모'
            with self.subTest(fence=fence):
                self.assertEqual([s['body'] for s in answer_sections(markdown)], [body, '둘째'])
                self.assertEqual(check_answers(markdown, parse_questions('1. 동기'))[0]['counts'], count(body))
                self.assertIn('## Q2. 협업\n둘째\n# 작성 판단\n메모', replace_answer(markdown, 1, '수정'))

    def test_pasted_indentation_does_not_merge_independently_bounded_questions(self):
        for marker in ('{}.', '{})', '({})', '[{}]'):
            for newline in ('\n', '\r\n'):
                for indent in ('  ', '\t'):
                    with self.subTest(marker=marker, newline=newline, indent=indent):
                        raw = newline.join([marker.format(1) + ' 지원동기 (500자 이내)',
                                            indent + marker.format(2) + ' 협업 경험 (1000자 이내)',
                                            indent * 2 + marker.format(3) + ' 입사 후 포부 (500자 내로 작성)'])
                        questions = parse_questions(raw)
                        self.assertEqual([q['number'] for q in questions], [1, 2, 3])
                        self.assertEqual([q['limit']['value'] for q in questions], [500, 1000, 500])
                        self.assertTrue(all(not q['limit'].get('ambiguous') for q in questions))

    def test_actual_nested_numbered_requirements_keep_layout_and_parent(self):
        for marker in ('{}.', '{})', '({})', '[{}]'):
            with self.subTest(marker=marker):
                body = '\n'.join(['협업 경험 (1000자 이내)',
                                   '  ' + marker.format(1) + ' 당시 상황',
                                   '  ' + marker.format(2) + ' 본인 역할  ',
                                   '  ' + marker.format(3) + ' 배운 점'])
                questions = parse_questions(marker.format(1) + ' ' + body + '\n' +
                                            marker.format(2) + ' 입사 후 포부 (500자 이내)')
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], body)
                self.assertEqual([q['limit']['value'] for q in questions], [1000, 500])

    def test_nested_numbering_with_its_own_limits_is_not_promoted(self):
        raw = ('1. 협업 경험\n  1. 상황 (100자 이내)\n  2. 행동 (200자 이내)\n'
               '  3. 결과 (300자 이내)\n2. 포부 (500자 이내)')
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertIn('  2. 행동 (200자 이내)', questions[0]['text'])
        self.assertIn('  3. 결과 (300자 이내)', questions[0]['text'])

    def test_ambiguous_indented_numbers_do_not_override_real_subrequirements(self):
        raw = '1. 협업 경험 (1000자 이내)\n  2) 본인의 역할\n  3) 결과\n2. 포부 (500자 이내)'
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertIn('  2) 본인의 역할\n  3) 결과', questions[0]['text'])

    def test_preface_is_preserved_with_first_real_question_without_an_extra_number(self):
        for marker in ('{}.', '{})', '({})', '[{}]', '문항 {}.', '[문항 {}]'):
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(marker=marker, newline=newline):
                    preface = newline.join(['아래 두 문항을 작성하세요.', '', '본인의 경험만 작성하세요.  '])
                    first = '지원동기 (500자 이내)'
                    second = '협업 경험 (500자 이내)'
                    raw = preface + newline + marker.format(1) + ' ' + first + newline + marker.format(2) + ' ' + second
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual([q['text'] for q in questions], [preface + newline + first, second])
                    self.assertEqual([q['limit']['value'] for q in questions], [500, 500])
                    rows = check_answers('## 문항 1. 동기\n' + '가' * 600 + '\n## 문항 2. 협업\n짧음', questions)
                    self.assertEqual([row['state'] for row in rows], ['over', 'ok'])

    def test_unindented_different_marker_restarts_belong_to_their_parent(self):
        for parent, child in (('문항 {}.', '{})'), ('질문 {}.', '({})'),
                              ('Q{}.', '[{}]'), ('{}.', '{})')):
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(parent=parent, child=child, newline=newline):
                    bodies = [newline.join(['지원동기 (500자 이내)', child.format(1) + '회사선택',
                                            '', child.format(2) + '직무선택  ', '선택 이유를 설명하세요.']),
                              newline.join(['협업 경험 (500자 이내)', child.format(1) + '당시상황',
                                            child.format(2) + '본인행동'])]
                    raw = parent.format(1) + ' ' + bodies[0] + newline + parent.format(2) + ' ' + bodies[1]
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual([q['text'] for q in questions], bodies)
                    self.assertEqual([q['limit']['value'] for q in questions], [500, 500])
                    self.assertEqual([row['state'] for row in check_answers(
                        '## 문항 1. 동기\n' + '가' * 600 + '\n## 문항 2. 협업\n짧음', questions)], ['over', 'ok'])

    def test_preface_allows_indented_peers_without_promoting_unnumbered_parent_children(self):
        for indent in ('  ', '\t'):
            with self.subTest(indent=indent):
                preface = '아래 두 문항을 작성하세요.'
                raw = preface + '\n' + indent + '1. 지원동기 (500자 이내)\n' + indent + '2. 협업 경험 (300자 이내)'
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], preface + '\n지원동기 (500자 이내)')
                raw = ('협업 경험을 설명하십시오.\n' + indent + '1) 당시상황 (100자 이내)\n' +
                       indent + '2) 본인행동 (200자 이내)\n문항 2. 포부 (500자 이내)')
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], raw.split('\n문항 2.')[0])

    def test_preface_and_child_lists_preserve_nonsequential_question_numbers(self):
        raw = ('작성 안내: 아래 질문에 답하세요.\n문항 7. 지원동기 (500자 이내)\n'
               '1)회사선택\n2)직무선택\n문항 9. 협업 경험 (300자 이내)')
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [7, 9])
        self.assertEqual([q['text'] for q in questions], [
            '작성 안내: 아래 질문에 답하세요.\n지원동기 (500자 이내)\n1)회사선택\n2)직무선택',
            '협업 경험 (300자 이내)'])

    def test_duplicate_peer_numbers_are_preserved_without_silent_renumbering(self):
        for marker in ('{}.', '{})', '문항 {}.', '[문항 {}]'):
            with self.subTest(marker=marker):
                raw = '\n'.join([marker.format(1) + ' 지원동기 (500자 이내)',
                                 marker.format(1) + ' 협업 경험 (500자 이내)',
                                 marker.format(2) + ' 입사 후 포부'])
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 1, 2])
                self.assertEqual([q['text'] for q in questions],
                                 ['지원동기 (500자 이내)', '협업 경험 (500자 이내)', '입사 후 포부'])

    def test_mixed_peer_markers_and_standalone_unnumbered_text_stay_intact(self):
        raw = '1. 동기 (500자 이내)\n2) 협업 경험 (300자 이내)\n(3) 포부\nQ4. 강점'
        self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 2, 3, 4])
        raw = '협업 경험을 작성하세요.\n본인의 판단과 행동을 설명하세요.'
        self.assertEqual(parse_questions(raw), [dict(number=1, text=raw, limit=None)])

    def test_unnumbered_real_question_is_not_reclassified_as_a_preface(self):
        for next_number in (1, 2):
            with self.subTest(next_number=next_number):
                questions = parse_questions('지원동기를 작성하세요.\n' + str(next_number) + '. 협업 경험을 설명하세요.')
                self.assertEqual([q['number'] for q in questions], [1, next_number])
                self.assertEqual([q['text'] for q in questions],
                                 ['지원동기를 작성하세요.', '협업 경험을 설명하세요.'])

    def test_natural_and_markdown_upper_bounds_are_enforced(self):
        for annotation in ('(500자 내로 작성)', '(500자내로 작성)', '(**500자** 이내)',
                           '(**500**자 이내)', '(__500자__ 이내)', '(**최대 500자**)',
                           '(**300자**~**500자**)', '(300~**500자**)',
                           '(공백 제외 **500자** 이내)'):
            with self.subTest(annotation=annotation):
                question = parse_questions('지원동기 ' + annotation)[0]
                self.assertEqual(question['limit']['value'], 500)
                self.assertEqual(question['limit']['unit'], 'chars')
                self.assertFalse(question['limit'].get('ambiguous'))
                self.assertEqual(limit_state(501, question['limit']), 'over')
                self.assertEqual(strip_length_annotations(question['text']), '지원동기')

    def test_dates_project_quantities_and_markdown_are_not_limits(self):
        for text in ('2026.10.18 프로젝트 **500건**을 설명하세요.',
                     '2024~2026년 프로젝트 500건과 300자격 요건',
                     '**500자** 문자열 처리 프로젝트를 설명하세요.',
                     '500자 내로딩 문자열을 다룬 경험',
                     '프로젝트 **3개** 이상 권장',
                     '2026.10.18 결과 300건, 팀원 10명'):
            with self.subTest(text=text):
                self.assertIsNone(parse_questions(text)[0]['limit'])
                self.assertEqual(strip_length_annotations(text), text)

    def test_recommended_lengths_are_retained_as_text_without_mandatory_bounds(self):
        for annotation in ('300자 이상 권장', '최소 300자 권장', '권장: 300자 이상',
                           '**300자** 이상 작성 권장', '300~500자 권장',
                           '500자 이내 권장'):
            with self.subTest(annotation=annotation):
                text = '지원동기 (' + annotation + ')'
                question = parse_questions(text)[0]
                self.assertIsNone(question['limit'])
                self.assertEqual(question['text'], text)
                self.assertEqual(check_answers('# 문항 1. 동기\n짧음', [question])[0]['state'], 'no_limit')
                self.assertEqual(strip_length_annotations(text), text)

    def test_recommended_and_required_bounds_do_not_conflict(self):
        for text, expected in (
            ('300자 이상 권장, 최대 500자', dict(value=500, unit='chars', without_spaces=False)),
            ('최대 200자, 300자 이상 권장', dict(value=200, unit='chars', without_spaces=False)),
            ('300자 이상 권장 / 1,000byte 이내', dict(value=1000, unit='bytes', without_spaces=False)),
            ('최소 100자, 300자 이상 권장', dict(value=None, minimum=100, unit='chars', without_spaces=False)),
        ):
            with self.subTest(text=text):
                limit = parse_questions(text)[0]['limit']
                self.assertEqual(limit, expected)
                self.assertEqual(limit_state(150, limit), 'ok')
        self.assertEqual(limit_state(299, parse_questions('300자 이상 필수')[0]['limit']), 'below_min')


if __name__ == '__main__':
    unittest.main()
