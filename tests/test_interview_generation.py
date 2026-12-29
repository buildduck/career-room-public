"""Tests for interview plan structured generation (W2), evidence catalog verification,
long document chunking, prompt constraints, and Markdown rendering.
"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codex_bridge import CodexBridge
from interviews import (
    COMPANY_RESEARCH_SCHEMA,
    CHUNK_ANALYSIS_SCHEMA,
    INTERVIEW_PLAN_SCHEMA,
    Interviews,
    ConflictError,
    validate_schema,
    build_evidence_catalog,
    chunk_text,
    is_safe_url,
    render_plan_markdown,
    validate_plan_response,
    validate_source_refs,
)
from store import Store, now, uid


class MockCodexBridge:
    """Configurable synthetic mock bridge recording all calls and returning structured JSON."""
    def __init__(self):
        self.calls = []
        self.research_sources = [
            {
                'type': 'official',
                'title': '공식 채용 페이지',
                'url': 'https://example.com/careers',
                'date': '2026-10-01',
                'excerpt': '테스트컴퍼니는 신뢰성 있는 대규모 분산 시스템을 구축하는 기업입니다.'
            },
            {
                'type': 'anecdote',
                'title': '기술 블로그 합격 후기',
                'url': 'https://blog.example.com/review',
                'date': '2026-09-15',
                'excerpt': '직무 인터뷰에서는 동시성 제어와 장애 복구 경험을 깊이 있게 검증했습니다.'
            }
        ]
        self.research_handler = None
        self.chunk_handler = None
        self.plan_handler = None
        self.fail_prepare_once = False
        self.prepare_attempts = 0

    def interview_structured(self, stage, context, model='', schema=None, repair_hint=''):
        record = {
            'stage': stage,
            'context': context,
            'model': model,
            'schema': schema,
            'repair_hint': repair_hint
        }
        self.calls.append(record)

        if stage == 'company_research':
            if self.research_handler:
                return self.research_handler(context, repair_hint)
            return json.dumps({'sources': self.research_sources}, ensure_ascii=False)

        elif stage == 'chunk_analysis':
            if self.chunk_handler:
                return self.chunk_handler(context, repair_hint)
            c_text = context.get('chunk_text', '')
            quote_sub = c_text[:30] if len(c_text) >= 30 else c_text
            return json.dumps({
                'summary': f"요약 for {context.get('source')}: {c_text[:50]}",
                'competencies': ['Python', 'SQL', '문제해결'],
                'experiences': ['백엔드 아키텍처 개선'],
                'source_quotes': [quote_sub],
                'suggested_questions': [
                    {
                        'question': '대용량 트래픽 처리 중 발생한 병목을 어떻게 해결했나요?',
                        'intent': '시스템 확장성 검증',
                        'quote': quote_sub
                    }
                ]
            }, ensure_ascii=False)

        elif stage == 'prepare_plan':
            if self.plan_handler:
                return self.plan_handler(context, repair_hint)

            self.prepare_attempts += 1
            if self.fail_prepare_once and self.prepare_attempts == 1:
                # Return invalid quote on first attempt
                return json.dumps({
                    'short_brief': '전략 브리핑입니다.',
                    'core_answers': {
                        'self_intro': {'target_30s': '30초 소개', 'target_60s': '60초 소개', 'target_90s': '90초 소개', 'keywords': ['성장'], 'source_refs': []},
                        'motivation': {'target_30s': '30초 동기', 'target_60s': '60초 동기', 'target_90s': '90초 동기', 'keywords': ['비전'], 'source_refs': []},
                        'experience': {'target_30s': '30초 경험', 'target_60s': '60초 경험', 'target_90s': '90초 경험', 'keywords': ['성능'], 'source_refs': []}
                    },
                    'questions': [
                        {
                            'question': f'면접 질문 {i+1}',
                            'reason': '역량 검증',
                            'competencies': ['기술력'],
                            'source_refs': [{'evidence_id': 'ev_ans_1', 'quote': '존재하지 않는 가짜 인용문'}],
                            'followups': ['추가 질문']
                        }
                        for i in range(10)
                    ],
                    'story_cards': [],
                    'difficult_questions': [],
                    'reverse_questions': ['역질문 1', '역질문 2', '역질문 3'],
                    'needs_confirmation': ['확인 필요 1']
                }, ensure_ascii=False)

            # Build valid plan referencing first evidence in context index
            ev_list = context.get('evidence_catalog_index', [])
            ref_eid = ev_list[0]['id'] if ev_list else 'ev_ans_1'
            ref_quote = ev_list[0]['text'][:20] if ev_list and len(ev_list[0]['text']) >= 20 else '테스트'

            questions = [
                {
                    'question': f'핵심 기술 질문 {i+1}',
                    'reason': f'질문 의도 {i+1}',
                    'competencies': ['백엔드', '데이터베이스'],
                    'source_refs': [{'evidence_id': ref_eid, 'quote': ref_quote}],
                    'followups': [f'꼬리 질문 {i+1}-1', f'꼬리 질문 {i+1}-2']
                }
                for i in range(10)
            ]
            story_cards = [
                {
                    'situation': '대용량 주문 폭주시 데이터 지연 상황',
                    'role': '백엔드 리드 개발자',
                    'action': '비동기 큐 도입 및 캐싱 레이어 분리',
                    'choice_reason': '응답 지연을 방지하기 위해',
                    'result': '처리량 3배 개선',
                    'learning': '단계적 장애 격리의 중요성 학습',
                    'source_refs': [{'evidence_id': ref_eid, 'quote': ref_quote}]
                }
            ]
            difficult = [
                {
                    'question': '이전 프로젝트에서 발생한 기술 부채를 어떻게 해결하셨나요?',
                    'reason': '설계 판단 검증',
                    'suggested_direction': '한계점을 솔직히 인정하고 개선 방향 설명',
                    'source_refs': [{'evidence_id': ref_eid, 'quote': ref_quote}]
                }
            ]
            reverse_q = [
                '현재 팀의 배포 주기와 온콜 운영 방식이 궁금합니다.',
                '신규 입사자가 첫 3개월 동안 가장 기여하기를 기대하시는 영역은 무엇인가요?',
                '최근 기술 부채 해결과 기능 개발의 우선순위를 어떻게 조율하시나요?'
            ]
            core_answers = {
                'self_intro': {
                    'target_30s': '데이터 신뢰성을 최우선으로 생각하는 백엔드 개발자입니다.',
                    'target_60s': '데이터 신뢰성을 최우선으로 생각하며 분산 환경의 주문 파이프라인을 개선해 왔습니다.',
                    'target_90s': '데이터 신뢰성을 바탕으로 대용량 트래픽 환경에서 병목을 해결하고 팀의 엔지니어링 표준을 높여온 개발자입니다.',
                    'keywords': ['신뢰성', '분산시스템', '성능개선'], 'source_refs': []
                },
                'motivation': {
                    'target_30s': '안정적인 시스템을 지향하는 테스트컴퍼니의 비전에 기여하고자 지원했습니다.',
                    'target_60s': '테스트컴퍼니가 다루는 고트래픽 서비스의 확장성 문제를 주도적으로 해결하기 위해 지원했습니다.',
                    'target_90s': '테스트컴퍼니의 대규모 트래픽 도전을 경험하고 시스템 안정성을 강화하며 함께 성장하고자 지원했습니다.',
                    'keywords': ['확장성', '시스템안정성', '성장'], 'source_refs': []
                },
                'experience': {
                    'target_30s': '주문 파이프라인의 병목을 해결하여 처리량을 3배 개선한 경험이 있습니다.',
                    'target_60s': '주문 파이프라인의 비동기 큐 전환 및 데이터 정합성 보장을 통해 처리량을 3배 개선했습니다.',
                    'target_90s': '주문 파이프라인의 비동기 큐 전환과 분산 락 적용으로 데이터 정합성을 유지하면서 처리량을 3배 개선한 경험이 있습니다.',
                    'keywords': ['비동기큐', '데이터정합성', '처리량개선'], 'source_refs': []
                }
            }

            return json.dumps({
                'short_brief': '테스트컴퍼니 백엔드 직무 면접 대비 핵심 전략 브리핑입니다.',
                'core_answers': core_answers,
                'questions': questions,
                'story_cards': story_cards,
                'difficult_questions': difficult,
                'reverse_questions': reverse_q,
                'needs_confirmation': ['프로젝트 기여도 수치 재확인 필요']
            }, ensure_ascii=False)

        return '{}'


class InterviewGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.store = Store(self.data_dir)
        self.interviews = Interviews(self.store)

    def tearDown(self):
        self.store.close()
        self.temp_dir.cleanup()

    def create_test_application(self, markdown=None, questions=None, resume='개인 이력서 본문'):
        self.store.save_profile({
            'name': '홍길동',
            'role': '백엔드 엔지니어',
            'location': '서울',
            'preferences': '재택 근무 선호',
            'resume': resume
        })
        job = self.store.create(
            'jobs',
            title='백엔드 엔지니어',
            company='테스트컴퍼니',
            location='서울',
            description='대용량 트래픽 환경에서 데이터 정합성을 보장하는 백엔드 개발자 채용',
            active=True
        )
        if questions is None:
            questions = (
                "[문항 1] 지원 동기를 적어 주세요. (500자 이내)\n"
                "[문항 2] 주요 프로젝트 경험을 기술해 주세요. (1000자 이내)"
            )
        if markdown is None:
            markdown = (
                "# 직무 적합도 검토\n"
                "백엔드 개발 역량이 강조된 초안입니다.\n\n"
                "## 문항 1\n"
                "테스트컴퍼니의 안정적인 시스템 지향점에 깊이 공감하여 지원했습니다.\n\n"
                "## 문항 2\n"
                "대용량 트래픽 환경에서 데이터 정합성을 보장하는 주문 파이프라인을 구축했습니다."
            )
        app = self.store.create(
            'applications',
            job_id=job['id'],
            questions=questions,
            markdown=markdown,
            status='done'
        )
        return app

    # -------------------------------------------------------------------------
    # 1. Company Research Privacy Boundary
    # -------------------------------------------------------------------------

    def test_company_research_contains_no_personal_info_and_validates_urls(self):
        """회사 조사 한 별도 호출에는 오직 company+title만 전달, 개인자료/message/이름/연락처 절대 미포함."""
        app = self.create_test_application(resume='개인 연락처: 000-0000-0000, 이메일: user@example.com')
        receipt = self.interviews.prepare(app['id'], 'req_prep_1', stage='practical')
        plan_id = receipt['plan']['id']

        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')
        self.assertIsNotNone(claimed)

        mock_bridge = MockCodexBridge()
        # Include unsafe URLs in research output to test security filtering
        mock_bridge.research_sources = [
            {
                'type': 'official',
                'title': '공식 사이트',
                'url': 'https://company.example.com/about',
                'date': '2026-10-01',
                'excerpt': '테스트컴퍼니는 신뢰성 있는 대규모 분산 시스템을 구축하는 기업입니다.'
            },
            {
                'type': 'anecdote',
                'title': '로컬 공격 시도 URL',
                'url': 'http://localhost:8080/internal',
                'date': '2026-10-01',
                'excerpt': '로컬호스트 출처는 배제되어야 합니다.'
            },
            {
                'type': 'anecdote',
                'title': '사설 IP 시도 URL',
                'url': 'http://192.168.1.1/admin',
                'date': '2026-10-01',
                'excerpt': '사설 IP 출처는 배제되어야 합니다.'
            }
        ]

        mock_bridge.research_handler = lambda c, h: json.dumps({'sources': mock_bridge.research_sources[:1] if h else mock_bridge.research_sources}, ensure_ascii=False)
        result = self.interviews.generate_preparation(claimed, mock_bridge)
        self.assertIn('questions', result)

        # Inspect the company_research call context
        research_calls = [c for c in mock_bridge.calls if c['stage'] == 'company_research']
        self.assertEqual(len(research_calls), 2)
        co_context = research_calls[0]['context']

        # Strictly company and title only
        self.assertEqual(set(co_context.keys()), {'company', 'title'})
        self.assertEqual(co_context['company'], '테스트컴퍼니')
        self.assertEqual(co_context['title'], '백엔드 엔지니어')

        # Assert no personal info anywhere in research context
        co_str = json.dumps(co_context, ensure_ascii=False)
        self.assertNotIn('홍길동', co_str)
        self.assertNotIn('000-0000-0000', co_str)
        self.assertNotIn('user@example.com', co_str)
        self.assertNotIn('이력서', co_str)

        # Assert unsafe URLs (localhost, private IP) were filtered out
        valid_research_sources = result['company_research']
        self.assertEqual(len(valid_research_sources), 1)
        self.assertEqual(valid_research_sources[0]['url'], 'https://company.example.com/about')

    # -------------------------------------------------------------------------
    # 2. Valid Catalog Quote and Server-Generated IDs
    # -------------------------------------------------------------------------

    def test_valid_catalog_quote_and_server_generated_ids(self):
        """유효 catalog quote/id 시 정상 검증 통과 및 서버 고유 ID 발급."""
        app = self.create_test_application()
        receipt = self.interviews.prepare(app['id'], 'req_prep_2', stage='practical')
        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')

        mock_bridge = MockCodexBridge()
        result = self.interviews.generate_preparation(claimed, mock_bridge)

        self.assertEqual(len(result['questions']), 10)
        for idx, q in enumerate(result['questions']):
            self.assertTrue(q['id'].startswith('q_'))
            self.assertEqual(q['number'], idx + 1)
            self.assertTrue(len(q['source_refs']) > 0)
            for ref in q['source_refs']:
                eid = ref['evidence_id']
                quote = ref['quote']
                # Exact substring verification
                catalog_item = result['evidence_catalog'][eid]
                self.assertIn(quote, catalog_item['text'])

        for card in result['story_cards']:
            self.assertTrue(card['id'].startswith('card_'))
            self.assertTrue(len(card['situation']) > 0)
            self.assertTrue(len(card['role']) > 0)

        for dq in result['difficult_questions']:
            self.assertTrue(dq['id'].startswith('diff_'))

        # Check ready plan persisted in database
        plan = self.interviews.get_plan(claimed['target_id'])
        self.assertEqual(plan['status'], 'ready')
        self.assertEqual(len(plan['questions']), 10)

    # -------------------------------------------------------------------------
    # 3. Invalid Quote / ID Triggers Repair; Failure Preserves Raw Response
    # -------------------------------------------------------------------------

    def test_invalid_quote_triggers_repair_and_error_raw_preserved_on_failure(self):
        """잘못된 id/quote 1회 repair 후 실패 시 raw AI response/error와 원문 보존 (가짜 정상 fallback 금지)."""
        app = self.create_test_application()
        self.interviews.prepare(app['id'], 'req_prep_3', stage='practical')
        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')

        mock_bridge = MockCodexBridge()
        # Always return invalid quote
        def invalid_plan_handler(ctx, repair_hint):
            return json.dumps({
                'short_brief': '전략 브리핑입니다.',
                'core_answers': {
                    'self_intro': {'target_30s': '30s', 'target_60s': '60s', 'target_90s': '90s', 'keywords': ['A'], 'source_refs': []},
                    'motivation': {'target_30s': '30s', 'target_60s': '60s', 'target_90s': '90s', 'keywords': ['B'], 'source_refs': []},
                    'experience': {'target_30s': '30s', 'target_60s': '60s', 'target_90s': '90s', 'keywords': ['C'], 'source_refs': []}
                },
                'questions': [
                    {
                        'question': f'면접 질문 {i+1}',
                        'reason': '의도',
                        'competencies': ['역량'],
                        'source_refs': [{'evidence_id': 'unknown_id', 'quote': '없는 인용'}],
                        'followups': ['꼬리 질문']
                    }
                    for i in range(10)
                ],
                'story_cards': [],
                'difficult_questions': [],
                'reverse_questions': ['역질문 1', '역질문 2', '역질문 3'],
                'needs_confirmation': []
            }, ensure_ascii=False)

        mock_bridge.plan_handler = invalid_plan_handler

        with self.assertRaises(ValueError) as ctx:
            self.interviews.generate_preparation(claimed, mock_bridge)

        self.assertIn('Interview preparation failed validation', str(ctx.exception))

        # Exactly 2 prepare_plan calls: 1 initial + 1 repair
        prep_calls = [c for c in mock_bridge.calls if c['stage'] == 'prepare_plan']
        self.assertEqual(len(prep_calls), 2)
        self.assertTrue(len(prep_calls[1]['repair_hint']) > 0)
        self.assertIn('unknown_id', prep_calls[1]['repair_hint'])

        # Plan and request must be in 'error' state preserving raw error
        plan = self.store.get('interview_plans', claimed['target_id'])
        self.assertEqual(plan['status'], 'error')
        self.assertTrue(len(plan['error']) > 0)
        self.assertIn('raw_error', plan)
        self.assertIn('unknown_id', plan['raw_error']['raw_response'])

        req = self.store.get('interview_requests', claimed['id'])
        self.assertEqual(req['status'], 'error')

    # -------------------------------------------------------------------------
    # 4. Repair Succeeds on Second Attempt
    # -------------------------------------------------------------------------

    def test_repair_succeeds_on_second_attempt(self):
        """1회 repair 호출 시 검증 통과하면 정상 ready plan 저장."""
        app = self.create_test_application()
        self.interviews.prepare(app['id'], 'req_prep_4', stage='practical')
        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')

        mock_bridge = MockCodexBridge()
        mock_bridge.fail_prepare_once = True

        result = self.interviews.generate_preparation(claimed, mock_bridge)
        self.assertEqual(len(result['questions']), 10)

        # 2 prepare_plan calls occurred
        prep_calls = [c for c in mock_bridge.calls if c['stage'] == 'prepare_plan']
        self.assertEqual(len(prep_calls), 2)
        self.assertTrue(len(prep_calls[1]['repair_hint']) > 0)

        plan = self.interviews.get_plan(claimed['target_id'])
        self.assertEqual(plan['status'], 'ready')

    # -------------------------------------------------------------------------
    # 5. Question and Reverse Question Count Validation
    # -------------------------------------------------------------------------

    def test_question_count_validation_8_to_12_and_reverse_3_to_5(self):
        """prep target10 (8~12 valid), reverse_questions 3~5 검증."""
        catalog = {'ev_1': {'id': 'ev_1', 'text': '문맥 텍스트 예시입니다.'}}

        def base_data(q_count, rev_count):
            return {
                'short_brief': '요약',
                'core_answers': {
                    'self_intro': {'target_30s': '30s', 'target_60s': '60s', 'target_90s': '90s', 'keywords': ['A'], 'source_refs': []},
                    'motivation': {'target_30s': '30s', 'target_60s': '60s', 'target_90s': '90s', 'keywords': ['B'], 'source_refs': []},
                    'experience': {'target_30s': '30s', 'target_60s': '60s', 'target_90s': '90s', 'keywords': ['C'], 'source_refs': []}
                },
                'questions': [
                    {
                        'question': f'질문 {i+1}',
                        'reason': '의도',
                        'competencies': ['역량'],
                        'source_refs': [{'evidence_id': 'ev_1', 'quote': '문맥'}],
                        'followups': ['꼬리']
                    }
                    for i in range(q_count)
                ],
                'story_cards': [],
                'difficult_questions': [],
                'reverse_questions': [f'역질문 {i+1}' for i in range(rev_count)],
                'needs_confirmation': []
            }

        # 7 questions -> invalid (below 8)
        ok, err = validate_plan_response(base_data(7, 3), catalog)
        self.assertFalse(ok)
        self.assertIn('between 8 and 12', err)

        # 13 questions -> invalid (above 12)
        ok, err = validate_plan_response(base_data(13, 3), catalog)
        self.assertFalse(ok)
        self.assertIn('between 8 and 12', err)

        # 2 reverse questions -> invalid (below 3)
        ok, err = validate_plan_response(base_data(10, 2), catalog)
        self.assertFalse(ok)
        self.assertIn('between 3 and 5', err)

        # 6 reverse questions -> invalid (above 5)
        ok, err = validate_plan_response(base_data(10, 6), catalog)
        self.assertFalse(ok)
        self.assertIn('between 3 and 5', err)

        # 8 questions, 3 reverse questions -> valid
        ok, err = validate_plan_response(base_data(8, 3), catalog)
        self.assertTrue(ok)
        self.assertIsNone(err)

        # 12 questions, 5 reverse questions -> valid
        ok, err = validate_plan_response(base_data(12, 5), catalog)
        self.assertTrue(ok)

    # -------------------------------------------------------------------------
    # 6. Long Document Chunking: 45,000+ Chars, All Receipts Tracked
    # -------------------------------------------------------------------------

    def test_long_document_chunking_45000_chars_all_receipts(self):
        """45000자+ 긴 문서: 30000 firsttruncate 금지, 문항→문단 chunk, 모든 chunk receipt 저장 및 분석."""
        # Create 5 questions of 10,000 chars each = 50,000 chars total
        long_questions = "\n".join(f"[문항 {i+1}] 문항 {i+1}에 대해 서술하세요." for i in range(5))
        sections = []
        for i in range(5):
            # Paragraphs of repeated text
            p_text = f"문항 {i+1} 답변 시작 대용량 트래픽 환경 엔지니어링 경험 내용. " * 300
            sections.append(f"## 문항 {i+1}\n{p_text}")
        long_markdown = "# 지원서 전체\n\n" + "\n\n".join(sections)
        self.assertGreater(len(long_markdown), 45000)

        app = self.create_test_application(markdown=long_markdown, questions=long_questions)
        self.interviews.prepare(app['id'], 'req_prep_5', stage='practical')
        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')

        mock_bridge = MockCodexBridge()
        result = self.interviews.generate_preparation(claimed, mock_bridge)

        receipts = result['chunk_receipts']
        self.assertTrue(len(receipts) >= 5)

        # Check receipts for all questions including Q5 (past 40000 chars)
        q_nums_in_receipts = {r['question_number'] for r in receipts if r['source_type'] == 'cover_letter'}
        self.assertEqual(q_nums_in_receipts, {1, 2, 3, 4, 5})

        for r in receipts:
            self.assertEqual(r['status'], 'analyzed')
            self.assertTrue(len(r['checksum']) == 64)
            self.assertGreater(r['length'], 0)

        # Check all chunk analysis calls were made
        chunk_calls = [c for c in mock_bridge.calls if c['stage'] == 'chunk_analysis']
        self.assertEqual(len(chunk_calls), len(receipts))

        # Check plan was updated with chunk_receipts
        plan = self.interviews.get_plan(claimed['target_id'])
        self.assertEqual(len(plan['chunk_receipts']), len(receipts))

    # -------------------------------------------------------------------------
    # 7. Memory Conflict Detection: Latest Memory Supersedes
    # -------------------------------------------------------------------------

    def test_correction_two_sources_preserved_latest_memory_supersedes(self):
        """정정 시점은 메타데이터이며, 실제 충돌 판정과 구분하고 두 원문을 보존한다."""
        app = self.create_test_application(markdown=(
            "## 문항 1\n과거 지원서 제출 당시에는 3인 팀 프로젝트로 작성했습니다."
        ), questions="[문항 1] 팀 프로젝트 경험을 적어주세요.")

        # Freeze as submitted version
        self.interviews.freeze_version(app['id'], 'req_freeze_1', kind='submitted')

        # User later adds memory correcting the claim
        mem1 = self.store.save_memory({
            'content': '과거 3인 팀 프로젝트라고 적었으나 실제 본인이 단독으로 리딩한 프로젝트였음',
            'kind': 'experience',
            'scope': 'shared',
            'subject': 'self',
            'source_quote': '과거 3인 팀 프로젝트라고 적었으나 실제 본인이 단독으로 리딩한 프로젝트였음'
        })

        # Prepare interview plan
        receipt = self.interviews.prepare(app['id'], 'req_prep_6', stage='practical')
        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')

        mock_bridge = MockCodexBridge()
        result = self.interviews.generate_preparation(claimed, mock_bridge)

        # Inspect evidence catalog: both submitted cover letter and memory exist!
        catalog = result['evidence_catalog']
        submitted_entries = [item for item in catalog.values() if item['kind'] == 'submitted_claim']
        memory_entries = [item for item in catalog.values() if item['kind'] == 'user_claim' and item.get('source_type') == 'memory']

        self.assertTrue(len(submitted_entries) > 0)
        self.assertTrue(len(memory_entries) > 0)

        # Inspect prep_context passed to bridge: conflict marker present
        prep_call = next(c for c in mock_bridge.calls if c['stage'] == 'prepare_plan')
        conflicts = prep_call['context']['correction_metadata']
        self.assertTrue(len(conflicts) > 0)
        self.assertNotIn('period conflict', conflicts[0]['note'])
        self.assertEqual(conflicts[0]['supersedes'], '')
        self.assertIn(mem1['id'], conflicts[0]['evidence_id'])

    # -------------------------------------------------------------------------
    # 8. Stale Plan Detection
    # -------------------------------------------------------------------------

    def test_get_plan_stale_detection(self):
        """get_plan stale(profile_revision/sharedsignature/currentdraft/latestsubmitted changed) 표시."""
        app = self.create_test_application()
        receipt = self.interviews.prepare(app['id'], 'req_prep_7', stage='practical')
        plan_id = receipt['plan']['id']

        plan = self.interviews.get_plan(plan_id)
        self.assertEqual(plan['basis_kind'], 'draft')
        self.assertFalse(plan['stale'])

        # 1. Profile revision change triggers stale
        self.store.save_profile({'name': '홍길동_수정'})
        plan_after_profile = self.interviews.get_plan(plan_id)
        self.assertTrue(plan_after_profile['stale'])

        # Reset profile revision match
        self.store.update('interview_plans', plan_id, profile_revision=self.store.profile()['revision'])
        self.assertFalse(self.interviews.get_plan(plan_id)['stale'])

        # 2. Shared memory added triggers stale
        self.store.save_memory({
            'content': '새로운 기술 스택 Redis 추가 습득',
            'kind': 'fact',
            'scope': 'shared',
            'subject': 'self'
        })
        self.assertTrue(self.interviews.get_plan(plan_id)['stale'])

    # -------------------------------------------------------------------------
    # 9. Evidence Lookup API
    # -------------------------------------------------------------------------

    def test_get_evidence_lookup(self):
        """get_evidence(plan_id, evidence_id) route."""
        app = self.create_test_application()
        self.interviews.prepare(app['id'], 'req_prep_8', stage='practical')
        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')

        mock_bridge = MockCodexBridge()
        result = self.interviews.generate_preparation(claimed, mock_bridge)
        plan_id = claimed['target_id']

        # Lookup existing evidence
        catalog = result['evidence_catalog']
        sample_eid = next(iter(catalog.keys()))
        ev = self.interviews.get_evidence(plan_id, sample_eid)
        self.assertIsNotNone(ev)
        self.assertEqual(ev['id'], sample_eid)

        # Lookup unknown evidence
        unknown_ev = self.interviews.get_evidence(plan_id, 'non_existent_id')
        self.assertIsNone(unknown_ev)

    # -------------------------------------------------------------------------
    # 10. Markdown Rendering
    # -------------------------------------------------------------------------

    def test_render_plan_markdown(self):
        """render_plan_markdown structured summary generation."""
        app = self.create_test_application()
        self.interviews.prepare(app['id'], 'req_prep_9', stage='practical')
        self.interviews.claim_runtime('worker-1', ttl=60.0)
        claimed = self.interviews.claim_request('worker-1')

        mock_bridge = MockCodexBridge()
        result = self.interviews.generate_preparation(claimed, mock_bridge)

        md = render_plan_markdown(result)
        self.assertIn("# 면접 준비 요약: 테스트컴퍼니 - 백엔드 엔지니어", md)
        self.assertIn("### 전략 브리핑", md)
        self.assertIn("## 회사·직무 핵심 (출처 포함)", md)
        self.assertIn("## 핵심 답변 (30초 / 60초 / 90초)", md)
        self.assertIn("## 예상 질문 (10개)", md)
        self.assertIn("## 내 경험 STAR 답변", md)
        self.assertIn("## 까다로운 질문 대비", md)
        self.assertIn("## 면접관에게 할 질문 (역질문)", md)
        self.assertIn("## 지원서 일관성 및 당일 확인 필요 사항", md)

    # -------------------------------------------------------------------------
    # 11. Legacy Compatibility
    # -------------------------------------------------------------------------

    def test_legacy_interview_prep_and_markdown_compatibility(self):
        """기존 legacy interview_markdown 및 codex_bridge interview_prep 유지 호환."""
        legacy_plan = {
            'id': 'legacy_1',
            'company': '구기업',
            'title': '구직무',
            'markdown': '## 기존 면접 준비 마크다운 문서입니다.'
        }
        md = render_plan_markdown(legacy_plan)
        self.assertEqual(md, '## 기존 면접 준비 마크다운 문서입니다.')


    def claim_fixture(self, **kwargs):
        app = self.create_test_application(**kwargs)
        self.interviews.prepare(app['id'], 'new-prep')
        self.interviews.claim_runtime('worker', ttl=60)
        return self.interviews.claim_request('worker')

    def test_tail_of_cover_letter_and_resume_is_available_to_final_generation(self):
        answer_tail, resume_tail = '자소서 끝의 실제 행동: 장애 원인을 분리했습니다.', '이력서 끝의 실제 경험: 복구 절차를 검증했습니다.'
        raw = '## 문항 1\n' + '앞부분 자료. ' * 6000 + answer_tail
        req = self.claim_fixture(markdown=raw, questions='[문항 1] 경험?', resume='프로필 내용. ' * 6000 + resume_tail)
        bridge = MockCodexBridge()
        def analysis(ctx, hint):
            text = ctx['chunk_text']
            quotes = [tail for tail in (answer_tail, resume_tail) if tail in text] or [text[:30]]
            return json.dumps(dict(summary='원문 조각 요약', competencies=[], experiences=[],
                                   source_quotes=quotes, suggested_questions=[]), ensure_ascii=False)
        bridge.chunk_handler = analysis
        result = self.interviews.generate_preparation(req, bridge)
        final = next(c['context'] for c in bridge.calls if c['stage'] == 'prepare_plan')
        selected_text = json.dumps(final['evidence_catalog_index'], ensure_ascii=False)
        self.assertIn(answer_tail, selected_text)
        self.assertIn(resume_tail, selected_text)
        self.assertTrue(any(r['source_type'] == 'resume' and r['chunk_index'] >= 1 for r in result['chunk_receipts']))
        for call in [c for c in bridge.calls if c['stage'] == 'chunk_analysis']:
            self.assertLessEqual(len(call['context']['chunk_text']), 24000)
        self.assertEqual(''.join(chunk_text(raw)), raw)

    def test_repaired_chunk_bad_quote_keeps_all_raws_and_unprocessed_receipts(self):
        req = self.claim_fixture(markdown='## 문항 1\n' + '자료. ' * 12000, questions='[문항 1] 경험?')
        bridge = MockCodexBridge()
        bridge.chunk_handler = lambda c, h: json.dumps(dict(summary='요약', competencies=[], experiences=[],
                                           source_quotes=['원문에 없는 인용문'], suggested_questions=[]))
        with self.assertRaises(ValueError):
            self.interviews.generate_preparation(req, bridge)
        plan = self.store.get('interview_plans', req['target_id'])
        self.assertEqual(plan['status'], 'error')
        self.assertEqual(plan['chunk_receipts'][0]['status'], 'error')
        self.assertTrue(any(r['status'] == 'pending' for r in plan['chunk_receipts']))
        self.assertEqual(len([r for r in plan['raw_responses'] if r['stage'] == 'chunk_analysis']), 2)
        self.assertEqual(len([c for c in bridge.calls if c['stage'] == 'chunk_analysis']), 2)

    def test_company_invalid_schema_or_private_url_requires_repair_then_errors(self):
        req = self.claim_fixture()
        bridge = MockCodexBridge()
        bridge.research_sources[0]['url'] = 'http://127.0.0.1/secret'
        with self.assertRaises(ValueError):
            self.interviews.generate_preparation(req, bridge)
        plan = self.store.get('interview_plans', req['target_id'])
        self.assertEqual(len(plan['raw_responses']), 2)
        self.assertEqual(plan['status'], 'error')
        with self.assertRaises(ValueError):
            validate_schema({'sources': [{'type': 123}]}, COMPANY_RESEARCH_SCHEMA)

    def test_obsolete_nonce_does_not_call_model_or_modify_plan(self):
        req = self.claim_fixture()
        self.interviews.fail_request(req['id'], req['attempt_nonce'], 'interrupted')
        before = self.store.get('interview_plans', req['target_id'])
        bridge = MockCodexBridge()
        with self.assertRaises(ConflictError):
            self.interviews.generate_preparation(req, bridge)
        self.assertEqual(bridge.calls, [])
        self.assertEqual(before, self.store.get('interview_plans', req['target_id']))

    def test_empty_experiences_allowed_and_keyword_item_type_checked(self):
        req = self.claim_fixture()
        bridge = MockCodexBridge()
        def handler(ctx, hint):
            generator = MockCodexBridge()
            value = json.loads(generator.interview_structured('prepare_plan', ctx))
            value['story_cards'] = []
            return json.dumps(value)
        bridge.plan_handler = handler
        result = self.interviews.generate_preparation(req, bridge)
        self.assertEqual(result['story_cards'], [])
        stripped = {k: result[k] for k in INTERVIEW_PLAN_SCHEMA['properties']}
        stripped['questions'] = [{k: v for k, v in q.items() if k not in ('id', 'number')} for q in stripped['questions']]
        stripped['difficult_questions'] = [{k: v for k, v in q.items() if k != 'id'} for q in stripped['difficult_questions']]
        stripped['core_answers']['experience']['keywords'] = [42]
        ok, error = validate_plan_response(stripped, result['evidence_catalog'])
        self.assertFalse(ok)
        self.assertIn('keywords[0]', error)


if __name__ == '__main__':
    unittest.main()
