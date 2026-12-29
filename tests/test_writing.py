"""Writing sidecar tests use only synthetic data in an isolated temporary store."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career import Career
from experience_catalog import ExperienceCatalog
from interviews import ConflictError
from store import Store
from update_guard import isolated_self_test
from writing import Writing


class WritingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='writing-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        isolation = isolated_self_test(self.root)
        isolation.__enter__(); self.addCleanup(isolation.__exit__, None, None, None)
        self.store = Store(self.root / 'data', recover=False)
        self.addCleanup(self.store.close)
        self.career = Career(self.store)
        self.writing = Writing(self.store, self.career)
        self.job = self.store.create('jobs', company='합성기업', title='운영', description='안내 업무')
        self.memory = self.store.save_memory(dict(content='안내 문서를 작성했다.', kind='experience', scope='shared'))
        self.other_memory = self.store.save_memory(dict(content='문의 유형을 분류했다.', kind='experience', scope='shared'))
        self.questions = [dict(number=1, question='직접 한 일'), dict(number=2, question='배운 점')]
        self.answers = [dict(number=1, question='직접 한 일', text='안내 문서를 작성했다.'),
                        dict(number=2, question='배운 점', text='문의 유형을 분류했다.')]
        self.context = self.career.context(job_id=self.job['id'])
        self.rid = 0

    def request(self):
        self.rid += 1
        return 'writing-test-' + str(self.rid)

    def ref(self, context=None, memory=None):
        context = context or self.context; memory = memory or self.memory
        eid = next(k for k, e in context['evidence_catalog'].items() if e.get('memory_id') == memory['id'])
        return dict(evidence_id=eid, quote=memory['content'])

    def spec(self, context=None):
        context = context or self.context
        items = context['experience_catalog']['items']
        return dict(questions=[dict(number=q['number'], requirements=['본인 행동'], intent='행동 확인',
            frame='행동과 이유', key_message='직접 한 일', episodes=[dict(
                experience_id=next(e['id'] for e in items if m['id'] in e['claim_ids']),
                episode=m['content'], reason='문항과 관련된 직접 행동', evidence_refs=[self.ref(context, m)])], gaps=[])
            for q, m in zip(self.questions, (self.memory, self.other_memory))])

    def plan(self, **kwargs):
        args = dict(action='record', request_id=self.request(), context_id=self.context['context_id'],
                    questions=self.questions, spec=self.spec())
        args.update(kwargs)
        return self.writing.call_plan(**args)['writing_plan_id']

    def review_body(self, answers=None, context=None):
        answers = answers or self.answers
        return dict(claims=[dict(number=a['number'], quote=a['text'], refs=[self.ref(context,
            self.memory if a['number'] == 1 else self.other_memory)], support='supported', reason='선택 원문에 있는 행동') for a in answers],
            coverage=[dict(number=a['number'], requirements=[dict(requirement='본인 행동', status='covered',
                quote=a['text'], reason='본인 행동이 명시됨')]) for a in answers], issues=[],
            # Explicit synthetic reviewer reports for these tiny fixtures, not a
            # product quality verdict inferred by the test or the engine.
            quality_checks=[dict(number=a['number'], checks=[
                dict(criterion=criterion, status=status,
                     quote=a['text'] if status == 'pass' else '', reason=reason)
                for criterion, status, reason in (
                    ('question_fit', 'pass', '합성 문항이 묻는 직접 행동을 답한다.'),
                    ('judgment_action', 'pass', '작성 또는 분류라는 구체적 행동이 있다.'),
                    ('role_boundary', 'pass', '원문에 있는 본인 행동만 진술한다.'),
                    ('result_scope', 'pass', '수치나 확대된 결과를 추가하지 않는다.'),
                    ('company_role_fit', 'not_applicable', '이 합성 문항은 지원동기나 회사 연결을 묻지 않는다.'),
                    ('episode_distinction', 'pass', '작성과 문의 분류라는 서로 다른 행동을 배치했다.'),
                    ('korean_clarity', 'pass', '짧은 한국어 문장으로 행동을 명시한다.'),
                    ('source_scope', 'pass', '선택한 공유 원문의 범위만 사용한다.'),
                )]) for a in answers])

    def prepare(self, plan=None, answers=None, **kwargs):
        return self.writing.call_review(action='prepare', request_id=self.request(),
            writing_plan_id=plan or self.plan(), answers=answers or self.answers, **kwargs)

    def review(self, plan=None, answers=None, context=None, body=None, parent_review_id=''):
        plan = plan or self.plan(); answers = answers or self.answers
        prepared = self.prepare(plan, answers, parent_review_id=parent_review_id)
        return self.writing.call_review(action='record', request_id=self.request(), writing_plan_id=plan,
            answers=answers, review=body or self.review_body(answers, context), review_id=prepared['review_id'],
            parent_review_id=parent_review_id)['content_review_id']

    def attach(self, old=None, final=None, incoming=None, **kwargs):
        with self.store.write_transaction() as db:
            return self.writing.attach(db, old or {}, final or self.answers, incoming or self.answers, self.job, **kwargs)

    def ready(self):
        plan = self.plan(); review = self.review(plan)
        fields = self.attach(writing_plan_id=plan, content_review_id=review, context_id=self.context['context_id'])
        return dict(fields, job_id=self.job['id'], answers=copy.deepcopy(self.answers))

    def test_prepare_is_compact_and_never_infers_requirements(self):
        self.store.save_memory(dict(content='개인 비밀', scope='personal', kind='experience'))
        context = self.career.context(job_id=self.job['id'])
        before = self.store.snapshot(('writing_plans', 'writing_content_reviews'))
        result = self.writing.call_plan(context_id=context['context_id'], questions=self.questions)
        self.assertEqual(before, self.store.snapshot(('writing_plans', 'writing_content_reviews')))
        self.assertNotIn('개인 비밀', json.dumps(result, ensure_ascii=False))
        self.assertTrue(all('text' not in e for e in result['evidence_index']))
        self.assertNotIn('requirements', result['questions'][0])
        self.assertIn('schema', result)

    def test_invalid_questions_limits_and_missing_specs(self):
        invalid = [[], [self.questions[0]] * 2, [dict(self.questions[0], limit=True)],
                   [dict(self.questions[0], limit=0)], [dict(self.questions[0], limit=10, unit='chars')],
                   [dict(self.questions[0], unit='bytes')], [dict(number=1, question=' ')]]
        for qs in invalid:
            with self.subTest(qs=qs), self.assertRaises(ValueError):
                self.writing.call_plan(context_id=self.context['context_id'], questions=qs)
        spec = self.spec(); spec['questions'].pop()
        with self.assertRaises(ValueError):
            self.plan(spec=spec)
        spec = self.spec(); spec['questions'].append(spec['questions'][0])
        with self.assertRaises(ValueError):
            self.plan(spec=spec)

    def test_exact_refs_and_experience_membership(self):
        for replacement in (dict(evidence_id='fake', quote='안내'), dict(self.ref(), quote='없는 인용'), self.ref(memory=self.other_memory)):
            spec = self.spec(); spec['questions'][0]['episodes'][0]['evidence_refs'] = [replacement]
            with self.subTest(ref=replacement), self.assertRaises(ValueError):
                self.plan(spec=spec)

    def test_summary_index_and_private_ids_are_not_proof(self):
        spec = self.spec()
        eid, ev = next((k, e) for k, e in self.context['evidence_catalog'].items() if e['source_type'] == 'experience_catalog')
        spec['questions'][0]['episodes'][0]['evidence_refs'] = [dict(evidence_id=eid, quote=ev['text'])]
        with self.assertRaises(ValueError):
            self.plan(spec=spec)
        spec = self.spec(); spec['questions'][0]['episodes'][0]['experience_id'] = 'private-or-fake'
        with self.assertRaises(ValueError):
            self.plan(spec=spec)
        ctx = self.store.get('career_contexts', self.context['context_id'])
        ctx['evidence_catalog'][self.ref()['evidence_id']]['fact_usage'] = False
        self.store.put('career_contexts', ctx)
        with self.assertRaises(ValueError):
            self.plan()

    def test_same_experience_distinct_episodes_and_duplicate_warning(self):
        spec = self.spec(); episode = copy.deepcopy(spec['questions'][0]['episodes'][0])
        episode['episode'] = '같은 문서 작업에서 다른 판단 장면'
        spec['questions'][1]['episodes'] = [episode]
        plan = self.plan(spec=spec)
        self.assertEqual(self.writing.call_plan(action='get', plan_id=plan)['warnings'], [])
        spec['questions'][1]['episodes'][0]['episode'] = spec['questions'][0]['episodes'][0]['episode']
        result = self.writing.call_plan(action='record', request_id=self.request(), context_id=self.context['context_id'],
                                       questions=self.questions, spec=spec)
        self.assertEqual(len(result['warnings']), 1)

    def test_unrelated_long_source_does_not_block_selected_source(self):
        self.store.save_profile(dict(resume='미선택 장문 ' * 6000))
        self.context = self.career.context(job_id=self.job['id'])
        self.assertTrue(self.plan())

    def test_selected_long_source_requires_every_chunk(self):
        document = self.store.create('career_documents', text='선택 장문 ' * 6000, scope='shared', status='active')
        self.context = self.career.context(job_id=self.job['id'])
        eid = next(k for k, e in self.context['evidence_catalog'].items() if e.get('document_id') == document['id'])
        spec = self.spec(); ep = spec['questions'][0]['episodes'][0]
        ep.update(experience_id='', evidence_refs=[dict(evidence_id=eid, quote='선택 장문')])
        with self.assertRaises(ValueError):
            self.plan(spec=spec)
        total = self.context['evidence_catalog'][eid]['chunk_count']
        self.career.evidence_chunk(self.context['context_id'], eid, 0)
        with self.assertRaises(ValueError):
            self.plan(spec=spec)
        for i in range(1, total):
            self.career.evidence_chunk(self.context['context_id'], eid, i)
        self.assertTrue(self.plan(spec=spec))

    def test_stale_context_and_private_revocation_fail_closed(self):
        plan = self.plan()
        self.store.update('memories', self.memory['id'], scope='personal')
        with self.assertRaises(ConflictError):
            self.prepare(plan)
        with self.assertRaises(ConflictError):
            self.writing.call_plan(action='get', plan_id=plan)

    def test_review_prepare_contains_only_selected_quotes(self):
        plan = self.plan(); result = self.prepare(plan, self.answers[:1])
        encoded = json.dumps(result['reviewer_input'], ensure_ascii=False)
        self.assertIn(self.memory['content'], encoded)
        self.assertNotIn(self.other_memory['content'], encoded)
        self.assertEqual(len(result['reviewer_input']['answers']), 1)

    def test_coverage_must_evaluate_each_requirement_exactly_once(self):
        plan = self.plan(); prepared = self.prepare(plan)
        variants = []
        body = self.review_body(); body['coverage'].pop(); variants.append(body)
        body = self.review_body(); body['coverage'][0]['requirements'] *= 2; variants.append(body)
        body = self.review_body(); body['coverage'][0]['requirements'][0]['requirement'] = '다른 요구'; variants.append(body)
        body = self.review_body(); body['coverage'][0]['requirements'][0]['quote'] = ''; variants.append(body)
        for body in variants:
            with self.assertRaises(ValueError):
                self.writing.call_review(action='record', request_id=self.request(), writing_plan_id=plan,
                    answers=self.answers, review_id=prepared['review_id'], review=body)

    def test_bad_body_quote_source_quote_and_empty_positive_refs_rejected(self):
        plan = self.plan(); prepared = self.prepare(plan)
        for change in ('body', 'source', 'empty', 'unselected'):
            body = self.review_body()
            if change == 'body': body['claims'][0]['quote'] = '없는 답변'
            if change == 'source': body['claims'][0]['refs'][0]['quote'] = '없는 근거'
            if change == 'empty': body['claims'][0]['refs'] = []
            if change == 'unselected': body['claims'][0]['refs'] = [self.ref(memory=self.other_memory)]
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.writing.call_review(action='record', request_id=self.request(), writing_plan_id=plan,
                    answers=self.answers, content_review_id=prepared['review_id'], review=body)

    def test_immutable_answers_round_limit_and_no_parent_fork(self):
        plan = self.plan(); prepared = self.prepare(plan)
        changed = copy.deepcopy(self.answers); changed[0]['text'] += ' 수정'
        with self.assertRaises(ConflictError):
            self.writing.call_review(action='record', request_id=self.request(), writing_plan_id=plan,
                answers=changed, review_id=prepared['review_id'], review=self.review_body())
        first = self.writing.call_review(action='record', request_id=self.request(), writing_plan_id=plan,
            answers=self.answers, review_id=prepared['review_id'], review=self.review_body())['content_review_id']
        with self.assertRaises(ValueError):
            self.prepare(plan, [dict(self.answers[0], question='이름을 바꾼 다른 문항')], parent_review_id=first)
        second_prepared = self.prepare(plan, changed, parent_review_id=first)
        with self.assertRaises(ConflictError):
            self.prepare(plan, parent_review_id=first)
        second_body = self.review_body(changed)
        second = self.writing.call_review(action='record', request_id=self.request(), writing_plan_id=plan,
            answers=changed, parent_review_id=first, review_id=second_prepared['review_id'], review=second_body)['content_review_id']
        with self.assertRaises(ValueError):
            self.prepare(plan, changed, parent_review_id=second)

    def test_domain_idempotency_and_failed_mutations_are_atomic(self):
        args = dict(action='record', request_id='same', context_id=self.context['context_id'], questions=self.questions, spec=self.spec())
        first = self.writing.call_plan(**args)
        self.assertEqual(first['writing_plan_id'], self.writing.call_plan(**args)['writing_plan_id'])
        self.assertTrue(self.writing.call_plan(**args)['replay'])
        with self.assertRaises(ConflictError):
            self.writing.call_feedback(action='undo', request_id='same', feedback_id='missing')
        self.assertEqual(len(self.store.list('writing_plans')), 1)
        self.assertEqual(self.store.list('writing_feedback'), [])

    def test_review_prepare_and_record_replay_and_aliases(self):
        plan = self.plan(); args = dict(action='prepare', writing_plan_id=plan, answers=self.answers)
        prepared = self.writing.call_review(**args)
        self.assertTrue(self.writing.call_review(**args)['replay'])
        args = dict(action='record', request_id=self.request(), writing_plan_id=plan, answers=self.answers, review=self.review_body())
        result = self.writing.call_review(**args)
        self.assertEqual(result['content_review_id'], prepared['review_id'])
        self.assertTrue(self.writing.call_review(**args)['replay'])
        with self.assertRaises(ConflictError):
            self.writing.call_review(**dict(args, request_id=self.request(), content_review_id=prepared['review_id']))

    def test_hard_issues_unsupported_partial_missing_and_gaps_block_ready(self):
        for change in ('fact', 'required', 'unsupported', 'partial', 'missing', 'gap', 'empty'):
            spec = self.spec(); body = self.review_body()
            if change in ('fact', 'required'):
                body['issues'] = [dict(number=1, quote=self.answers[0]['text'], severity=change, reason='확인 필요')]
            elif change in ('unsupported', 'partial'): body['claims'][0]['support'] = change
            elif change == 'missing': body['coverage'][0]['requirements'][0]['status'] = 'missing'
            elif change == 'gap': spec['questions'][0]['gaps'] = ['개인 역할 추가 확인']
            else: body['claims'] = []
            plan = self.plan(spec=spec); review = self.review(plan, body=body)
            result = self.attach(writing_plan_id=plan, content_review_id=review)
            self.assertIn(result['writing_quality']['status'], ('needs_confirmation', 'unreviewed'))

    def test_all_three_units_enforce_exact_limit(self):
        for unit, limit in (('with_spaces', 2), ('without_spaces', 2), ('bytes', 4)):
            qs = [dict(q, limit=limit, unit=unit) for q in self.questions]
            plan = self.plan(questions=qs); review = self.review(plan)
            result = self.attach(writing_plan_id=plan, content_review_id=review)
            self.assertEqual(result['writing_quality']['status'], 'needs_confirmation')
            self.assertTrue(any(i.get('unit') == unit for i in result['writing_quality_by_question']['1']['issues']))

    def test_limit_boundary_passes_in_all_units(self):
        for unit in ('with_spaces', 'without_spaces', 'bytes'):
            def size(text):
                return len(text.encode('utf-8')) if unit == 'bytes' else len(''.join(text.split())) if unit == 'without_spaces' else len(text)
            qs = [dict(q, limit=size(a['text']), unit=unit) for q, a in zip(self.questions, self.answers)]
            plan = self.plan(questions=qs); review = self.review(plan)
            self.assertEqual(self.attach(writing_plan_id=plan, content_review_id=review)['writing_quality']['status'], 'ready')

    def test_partial_change_only_invalidates_changed_question(self):
        app = self.ready(); before = copy.deepcopy(app)
        changed = copy.deepcopy(self.answers); changed[1]['text'] += ' 추가'
        result = self.attach(app, final=changed, incoming=changed[1:])
        self.assertEqual(result['writing_quality_by_question']['1'], app['writing_quality_by_question']['1'])
        self.assertEqual(result['writing_quality_by_question']['2']['status'], 'stale')
        self.assertEqual(app, before)
        with self.assertRaises(ConflictError):
            self.attach(app, final=changed, incoming=changed[1:], content_review_id=app['writing_quality_by_question']['2']['content_review_id'])

    def test_explicit_review_must_cover_incoming_answers(self):
        plan = self.plan(); review = self.review(plan, self.answers[:1])
        with self.assertRaises(ValueError):
            self.attach(writing_plan_id=plan, content_review_id=review)
        partial = self.attach(writing_plan_id=plan, content_review_id=review, incoming=self.answers[:1])
        self.assertEqual(partial['writing_quality_by_question']['1']['status'], 'ready')
        self.assertEqual(partial['writing_quality_by_question']['2']['status'], 'unreviewed')

    def test_new_context_and_plan_preserve_unchanged_question(self):
        app = self.ready()
        fresh = self.career.context(job_id=self.job['id'])
        self.assertNotEqual(self.ref()['evidence_id'], self.ref(fresh)['evidence_id'])
        plan = self.plan(context_id=fresh['context_id'], spec=self.spec(fresh))
        review = self.review(plan, self.answers[1:], context=fresh)
        result = self.attach(app, incoming=self.answers[1:], writing_plan_id=plan, content_review_id=review,
                             context_id=fresh['context_id'])
        self.assertEqual(result['writing_quality']['status'], 'ready')
        self.assertEqual(result['writing_quality_by_question']['1'], app['writing_quality_by_question']['1'])
        changed_spec = self.spec(fresh); changed_spec['questions'][0]['requirements'].append('새 요구')
        next_plan = self.plan(context_id=fresh['context_id'], spec=changed_spec)
        result = self.attach(app, incoming=self.answers[1:], writing_plan_id=next_plan)
        self.assertEqual(result['writing_quality_by_question']['1']['status'], 'stale')

    def test_summary_is_read_only_compact_and_rechecks_new_requests(self):
        app = self.ready(); before = copy.deepcopy(app)
        writer = Writing(self.store, self.career)
        with patch.object(self.store, 'active_memories', wraps=self.store.active_memories) as signature:
            self.assertEqual(writer.summary(app)['status'], 'ready')
            writer.summary(app)
            self.assertEqual(signature.call_count, 1)
        encoded = json.dumps(writer.summary(app), ensure_ascii=False)
        self.assertNotIn('안내 문서를 작성했다.', encoded)
        self.assertNotIn('claims', encoded)
        self.store.save_profile(dict(role='정정 직무'))
        self.assertEqual(Writing(self.store, self.career).summary(app)['status'], 'stale')
        self.assertEqual(app, before)
        with self.assertRaises(ConflictError):
            self.attach(app, writing_plan_id=app['writing_plan_id'])

    def test_importance_change_preserves_current_review(self):
        app = self.ready()
        group = self.context['experience_catalog']['items'][0]
        self.store.update('representative_experiences', group['id'], importance=5, importance_source='user')
        self.assertEqual(Writing(self.store, self.career).summary(app)['status'], 'ready')

    def test_summary_shares_current_signatures_across_distinct_contexts(self):
        first = self.ready()
        self.context = self.career.context(job_id=self.job['id'])
        second = self.ready()
        writer = Writing(self.store, self.career)
        with patch.object(self.store, 'active_memories', wraps=self.store.active_memories) as signature:
            self.assertEqual(writer.summary(first)['status'], 'ready')
            self.assertEqual(writer.summary(second)['status'], 'ready')
            self.assertEqual(signature.call_count, 1)

    def test_unrelated_document_addition_preserves_review_but_plan_selection_change_stales(self):
        app = self.ready()
        self.store.create('career_documents', text='새 원문', scope='shared', status='active')
        self.assertEqual(Writing(self.store, self.career).summary(app)['status'], 'ready')
        self.context = self.career.context(job_id=self.job['id'])
        app = self.ready(); spec = self.spec()
        spec['questions'][0]['episodes'][0]['reason'] = '다른 선택 판단'
        plan = self.plan(spec=spec)
        derived = dict(app, writing_plan_id=plan)
        states = Writing(self.store, self.career).summary(derived)['questions']
        self.assertEqual([q['status'] for q in states], ['stale', 'ready'])

    def test_legacy_draft_unreviewed_and_wrong_job_context_rejected(self):
        result = self.attach()
        self.assertEqual(result['writing_quality']['status'], 'unreviewed')
        self.assertEqual(self.attach(result)['writing_quality']['status'], 'unreviewed')
        app = self.ready(); other = self.store.create('jobs', title='다른 공고', company='다른 기업')
        with self.store.write_transaction() as db, self.assertRaises(ConflictError):
            self.writing.attach(db, {}, self.answers, self.answers, other, writing_plan_id=app['writing_plan_id'])

    def feedback_app(self):
        app = self.store.create('applications', job_id=self.job['id'], answers=self.answers, revision=2)
        before = copy.deepcopy(self.answers); before[0]['text'] = '안내 문서 작성'
        self.store.create('application_versions', application_id=app['id'], answers=before, revision=1)
        return app

    def feedback_args(self, app):
        return dict(action='record', request_id=self.request(), application_id=app['id'], number=1,
                    reason='자연스러운 종결', before='안내 문서 작성', after='안내 문서를 작성했다.', confirmed=True)

    def test_feedback_local_style_confirmation_undo_and_facts_untouched(self):
        app = self.feedback_app(); other = self.store.create('applications', answers=self.answers)
        before = self.store.snapshot(('profile', 'memories', 'career_documents', 'applications', 'application_versions'))
        args = self.feedback_args(app)
        with self.assertRaises(ValueError):
            self.writing.call_feedback(**dict(args, confirmed=False))
        record = self.writing.call_feedback(**args)
        self.assertTrue(self.writing.call_feedback(**args)['replay'])
        self.assertEqual(self.writing.preferences()['items'], [])
        self.assertEqual(self.writing.preferences(other['id'])['items'], [])
        self.assertEqual(len(self.writing.preferences(app['id'])['items']), 1)
        style = self.writing.call_feedback(**dict(args, request_id=self.request(), scope='style'))
        self.assertEqual(len(self.writing.preferences(other['id'])['items']), 1)
        undo_args = dict(action='undo', request_id=self.request(), feedback_id=style['feedback_id'])
        self.assertFalse(self.writing.call_feedback(**undo_args)['active'])
        self.assertTrue(self.writing.call_feedback(**undo_args)['replay'])
        self.assertEqual(len(self.store.get('writing_feedback', style['feedback_id'])['events']), 2)
        self.assertEqual(len(self.writing.preferences(app['id'])['items']), 1)
        self.assertEqual(before, self.store.snapshot(tuple(before)))
        self.assertEqual(self.store.get('writing_feedback', record['feedback_id'])['scope'], 'question')

    def test_feedback_cannot_cross_application_or_question(self):
        app = self.feedback_app(); args = self.feedback_args(app)
        for changes in (dict(before='없는 본문'), dict(after='없는 수정'), dict(number=2), dict(scope='global'), dict(number=None)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.writing.call_feedback(**dict(args, **changes))
        self.store.create('application_versions', application_id='other-app', answers=[dict(
            self.answers[0], text='다른 지원서의 이전 문장')])
        with self.assertRaises(ValueError):
            self.writing.call_feedback(**dict(args, before='다른 지원서의 이전 문장'))
        self.assertEqual(self.store.list('writing_feedback'), [])


if __name__ == '__main__':
    unittest.main()
