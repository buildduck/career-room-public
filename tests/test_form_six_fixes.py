"""Realistic Korean form regressions; synthetic data and temporary stores only."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from forms import check_answers, limit_state, measure, parse_questions, strip_length_annotations


class FormSixFixesTests(unittest.TestCase):
    def states(self, raw, *bodies):
        markdown = '\n'.join('## 문항 {}. 답변\n{}'.format(i, body) for i, body in enumerate(bodies, 1))
        return [row['state'] for row in check_answers(markdown, parse_questions(raw))]

    def test_common_preface_bound_checks_every_answer_without_rewriting_questions(self):
        preface = '작성 안내: 모든 문항은 공백 포함 100자 이내로 작성하세요.'
        raw = preface + '\n1. 지원동기\n2. 협업 경험'
        qs = parse_questions(raw)
        self.assertEqual([q['text'] for q in qs], [preface + '\n지원동기', '협업 경험'])
        self.assertEqual([q['limit']['value'] for q in qs], [100, 100])
        self.assertEqual(self.states(raw, '가' * 99, '나' * 121), ['ok', 'over'])

    def test_common_footer_and_unlabelled_common_preface_apply_to_each_question(self):
        for raw in ('각 문항은 공백 제외 100자 이내로 작성하세요.\n1. 지원동기\n2. 협업 경험',
                    '1. 지원동기\n2. 협업 경험\n※ 모든 문항은 공백 제외 100자 이내로 작성하세요.'):
            with self.subTest(raw=raw):
                qs = parse_questions(raw)
                self.assertEqual([q['number'] for q in qs], [1, 2])
                self.assertTrue(all(q['limit']['without_spaces'] for q in qs))
                self.assertEqual(self.states(raw, '가 ' * 75, '나' * 101), ['ok', 'over'])

    def test_wrapped_common_bounds_and_space_rule_apply_to_all_questions(self):
        for common in ('공통 분량:\n100자부터 300자까지\n공백은 제외입니다.',
                       '각 문항은 공백 제외입니다.\n최소 100자\n최대 300자'):
            with self.subTest(common=common):
                qs = parse_questions(common + '\n1. 지원동기\n2. 협업 경험')
                self.assertEqual([q['number'] for q in qs], [1, 2])
                self.assertEqual([q['limit'] for q in qs],
                                 [dict(value=300, minimum=100, unit='chars', without_spaces=True)] * 2)

    def test_common_space_rule_without_common_bound_applies_to_local_bounds(self):
        raw = '모든 문항은 공백은 제외합니다.\n1. 지원동기 (100자 이내)\n2. 협업 경험 (200자 이내)'
        qs = parse_questions(raw)
        self.assertEqual([q['limit']['without_spaces'] for q in qs], [True, True])
        self.assertEqual(self.states(raw, '가 ' * 75, '나 ' * 150), ['ok', 'ok'])

    def test_local_bounds_and_counting_rules_override_only_explicit_common_fields(self):
        raw = ('작성 안내: 각 문항은 최소 100자, 최대 300자, 공백 제외입니다.\n'
               '1. 지원동기 (최대 200자, 공백 포함)\n2. 협업 경험 (최소 150자)')
        qs = parse_questions(raw)
        self.assertEqual(qs[0]['limit'], dict(value=200, minimum=100, unit='chars', without_spaces=False))
        self.assertEqual(qs[1]['limit'], dict(value=300, minimum=150, unit='chars', without_spaces=True))
        self.assertEqual(self.states(raw, '가' * 201, '나' * 149), ['over', 'below_min'])

    def test_local_unit_override_does_not_inherit_a_bound_in_a_different_unit(self):
        raw = ('각 문항은 최소 100자, 최대 300자, 공백 제외.\n'
               '1. 지원동기 (최대 600byte)\n2. 협업 경험')
        qs = parse_questions(raw)
        self.assertEqual(qs[0]['limit'], dict(value=600, unit='bytes', without_spaces=True))
        self.assertEqual(measure('가 ' * 200, qs[0]['limit'])[1], 600)
        self.assertEqual(qs[1]['limit']['minimum'], 100)

    def test_explicit_local_exception_can_allow_more_than_the_common_maximum(self):
        raw = '각 문항은 500자 이내.\n1. 지원동기 (1000자 이내)\n2. 협업 경험'
        self.assertEqual(self.states(raw, '가' * 600, '나' * 600), ['ok', 'over'])

    def test_local_counting_rule_without_another_bound_overrides_common_rule(self):
        raw = '모든 문항은 공백 포함 100자 이내.\n1. 지원동기 (공백은 제외)\n2. 협업 경험'
        self.assertEqual(self.states(raw, '가 ' * 75, '나 ' * 75), ['ok', 'over'])

    def test_conflicting_common_conditions_stay_ambiguous_for_every_question(self):
        for common in ('모든 문항은 최소 500자, 최대 300자.',
                       '각 문항은 공백 포함 100자 이내.\n모든 문항은 공백 제외 200자 이내.'):
            with self.subTest(common=common):
                qs = parse_questions(common + '\n1. 지원동기\n2. 협업 경험')
                self.assertEqual([q['number'] for q in qs], [1, 2])
                for q in qs:
                    self.assertTrue(q['limit']['ambiguous'])
                    self.assertEqual(limit_state(50, q['limit']), 'ambiguous')

    def test_inherited_minimum_and_local_maximum_conflict_is_not_reported_ok(self):
        qs = parse_questions('각 문항은 최소 200자.\n1. 지원동기 (최대 100자)\n2. 협업 경험')
        self.assertTrue(qs[0]['limit']['ambiguous'])
        self.assertEqual(limit_state(150, qs[0]['limit']), 'ambiguous')
        self.assertEqual(limit_state(150, qs[1]['limit']), 'below_min')

    def test_unsupported_common_units_are_not_guessed(self):
        qs = parse_questions('공통 분량: 최대 20단어.\n1. 지원동기\n2. 협업 경험')
        for q in qs:
            self.assertNotIn('unit', q['limit'])
            self.assertEqual(limit_state(measure('가나다', q['limit'])[1], q['limit']), 'ambiguous')

    def test_from_until_notation_enforces_lower_and_upper_bounds(self):
        for annotation in ('100자부터 300자까지 작성', '최소 100자부터 최대 300자까지',
                           '100부터 300자까지', '100글자부터 300글자까지'):
            with self.subTest(annotation=annotation):
                raw = '1. 지원동기 (' + annotation + ')'
                limit = parse_questions(raw)[0]['limit']
                self.assertEqual(limit, dict(value=300, minimum=100, unit='chars', without_spaces=False))
                self.assertEqual(self.states(raw, '가' * 69), ['below_min'])
                self.assertEqual(self.states(raw, '가' * 301), ['over'])
                self.assertEqual(strip_length_annotations(raw), '1. 지원동기')

    def test_generic_preface_does_not_create_a_duplicate_question(self):
        for newline in ('\n', '\r\n', '\r'):
            with self.subTest(newline=newline):
                preface = '자기소개서 유의사항: 개인정보를 쓰지 마세요.'
                qs = parse_questions(newline.join([preface, '1. 지원동기 (100자 이내)', '2. 협업 경험 (200자 이내)']))
                self.assertEqual([q['number'] for q in qs], [1, 2])
                self.assertEqual(qs[0]['text'], preface + newline + '지원동기 (100자 이내)')

    def test_numbered_guidelines_keep_their_numbers_and_original_layout(self):
        for newline in ('\n', '\r\n', '\r'):
            with self.subTest(newline=newline):
                preface = newline.join(['작성 안내:', '1) 본인의 경험만 작성하세요.', '2) 개인정보는 기재하지 마세요.'])
                qs = parse_questions(preface + newline + '1. 지원동기 (100자 이내)' + newline + '2. 협업 경험 (200자 이내)')
                self.assertEqual([q['number'] for q in qs], [1, 2])
                self.assertEqual(qs[0]['text'], preface + newline + '지원동기 (100자 이내)')
                self.assertEqual([q['limit']['value'] for q in qs], [100, 200])

    def test_true_duplicate_questions_after_a_preface_are_not_dropped(self):
        for first, second in (('1.', '1.'), ('1)', '1)'), ('문항 1:', '[문항 1]')):
            with self.subTest(first=first, second=second):
                raw = '작성 안내:\n' + first + ' 지원동기\n' + second + ' 협업 경험\n2. 포부'
                self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 1, 2])

    def test_unnumbered_real_question_is_not_a_generic_instruction(self):
        raw = '지원동기를 작성하세요.\n1. 협업 경험 (200자 이내)'
        self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 1])
        self.assertEqual(parse_questions('협업 경험의 유의사항을 설명하세요.')[0]['text'],
                         '협업 경험의 유의사항을 설명하세요.')

    def test_multiline_indented_peer_bound_is_not_swallowed(self):
        for marker in ('{}.', '{})', '({})', '[{}]'):
            for newline in ('\n', '\r\n'):
                with self.subTest(marker=marker, newline=newline):
                    raw = newline.join([marker.format(1) + ' 지원동기', '(100자 이내)',
                                        '  ' + marker.format(2) + ' 협업 경험', '  (200자 이내)'])
                    qs = parse_questions(raw)
                    self.assertEqual([q['number'] for q in qs], [1, 2])
                    self.assertEqual([q['limit']['value'] for q in qs], [100, 200])
                    self.assertIn(newline + '  (200자 이내)', qs[1]['text'])

    def test_real_nested_numbered_requirements_with_their_own_limits_stay_nested(self):
        raw = ('작성 안내:\n1. 협업 경험\n  1. 상황\n  (100자 이내)\n'
               '  2. 행동\n  (200자 이내)\n2. 포부 (500자 이내)')
        qs = parse_questions(raw)
        self.assertEqual([q['number'] for q in qs], [1, 2])
        self.assertIn('  1. 상황\n  (100자 이내)\n  2. 행동\n  (200자 이내)', qs[0]['text'])

    def test_same_indent_subrequirements_and_nonsequential_parents_are_preserved(self):
        raw = ('자기소개서 유의사항: 개인정보를 쓰지 마세요.\n문항 7: 협업 경험 (500자 이내)\n'
               '1) 당시 상황\n2) 본인 행동\n문항 9: 포부 (300자 이내)')
        qs = parse_questions(raw)
        self.assertEqual([q['number'] for q in qs], [7, 9])
        self.assertIn('\n1) 당시 상황\n2) 본인 행동', qs[0]['text'])

    def test_recommendation_with_subject_particle_is_not_a_required_range(self):
        for annotation in ('권장 분량은 100~200자', '추천 분량은 100자 이상', '권장 분량: 100~200자'):
            with self.subTest(annotation=annotation):
                raw = '지원동기 (' + annotation + ')'
                self.assertIsNone(parse_questions(raw)[0]['limit'])
                self.assertEqual(strip_length_annotations(raw), raw)
                self.assertEqual(self.states(raw, '가' * 69), ['no_limit'])

    def test_common_recommendations_and_project_quantities_do_not_create_required_bounds(self):
        for preface in ('작성 안내: 모든 문항의 권장 분량은 100~200자.',
                        '각 문항에서 2024.03.01~2025.02.28 프로젝트 500건을 설명하세요.',
                        '모든 문항에서 100자부터 300자까지의 문자열 처리 경험을 설명하세요.'):
            with self.subTest(preface=preface):
                qs = parse_questions(preface + '\n1. 지원동기\n2. 협업 경험')
                self.assertEqual([q['number'] for q in qs], [1, 2])
                self.assertEqual([q['limit'] for q in qs], [None, None])

    def test_common_recommended_counting_rule_does_not_override_mandatory_local_rule(self):
        raw = ('모든 문항의 권장 분량은 공백 제외 100~200자.\n'
               '1. 지원동기 (공백 포함 300자 이내)\n2. 협업 경험 (공백 포함 500자 이내)')
        qs = parse_questions(raw)
        self.assertEqual([q['limit']['without_spaces'] for q in qs], [False, False])
        self.assertEqual([q['limit']['value'] for q in qs], [300, 500])

    def test_unrelated_compound_word_is_not_a_common_condition(self):
        qs = parse_questions('1. 안전 항목을 설명하세요. (100자 이내)\n2. 협업 경험 (200자 이내)')
        self.assertEqual([q['limit']['value'] for q in qs], [100, 200])

    def test_subject_particle_space_exclusion_uses_the_correct_character_count(self):
        for rule in ('공백은 제외', '띄어쓰기는 제외', '공백을 제외'):
            with self.subTest(rule=rule):
                raw = '1. 지원동기 (' + rule + ', 100자 이내)'
                q = parse_questions(raw)[0]
                self.assertEqual(measure('가 ' * 74 + '가', q['limit'])[1], 75)
                self.assertEqual(self.states(raw, '가 ' * 74 + '가'), ['ok'])
                self.assertEqual(strip_length_annotations(q['text']), '지원동기')

    def test_colon_question_markers_preserve_the_same_semantic_question_text(self):
        for marker in ('문항 1:', '질문 1：', 'Q1:', '[문항 1]:', '1:'):
            with self.subTest(marker=marker):
                q = parse_questions(marker + ' 지원동기 (100자 이내)')[0]
                self.assertEqual((q['number'], strip_length_annotations(q['text'])), (1, '지원동기'))
        raw = '문항 1: 경험\n2024.03.01 결과 500건\n10:30 작업\n문항 2: 포부'
        self.assertEqual([q['number'] for q in parse_questions(raw)], [1, 2])


class FormSixFixesIntegrationTests(unittest.TestCase):
    def setUp(self):
        import test_writing_flow as fixtures
        self.f = fixtures.WritingFlowTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.assertTrue(Path(self.f.tmp.name).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))

    def save_reviewed(self):
        ctx, plan, eid = self.f.plan()
        review = self.f.review(plan, eid, self.f.answers)
        return self.f.save('six-fixes-save', ctx, plan, review, reader_review_id=self.f.reader(self.f.answers))

    def test_common_bound_prevents_false_ready_after_save_and_refresh(self):
        from writing import Writing
        first, second = self.f.questions
        original = first['question']
        preface = '작성 안내: 모든 문항은 공백 포함 100자 이내로 작성하세요.'
        first.update(question=preface + '\n' + original, limit=100)
        self.f.answers[0]['question'] = first['question']
        second.pop('limit'); second.pop('unit')
        self.f.answers[1]['text'] = self.f.source
        self.f.raw = preface + '\n1. ' + original + '\n2. ' + second['question']
        result = self.save_reviewed()
        self.assertGreater(len(self.f.answers[1]['text']), 100)
        self.assertFalse(result['writing_quality']['ready_to_use'])
        app = self.f.store.get('applications', result['application_id'])
        self.assertFalse(Writing(self.f.store, self.f.api).summary(app)['ready_to_use'])
        self.assertEqual([a['text'] for a in result['answers']], [a['text'] for a in self.f.answers])

    def test_from_until_minimum_prevents_false_ready_without_padding_the_answer(self):
        first = self.f.questions[0]
        first['question'] += ' (100자부터 300자까지 작성)'
        self.f.answers[0]['question'] = first['question']
        self.f.raw = '[문항 1] ' + first['question'] + '\n[문항 2] ' + self.f.questions[1]['question'] + ' (500자 이내)'
        result = self.save_reviewed()
        self.assertFalse(result['writing_quality']['ready_to_use'])
        self.assertEqual(result['answers'][0]['text'], self.f.answers[0]['text'])
        self.assertTrue(any('최소' in i['reason'] for i in result['writing_quality_by_question']['1']['issues']))

    def test_recommended_range_does_not_block_an_otherwise_reviewed_answer(self):
        first = self.f.questions[0]
        first['question'] += ' (권장 분량은 100~200자)'
        first.pop('limit'); first.pop('unit')
        self.f.answers[0]['question'] = first['question']
        self.f.raw = '[문항 1] ' + first['question'] + '\n[문항 2] ' + self.f.questions[1]['question'] + ' (500자 이내)'
        self.assertTrue(self.save_reviewed()['writing_quality']['ready_to_use'])

    def test_partial_save_with_only_number_marker_changed_preserves_untouched_question(self):
        first = self.save_reviewed()
        self.assertTrue(first['writing_quality']['ready_to_use'])
        prior = self.f.store.get('applications', first['application_id'])
        raw = self.f.raw.replace('[문항 1]', '문항 1:')
        second = self.f.api.application_save('six-fixes-partial', self.f.job['id'], self.f.answers[1:],
            application_id=first['application_id'], revision=first['revision'], questions=raw)
        self.assertEqual([q['status'] for q in second['writing_quality']['questions']], ['ready', 'ready'])
        self.assertTrue(second['writing_quality']['ready_to_use'])
        saved = self.f.store.get('applications', first['application_id'])
        self.assertEqual(saved['answers'], prior['answers'])


if __name__ == '__main__':
    unittest.main()
