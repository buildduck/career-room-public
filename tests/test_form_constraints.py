"""Independent form regressions: no server, store, UI, or private applicant data."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forms import (answer_sections, check_answers, count, limit_state, measure,
                   parse_questions, replace_answer, strip_length_annotations)


class FormConstraintTest(unittest.TestCase):
    def limit(self, text):
        return parse_questions(text)[0]['limit']

    def test_explicit_bounds_and_range_notation(self):
        for text, maximum, minimum, unit in (
            ('300~500자', 500, 300, 'chars'),
            ('300-500자', 500, 300, 'chars'),
            ('300자~500자', 500, 300, 'chars'),
            ('300자 이상500자 이하', 500, 300, 'chars'),
            ('최소200자·최대500자', 500, 200, 'chars'),
            ('최소200자', None, 200, 'chars'),
            ('최소 300자 이상 작성', None, 300, 'chars'),
            ('최대20자', 20, None, 'chars'),
            ('10자미만', 9, None, 'chars'),
            ('200자초과', None, 201, 'chars'),
            ('1,000~1,500byte', 1500, 1000, 'bytes'),
            ('최소 1바이트', None, 1, 'bytes'),
            ('0자 이하', 0, None, 'chars'),
        ):
            with self.subTest(text=text):
                expected = dict(value=maximum, unit=unit, without_spaces=False)
                if minimum is not None:
                    expected['minimum'] = minimum
                self.assertEqual(self.limit(text), expected)

    def test_normal_legacy_upper_limit_dicts_are_unchanged(self):
        for text, maximum, unit, excluded in (
            ('지원동기 (공백 포함 500자 이내)', 500, 'chars', False),
            ('직무 경험 (최대 1,000자, 공백 제외)', 1000, 'chars', True),
            ('강점 (800 bytes)', 800, 'bytes', False),
            ('포부 [500글자 이하]', 500, 'chars', False),
            ('동기 (500자까지)', 500, 'chars', False),
            ('동기 (500자 제한)', 500, 'chars', False),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.limit(text), dict(value=maximum, unit=unit, without_spaces=excluded))

    def test_interposed_space_qualifiers_and_particles_enforce_exact_bounds(self):
        for annotation, unit, excluded, minimum in (
            ('500자(공백 포함) 이내로 작성하세요.', 'chars', False, None),
            ('500글자 [띄어쓰기를 제외하고 계산] 이하로 작성하세요.', 'chars', True, None),
            ('500자를(공백을 포함하여) 작성하세요.', 'chars', False, None),
            ('500자(공백 포함)로 작성하세요.', 'chars', False, None),
            ('500자로 작성하세요.', 'chars', False, None),
            ('500바이트(공백을 제외한) 이내로 작성하세요.', 'bytes', True, None),
            ('**500자**(공백 포함) 이내로 작성하세요.', 'chars', False, None),
            ('300자(공백 제외)~500자(공백 제외) 이내로 작성하세요.', 'chars', True, 300),
            ('300~500bytes(공백 포함)를 입력하세요.', 'bytes', False, 300),
            ('최소300자(공백 포함) 이상, 최대500자(공백 포함) 이하', 'chars', False, 300),
        ):
            with self.subTest(annotation=annotation):
                raw = '1. 지원동기를 ' + annotation
                questions = parse_questions(raw)
                expected = dict(value=500, unit=unit, without_spaces=excluded)
                if minimum is not None:
                    expected['minimum'] = minimum
                self.assertEqual(questions[0]['text'], raw[3:])
                self.assertEqual(questions[0]['limit'], expected)
                for length, state in ((500, 'ok'), (600, 'over')):
                    row = check_answers('## 문항 1. 지원동기\n' + 'a' * length, questions)[0]
                    self.assertEqual((row['used'], row['state']), (length, state))
                self.assertEqual(measure('a ' * 299 + 'a', expected)[1], 300 if excluded else 599)
                if minimum is not None:
                    self.assertEqual(limit_state(299, expected), 'below_min')

    def test_interposed_qualifiers_strip_without_leaving_length_particles(self):
        for annotation in ('500자(공백 포함) 이내로 작성',
                           '500자를(공백 포함) 작성', '500자(공백 제외)로 작성',
                           '300자(공백 제외)~500자(공백 제외) 이내로 작성',
                           '300~500bytes[공백 포함]를 입력'):
            with self.subTest(annotation=annotation):
                self.assertEqual(strip_length_annotations('지원동기 (' + annotation + ')'), '지원동기')
        self.assertEqual(strip_length_annotations('지원동기를 500자(공백 포함) 이내로 작성하세요.'),
                         '지원동기를 작성하세요.')

    def test_explicit_but_unrecognized_qualifiers_are_ambiguous_not_unlimited(self):
        for annotation in ('500자(줄바꿈 제외) 이내로 작성하세요.',
                           '500자(줄바꿈 제외) 이내로 반드시 작성하세요.',
                           '500bytes[영문 기준 별도 계산] 이하로 입력하세요.',
                           '20단어(공백 포함) 이내로 작성하세요.',
                           '300자(공백 포함)~500자(공백 포함) 내외로 작성하세요.'):
            with self.subTest(annotation=annotation):
                questions = parse_questions('지원동기 ' + annotation)
                limit = questions[0]['limit']
                self.assertIsNotNone(limit)
                self.assertTrue(limit['ambiguous'])
                self.assertTrue(limit['issues'])
                self.assertEqual(check_answers('## 문항 1. 답변\n' + '가' * 600, questions)[0]['state'],
                                 'ambiguous')
        self.assertIn('줄바꿈 제외', strip_length_annotations('지원동기 (500자(줄바꿈 제외) 이내로 작성)'))

    def test_interposed_notes_do_not_turn_quantities_or_recommendations_into_bounds(self):
        for text in (
            '500자(공백 포함) 문자열 처리 프로젝트를 설명하세요.',
            '500바이트[공백 제외] 패킷 처리 경험을 설명하세요.',
            '500자(공백 포함) 이내의 문자열 처리 경험을 설명하세요.',
            '최대500바이트(인코딩 기준 별도) 패킷 처리 경험을 설명하세요.',
            '2026.10.19 프로젝트 500건, 300자격 요건을 설명하세요.',
            '지원동기 (500자(공백 포함) 이내로 작성 권장)',
            '지원동기 (권장 분량: 500자(공백 제외) 이내)',
            '지원동기 (300자(공백 제외)~500자(공백 제외) 권장)',
            '지원동기 (500자(공백 포함) 이내(권장))',
            '지원동기 (500자(줄바꿈 제외) 이내로 작성 권장)',
        ):
            with self.subTest(text=text):
                questions = parse_questions(text)
                self.assertIsNone(questions[0]['limit'])
                self.assertEqual(check_answers('## 문항 1. 답변\n' + '가' * 600, questions)[0]['state'], 'no_limit')
                self.assertEqual(strip_length_annotations(text), text)

    def test_recommended_space_rules_do_not_override_required_space_rules(self):
        for recommended, required, excluded in (
            ('공백 제외', '공백 포함', False), ('공백 포함', '공백 제외', True),
        ):
            with self.subTest(recommended=recommended, required=required):
                advice = '권장: 300자(' + recommended + ') 이내'
                raw = '지원동기 (' + advice + '), 최대500자(' + required + ')'
                limit = self.limit(raw)
                self.assertEqual(limit, dict(value=500, unit='chars', without_spaces=excluded))
                self.assertEqual(measure('a ' * 299 + 'a', limit)[1], 300 if excluded else 599)
                self.assertIn(advice, strip_length_annotations(raw))

    def test_new_graduate_form_layout_preserves_questions_and_numbering(self):
        raw = ('[문항 1] 지원 직무를 선택한 이유와 준비 과정을 기술하십시오.\n'
               '(공백 포함 300자 이상 500자 이하)\n'
               '2) 프로젝트에서 본인의 판단과 역할을 구체적으로 기술하십시오.\n'
               '2024.03.01~2025.02.28 활동을 포함할 수 있습니다.\n'
               '(최소 200자·최대 500자, 공백 제외)\n'
               '(3) 입사 후 기여 방안을 기술하십시오. (1,000~1,500byte)\n'
               'Q4. 추가로 전달할 내용을 기술하십시오.')
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [1, 2, 3, 4])
        self.assertTrue(questions[0]['text'].startswith('지원 직무를'))
        self.assertIn('2024.03.01~2025.02.28', questions[1]['text'])
        self.assertEqual(questions[1]['limit'], dict(value=500, minimum=200, unit='chars', without_spaces=True))
        self.assertEqual(questions[2]['limit'], dict(value=1500, minimum=1000, unit='bytes', without_spaces=False))
        self.assertEqual(questions[3]['text'], '추가로 전달할 내용을 기술하십시오.')
        self.assertIsNone(questions[3]['limit'])

    def test_existing_and_bracket_number_formats(self):
        for marker in ('1.', '1)', '(1)', '[문항 1]', '질문 1', 'Q1', 'Q1.', '[1]'):
            with self.subTest(marker=marker):
                self.assertEqual(parse_questions(marker + ' 지원동기 (500자 이내)'), [
                    dict(number=1, text='지원동기 (500자 이내)',
                         limit=dict(value=500, unit='chars', without_spaces=False))])

    def test_dates_periods_and_project_numbers_are_not_length_limits(self):
        for text in (
            '2026년 신입 공채, 2024~2025년 프로젝트 300건을 설명하세요.',
            '프로젝트 기간 2024-2026, 팀원 10명, 1,000건의 데이터를 설명하세요.',
            '500자 문자열 처리 프로젝트의 성과를 설명하세요.',
            '300자격 요건에 대한 본인의 판단을 설명하세요.',
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.limit(text))
                self.assertEqual(strip_length_annotations(text), text)
        questions = parse_questions('1. 프로젝트 경험\n2026.10.18 결과 300건\n1.5배 개선\n2. 지원동기')
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertIn('1.5배 개선', questions[0]['text'])
        self.assertTrue(all(q['limit'] is None for q in questions))

    def test_ambiguous_limits_have_explanations_and_do_not_crash(self):
        for text in (
            '최소500자·최대300자', '500~300자', '최소300자 이하',
            '300자~500bytes', '500자 이하, 1,000bytes 이하',
            '최대20단어', '최대2페이지', '최대500tokens',
            '최대500자 내외', '500자 이하 (공백 포함, 공백 제외)',
            '최대300자 최대500자', '1,00자 이하', '0자 미만',
            '9' * 100 + '자 이하',
        ):
            with self.subTest(text=text):
                limit = self.limit(text)
                self.assertTrue(limit['ambiguous'])
                self.assertTrue(limit['issues'])
                self.assertTrue(all(isinstance(issue, str) and issue for issue in limit['issues']))
                counts, used = measure('가 나', limit)
                self.assertEqual(counts, count('가 나'))
                self.assertEqual(limit_state(used, limit), 'ambiguous')
                self.assertEqual(check_answers('## 문항 1. 답변\n가 나', parse_questions(text))[0]['state'], 'ambiguous')

    def test_approximate_targets_preserve_prompt_without_mandatory_bounds(self):
        for text in ('지원 동기 및 입사 후 포부(600자 내외)',
                     '직무 관련 위주 교내외 활동(600글자 내외)',
                     '지원 동기 1800bytes 내외'):
            with self.subTest(text=text):
                question = parse_questions(text)[0]
                self.assertIn(text, question['text'])
                self.assertIsNone(question['limit'])
                self.assertEqual(check_answers('## 문항 1. 답변\n' + '가' * 604,
                                               [question])[0]['state'], 'no_limit')
        self.assertEqual(self.limit('600자 내외, 최대 700자')['value'], 700)
        self.assertTrue(self.limit('최대 600자 내외')['ambiguous'])
        self.assertTrue(self.limit('600단어 내외')['ambiguous'])

    def test_approximate_line_preserves_following_common_mandatory_bound(self):
        for bound, key, value in [('최대 700자', 'value', 700),
                                  ('최소 500자', 'minimum', 500)]:
            raw = '각 문항 공통 작성 조건\n600자 내외\n' + bound + '\n1. 지원동기\n2. 입사 후 포부'
            questions = parse_questions(raw)
            self.assertEqual(len(questions), 2)
            self.assertTrue(all(q['limit'][key] == value for q in questions))
        rows = check_answers('## 문항 2. 입사 후 포부\n' + '가' * 701,
                             parse_questions('각 문항 공통 작성 조건\n600자 내외\n최대 700자\n1. 지원동기\n2. 입사 후 포부'))
        self.assertEqual(rows[0]['state'], 'over')

    def test_approximate_heading_still_separates_unnumbered_question_from_guide(self):
        qs = parse_questions('작성 안내\n1. 본인의 경험만 작성하세요.\n\n지원동기 (600자 내외)\n2. 입사 후 포부 (700자 이하)')
        self.assertEqual(len(qs), 2)
        self.assertNotIn('본인의 경험만', qs[0]['prompt_text'])
        self.assertTrue(all('본인의 경험만 작성하세요.' in q['review_instructions'] for q in qs))

    def test_count_shape_and_utf8_space_exclusion(self):
        body = '가 나\tA\n🙂\u3000'
        expected = dict(with_spaces=8, without_spaces=4, bytes_utf8=len(body.encode('utf-8')))
        self.assertEqual(count(body), expected)
        limit = self.limit('최대20bytes (공백 제외)')
        self.assertEqual(measure(body, limit), (expected, len('가나A🙂'.encode('utf-8'))))
        limit['without_spaces'] = False
        self.assertEqual(measure(body, limit), (expected, expected['bytes_utf8']))
        self.assertEqual(measure(None, self.limit('최소1바이트 (공백 제외)'))[1], 0)
        self.assertEqual(count(None), dict(with_spaces=0, without_spaces=0, bytes_utf8=0))

    def test_limit_state_boundaries_and_no_invented_short_threshold(self):
        bounded = self.limit('300~500자')
        for used, state in ((299, 'below_min'), (300, 'ok'), (500, 'ok'), (501, 'over')):
            self.assertEqual(limit_state(used, bounded), state)
        for used in (0, 1, 200, 500):
            self.assertEqual(limit_state(used, self.limit('최대500자')), 'ok')
        self.assertEqual(limit_state(199, self.limit('최소200자')), 'below_min')
        self.assertEqual(limit_state(9999, self.limit('최소200자')), 'ok')
        self.assertEqual(limit_state(0, self.limit('최대0자')), 'ok')
        self.assertEqual(limit_state(1, self.limit('최대0자')), 'over')
        self.assertEqual(limit_state(None, None), 'no_limit')
        self.assertEqual(limit_state(10, dict(value=None)), 'no_limit')
        self.assertEqual(limit_state(10, dict(value=5, minimum=20)), 'ambiguous')

    def test_check_answers_uses_shared_states_and_preserves_row_shape(self):
        questions = parse_questions('1. 동기 (최소3자)\n2. 경험 (최대20자)\n3. 포부\n4. 강점 (최대4byte, 공백 제외)')
        rows = check_answers('## 문항 1. 동기\n가나\n## 문항 2. 경험\n짧음\n## 문항 3. 포부\n내용\n## 문항 4. 강점\n가 나', questions)
        self.assertEqual([r['state'] for r in rows], ['below_min', 'ok', 'no_limit', 'over'])
        self.assertEqual([r['used'] for r in rows], [2, 2, None, 6])
        self.assertEqual(rows[0]['title'], '문항 1. 동기')
        self.assertEqual(set(rows[0]), {'number', 'title', 'counts', 'limit', 'used', 'state'})
        for row in rows:
            self.assertEqual(row['state'], limit_state(row['used'], row['limit']))

    def test_strip_legacy_six_annotations_and_new_bounds(self):
        base = '지원 동기와 입사 후 포부를 설명하십시오.'
        for annotation in (
            '(300자 이내)', '(공백 포함 300자 이내)', '(공백 포함300자이내)',
            '(300자이내,공백포함)', '(300자,공백제외)', '[최대300자]',
            '(300~500자)', '(300-500자)', '(300자 이상500자 이하)',
            '(최소200자·최대500자)', '(최소200자)', '(200자초과)',
            '(1,000~1,500byte, 공백 제외)', '(띄어쓰기 제외 500글자 이하)',
        ):
            with self.subTest(annotation=annotation):
                self.assertEqual(strip_length_annotations(base + ' ' + annotation), base)

    def test_strip_preserves_meaningful_parenthetical_instructions(self):
        base = '프로젝트 경험을 설명하십시오.'
        for annotation, expected in (
            ('(300자,팀성과제외)', '(팀성과제외)'),
            ('(300자,팀성과포함)', '(팀성과포함)'),
            ('[최대300자,개인기여만]', '[개인기여만]'),
            ('(최소200자·최대500자, 본인의 판단을 설명)', '(본인의 판단을 설명)'),
            ('(2024~2026년 활동, 3개월 이상 경험)', '(2024~2026년 활동, 3개월 이상 경험)'),
            ('(공백 포함 여부를 설명)', '(공백 포함 여부를 설명)'),
            ('(공백 포함 여부를 설명, 500자 이하)', '(공백 포함 여부를 설명)'),
        ):
            with self.subTest(annotation=annotation):
                stripped = strip_length_annotations(base + ' ' + annotation)
                self.assertEqual(stripped, base + ' ' + expected)
                self.assertNotEqual(stripped, base)
        self.assertNotEqual(strip_length_annotations('지원동기 (500자 이하)'),
                            strip_length_annotations('입사 후 포부 (500자 이하)'))

    def test_answer_sections_and_replacement_keep_unrelated_sections(self):
        markdown = '# 조사\n원문\n## 문항 7. 경험\n가나다\n# 근거\n보존\n'
        self.assertEqual(answer_sections(markdown), [dict(number=7, title='문항 7. 경험', body='가나다')])
        self.assertEqual(replace_answer(markdown, 7, '새 답변'),
                         '# 조사\n원문\n## 문항 7. 경험\n\n새 답변\n\n# 근거\n보존\n')

    def test_nested_question_numbers_preserve_parent_requirements_and_layout(self):
        for indent, child_indent in (('', '  '), ('    ', '      '), ('\t', '\t\t')):
            for newline in ('\n', '\r\n'):
                with self.subTest(indent=indent, newline=newline):
                    raw = newline.join([
                        indent + '[문항 1] 협업 경험 (1,000자 이내)',
                        child_indent + '1) 당시 상황과 공동 목표',
                        '', child_indent + '2) 본인의 역할과 행동  ',
                        child_indent + '3) 결과와 배운 점',
                        indent + '2. 입사 후 포부 (500자 이내)'])
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual(questions[0]['text'], newline.join([
                        '협업 경험 (1,000자 이내)', child_indent + '1) 당시 상황과 공동 목표',
                        '', child_indent + '2) 본인의 역할과 행동  ', child_indent + '3) 결과와 배운 점']))
                    self.assertEqual([q['limit']['value'] for q in questions], [1000, 500])

    def test_indented_top_level_questions_and_explicit_markers_are_not_swallowed(self):
        questions = parse_questions('    1. 동기\n      1) 지원 이유\n    2. 경험\n      2) 본인 역할')
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertIn('      1) 지원 이유', questions[0]['text'])
        questions = parse_questions('  [문항 1]\n    1) 상황\n    [문항 2] 포부\n      1) 실천 계획')
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertEqual(questions[0]['text'], '1) 상황')
        self.assertEqual(questions[1]['text'], '포부\n      1) 실천 계획')

    def test_unnumbered_parent_does_not_promote_its_indented_subitems(self):
        for header in ('협업 경험을 설명하십시오.', '[문항] 협업 경험을 설명하십시오.'):
            with self.subTest(header=header):
                questions = parse_questions('    ' + header + '\n      1) 상황\n      2) 행동\n    [문항 2] 포부')
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], header + '\n      1) 상황\n      2) 행동')

    def test_natural_space_rules_measure_and_strip_together(self):
        for rule, excluded in (
            ('공백을 제외한', True), ('공백를 제외한', True), ('공백을 미포함한', True),
            ('공백을 제외하고 계산', True), ('띄어쓰기빼고', True), ('띄어쓰기를 빼고', True),
            ('공백을 포함한', False), ('공백를 포함한', False), ('띄어쓰기를 포함하여', False),
        ):
            for annotation in (f'({rule} 500자 이내)', f'(500자 이내, {rule})', f'[{rule} 500자]'):
                with self.subTest(annotation=annotation):
                    limit = self.limit('지원동기 ' + annotation)
                    self.assertEqual(limit, dict(value=500, unit='chars', without_spaces=excluded))
                    _, used = measure('가 ' * 299 + '가', limit)
                    self.assertEqual(used, 300 if excluded else 599)
                    self.assertEqual(limit_state(used, limit), 'ok' if excluded else 'over')
                    self.assertEqual(strip_length_annotations('지원동기 ' + annotation), '지원동기')
        limit = self.limit('최대 7바이트 (공백을 제외한)')
        self.assertEqual(measure('가 😀\r\n', limit)[1], 7)
        self.assertTrue(self.limit('500자 이내 (공백을 포함한, 띄어쓰기빼고)')['ambiguous'])
        self.assertEqual(strip_length_annotations('공백을 제외한 이유를 설명 (500자 이하)'),
                         '공백을 제외한 이유를 설명')

    def test_answer_subheadings_and_fenced_fake_questions_preserve_exact_body(self):
        for newline in ('\n', '\r\n', '\r'):
            for fence in ('```', '~~~~'):
                with self.subTest(newline=newline, fence=fence):
                    body = newline.join(['**첫** 문단  ', '', '### 판단과 행동',
                        '  원문의 들여쓰기', '#### 77. 하위 제목', fence + 'text',
                        '## 문항 88. 코드 속 가짜 문항', '# 작성 판단', fence, '마지막 본문'])
                    preface = newline.join([fence + 'text', '## 문항 99. 예시', fence, ''])
                    markdown = preface + '## 문항 1. 협업' + newline + body + newline + newline + \
                        '# 문항 2. 포부' + newline + '둘째 **답변**' + newline + '# 작성 판단' + newline + '검토 메모'
                    sections = answer_sections(markdown)
                    self.assertEqual(sections, [dict(number=1, title='문항 1. 협업', body=body.replace('**첫**', '첫')),
                                               dict(number=2, title='문항 2. 포부', body='둘째 답변')])
                    checks = check_answers(markdown, parse_questions('1. 협업 (80자 이내)\n2. 포부 (20자 이내)'))
                    self.assertEqual(checks[0]['counts'], count(body.replace('**첫**', '첫')))
                    self.assertEqual(checks[0]['state'], 'over')
                    tail = '# 문항 2. 포부' + newline + '둘째 **답변**' + newline + '# 작성 판단' + newline + '검토 메모'
                    self.assertEqual(replace_answer(markdown, 1, '새 본문'),
                                     preface + '## 문항 1. 협업' + newline * 2 + '새 본문' + newline * 2 + tail)
                    self.assertEqual(replace_answer(markdown, 99, '바꾸면 안 됨'), markdown)

    def test_fence_closure_requires_the_same_character_and_enough_markers(self):
        body = '````text\n## 문항 9. 코드\n```\n# 작성 판단\n~~~~\n````\n### 결과\n보존'
        markdown = '## 문항 1. 경험\n' + body + '\n## 작성 판단\n메모\n## 문항 2. 포부\n둘째'
        self.assertEqual([s['body'] for s in answer_sections(markdown)], [body, '둘째'])
        self.assertEqual(answer_sections('## 문항 1. 경험\n~~~\n## 문항 9. 미닫힌 코드'),
                         [dict(number=1, title='문항 1. 경험', body='~~~\n## 문항 9. 미닫힌 코드')])


if __name__ == '__main__':
    unittest.main()
