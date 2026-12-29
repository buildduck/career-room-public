"""Tests for interview storage, cover letter versioning, atomic submissions,
idempotency, concurrency, and runtime lease.
"""
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from interviews import ConflictError, Interviews
from store import Store, now, uid


def create_fixture_ready_plan(store, application_id, question_count=10):
    """Test helper creating ready plans with server-generated question IDs (synthetic only, not real AI)."""
    app = store.get('applications', application_id)
    plan_id = uid()
    timestamp = now()
    questions = [
        {
            'id': f'q_{i+1}_{uid()[:8]}',
            'number': i + 1,
            'question': f'합성 면접 질문 {i+1}',
            'intent': '핵심 직무 역량 검증',
            'synthetic': True,
            'note': 'Fixture only, not real AI'
        }
        for i in range(question_count)
    ]
    plan = {
        'id': plan_id,
        'application_id': application_id,
        'status': 'ready',
        'stage': 'practical',
        'scheduled_at': '2026-10-15',
        'notes': '합성 테스트 플랜',
        'model': 'mock',
        'basis_type': 'draft',
        'basis_version_id': None,
        'basis_confirmed_at': None,
        'basis_captured_at': timestamp,
        'basis_markdown': app.get('markdown', ''),
        'basis_answers': [],
        'profile_snapshot': store.profile(),
        'job_snapshot': app.get('job_snapshot') or store.get('jobs', app['job_id']),
        'memories_snapshot': store.active_memories(shared_only=True),
        'profile_revision': store.profile().get('revision', 0),
        'memory_signature': '0:',
        'source_signature': 'mock',
        'company': app.get('company', ''),
        'title': app.get('title', ''),
        'questions': questions,
        'experience_cards': [],
        'error': '',
        'created_at': timestamp,
        'updated_at': timestamp
    }
    store.put('interview_plans', plan)
    return plan


class InterviewStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.store = Store(self.data_dir)
        self.interviews = Interviews(self.store)

    def tearDown(self):
        self.store.close()
        self.temp_dir.cleanup()

    def create_done_application(self, markdown=None, questions=None):
        job = self.store.create(
            'jobs',
            title='백엔드 엔지니어',
            company='테스트컴퍼니',
            location='서울',
            description='Python과 SQLite를 사용하는 웹 서비스 백엔드 개발자 채용',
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
            title=job['title'],
            company=job['company'],
            status='done',
            pipeline='drafted',
            questions=questions,
            markdown=markdown
        )
        return app

    # -------------------------------------------------------------------------
    # 1. 제출후 draft edit 시 이전 version immutable 유지
    # -------------------------------------------------------------------------
    def test_freeze_version_preserves_old_version_after_draft_update(self):
        app = self.create_done_application()
        version = self.interviews.freeze_version(app['id'], 'req-freeze-1', kind='submitted')

        self.assertEqual(version['version_number'], 1)
        self.assertEqual(version['kind'], 'submitted')
        self.assertIsNotNone(version['confirmed_at'])
        self.assertIsNotNone(version['captured_at'])
        self.assertEqual(len(version['answers']), 2)
        initial_markdown = version['markdown']
        initial_sha256 = version['sha256']

        # Update application draft
        new_markdown = (
            "## 문항 1\n완전히 새로운 초안으로 수정된 내용입니다.\n\n"
            "## 문항 2\n두 번째 문항도 수정되었습니다."
        )
        self.store.update('applications', app['id'], markdown=new_markdown, edited_at='2026-10-03T12:00:00Z')

        # Re-fetch version from store and ensure it is immutable
        saved_version = self.store.get('application_versions', version['id'])
        self.assertEqual(saved_version['markdown'], initial_markdown)
        self.assertEqual(saved_version['sha256'], initial_sha256)
        self.assertEqual(saved_version['answers'][0]['text'], "테스트컴퍼니의 안정적인 시스템 지향점에 깊이 공감하여 지원했습니다.")

    # -------------------------------------------------------------------------
    # 2. pipeline applied 자동 확인 금지 (pipelineappliedautomaticconfirmationX)
    # -------------------------------------------------------------------------
    def test_pipeline_applied_does_not_auto_create_submitted_version(self):
        app = self.create_done_application()
        self.store.update('applications', app['id'], pipeline='applied', pipeline_at='2026-10-03T10:00:00Z')

        versions = [v for v in self.store.list('application_versions') if v.get('application_id') == app['id']]
        self.assertEqual(len(versions), 0, "Changing pipeline to applied must not create application_versions")

    # -------------------------------------------------------------------------
    # 3. duplicate id replay / different payload Conflict
    # -------------------------------------------------------------------------
    def test_idempotent_replay_and_changed_payload_conflict(self):
        app = self.create_done_application()

        # First call: prepare
        res1 = self.interviews.prepare(app['id'], 'req-prep-idemp', stage='practical', notes='첫 요청')
        plan1_id = res1['plan']['id']

        # Replay same request_id with identical payload
        res2 = self.interviews.prepare(app['id'], 'req-prep-idemp', stage='practical', notes='첫 요청')
        self.assertTrue(res2.get('replay'), "Replay should have replay=True flag")
        self.assertEqual(res2['plan']['id'], plan1_id)

        # Same request_id with different payload -> ConflictError
        with self.assertRaises(ConflictError):
            self.interviews.prepare(app['id'], 'req-prep-idemp', stage='executive', notes='변경된 다른 요청')

    # -------------------------------------------------------------------------
    # 4. 강제 _put_raw failure 주입 시 롤백 (raw+requestrollback)
    # -------------------------------------------------------------------------
    def test_failed_partial_write_rolls_back_atomically(self):
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)
        session = self.interviews.start(plan['id'], 'req-start-rollback')

        initial_rev = session['revision']
        q_id = session['current_question_id']

        # Inject an error when persisting interview_requests
        real_put = self.interviews._put_raw

        def faulty_put(cursor, kind, data):
            if kind == 'interview_requests':
                raise RuntimeError('Simulated database write failure')
            return real_put(cursor, kind, data)

        with patch.object(self.interviews, '_put_raw', side_effect=faulty_put):
            with self.assertRaises(RuntimeError):
                self.interviews.submit_answer(
                    session['id'], 'req-ans-fail', q_id, initial_rev, '중간 실패 시 롤백되어야 하는 답변'
                )

        # Verify atomic rollback: no turn, no request, revision unchanged
        turns = [t for t in self.store.list('interview_turns') if t.get('session_id') == session['id']]
        self.assertEqual(len(turns), 0, "No turn should be persisted on rollback")

        current_session = self.store.get('interview_sessions', session['id'])
        self.assertEqual(current_session['revision'], initial_rev, "Revision must not increment on rollback")
        self.assertEqual(current_session['phase'], 'question')

    # -------------------------------------------------------------------------
    # 5. 두 Store/threads same qid rev submit: 하나 성공, 하나 conflict
    # -------------------------------------------------------------------------
    def test_two_stores_concurrent_submit_same_question_one_succeeds_one_conflicts(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)
        session = self.interviews.start(plan['id'], 'req-start-concur')
        store2 = Store(self.data_dir, recover=False)
        gate = threading.Barrier(2)
        def submit(engine, identifier):
            gate.wait(timeout=5)
            try:
                return engine.submit_answer(session['id'], identifier, session['current_question_id'],
                                            session['revision'], identifier)
            except ConflictError as error:
                return error
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(submit, self.interviews, 'req-ans-1'),
                           pool.submit(submit, Interviews(store2), 'req-ans-2')]
                results = [f.result(timeout=10) for f in futures]
            self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
            self.assertEqual(sum(isinstance(r, ConflictError) for r in results), 1)
            conflict = next(r for r in results if isinstance(r, ConflictError))
            self.assertEqual(conflict.current_state['revision'], 2)
            turns = self.interviews.get_session(session['id'])['turns']
            self.assertEqual(len(turns), 1)
            self.assertIn(turns[0]['user_text'], ('req-ans-1', 'req-ans-2'))
            self.assertEqual(len(self.store.list('interview_requests')), 1)
        finally:
            store2.close()

    # -------------------------------------------------------------------------
    # 6. processing 중 새 답변 거절 (processingnewanswerdenied)
    # -------------------------------------------------------------------------
    def test_processing_new_answer_denied(self):
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)
        session = self.interviews.start(plan['id'], 'req-start-proc')

        q_id = session['current_question_id']
        rev = session['revision']

        # First submission sets session phase to 'processing'
        res = self.interviews.submit_answer(session['id'], 'req-ans-first', q_id, rev, '첫 번째 답변')
        self.assertEqual(res['session']['phase'], 'processing')
        new_rev = res['session']['revision']

        # Second submission while phase is 'processing' must be denied with ConflictError
        with self.assertRaises(ConflictError) as ctx:
            self.interviews.submit_answer(session['id'], 'req-ans-second', q_id, new_rev, '중복 처리 답변')
        self.assertIn("session phase is 'processing'", str(ctx.exception))

    # -------------------------------------------------------------------------
    # 7. close/reopen 시 raw answer 및 evaluate request 보존
    # -------------------------------------------------------------------------
    def test_close_and_reopen_preserves_raw_answers_and_requests(self):
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)
        session = self.interviews.start(plan['id'], 'req-start-reopen')

        q_id = session['current_question_id']
        rev = session['revision']
        raw_text = '서버 재시작 후에도 정확히 보존되어야 하는 사용자 원문 답변입니다.'
        self.interviews.submit_answer(session['id'], 'req-ans-reopen', q_id, rev, raw_text)

        # Close current store and simulate server shutdown
        self.store.close()

        # Reopen new store on same directory
        reopened_store = Store(self.data_dir, recover=True)
        try:
            turns = reopened_store.list('interview_turns')
            matching = [t for t in turns if t.get('session_id') == session['id']]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching[0]['user_text'], raw_text)

            reqs = reopened_store.list('interview_requests')
            eval_req = next((r for r in reqs if r.get('target_id') == matching[0]['id']), None)
            self.assertIsNotNone(eval_req)
            self.assertEqual(eval_req['status'], 'queued')
            self.assertEqual(eval_req['kind'], 'evaluate')
        finally:
            reopened_store.close()

    # -------------------------------------------------------------------------
    # 8. runtime lease 수명주기: owner, expiry, heartbeat, claim, recovery, live owner 보호, nonce late result 거절
    # -------------------------------------------------------------------------
    def test_runtime_lease_full_lifecycle(self):
        owner_a = 'worker-node-alpha'
        owner_b = 'worker-node-beta'

        # 1. Owner A claims lease
        self.assertTrue(self.interviews.claim_runtime(owner_a, ttl=20.0))

        # 2. Owner B tries to claim while Owner A is active -> denied
        self.assertFalse(self.interviews.claim_runtime(owner_b, ttl=20.0))

        # 3. Create a queued evaluation request
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)
        session = self.interviews.start(plan['id'], 'req-start-lease')
        sub = self.interviews.submit_answer(
            session['id'], 'req-ans-lease', session['current_question_id'], session['revision'], '테스트 답변'
        )
        req_id_internal = sub['request']['id']

        # 4. Unmatched owner cannot claim request
        self.assertIsNone(self.interviews.claim_request(owner_b))

        # 5. Matching active owner claims request
        claimed_req = self.interviews.claim_request(owner_a)
        self.assertIsNotNone(claimed_req)
        self.assertEqual(claimed_req['id'], req_id_internal)
        self.assertEqual(claimed_req['status'], 'running')
        stale_nonce = claimed_req['attempt_nonce']
        self.assertTrue(bool(stale_nonce))

        # 6. Live owner is protected: recover_expired does nothing while lease is active
        recovered_live = self.interviews.recover_expired(owner_id=owner_a)
        self.assertEqual(len(recovered_live), 0, "Live owner requests must not be recovered")
        req_check = self.store.get('interview_requests', req_id_internal)
        self.assertEqual(req_check['status'], 'running')

        # 7. Expired heartbeat cannot renew lease
        with patch('time.time', return_value=time.time() + 30.0):
            self.assertFalse(self.interviews.heartbeat_runtime(owner_a, ttl=20.0))

        # 8. When lease expires, recover_expired recovers interrupted running request
        with patch('time.time', return_value=time.time() + 30.0):
            recovered = self.interviews.recover_expired()
            self.assertIn(req_id_internal, recovered)

        req_after = self.store.get('interview_requests', req_id_internal)
        self.assertEqual(req_after['status'], 'error')
        self.assertEqual(req_after['attempt_nonce'], '')
        self.assertIn('manual retry', req_after['error'])

        # Turn evaluation status is set to error, session phase is restored to question
        turn_after = self.store.get('interview_turns', sub['turn']['id'])
        self.assertEqual(turn_after['evaluation_status'], 'error')
        session_after = self.store.get('interview_sessions', session['id'])
        self.assertEqual(session_after['phase'], 'question')

        # 9. Stale attempt tries to finish late with old nonce -> rejected (returns False)
        late_result = self.interviews.finish_request(
            req_id_internal, stale_nonce, result={'evaluation': 'late'}
        )
        self.assertFalse(late_result, "Late result with stale nonce must be rejected")

        # 10. Late fail with stale nonce -> rejected
        late_fail = self.interviews.fail_request(req_id_internal, stale_nonce, error='late fail')
        self.assertFalse(late_fail)

    # -------------------------------------------------------------------------
    # 9. real 모드 종료 전 feedback 비공개 (realmodehidden)
    # -------------------------------------------------------------------------
    def test_real_mode_hides_feedback_before_completion(self):
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)

        session = self.interviews.start(plan['id'], 'req-start-real', mode='real')
        self.assertEqual(session['mode'], 'real')

        q_id = session['current_question_id']
        sub = self.interviews.submit_answer(session['id'], 'req-ans-real', q_id, session['revision'], '실전 모드 답변')
        turn_id = sub['turn']['id']

        # Finish evaluation request atomically via CAS
        claimed = self.interviews.claim_request(owner_id='tester')
        # Claim with active runtime
        self.interviews.claim_runtime('tester', ttl=20.0)
        claimed = self.interviews.claim_request(owner_id='tester')
        self.assertIsNotNone(claimed)
        finished = self.interviews.finish_request(
            claimed['id'],
            claimed['attempt_nonce'],
            result={
                'evaluation': {'score': 85},
                'feedback': {'strength': '명확한 전달', 'improvement': '지표 추가'},
                'criteria': {'relevance': 'good'},
                'examples': ['좋은 답변 예시']
            }
        )
        self.assertTrue(finished)

        # Before session completion: feedback/criteria/examples hidden
        active_view = self.interviews.get_session(session['id'])
        t_view = active_view['turns'][0]
        self.assertNotIn('evaluation', t_view)
        self.assertNotIn('feedback', t_view)
        self.assertNotIn('criteria', t_view)
        self.assertNotIn('examples', t_view)
        self.assertEqual(t_view['evaluation_status'], 'hidden_until_completion')

        # Complete session
        self.store.update('interview_sessions', session['id'], status='completed')

        # After session completion: feedback revealed
        completed_view = self.interviews.get_session(session['id'])
        t_comp = completed_view['turns'][0]
        self.assertIn('evaluation', t_comp)
        self.assertIn('feedback', t_comp)
        self.assertEqual(t_comp['feedback']['strength'], '명확한 전달')

    # -------------------------------------------------------------------------
    # 10. 12000자 / bool revision 제한 검증 (12000/boolrevision limits)
    # -------------------------------------------------------------------------
    def test_text_limits_and_boolean_revision_rejection(self):
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)
        session = self.interviews.start(plan['id'], 'req-start-limits')

        q_id = session['current_question_id']
        rev = session['revision']

        # Draft > 12000 chars rejected
        with self.assertRaises(ValueError):
            self.interviews.save_draft(session['id'], 'req-d-long', q_id, rev, 'x' * 12001)

        # Draft boolean revision rejected
        with self.assertRaises(ValueError):
            self.interviews.save_draft(session['id'], 'req-d-bool', q_id, True, '초안 내용')

        # Answer > 12000 chars rejected
        with self.assertRaises(ValueError):
            self.interviews.submit_answer(session['id'], 'req-a-long', q_id, rev, 'x' * 12001)

        # Answer boolean revision rejected
        with self.assertRaises(ValueError):
            self.interviews.submit_answer(session['id'], 'req-a-bool', q_id, True, '답변 내용')

        # Empty answer rejected
        with self.assertRaises(ValueError):
            self.interviews.submit_answer(session['id'], 'req-a-empty', q_id, rev, '   ')

    # -------------------------------------------------------------------------
    # 11. prepare가 draft를 immutable version으로 고정하고 basis 연결
    # -------------------------------------------------------------------------
    def test_prepare_freezes_draft_and_links_basis_version(self):
        app = self.create_done_application(markdown="## 문항 1\n초안 답변 1\n\n## 문항 2\n초안 답변 2")
        res = self.interviews.prepare(app['id'], 'req-prep-draft', stage='practical')
        plan = res['plan']

        self.assertEqual(plan['basis_type'], 'draft')
        self.assertIsNotNone(plan['basis_version_id'])
        self.assertIsNone(plan['basis_confirmed_at'])
        self.assertIsNotNone(plan['basis_captured_at'])
        self.assertIn('초안 답변 1', plan['basis_markdown'])
        self.assertEqual(len(plan['basis_answers']), 2)
        self.assertEqual(plan['basis_answers'][0]['text'], '초안 답변 1')

        # Check version record was stored
        version = self.store.get('application_versions', plan['basis_version_id'])
        self.assertEqual(version['kind'], 'draft')
        self.assertIsNone(version['confirmed_at'])
        self.assertIsNotNone(version['captured_at'])

    # -------------------------------------------------------------------------
    # 12. start custom question_ids 검증
    # -------------------------------------------------------------------------
    def test_start_question_ids_validation(self):
        app = self.create_done_application()
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=10)
        q_ids = [q['id'] for q in plan['questions']]

        # String rejected
        with self.assertRaises(ValueError):
            self.interviews.start(plan['id'], 'req-q-str', question_ids="q_1")

        # Invalid ID rejected (no silent drop)
        with self.assertRaises(ValueError):
            self.interviews.start(plan['id'], 'req-q-inv', question_ids=[q_ids[0], "non_existent_qid"])

        # Duplicates rejected
        with self.assertRaises(ValueError):
            self.interviews.start(plan['id'], 'req-q-dup', question_ids=[q_ids[0], q_ids[0]])

        # More than 5 rejected
        with self.assertRaises(ValueError):
            self.interviews.start(plan['id'], 'req-q-6', question_ids=q_ids[:6])

        # Valid custom 3 questions
        session = self.interviews.start(plan['id'], 'req-q-valid', question_ids=q_ids[2:5])
        self.assertEqual(session['question_ids'], q_ids[2:5])
        self.assertEqual(session['current_question_id'], q_ids[2])

    # -------------------------------------------------------------------------
    # 13. unnumbered 외부 제출본 전체 문서 보존 (is_full_document)
    # -------------------------------------------------------------------------
    def test_unnumbered_external_document_preserved_fully(self):
        app = self.create_done_application()
        external_text = "이 문서는 외부에서 작성되어 문항 머리말이 없는 전체 자유 형식 자소서입니다.\n길이에 제한 없이 그대로 보존됩니다."
        version = self.interviews.freeze_version(app['id'], 'req-freeze-ext', kind='submitted', markdown=external_text)

        self.assertEqual(version['markdown'], external_text)
        self.assertEqual(len(version['answers']), 1)
        self.assertTrue(version['answers'][0].get('is_full_document'))
        self.assertEqual(version['answers'][0]['text'], external_text)

    # -------------------------------------------------------------------------
    # 14. list_for_application 대형 본문 제외 요약 검증
    # -------------------------------------------------------------------------
    def test_list_for_application_excludes_large_content(self):
        app = self.create_done_application()
        self.interviews.freeze_version(app['id'], 'req-list-f1')
        self.interviews.prepare(app['id'], 'req-list-p1')
        plan = create_fixture_ready_plan(self.store, app['id'], question_count=5)
        self.interviews.start(plan['id'], 'req-list-s1')

        summary = self.interviews.list_for_application(app['id'])
        self.assertEqual(len(summary['versions']), 1)  # preparation reuses the confirmed submitted version
        self.assertEqual(len(summary['plans']), 2)
        self.assertEqual(len(summary['sessions']), 1)

        # Invariants: large payloads are stripped
        self.assertNotIn('markdown', summary['versions'][0])
        self.assertNotIn('profile_snapshot', summary['plans'][0])
        self.assertNotIn('basis_markdown', summary['plans'][0])
        self.assertNotIn('turns', summary['sessions'][0])


if __name__ == '__main__':
    unittest.main()
