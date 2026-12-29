"""Document headings and guidance boundaries using synthetic, isolated draft saves."""
import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from forms import check_answer, parse_questions, strip_length_annotations
from reader_review import limits_for
from workspace import call_tool
import test_writing_flow as fixtures


HEADERS = ('### {number}. {text}', '**{number}. {text}**', 'circled')


def heading(style, number, text):
    if style == 'circled':
        return chr(ord('①') + number - 1) + ' ' + text
    return style.format(number=number, text=text)


class FormPreservingDraftsTests(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.WritingFlowTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.assertTrue(Path(fixture.tmp.name).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        return fixture

    def test_document_headers_preserve_common_guidance_prompt_and_child_limits(self):
        for style in HEADERS:
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(style=style, newline=newline):
                    guide = '작성 안내: 모든 문항은 공백 제외 800자 이내로 작성하세요.'
                    prompt = '협업 **경험** (300자 이내)'
                    children = newline.join(['  1) 당시 상황 (120자 이내)',
                                             '  2) 본인 행동 (200자 이내)',
                                             '### 참고 사항', '2026.10.19 기록은 사례의 날짜입니다.'])
                    raw = newline.join(['자기소개서', guide, heading(style, 1, prompt), children,
                                        heading(style, 2, '지원동기 (500자 이내)')])
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual(questions[0]['instructions'], '자기소개서')
                    self.assertEqual(questions[0]['text'], newline.join([guide, prompt, children]))
                    self.assertEqual(questions[0]['prompt_text'], newline.join([prompt, children]))
                    self.assertEqual(questions[1]['text'], '지원동기 (500자 이내)')
                    self.assertEqual([q['limit'] for q in questions],
                                     [dict(value=n, unit='chars', without_spaces=True) for n in (300, 500)])
                    self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [120, 200])
                    self.assertEqual(check_answer('상황: ' + '가' * 121 + '\n행동: 합성 행동', questions[0])['state'], 'over')

    def test_first_question_then_next_question_is_saved_through_call_tool(self):
        for style in HEADERS:
            with self.subTest(style=style):
                fixture = self.fixture()
                guide = '작성 안내:\n1. 본인의 경험만 작성하세요.\n2. 개인정보는 기재하지 마세요.'
                raw = guide + '\n' + '\n'.join(heading(style, q['number'], q['question'] + f" ({q['limit']}자 이내)")
                                                   for q in fixture.questions)
                answers = copy.deepcopy(fixture.answers)
                answers[0]['text'] = '  ' + answers[0]['text'] + '\r\n\r\n원문 보존😀  '
                answers[1]['text'] += '\n\n둘째 답변의 끝 공백  '
                original = copy.deepcopy(answers)
                preserved = fixture.store.snapshot(('career_documents', 'memories', 'representative_experiences'))
                context = call_tool(fixture.store, 'career_context', dict(job_id=fixture.job['id'], query='합성 문항별 초안 저장'))
                first_args = dict(request_id='preserving-first', job_id=fixture.job['id'], context_id=context['context_id'],
                                  answers=answers[:1], questions=raw)
                first = call_tool(fixture.store, 'career_application_save', first_args)
                first_file = Path(first['path']).read_bytes()
                first_version = copy.deepcopy(fixture.store.get('application_versions', first['version_id']))
                self.assertEqual([a['number'] for a in first['answers']], [1])
                self.assertEqual([q['number'] for q in first['missing_questions']], [2])
                self.assertEqual(first['answers'][0]['text'], answers[0]['text'])
                self.assertIn(answers[0]['text'], first_file.decode('utf-8'))
                self.assertEqual(fixture.store.get('applications', first['application_id'])['questions'], raw)
                context = call_tool(fixture.store, 'career_context', dict(application_id=first['application_id'], query='합성 다음 문항 추가'))
                second = call_tool(fixture.store, 'career_application_save', dict(
                    request_id='preserving-next', job_id=fixture.job['id'], application_id=first['application_id'],
                    revision=first['revision'], context_id=context['context_id'], answers=answers[1:], questions=raw))
                saved = fixture.store.get('applications', first['application_id'])
                self.assertEqual(second['application_id'], first['application_id'])
                self.assertEqual(second['revision'], first['revision'] + 1)
                self.assertEqual([a['number'] for a in second['answers']], [1, 2])
                self.assertEqual([a['text'] for a in second['answers']], [a['text'] for a in answers])
                self.assertEqual(saved['questions'], raw)
                self.assertEqual(saved['answers'], answers)
                self.assertEqual(second['missing_questions'], [])
                self.assertEqual(len(fixture.store.list('applications')), 1)
                self.assertEqual(Path(first['path']).read_bytes(), first_file)
                self.assertEqual(fixture.store.get('application_versions', first['version_id']), first_version)
                self.assertEqual(fixture.store.snapshot(tuple(preserved)), preserved)
                self.assertEqual(answers, original)
                self.assertFalse(second['writing_quality']['ready_to_use'])
                input_id = hashlib.sha256(first_args['request_id'].encode()).hexdigest()[:32]
                self.assertEqual(fixture.store.get('career_inputs', input_id)['payload']['questions'], raw)
                self.assertEqual(fixture.store.get('career_inputs', input_id)['payload']['answers'], answers[:1])
                self.assertTrue(call_tool(fixture.store, 'career_application_save', first_args)['replay'])

    def test_same_style_guide_restart_needs_no_blank_line(self):
        styles = ('{number}. {text}', '{number}) {text}', '({number}) {text}', '[{number}] {text}') + HEADERS
        for style in styles:
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(style=style, newline=newline):
                    guide = newline.join(['작성 안내:', heading(style, 1, '본인의 경험만 작성하세요.'),
                                          heading(style, 2, '개인정보는 기재하지 마세요.')])
                    raw = newline.join([guide, heading(style, 1, '실제문항(300자이내)'),
                                        heading(style, 2, '다음문항(500자이내)')])
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 2])
                    self.assertEqual([q['text'] for q in questions],
                                     [guide + newline + '실제문항(300자이내)', '다음문항(500자이내)'])
                    self.assertEqual(questions[0]['prompt_text'], '실제문항(300자이내)')
                    self.assertEqual([q['limit']['value'] for q in questions], [300, 500])

    def test_numbered_common_rule_keeps_its_limit_for_each_question_without_blank(self):
        for style in HEADERS:
            with self.subTest(style=style):
                guide = '\n'.join(['작성 안내:', heading(style, 1, '본인의 경험만 작성하세요.'),
                                   heading(style, 2, '모든 문항은 공백 제외 800자 이내로 작성하세요.')])
                raw = guide + '\n' + heading(style, 1, '지원동기') + '\n' + heading(style, 2, '협업 경험 (500자 이내)')
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], guide + '\n지원동기')
                self.assertEqual([q['limit'] for q in questions],
                                 [dict(value=n, unit='chars', without_spaces=True) for n in (800, 500)])

    def test_real_duplicate_questions_are_rejected_by_native_save_and_keep_raw_input(self):
        for style in HEADERS:
            with self.subTest(style=style):
                fixture = self.fixture()
                guide = '작성 안내:\n1. 본인의 경험만 작성하세요.\n2. 개인정보는 기재하지 마세요.'
                raw = guide + '\n' + '\n'.join([heading(style, 1, '지원동기 (300자 이내)'),
                                               heading(style, 1, '협업 경험 (500자 이내)'),
                                               heading(style, 2, '입사 후 포부')])
                self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 1, 2])
                with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                    limits_for(fixture.answers, raw)
                context = call_tool(fixture.store, 'career_context', dict(job_id=fixture.job['id'], query='합성 중복 문항 보존 검사'))
                args = dict(request_id='preserving-duplicate', job_id=fixture.job['id'], context_id=context['context_id'],
                            answers=fixture.answers[:1], questions=raw)
                with self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                    call_tool(fixture.store, 'career_application_save', args)
                self.assertEqual(fixture.store.list('applications'), [])
                input_id = hashlib.sha256(args['request_id'].encode()).hexdigest()[:32]
                pending = fixture.store.get('career_inputs', input_id)
                self.assertEqual(pending['status'], 'pending')
                self.assertEqual(pending['payload']['questions'], raw)
                self.assertEqual(pending['payload']['answers'], args['answers'])

    def test_guide_matching_does_not_hide_real_wrapped_or_inline_limits(self):
        for first in ('본인의 경험만 작성하세요. (300자 이내)',
                      '본인의 경험만 작성하세요.\n(300자 이내)',
                      '300자 이내로 본인의 경험만 작성하세요.'):
            for marker in ('1.', '[문항 1]'):
                with self.subTest(first=first, marker=marker):
                    raw = '작성 안내:\n1. ' + first + '\n' + marker + ' 실제문항 (500자 이내)\n2. 포부'
                    questions = parse_questions(raw)
                    self.assertEqual([q['number'] for q in questions], [1, 1, 2])
                    self.assertIn(first, questions[0]['text'])
                    self.assertEqual(questions[0]['limit']['value'], 300)

    def test_changed_marker_guidance_does_not_hide_indented_child_requirements(self):
        for marker in ('{number}. {text}', '{number}) {text}') + HEADERS:
            with self.subTest(marker=marker):
                children = '\n'.join('  ' + heading(marker, n, text) for n, text in (
                    (1, '당시 상황 (200자 이내)'), (2, '본인 행동 (500자 이내)')))
                raw = '작성 안내:\n1. 본인의 경험만 작성하세요.\n' + children + '\n2. 지원동기'
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], '작성 안내:\n본인의 경험만 작성하세요.\n' + children)
                self.assertIsNone(questions[0]['limit'])
                self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [200, 500])

    def test_new_headers_keep_nested_numbers_dates_and_unlabelled_subheadings_in_parent(self):
        for style in HEADERS:
            with self.subTest(style=style):
                body = '\n'.join(['협업 경험 (1000자 이내)', '### 당시 상황',
                                  '2026.10.19에 시작한 합성 활동입니다.',
                                  '  ' + heading(style, 1, '상황 (200자 이내)'),
                                  '  ' + heading(style, 2, '행동 (500자 이내)')])
                raw = heading(style, 1, body.split('\n', 1)[0]) + '\n' + body.split('\n', 1)[1] + '\n' + heading(style, 2, '포부')
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], body)
                self.assertEqual(questions[0]['limit']['value'], 1000)
                self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [200, 500])
                self.assertIsNone(questions[1]['limit'])

    def test_deeper_markdown_numbered_subheadings_stay_with_the_parent(self):
        raw = ('### 1. 협업 경험 (1000자 이내)\n#### 1. 상황 (200자 이내)\n'
               '#### 2. 행동 (500자 이내)\n### 2. 포부 (300자 이내)')
        questions = parse_questions(raw)
        self.assertEqual([q['number'] for q in questions], [1, 2])
        self.assertEqual(questions[0]['text'], raw[7:].split('\n### 2.')[0])
        self.assertEqual([s['limit']['value'] for s in questions[0]['sub_limits']], [200, 500])

    def test_circled_numbers_are_normalized_without_renumbering_or_duplicate_hiding(self):
        raw = '① 첫 문항 (300자 이내)\n⑨ 아홉째 문항\n⑳ 스무째 문항'
        self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 9, 20])
        self.assertEqual([q['number'] for q in parse_questions(raw + '\n⑳ 중복 문항')], [1, 9, 20, 20])

    def test_decorated_dates_and_decimal_numbers_are_not_promoted_to_questions(self):
        for line in ('### 2026.10.19 합성 활동', '**2026-10-19** 합성 날짜',
                     '### **2026/10/19 합성 날짜**', '### 1.5배 변화는 확인하지 않았습니다.'):
            with self.subTest(line=line):
                raw = '### 1. 협업 경험 (300자 이내)\n' + line + '\n### 2. 지원동기 (500자 이내)'
                questions = parse_questions(raw)
                self.assertEqual([q['number'] for q in questions], [1, 2])
                self.assertEqual(questions[0]['text'], '협업 경험 (300자 이내)\n' + line)
                self.assertEqual([q['limit']['value'] for q in questions], [300, 500])

    def test_bold_heading_followed_by_conditions_keeps_their_meaning_and_bounds(self):
        prompt = '협업 **경험**'
        conditions = ' (팀성과 제외, 공백 제외 300자 이내)'
        question = parse_questions('**1. ' + prompt + '**' + conditions)[0]
        self.assertEqual(question['text'], prompt + conditions)
        self.assertEqual(question['limit'], dict(value=300, unit='chars', without_spaces=True))
        ordinary = parse_questions('1. **협업 경험**' + conditions)[0]
        self.assertEqual(ordinary['text'], '**협업 경험**' + conditions)
        self.assertIn('팀성과 제외', strip_length_annotations(question['text']))

    def test_heading_wrappers_do_not_strip_meaning_or_change_length_semantics(self):
        for style in HEADERS + ('**{number}.** {text}', '### **{number}. {text}**'):
            with self.subTest(style=style):
                prompt = '경험 **원문** (팀성과 제외, 공백 제외 최소 200자, 최대 300자)'
                question = parse_questions(heading(style, 1, prompt))[0]
                self.assertEqual(question['text'], prompt)
                self.assertEqual(question['limit'], dict(value=300, minimum=200, unit='chars', without_spaces=True))
                normalized = strip_length_annotations(question['text'])
                self.assertIn('팀성과 제외', normalized)
                self.assertNotEqual(normalized, strip_length_annotations(prompt.replace('팀성과 제외', '팀성과 포함')))
                self.assertEqual(check_answer('가 ' * 301, question)['state'], 'over')
                self.assertEqual(check_answer('가' * 199, question)['state'], 'below_min')


if __name__ == '__main__':
    unittest.main()
