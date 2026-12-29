"""Scoped Korean form constraints; synthetic text and isolated temporary stores only."""
from pathlib import Path
import sys
import unittest
import tempfile

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from forms import check_answer, check_answers, count, limit_state, measure, parse_questions, strip_length_annotations
from reader_review import limits_for, question_texts_for
from writing import question_limit


class FormSevenFixesTests(unittest.TestCase):
    nested = ('1. 협업 경험 (1000자 이내)\n'
              '  1) 당시 상황 (200자 이내)\n'
              '  2) 본인 행동 (500자 이내)\n'
              '2. 지원동기 (500자 이내)')
    divided = ('1. 지원동기를 작성하세요.\n'
               '2. 강점을 두 가지 항목으로 나누어 작성하세요. 각 항목은 200자 이내로 작성하세요.')

    def row(self, raw, body, number=1):
        return check_answers('## 문항 {}. 합성 답변\n{}'.format(number, body), parse_questions(raw))[0]

    def test_document_title_is_instructions_without_a_false_or_changed_question(self):
        for newline in ('\n', '\r\n', '\r'):
            with self.subTest(newline=newline):
                raw = newline.join(['자기소개서', '1. 지원동기 (500자 이내)', '2. 협업 경험 (700자 이내)'])
                qs = parse_questions(raw)
                self.assertEqual([q['number'] for q in qs], [1, 2])
                self.assertEqual([q['text'] for q in qs], ['지원동기 (500자 이내)', '협업 경험 (700자 이내)'])
                self.assertEqual(qs[0]['instructions'], '자기소개서')
                answers = [dict(number=q['number'], question=strip_length_annotations(q['text']), text='합성 본문') for q in qs]
                self.assertEqual([limit['value'] for limit in limits_for(answers, raw).values()], [500, 700])
                self.assertEqual(strip_length_annotations(question_texts_for(answers, raw)['1']), answers[0]['question'])

    def test_title_does_not_swallow_a_real_unnumbered_question_or_real_duplicates(self):
        raw = '자기소개서\n지원동기를 작성하세요.\n1. 협업 경험 (700자 이내)'
        self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 1])
        self.assertEqual(parse_questions(raw)[0]['text'], '지원동기를 작성하세요.')
        for raw in ('자기소개서\n1. 동기\n1. 경험', raw, '작성 안내:\n1. 동기\n1. 경험'):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, '문항 번호가 중복'):
                limits_for([dict(number=1, question='동기', text='합성')], raw)

    def test_title_and_existing_guidance_preserve_meaningful_instructions(self):
        raw = '자기소개서\n작성 안내: 본인의 경험만 작성하세요.\n1. 지원동기 (500자 이내)\n2. 협업'
        qs = parse_questions(raw)
        self.assertEqual(qs[0]['instructions'], '자기소개서')
        self.assertEqual(qs[0]['text'], '작성 안내: 본인의 경험만 작성하세요.\n지원동기 (500자 이내)')
        raw = '협업 경험의 유의사항과 본인의 행동을 설명하세요. (500자 이내)'
        self.assertEqual(parse_questions(raw)[0]['text'], raw)
        self.assertEqual(len(parse_questions(raw)), 1)

    def test_local_each_item_bound_never_becomes_an_overall_or_sibling_bound(self):
        qs = parse_questions(self.divided)
        self.assertEqual([q['limit'] for q in qs], [None, None])
        self.assertNotIn('sub_limits', qs[0])
        self.assertEqual(qs[1]['sub_limits'][0]['limit']['value'], 200)
        self.assertEqual(qs[1]['sub_limits'][0]['expected_count'], 2)
        self.assertEqual(self.row(self.divided, '가' * 301)['state'], 'no_limit')
        body = '1) ' + '가' * 180 + '\n2) ' + '나' * 190
        row = self.row(self.divided, body, 2)
        self.assertEqual(row['state'], 'ok')
        self.assertEqual([s['used'] for s in row['sub_limits']], [180, 190])
        self.assertIsNone(row['limit'])
        self.assertIsNone(row['used'])

    def test_wrapped_local_each_item_condition_stays_local(self):
        raw = self.divided.replace('작성하세요. 각 항목은 200자 이내로 작성하세요.',
                                   '작성하세요.\n각 항목은\n200자 이내로 작성하세요.')
        qs = parse_questions(raw)
        self.assertEqual([q['limit'] for q in qs], [None, None])
        self.assertEqual(qs[1]['sub_limits'][0]['limit']['value'], 200)
        self.assertEqual(self.row(raw, '1) 합성 강점\n2) 다른 강점', 2)['state'], 'ok')

    def test_global_each_question_preface_and_footer_still_apply(self):
        for scope in ('각 문항', '모든 질문', '전체 답변', '각 항목'):
            common = scope + '은 공백 제외 600자 이내로 작성하세요.'
            for raw in (common + '\n1. 지원동기\n2. 협업 경험',
                        '1. 지원동기\n2. 협업 경험\n※ ' + common):
                with self.subTest(raw=raw):
                    qs = parse_questions(raw)
                    self.assertEqual([q['limit'] for q in qs],
                                     [dict(value=600, unit='chars', without_spaces=True)] * 2)
                    self.assertEqual(self.row(raw, '가 ' * 601)['state'], 'over')

    def test_global_bound_and_local_each_item_bound_keep_separate_scopes(self):
        raw = '각 문항은 600자 이내.\n' + self.divided
        qs = parse_questions(raw)
        self.assertEqual([q['limit']['value'] for q in qs], [600, 600])
        self.assertEqual(qs[1]['sub_limits'][0]['limit']['value'], 200)
        row = self.row(raw, '1) ' + '가' * 190 + '\n2) ' + '나' * 190, 2)
        self.assertEqual(row['state'], 'ok')
        row = self.row(raw, '1) ' + '가' * 201 + '\n2) 합성 강점', 2)
        self.assertEqual(row['state'], 'over')
        self.assertLess(row['used'], 600)

    def test_parent_and_numbered_child_limits_are_separate_and_exact(self):
        qs = parse_questions(self.nested)
        self.assertEqual([q['number'] for q in qs], [1, 2])
        self.assertEqual(qs[0]['text'], self.nested[3:].split('\n2. 지원동기')[0])
        self.assertEqual([q['limit']['value'] for q in qs], [1000, 500])
        self.assertFalse(qs[0]['limit'].get('ambiguous'))
        self.assertEqual([s['limit']['value'] for s in qs[0]['sub_limits']], [200, 500])
        self.assertEqual(qs[0]['limit'], question_limit(dict(limit=1000, unit='with_spaces')))
        self.assertEqual(limits_for([dict(number=1, question='협업 경험', text='합성')], self.nested)['1'], qs[0]['limit'])
        self.assertEqual(measure('가' * 701, qs[0]['limit'])[1], 701)
        self.assertEqual(limit_state(701, qs[0]['limit']), 'ok')

    def test_identifiable_situation_and_action_sections_are_compliant(self):
        for first, second in (('1) 당시 상황:', '2) 본인 행동:'),
                              ('### 당시 상황', '### 본인 행동'), ('상황:', '행동:'),
                              ('**[상황]**', '**[행동]**')):
            with self.subTest(first=first, second=second):
                body = first + '\n' + '가' * 150 + '\n' + second + '\n' + '나' * 400
                row = self.row(self.nested, body)
                self.assertEqual(row['state'], 'ok')
                self.assertEqual([s['used'] for s in row['sub_limits']], [150, 400])
                self.assertEqual(row['counts'], count(body.replace('**', '')))

    def test_numbered_response_paragraphs_do_not_require_extra_headings(self):
        row = self.row(self.nested, '1) ' + '가' * 150 + '\n2) ' + '나' * 400)
        self.assertEqual(row['state'], 'ok')
        self.assertEqual([s['used'] for s in row['sub_limits']], [150, 400])

    def test_child_overflow_is_detected_even_while_total_is_within_1000(self):
        row = self.row(self.nested, '상황: ' + '가' * 201 + '\n행동: ' + '나' * 400)
        self.assertLess(row['used'], 1000)
        self.assertEqual(row['state'], 'over')
        self.assertEqual([s['state'] for s in row['sub_limits']], ['over', 'ok'])

    def test_shared_single_body_helper_matches_markdown_checks_without_rejecting_drafts(self):
        question = parse_questions(self.nested)[0]
        for body, state in (('상황: 합성 상황\n행동: 합성 행동', 'ok'),
                            ('1) ' + '가' * 201 + '\n2) 합성 행동', 'over'),
                            ('하나의 문단에 합쳐 쓴 상황과 행동입니다.', 'ambiguous'), ('', 'ambiguous')):
            with self.subTest(body=body):
                single = check_answer(body, question)
                self.assertEqual(single['state'], state)
                markdown = self.row(self.nested, body)
                self.assertEqual(single, {k: v for k, v in markdown.items() if k not in ('number', 'title')})
                self.assertEqual(single['limit'], question_limit(dict(limit=1000)))
                if state == 'ambiguous':
                    self.assertTrue(any(s.get('issues') for s in single['sub_limits']))
        self.assertEqual(check_answer(None, None), dict(counts=count(''), used=None, limit=None, state='no_limit'))

    def test_unbounded_sibling_marks_a_boundary_without_adding_a_required_length_check(self):
        raw = self.nested.replace('본인 행동 (500자 이내)', '본인 행동')
        question = parse_questions(raw)[0]
        self.assertIsNone(question['sub_limits'][1]['limit'])
        for body in ('상황: ' + '가' * 150 + '\n행동: ' + '나' * 400,
                     '1) ' + '가' * 150 + '\n2) ' + '나' * 400, '상황: ' + '가' * 150):
            with self.subTest(body=body):
                row = check_answer(body, question)
                self.assertEqual(row['state'], 'ok')
                self.assertEqual([(s['number'], s['used']) for s in row['sub_limits']], [(1, 150)])

    def test_duplicate_child_numbers_require_scoped_confirmation_without_corrupting_total(self):
        raw = self.nested.replace('  2) 본인 행동', '  1) 본인 행동')
        row = self.row(raw, '1) 합성 상황과 행동')
        self.assertEqual(row['state'], 'ambiguous')
        self.assertEqual(row['limit'], dict(value=1000, unit='chars', without_spaces=False))

    def test_missing_child_titles_never_raise_when_a_draft_is_unstructured(self):
        raw = '1. 협업 경험 (1000자 이내)\n  1) (200자 이내)\n  2)\n2. 지원동기 (500자 이내)'
        question = parse_questions(raw)[0]
        self.assertEqual(check_answer('구분하지 않은 합성 초안', question)['state'], 'ambiguous')
        self.assertEqual(check_answer('1) 합성 상황\n2) 합성 행동', question)['state'], 'ok')

    def test_unstructured_or_missing_child_boundaries_require_only_scoped_confirmation(self):
        for body in ('상황과 행동을 하나의 문단에 합쳐 작성했습니다.', '상황: 합성 상황',
                     '상황: 첫째\n상황: 중복\n행동: 합성 행동'):
            with self.subTest(body=body):
                row = self.row(self.nested, body)
                self.assertEqual(row['state'], 'ambiguous')
                self.assertFalse(row['limit'].get('ambiguous'))
                self.assertTrue(any(s['state'] == 'ambiguous' and s['issues'] for s in row['sub_limits']))
        for body in ('한 문단에 쓴 강점 두 가지입니다.', '1) 첫 강점', '1) 첫 강점\n1) 중복 강점'):
            with self.subTest(body=body):
                self.assertEqual(self.row(self.divided, body, 2)['state'], 'ambiguous')

    def test_fake_sections_inside_fenced_text_do_not_establish_child_boundaries(self):
        body = '```text\n1) 가짜 상황\n2) 가짜 행동\n```\n구분하지 않은 합성 답변'
        self.assertEqual(self.row(self.nested, body)['state'], 'ambiguous')

    def test_children_without_an_explicit_total_do_not_invent_an_overall_limit(self):
        raw = self.nested.replace('협업 경험 (1000자 이내)', '협업 경험')
        qs = parse_questions(raw)
        self.assertIsNone(qs[0]['limit'])
        self.assertEqual([s['limit']['value'] for s in qs[0]['sub_limits']], [200, 500])
        row = self.row(raw, '상황: 합성 상황\n행동: 합성 행동')
        self.assertEqual(row['state'], 'ok')
        self.assertIsNone(row['used'])

    def test_wrapped_child_limits_and_parent_total_footer_keep_scopes(self):
        raw = ('문항 7: 협업 경험\n1) 당시 상황\n(200자 이내)\n'
               '2) 본인 행동\n(500자 이내)\n전체 답변은 1000자 이내.\n문항 9: 포부 (500자 이내)')
        qs = parse_questions(raw)
        self.assertEqual([q['number'] for q in qs], [7, 9])
        self.assertEqual(qs[0]['limit']['value'], 1000)
        self.assertEqual([s['limit']['value'] for s in qs[0]['sub_limits']], [200, 500])
        self.assertEqual(self.row(raw, '상황: 합성 상황\n행동: 합성 행동', 7)['state'], 'ok')

    def test_child_counting_units_and_space_conventions_are_independent(self):
        raw = ('1. 협업 경험 (공백 포함 1000자 이내)\n'
               '  1) 당시 상황 (공백 제외 6bytes 이내)\n'
               '  2) 본인 행동 (2자 이내)\n2. 지원동기 (500자 이내)')
        qs = parse_questions(raw)
        self.assertEqual(qs[0]['limit'], dict(value=1000, unit='chars', without_spaces=False))
        row = self.row(raw, '상황: 가 나\n행동: 실행')
        self.assertEqual(row['state'], 'ok')
        self.assertEqual([s['used'] for s in row['sub_limits']], [6, 2])
        self.assertEqual(self.row(raw, '상황: 가 나 다\n행동: 실행')['state'], 'over')

    def test_parent_counting_convention_can_be_inherited_without_numeric_bounds(self):
        raw = self.nested.replace('1000자 이내', '공백 제외 최소 300자, 최대 1000자')
        qs = parse_questions(raw)
        for sub in qs[0]['sub_limits']:
            self.assertTrue(sub['limit']['without_spaces'])
            self.assertNotIn('minimum', sub['limit'])
        row = self.row(raw, '상황: ' + '가 ' * 150 + '\n행동: ' + '나 ' * 400)
        self.assertEqual(row['state'], 'ok')
        self.assertEqual([s['used'] for s in row['sub_limits']], [150, 400])

    def test_true_parent_or_child_contradictions_and_unsupported_units_remain_ambiguous(self):
        for raw in (self.nested.replace('1000자 이내', '최소 1200자, 최대 1000자'),
                    self.nested.replace('200자 이내', '최소 300자, 최대 200자'),
                    self.nested.replace('200자 이내', '20단어 이내'),
                    '1. 협업 경험 (1000자 이내, 최대 800자)'):
            with self.subTest(raw=raw):
                self.assertEqual(self.row(raw, '상황: 합성 상황\n행동: 합성 행동')['state'], 'ambiguous')

    def test_legacy_public_shapes_and_count_contracts_are_unchanged(self):
        qs = parse_questions('1. 지원동기 (공백 제외 500자 이내)\n2. 경험')
        self.assertEqual(set(qs[0]), {'number', 'text', 'limit'})
        row = self.row('1. 지원동기 (공백 제외 500자 이내)', '가 나\t🙂')
        self.assertEqual(set(row), {'number', 'title', 'counts', 'limit', 'used', 'state'})
        self.assertEqual(row['counts'], count('가 나\t🙂'))
        self.assertEqual(row['used'], 3)
        self.assertEqual(row['state'], limit_state(row['used'], row['limit']))


class FormSevenFixesWritingIntegrationTests(unittest.TestCase):
    def test_plain_document_title_does_not_make_a_reviewed_normal_plan_stale(self):
        from test_writing_flow import WritingFlowTests
        from writing import Writing
        fixture = WritingFlowTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.assertTrue(Path(fixture.tmp.name).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        fixture.raw = '자기소개서\n' + fixture.raw
        ctx, plan, evidence_id = fixture.plan()
        review = fixture.review(plan, evidence_id, fixture.answers)
        result = fixture.save('title-normal-plan', ctx, plan, review, reader_review_id=fixture.reader(fixture.answers))
        self.assertTrue(result['writing_quality']['ready_to_use'])
        app = fixture.store.get('applications', result['application_id'])
        self.assertTrue(Writing(fixture.store, fixture.api).summary(app)['ready_to_use'])
        self.assertEqual(app['answers'], fixture.answers)
        self.assertEqual(app['questions'], fixture.raw)


if __name__ == '__main__':
    unittest.main()
