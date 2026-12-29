"""Synthetic contradictions through both native record and the existing repair loop."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career_experiences import CareerExperiences, CANDIDATE_SCHEMA, SCHEMA
from experience_grounding import GROUNDING_NOTE, validate_grounding
from store import Store

SOURCE = '4인 팀의 좌석 예약 프로젝트에서 안내 문서를 작성했습니다. 개발은 다른 팀원이 맡았습니다.'
HONEST = '이용 안내 문서를 문서화했으며 개발은 다른 팀원이 담당했습니다.'
WRONG = '예약 API를 직접 개발하여 오류율을 90% 줄였습니다.'


class GroundingRules(unittest.TestCase):
    def test_role_inversion_rejected_even_without_invented_number(self):
        with self.assertRaisesRegex(ValueError, '역할'):
            validate_grounding('예약 API를 직접 구현했습니다.', SOURCE)
        with self.assertRaisesRegex(ValueError, '역할'):
            validate_grounding('예약 API를 구축했습니다.', SOURCE)

    def test_documented_team_development_cannot_become_personal_development(self):
        quote = '4인 팀으로 예약 서비스를 개발했습니다. 저는 안내 문서를 작성했습니다.'
        with self.assertRaisesRegex(ValueError, '역할'):
            validate_grounding('제가 예약 서비스를 구현했습니다.', quote)
        validate_grounding('팀이 예약 서비스를 구현했고 저는 안내 문서를 문서화했습니다.', quote)

    def test_leadership_not_inferred_from_participation(self):
        with self.assertRaisesRegex(ValueError, '역할'):
            validate_grounding('개발을 총괄했습니다.', '동료가 개발을 맡았고 저는 안내 문서를 작성했습니다.')

    def test_honest_negative_role_and_paraphrase_are_allowed(self):
        validate_grounding(HONEST, SOURCE)
        validate_grounding('개발을 맡지 않았고 이용 안내 문서를 문서화했습니다.', SOURCE)

    def test_explicit_negative_cannot_be_flipped_to_a_positive(self):
        quote = '저는 코드를 개발하지 않았습니다. 안내 문서 작성만 담당했습니다.'
        with self.assertRaisesRegex(ValueError, '부정'):
            validate_grounding('코드를 직접 구현했습니다.', quote)
        validate_grounding('직접 구현하지 않았으며 안내 문서를 작성했습니다.', quote)

    def test_unsupported_negative_is_also_rejected(self):
        with self.assertRaisesRegex(ValueError, '부정'):
            validate_grounding('저는 개발을 맡지 않았습니다.', '저는 예약 서비스 개발과 테스트를 맡았습니다.')

    def test_negative_copula_is_not_treated_as_a_developer_role(self):
        quote = '저는 개발자가 아닙니다. 안내 문서 작성만 담당했습니다.'
        with self.assertRaises(ValueError): validate_grounding('저는 개발자였습니다.', quote)
        validate_grounding('개발자가 아니며 안내 문서를 문서화했습니다.', quote)

    def test_team_member_assignment_and_personalization_project_are_not_self_roles(self):
        with self.assertRaises(ValueError):
            validate_grounding('제가 API를 개발했습니다.', '팀원이 API를 개발했습니다. 저는 문서를 작성했습니다.')
        with self.assertRaises(ValueError):
            validate_grounding('개인화 서비스를 직접 개발했습니다.', '팀이 개인화 서비스를 개발했습니다. 저는 문서를 작성했습니다.')
        with self.assertRaises(ValueError):
            validate_grounding('예약 API를 구현했습니다.', '팀원들이 예약 API를 개발했습니다. 저는 문서를 작성했습니다.')

    def test_english_ownership_and_negation_are_not_flipped(self):
        quote = 'Another teammate developed the API. I wrote the documentation and did not develop the API.'
        with self.assertRaises(ValueError):
            validate_grounding('I implemented the API.', quote)
        validate_grounding('I documented the process and did not implement the API.', quote)
        with self.assertRaises(ValueError):
            validate_grounding('I implemented the API.', "I didn't develop the API. I wrote the documentation.")

    def test_invented_value_rejected_using_only_selected_quote(self):
        with self.assertRaisesRegex(ValueError, '수치'):
            validate_grounding('오류율을 90% 줄였습니다.', SOURCE)

    def test_same_digits_with_different_unit_are_rejected(self):
        with self.assertRaisesRegex(ValueError, '단위'):
            validate_grounding('오류율을 4% 줄였습니다.', '4인 팀으로 일하며 안내 문서를 작성했습니다.')
        with self.assertRaisesRegex(ValueError, '단위'):
            validate_grounding('시료 12파운드를 검토했습니다.', '시료 12온스를 검토했습니다.')

    def test_spelled_out_quantities_cannot_bypass_number_checks(self):
        for content in ('오류율을 구십 퍼센트 줄였습니다.', '오류율을 절반으로 줄였습니다.'):
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, '수치'):
                validate_grounding(content, '오류율을 10% 줄였습니다.')
        validate_grounding('오류율을 십 퍼센트 줄였습니다.', '오류율을 10% 줄였습니다.')
        validate_grounding('오류율을 50% 줄였습니다.', '오류율을 절반으로 줄였습니다.')

    def test_same_percent_with_different_metric_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '지표'):
            validate_grounding('정확도는 90%였습니다.', '팀의 오류율은 90%였습니다. 이를 기록했습니다.')

    def test_normalized_counts_and_exact_unit_conversions_are_allowed(self):
        validate_grounding('네 명 팀의 안내 문서를 작성했습니다.', SOURCE)
        validate_grounding('처리 시간은 120초였습니다.', '처리 시간은 2분으로 측정되었습니다.')
        validate_grounding('비용 1,200원을 절감했습니다.', '비용 1200원을 줄였습니다.')
        validate_grounding('오류율을 10퍼센트 줄였습니다.', '오류율을 10% 감소시켰습니다.')
        validate_grounding('시료 1000ml를 검토했습니다.', '시료 1리터를 검토했습니다.')

    def test_team_metric_cannot_become_personal_metric(self):
        quote = '팀 전체 사용자는 50명이었습니다. 저는 안내 문서를 작성했습니다.'
        with self.assertRaisesRegex(ValueError, '본인 성과'):
            validate_grounding('저의 사용자는 50명이었습니다.', quote)
        validate_grounding('팀 전체 이용자는 50명이고 저는 안내 문서를 문서화했습니다.', quote)

    def test_omitting_team_attribution_does_not_make_a_metric_personal(self):
        with self.assertRaisesRegex(ValueError, '본인 성과'):
            validate_grounding('이용자는 50명이었습니다.', '팀 사용자는 50명이었습니다. 저는 안내 문서를 작성했습니다.')

    def test_target_number_cannot_become_a_measured_result(self):
        with self.assertRaisesRegex(ValueError, '목표'):
            validate_grounding('오류율을 90% 줄였습니다.', '오류율을 90% 줄이는 것이 목표였으며 성과는 측정하지 않았습니다.')

    def test_unmeasured_result_cannot_be_asserted_even_without_a_number(self):
        quote = '안내 문서를 작성했습니다. 오류 감소 여부는 측정하지 않았습니다.'
        with self.assertRaisesRegex(ValueError, '성과'):
            validate_grounding('안내 문서를 작성하여 오류를 줄였습니다.', quote)
        validate_grounding('안내 문서를 문서화했고 오류 감소 여부는 측정하지 않았습니다.', quote)

    def test_personal_unmeasured_result_does_not_discard_team_count(self):
        quote = '팀 전체 이용자는 50명이었습니다. 개인 성과 수치는 측정하지 않았습니다.'
        validate_grounding('팀 전체 사용자는 50명이며 개인 성과는 정량화하지 않았습니다.', quote)
        with self.assertRaisesRegex(ValueError, '성과'):
            validate_grounding('개인 성과를 측정했습니다.', quote)

    def test_new_benefit_without_any_support_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '성과'):
            validate_grounding('안내 문서를 작성하여 업무 효율을 향상했습니다.', '안내 문서를 작성하고 전달했습니다.')

    def test_no_domain_or_whole_summary_substring_requirement(self):
        validate_grounding('신입 직원 세 명에게 회계 실무를 가르쳤습니다.', '신입 직원 3명에게 회계 실무 교육을 진행했습니다.')
        validate_grounding('생산 공정의 위험을 분석하고 점검했습니다.', '생산 공정의 위험 요소를 분석하며 안전 검토를 수행했습니다.')
        self.assertNotIn(HONEST, SOURCE)
        validate_grounding(HONEST, SOURCE)


class GroundingRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.environment = patch.dict(os.environ, {'CODEX_HOME': str(Path(self.tmp.name)/'empty-config')})
        self.environment.start(); self.addCleanup(self.environment.stop)
        self.store = Store(Path(self.tmp.name)/'data', recover=False); self.addCleanup(self.store.close)
        self.api = CareerExperiences(self.store)

    def doc(self, text=SOURCE):
        return self.store.create('career_documents', text=text, title='합성 경험.md', sha256='synthetic',
                                 scope='shared', status='active', source_type='user_document')

    def candidate(self, content=HONEST, quote=SOURCE, uncertainty=''):
        return dict(content=content, quote=quote, uncertainty=uncertainty)

    def prepare(self, doc, native=True):
        return self.api.prepare([doc['id']], native=native)['prepared_ids'][0]

    def bridge(self, responses):
        class Bridge:
            def __init__(self): self.calls = []; self.closed = False
            def connect(self, **kwargs): return {'connected': True}
            def experience_suggestions(self, chunk, model, repair_hint=''):
                self.calls.append((chunk['index'], model, repair_hint))
                return json.dumps({'candidates': responses[min(len(self.calls)-1, len(responses)-1)]}, ensure_ascii=False)
            def close(self): self.closed = True
        return Bridge()

    def test_actual_record_rejects_review_counterexample_atomically(self):
        doc = self.doc(); jid = self.prepare(doc)
        before = self.store.snapshot(('memories', 'settings', 'career_documents'))
        with self.assertRaisesRegex(ValueError, '수치'):
            self.api.record(jid, 0, [self.candidate(), self.candidate(WRONG)])
        self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertFalse(self.api.chunk(jid, 0)['already_recorded'])
        self.assertEqual(self.store.get('career_documents', doc['id'])['text'], SOURCE)
        self.assertEqual(self.prepare(doc), jid)
        self.assertEqual(self.api.record(jid, 0, [self.candidate()])['saved'], 1)

    def test_caveat_does_not_bypass_unsupported_role_or_number(self):
        jid = self.prepare(self.doc())
        for content in (WRONG, '제가 예약 API를 개발했습니다.'):
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.api.record(jid, 0, [self.candidate(content, uncertainty='본인 역할과 수치는 확인이 필요합니다.')])
        self.assertEqual(self.store.list('memories'), [])

    def test_number_elsewhere_in_document_does_not_support_selected_quote(self):
        doc = self.doc(SOURCE+'\n다른 활동의 오류율 감소 목표는 90%였습니다.')
        jid = self.prepare(doc)
        with self.assertRaisesRegex(ValueError, '수치'):
            self.api.record(jid, 0, [self.candidate(WRONG)])

    def test_legacy_native_schema_and_honest_claim_remain_compatible(self):
        self.assertEqual(set(CANDIDATE_SCHEMA['required']), {'content', 'quote', 'uncertainty'})
        self.assertFalse(CANDIDATE_SCHEMA['additionalProperties'])
        self.assertFalse(SCHEMA['additionalProperties'])
        jid = self.prepare(self.doc())
        self.api.record(jid, 0, [self.candidate()])
        memory = self.store.active_memories()[0]
        self.assertEqual(memory['verification'], 'source_derived')
        self.assertEqual(memory['source_quote'], SOURCE)
        self.assertIn(GROUNDING_NOTE, memory['limitations'])
        self.assertIn(GROUNDING_NOTE, self.api.status()['note'])
        self.assertIn('미측정', self.api.chunk(jid, 0)['instructions'])

    def test_existing_single_repair_can_fix_grounding_error(self):
        jid = self.prepare(self.doc(), native=False)
        bridge = self.bridge([[self.candidate(WRONG)], [self.candidate()]])
        result = self.api.run([jid], bridge)
        self.assertEqual((result['completed'], result['errors']), (1, 0))
        self.assertEqual(len(bridge.calls), 2)
        self.assertEqual(bridge.calls[0][2], '')
        self.assertIn('수치', bridge.calls[1][2])
        self.assertTrue(bridge.closed)
        self.assertEqual(self.store.active_memories()[0]['content'], HONEST)

    def test_two_bad_attempts_remain_retryable_without_saving_candidate(self):
        doc = self.doc(); jid = self.prepare(doc, native=False)
        bridge = self.bridge([[self.candidate('제가 예약 API를 개발했습니다.')]])
        result = self.api.run([jid], bridge)
        self.assertEqual((result['completed'], result['errors']), (0, 1))
        self.assertEqual(len(bridge.calls), 2)
        self.assertTrue(bridge.closed)
        self.assertEqual(self.store.list('memories'), [])
        self.assertFalse(self.api.chunk(jid, 0)['already_recorded'])
        self.assertEqual(self.store.get('career_documents', doc['id'])['text'], SOURCE)
        self.assertEqual(self.prepare(doc, native=False), jid)
        self.assertEqual(self.api.run([jid], self.bridge([[self.candidate()]]))['completed'], 1)

    def test_rejected_later_chunk_preserves_receipt_original_and_user_correction(self):
        doc = self.doc(SOURCE+'\n\n'+'배경 기록입니다. '*4000+'\n\n'+SOURCE)
        jid = self.prepare(doc); total = self.api.chunk(jid, 0)['total']
        self.assertGreater(total, 1)
        self.api.record(jid, 0, [self.candidate()])
        original = self.store.active_memories()[0]
        corrected = self.store.save_memory(dict(kind='experience', scope='shared', content='본인은 안내 문서만 작성했습니다.',
                                                supersedes=original['id']))
        before = copy.deepcopy(self.store.snapshot(('settings', 'memories', 'career_documents')))
        last = total-1
        self.assertIn(SOURCE, self.api.chunk(jid, last)['text'])
        with self.assertRaises(ValueError): self.api.record(jid, last, [self.candidate(WRONG)])
        self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertTrue(self.api.chunk(jid, 0)['already_recorded'])
        self.assertEqual(self.store.get('memories', corrected['id'])['status'], 'active')
        self.assertEqual(self.prepare(doc), jid)
        for index in range(1, total): self.api.record(jid, index, [self.candidate()] if index == last else [])
        self.assertEqual(self.store.active_memories()[0]['content'], corrected['content'])
        self.assertEqual(self.api.status()['completed'], 1)


if __name__ == '__main__': unittest.main()
