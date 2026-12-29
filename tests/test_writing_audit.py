"""Audit contracts exercised with declared synthetic reports and temporary data.

The reports below are test inputs, not engine-generated semantic assessments.
All acceptance, freshness, attachment and disclosure results come from real APIs.
"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career import Career
from interviews import ConflictError
from store import Store
from update_guard import isolated_self_test
from writing import QUALITY_CRITERIA, Writing


# Deliberately independent of the product dictionary: removing a criterion must
# fail the contract test, rather than silently changing the reviewer fixture.
SYNTHETIC_CHECKS = (
    ('question_fit', 'pass', '문항이 요구한 행동 또는 역할의 한계를 명시한다.'),
    ('judgment_action', 'pass', '분류·작성 또는 보조라는 본인의 구체적 행동을 적었다.'),
    ('role_boundary', 'pass', '보조와 주도의 권한 범위를 구분한다.'),
    ('result_scope', 'pass', '성과 수치를 만들거나 주도 경험 부재를 전체 경험 부재로 넓히지 않았다.'),
    ('company_role_fit', 'not_applicable', '이 문항은 회사 지원동기나 회사 특성의 연결을 묻지 않는다.'),
    ('episode_distinction', 'pass', '문서 작성과 심사 보조라는 서로 다른 장면을 배치했다.'),
    ('korean_clarity', 'pass', '본문만 읽어도 본인의 행동과 한계를 이해할 수 있다.'),
    ('source_scope', 'pass', '공유 원문의 핵심 개인 주장을 모두 점검한 합성 보고이다.'),
)


class WritingAuditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='writing-audit-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        isolation = isolated_self_test(self.root)
        isolation.__enter__()
        self.addCleanup(isolation.__exit__, None, None, None)
        self.store = Store(self.root / 'data', recover=False)
        self.addCleanup(self.store.close)
        self.career = Career(self.store)
        self.writer = Writing(self.store, self.career)
        self.job = self.store.create('jobs', company='가상 안내 기업', title='문의 운영',
            description='문의 분류 업무와 안내 문서 작성을 담당합니다.',
            url='https://example.com/synthetic-job')
        self.memories = [self.store.save_memory(dict(content=text, kind='experience', scope='shared'))
            for text in ('문의 유형을 나누고 안내 문서를 작성했습니다.',
                         '공급사 심사를 보조했지만, 심사를 주도한 경험은 없습니다.')]
        self.questions = [dict(number=1, question='본인이 직접 한 일을 설명하세요.'),
                          dict(number=2, question='심사에서 본인의 역할과 한계를 설명하세요.')]
        self.answers = [dict(q, text=m['content']) for q, m in zip(self.questions, self.memories)]
        self.context = self.career.context(job_id=self.job['id'])
        self.counter = 0

    def request(self):
        self.counter += 1
        return 'synthetic-audit-' + str(self.counter)

    def ref(self, number=1, context=None):
        context = context or self.context
        memory = self.memories[number - 1]
        eid = next(k for k, ev in context['evidence_catalog'].items()
                   if ev.get('memory_id') == memory['id'])
        return dict(evidence_id=eid, quote=memory['content'])

    def spec(self, context=None):
        context = context or self.context
        groups = context['experience_catalog']['items']
        return dict(questions=[dict(number=q['number'], requirements=['행동과 범위'],
            intent='본인의 행동과 권한 확인', frame='직접 행동과 한계',
            key_message='원문에 있는 역할만 설명한다.', episodes=[dict(
                experience_id=next(g['id'] for g in groups if m['id'] in g['claim_ids']),
                episode=m['content'], reason='해당 문항의 직접 행동과 권한을 보여 준다.',
                evidence_refs=[self.ref(q['number'], context)])], gaps=[])
            for q, m in zip(self.questions, self.memories)])

    def plan(self, spec=None, context=None):
        context = context or self.context
        return self.writer.call_plan(action='record', request_id=self.request(),
            context_id=context['context_id'], questions=self.questions,
            spec=spec if spec is not None else self.spec(context))['writing_plan_id']

    def report(self, answers=None, context=None):
        answers = self.answers if answers is None else answers
        return dict(claims=[dict(number=a['number'], quote=a['text'],
            refs=[self.ref(a['number'], context)], support='supported',
            reason='명시적으로 제공한 합성 원문의 행동과 범위에 일치한다.') for a in answers],
            coverage=[dict(number=a['number'], requirements=[dict(requirement='행동과 범위',
                status='covered', quote=a['text'], reason='본인의 행동과 범위를 답한다.')]) for a in answers],
            issues=[], quality_checks=[dict(number=a['number'], checks=[dict(
                criterion=criterion, status=status, quote=a['text'] if status == 'pass' else '',
                reason=reason) for criterion, status, reason in SYNTHETIC_CHECKS]) for a in answers])

    def prepare(self, plan, answers=None, **kwargs):
        return self.writer.call_review(action='prepare', request_id=self.request(),
            writing_plan_id=plan, answers=self.answers if answers is None else answers, **kwargs)

    def record(self, plan, prepared, report=None, answers=None, **kwargs):
        answers = self.answers if answers is None else answers
        return self.writer.call_review(action='record', request_id=self.request(),
            writing_plan_id=plan, answers=answers, review_id=prepared['review_id'],
            review=self.report(answers) if report is None else report, **kwargs)

    def complete(self, report=None, spec=None, answers=None):
        plan = self.plan(spec=spec)
        prepared = self.prepare(plan, answers)
        return plan, self.record(plan, prepared, report, answers)

    def reader(self, answers=None, issues=None):
        answers = self.answers if answers is None else answers
        prepared = self.career.reader_review(action='prepare', request_id=self.request(),
            job_id=self.job['id'], answers=answers, questions=self.raw_questions())
        self.career.reader_review(action='record', request_id=self.request(),
            review_id=prepared['review_id'], mode='self', issues=[] if issues is None else issues)
        return prepared['review_id']

    def raw_questions(self):
        return '\n'.join('[문항 {}] {}'.format(q['number'], q['question']) for q in self.questions)

    def save(self, plan, result, **kwargs):
        args = dict(request_id=self.request(), job_id=self.job['id'],
            answers=self.answers, questions=self.raw_questions(), context_id=self.context['context_id'],
            writing_plan_id=plan, content_review_id=result['content_review_id'])
        args.update(kwargs)
        return self.career.application_save(**args)

    def check(self, report, criterion, number=1):
        return next(c for q in report['quality_checks'] if q['number'] == number
                    for c in q['checks'] if c['criterion'] == criterion)

    def assert_invalid_reports_atomic(self, variants):
        plan = self.plan()
        prepared = self.prepare(plan)
        before = self.store.snapshot(('writing_content_reviews', 'interview_mutations'))
        for label, report in variants:
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.record(plan, prepared, report)
            self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertEqual(self.store.get('writing_content_reviews', prepared['review_id'])['status'], 'prepared')

    def test_eight_criteria_are_explicit_and_returned_with_severities(self):
        expected = {c[0] for c in SYNTHETIC_CHECKS}
        self.assertEqual(len(expected), 8)
        self.assertEqual(set(QUALITY_CRITERIA), expected)
        packet = self.prepare(self.plan())['reviewer_input']
        self.assertEqual(set(packet['quality_criteria']), expected)
        for criterion in expected:
            self.assertEqual(packet['quality_criteria'][criterion]['severity'], QUALITY_CRITERIA[criterion][1])
            self.assertTrue(packet['quality_criteria'][criterion]['action'])

    def test_legacy_report_without_audit_is_unreviewed_and_preserves_body(self):
        report = self.report()
        del report['quality_checks']
        original = copy.deepcopy(self.answers)
        plan, result = self.complete(report)
        self.assertEqual(result['status'], 'unreviewed')
        saved = self.save(plan, result)
        app = self.store.get('applications', saved['application_id'])
        before = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        self.assertEqual(Writing(self.store, self.career).summary(app)['status'], 'unreviewed')
        self.assertEqual(app['answers'], original)
        self.assertEqual(self.store.get('writing_content_reviews', result['content_review_id'])['review'], report)
        self.assertEqual(self.store.snapshot(tuple(before)), before)

    def test_old_ready_rows_are_downgraded_without_destructive_rewrite(self):
        plan, result = self.complete()
        saved = self.save(plan, result)
        app = self.store.get('applications', saved['application_id'])
        # Simulate an existing pre-audit serialized row, without migrating it.
        for entry in app['writing_quality_by_question'].values():
            entry.pop('quality_checks')
            entry.pop('review_contract_version')
        self.store.put('applications', app)
        before = self.store.snapshot(('applications', 'application_versions'))
        summary = Writing(self.store, self.career).summary(app)
        self.assertEqual(summary['status'], 'unreviewed')
        self.assertFalse(summary['ready_to_use'])
        self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertEqual(self.store.get('applications', app['id'])['answers'], self.answers)

    def test_missing_duplicate_unknown_criteria_and_question_rows_reject(self):
        variants = []
        report = self.report(); report['quality_checks'][0]['checks'].pop()
        variants.append(('missing criterion', report))
        report = self.report(); report['quality_checks'][0]['checks'][-1] = copy.deepcopy(report['quality_checks'][0]['checks'][0])
        variants.append(('duplicate criterion', report))
        report = self.report(); report['quality_checks'][0]['checks'][0]['criterion'] = 'made_up'
        variants.append(('unknown criterion', report))
        report = self.report(); report['quality_checks'].pop()
        variants.append(('missing question', report))
        report = self.report(); report['quality_checks'][1] = copy.deepcopy(report['quality_checks'][0])
        variants.append(('duplicate question', report))
        self.assert_invalid_reports_atomic(variants)

    def test_bad_body_quote_blank_pass_reason_and_status_reject(self):
        variants = []
        for field, value in (('quote', self.answers[1]['text']), ('quote', ''),
                             ('reason', ''), ('status', 'looks_good')):
            report = self.report(); self.check(report, 'question_fit')[field] = value
            variants.append((field + repr(value), report))
        self.assert_invalid_reports_atomic(variants)

    def test_essential_criteria_cannot_be_not_applicable(self):
        variants = []
        for criterion in ('question_fit', 'korean_clarity', 'source_scope'):
            report = self.report()
            self.check(report, criterion).update(status='not_applicable', quote='', reason='검토 생략 시도')
            variants.append((criterion, report))
        self.assert_invalid_reports_atomic(variants)

    def test_style_recommendations_are_visible_but_do_not_block(self):
        for criterion in ('episode_distinction', 'korean_clarity'):
            with self.subTest(criterion=criterion):
                report = self.report()
                self.check(report, criterion).update(status='revise', reason='이해는 되지만 표현 반복을 줄이면 좋겠다.')
                _, result = self.complete(report)
                self.assertEqual(result['status'], 'ready')
                entry = result['writing_quality_by_question']['1']
                self.assertTrue(any(i['severity'] == 'style' and '표현 반복' in i['reason'] for i in entry['issues']))

    def test_fact_and_required_criteria_block_even_with_supported_claims(self):
        for criterion in ('question_fit', 'judgment_action', 'role_boundary', 'result_scope',
                          'company_role_fit', 'source_scope'):
            with self.subTest(criterion=criterion):
                report = self.report()
                self.check(report, criterion).update(status='revise', quote=self.answers[0]['text'],
                    reason='해당 기준의 필수 정보 또는 사실 범위가 확인되지 않았다.')
                _, result = self.complete(report)
                self.assertEqual(result['status'], 'needs_confirmation')
                self.assertEqual(result['writing_quality_by_question']['2']['status'], 'ready')
                self.assertTrue(any(i['severity'] == QUALITY_CRITERIA[criterion][1]
                    for i in result['writing_quality_by_question']['1']['issues']))

    def test_context_notes_do_not_block_but_required_gaps_do(self):
        note = '업무 성과 수치는 미측정이며 이 행동 문항에 수치를 쓸 필요는 없다.'
        spec = self.spec(); spec['questions'][0]['context_notes'] = [note]
        _, result = self.complete(spec=spec)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['writing_quality_by_question']['1']['context_notes'], [note])
        spec['questions'][0]['gaps'] = ['질문이 요구한 본인의 최종 승인 권한은 확인되지 않았다.']
        _, blocked = self.complete(spec=spec)
        self.assertEqual(blocked['status'], 'needs_confirmation')
        self.assertEqual(blocked['writing_quality_by_question']['1']['gaps'], spec['questions'][0]['gaps'])

    def test_selected_quote_has_bounded_qualifier_context_and_full_selected_source(self):
        body = '앞쪽 문맥.' * 500 + '공급사 심사를 주도한 경험은 없습니다. 보조 참여만 했습니다.' + '뒤쪽 문맥.' * 500
        doc = self.store.create('career_documents', text=body, scope='shared', status='active')
        self.store.create('career_documents', text='UNSELECTED-AUDIT-SENTINEL', scope='shared', status='active')
        self.context = self.career.context(job_id=self.job['id'])
        eid = next(k for k, ev in self.context['evidence_catalog'].items() if ev.get('document_id') == doc['id'])
        spec = self.spec(); spec['questions'][0]['episodes'][0].update(experience_id='',
            evidence_refs=[dict(evidence_id=eid, quote='공급사 심사')])
        packet = self.prepare(self.plan(spec), self.answers[:1])['reviewer_input']
        fact = packet['facts'][0]
        self.assertIn('심사를 주도한 경험은 없습니다.', fact['source_context'])
        self.assertEqual(fact['source_context'], body[fact['context_start']:fact['context_end']])
        self.assertLessEqual(len(fact['source_context']), len(fact['quote']) + 2000)
        self.assertTrue(fact['more_context_available'])
        self.assertEqual(fact['source_length'], len(body))
        self.assertEqual(packet['source_materials'][0]['text'], body)
        self.assertNotIn('UNSELECTED-AUDIT-SENTINEL', json.dumps(packet, ensure_ascii=False))
        # Surrounding context is for review; it does not silently expand selected refs.
        report = self.report(self.answers[:1])
        report['claims'][0]['refs'] = [dict(evidence_id=eid, quote='보조 참여만 했습니다.')]
        plan = self.plan(spec); prepared = self.prepare(plan, self.answers[:1])
        with self.assertRaises(ValueError):
            self.record(plan, prepared, report, self.answers[:1])

    def test_source_materials_deduplicate_evidence_and_long_sources_require_chunks(self):
        doc = self.store.create('career_documents', text='긴 합성 원문입니다. ' * 2500,
                                scope='shared', status='active')
        self.context = self.career.context(job_id=self.job['id'])
        eid = next(k for k, ev in self.context['evidence_catalog'].items() if ev.get('document_id') == doc['id'])
        spec = self.spec()
        for q in spec['questions']:
            q['episodes'][0].update(experience_id='', evidence_refs=[dict(evidence_id=eid, quote='긴 합성 원문')])
        spec['questions'][1]['episodes'][0]['evidence_refs'][0]['quote'] = '원문입니다.'
        with self.assertRaises(ValueError):
            self.plan(spec)
        count = self.context['evidence_catalog'][eid]['chunk_count']
        for index in range(count):
            self.career.evidence_chunk(self.context['context_id'], eid, index)
        packet = self.prepare(self.plan(spec))['reviewer_input']
        self.assertEqual(len(packet['source_materials']), 1)
        material = packet['source_materials'][0]
        self.assertIsNone(material['text'])
        self.assertEqual(material['chunk_count'], count)
        self.assertEqual(material['length'], len(doc['text']))
        self.assertEqual(len(packet['facts']), 2)
        self.assertTrue(packet['facts'][0]['source_context'])

    def test_actual_job_and_latest_shared_correction_reach_reviewer(self):
        old = self.store.save_memory(dict(content='팀장으로 승인했다는 이전 합성 기록', scope='shared', kind='experience'))
        corrected = self.store.save_memory(dict(content='팀장 승인을 받았고 직접 승인한 것은 아니다.',
            scope='shared', kind='experience', supersedes=old['id']))
        private = self.store.save_memory(dict(content='PRIVATE-CORRECTION-BEFORE', scope='personal', kind='experience'))
        self.store.save_memory(dict(content='PRIVATE-CORRECTION-AFTER', scope='personal', kind='experience', supersedes=private['id']))
        self.context = self.career.context(job_id=self.job['id'])
        packet = self.prepare(self.plan())['reviewer_input']
        self.assertEqual(packet['job'], {k:self.job[k] for k in ('company', 'title', 'description', 'url')})
        correction = next(c for c in packet['latest_corrections'] if c['supersedes'] == old['id'])
        self.assertEqual(correction['text'], corrected['content'])
        self.assertIn(correction['evidence_id'], self.context['evidence_catalog'])
        self.assertNotIn('PRIVATE-CORRECTION', json.dumps(packet, ensure_ascii=False))

    def test_feedback_isolated_to_reviewed_question_and_other_answers_are_comparison_only(self):
        plan, result = self.complete()
        saved = self.save(plan, result)
        app = self.store.get('applications', saved['application_id'])
        previous = [dict(a, text='이전 합성 문장 {}'.format(a['number'])) for a in self.answers]
        self.store.create('application_versions', application_id=app['id'], answers=previous, revision=1)
        ids = {}
        for number, scope, reason in ((1, 'question', 'Q1-ONLY-FEEDBACK'),
                                     (2, 'question', 'Q2-ONLY-FEEDBACK'), (1, 'style', 'SHARED-STYLE')):
            result = self.writer.call_feedback(action='record', request_id=self.request(), application_id=app['id'],
                number=number, scope=scope, before=previous[number-1]['text'], after=self.answers[number-1]['text'],
                confirmed=True, reason=reason)
            ids[reason] = result['feedback_id']
        other = self.store.create('applications', job_id=self.job['id'], answers=self.answers, revision=2)
        self.store.create('application_versions', application_id=other['id'], answers=previous, revision=1)
        self.writer.call_feedback(action='record', request_id=self.request(), application_id=other['id'],
            number=2, before=previous[1]['text'], after=self.answers[1]['text'], confirmed=True, reason='OTHER-APP-FEEDBACK')
        self.context = self.career.context(application_id=app['id'])
        packet = self.prepare(self.plan(), self.answers[1:])['reviewer_input']
        self.assertEqual({r['id'] for r in packet['preferences']['items']},
                         {ids['Q2-ONLY-FEEDBACK'], ids['SHARED-STYLE']})
        self.assertEqual(packet['other_answers'], self.answers[:1])
        self.assertEqual([a['number'] for a in packet['answers']], [2])
        encoded = json.dumps(packet, ensure_ascii=False)
        self.assertNotIn('Q1-ONLY-FEEDBACK', encoded)
        self.assertNotIn('OTHER-APP-FEEDBACK', encoded)
        self.assertEqual({f['evidence_id'] for f in packet['facts']}, {self.ref(2)['evidence_id']})

    def test_compact_summary_connects_content_and_actual_reader_status(self):
        plan, result = self.complete()
        saved = self.save(plan, result)
        summary = saved['writing_quality']
        self.assertEqual((summary['status'], summary['reader_status'], summary['ready_to_use']),
                         ('ready', 'unreviewed', False))
        for field in ('claims', 'quality_checks', 'source_materials', 'source_context'):
            self.assertNotIn(field, json.dumps(summary))
        with_reader = self.save(plan, result, reader_review_id=self.reader())
        self.assertEqual(with_reader['writing_quality']['reader_status'], 'reviewed')
        self.assertTrue(with_reader['writing_quality']['ready_to_use'])
        issues = [dict(number=1, quote='문의 유형', category='missing_context',
            reason='이 합성 독자는 문의의 종류를 이해하지 못했다.', suggestion='문의 종류의 배경을 확인한다.')]
        blocked = self.save(plan, result, reader_review_id=self.reader(issues=issues))
        self.assertEqual(blocked['writing_quality']['reader_status'], 'needs_confirmation')
        self.assertFalse(blocked['writing_quality']['ready_to_use'])

    def test_revoked_source_removes_all_quality_details_without_rewriting_history(self):
        spec = self.spec(); spec['questions'][0]['context_notes'] = ['문의 분류는 보조 업무였다.']
        plan, result = self.complete(spec=spec)
        saved = self.save(plan, result)
        before = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        app = self.store.get('applications', saved['application_id'])
        self.store.update('memories', self.memories[0]['id'], scope='personal')
        writer = Writing(self.store, self.career)
        summary = writer.summary(app)
        self.assertEqual(summary['status'], 'stale')
        self.assertFalse(summary['ready_to_use'])
        details = writer.details(app, summary)
        self.assertEqual([q['status'] for q in summary['questions']], ['stale', 'ready'])
        for entry in [details['1']]:
            for field in ('claims', 'episodes', 'gaps', 'issues', 'quality_checks', 'context_notes', 'coverage'):
                self.assertEqual(entry[field], [], field)
        self.assertNotIn(self.memories[0]['content'], json.dumps(details, ensure_ascii=False))
        self.assertEqual(self.store.snapshot(tuple(before)), before)

    def research_context(self):
        context = self.career.context(job_id=self.job['id'])
        sources = [dict(type=kind, title='합성 회사 출처 ' + kind,
            url='https://example.com/synthetic-' + kind, date='2026-10-18',
            excerpt='공고는 문의 분류 업무를 요구합니다.') for kind in ('official', 'anecdote', 'unverified')]
        result = self.career.research_save(context['context_id'], sources, self.request())
        context['evidence_catalog'].update(result['evidence_catalog'])
        return context

    def company_spec(self):
        self.context = self.research_context()
        spec = self.spec()
        refs = [dict(evidence_id=eid, quote=ev['text']) for eid, ev in self.context['evidence_catalog'].items()
                if ev['source_type'] in ('job', 'web_research')]
        spec['questions'][0]['company_refs'] = refs
        return spec, refs

    def test_company_refs_preserve_experience_membership_and_reach_review_packet(self):
        spec, refs = self.company_spec()
        original_episode = copy.deepcopy(spec['questions'][0]['episodes'][0])
        plan = self.plan(spec)
        packet = self.prepare(plan, self.answers[:1])['reviewer_input']
        self.assertEqual(packet['plan'][0]['episodes'][0], original_episode)
        self.assertEqual({f['evidence_id'] for f in packet['facts']},
                         {r['evidence_id'] for r in refs} | {self.ref()['evidence_id']})
        self.assertEqual(len(packet['source_materials']), len(refs) + 1)
        self.assertTrue(all(m['text'] == self.context['evidence_catalog'][m['evidence_id']]['text']
                            for m in packet['source_materials']))
        invalid = copy.deepcopy(spec); invalid['questions'][0]['company_refs'] = [self.ref()]
        with self.assertRaises(ValueError):
            self.plan(invalid)
        invalid = copy.deepcopy(spec); invalid['questions'][0]['episodes'][0]['evidence_refs'] = [refs[0]]
        with self.assertRaises(ValueError):
            self.plan(invalid)

    def test_personal_supported_or_partial_claims_cannot_use_job_or_web_company_refs(self):
        spec, refs = self.company_spec()
        plan = self.plan(spec); prepared = self.prepare(plan)
        for ref in refs:
            for support in ('supported', 'partial'):
                for claim_type in (None, 'personal'):
                    with self.subTest(ref=ref['evidence_id'], support=support, claim_type=claim_type):
                        report = self.report(); claim = report['claims'][0]
                        claim.update(refs=[ref], support=support)
                        if claim_type is not None:
                            claim['claim_type'] = claim_type
                        with self.assertRaisesRegex(ValueError, '개인 경험'):
                            self.record(plan, prepared, report)
        self.assertEqual(self.store.get('writing_content_reviews', prepared['review_id'])['status'], 'prepared')

    def test_company_official_claim_allowed_but_anecdote_unverified_cannot_be_supported(self):
        spec, refs = self.company_spec()
        for kind in ('anecdote', 'unverified', 'official', 'job_posting'):
            with self.subTest(kind=kind):
                ref = next(r for r in refs if self.context['evidence_catalog'][r['evidence_id']]['kind'] == kind)
                company_quote = '공고는 문의 분류 업무를 요구합니다.'
                answers = copy.deepcopy(self.answers)
                answers[0]['text'] += ' ' + company_quote
                plan = self.plan(spec); prepared = self.prepare(plan, answers)
                report = self.report()
                report['claims'].append(dict(number=1, quote=company_quote, claim_type='company',
                    refs=[ref], support='supported', reason='선택한 회사 출처에서 문의 분류 업무를 명시한다.'))
                if kind in ('anecdote', 'unverified'):
                    with self.assertRaisesRegex(ValueError, '후기·미확인'):
                        self.record(plan, prepared, report, answers)
                    report['claims'][-1].update(support='needs_confirmation', reason='회사에 대한 미확인 출처로만 보존한다.')
                    result = self.record(plan, prepared, report, answers)
                    self.assertEqual(result['status'], 'needs_confirmation')
                else:
                    result = self.record(plan, prepared, report, answers)
                    self.assertEqual(result['status'], 'ready')
                claim = result['writing_quality_by_question']['1']['claims'][-1]
                self.assertEqual(claim['claim_type'], 'company')
                self.assertEqual(claim['refs'], [ref])
                saved = self.save(plan, result, answers=answers)
                self.assertEqual(saved['writing_quality']['status'], result['status'])
                self.assertEqual([{k:a[k] for k in ('number', 'question', 'text')}
                                  for a in saved['answers']], answers)
                self.assertEqual(self.store.get('applications', saved['application_id'])['answers'], answers)

    def test_company_ref_selection_changes_question_fingerprint(self):
        spec, refs = self.company_spec()
        plan = self.plan(spec)
        result = self.record(plan, self.prepare(plan))
        saved = self.save(plan, result)
        app = self.store.get('applications', saved['application_id'])
        changed = copy.deepcopy(spec); changed['questions'][0]['company_refs'] = refs[1:]
        newplan = self.plan(changed)
        derived = dict(app, writing_plan_id=newplan)
        statuses = Writing(self.store, self.career).summary(derived)['questions']
        self.assertEqual([q['status'] for q in statuses], ['stale', 'ready'])

    def test_duplicate_root_rejected_with_current_state_but_replay_and_disjoint_roots_allowed(self):
        plan = self.plan()
        args = dict(action='prepare', request_id=self.request(), writing_plan_id=plan, answers=self.answers)
        first = self.writer.call_review(**args)
        self.assertEqual(self.writer.call_review(**args)['review_id'], first['review_id'])
        self.assertTrue(self.writer.call_review(**args)['replay'])
        with self.assertRaises(ConflictError) as error:
            self.prepare(plan)
        self.assertEqual(error.exception.current_state, dict(review_id=first['review_id'], status='prepared', round=1))
        self.record(plan, first)
        with self.assertRaises(ConflictError) as error:
            self.prepare(plan, [dict(self.answers[0], text=self.answers[0]['text'] + ' 수정'), self.answers[1]])
        self.assertEqual(error.exception.current_state['status'], 'done')
        with self.assertRaises(ConflictError):
            self.prepare(plan, self.answers[:1])
        fresh_plan = self.plan()
        partial1 = self.prepare(fresh_plan, self.answers[:1])
        partial2 = self.prepare(fresh_plan, self.answers[1:])
        self.assertNotEqual(partial1['review_id'], partial2['review_id'])
        self.assertEqual(self.prepare(self.plan())['round'], 1)

    def test_revocation_blocks_prepare_and_record_receipt_replay(self):
        plan = self.plan()
        prepare_args = dict(action='prepare', request_id=self.request(), writing_plan_id=plan, answers=self.answers)
        prepared = self.writer.call_review(**prepare_args)
        record_args = dict(action='record', request_id=self.request(), writing_plan_id=plan,
            answers=self.answers, review_id=prepared['review_id'], review=self.report())
        self.writer.call_review(**record_args)
        self.assertTrue(self.writer.call_review(**record_args)['replay'])
        self.store.update('memories', self.memories[0]['id'], scope='personal')
        for args in (prepare_args, record_args):
            with self.subTest(action=args['action']), self.assertRaises(ConflictError):
                self.writer.call_review(**args)

    def test_completed_same_body_descendant_stales_ancestor_and_prevents_reattachment(self):
        plan, first = self.complete()
        saved = self.save(plan, first)
        app = self.store.get('applications', saved['application_id'])
        parent = first['content_review_id']
        second = self.prepare(plan, parent_review_id=parent)
        self.assertEqual(Writing(self.store, self.career).summary(app)['status'], 'ready')
        report = self.report(); self.check(report, 'role_boundary').update(status='revise', reason='후속 검토에서 권한 범위 확인이 필요해졌다.')
        result = self.record(plan, second, report, parent_review_id=parent)
        self.assertEqual(result['status'], 'needs_confirmation')
        self.assertEqual(Writing(self.store, self.career).summary(app)['status'], 'stale')
        with self.assertRaises(ConflictError):
            self.save(plan, first)
        current = self.save(plan, result)
        self.assertEqual(current['writing_quality']['status'], 'needs_confirmation')
        self.assertEqual(self.store.get('applications', app['id'])['answers'], self.answers)

    def test_actual_raw_question_change_stales_but_length_annotation_does_not(self):
        plan, result = self.complete()
        saved = self.save(plan, result)
        app = self.store.get('applications', saved['application_id'])
        for annotation in ('(300자 이내)', '(공백 포함 300자 이내)', '(공백 포함300자이내)',
                           '(300자이내,공백포함)', '(300자,공백제외)', '[최대300자]'):
            with self.subTest(annotation=annotation):
                annotated = copy.deepcopy(app)
                annotated['questions'] = self.raw_questions().replace(
                    self.questions[0]['question'], self.questions[0]['question'] + ' ' + annotation)
                summary = Writing(self.store, self.career).summary(annotated)
                self.assertEqual(summary['status'], 'ready')
                self.assertEqual([q['status'] for q in summary['questions']], ['ready', 'ready'])
        for semantic_note in ('(300자,팀성과제외)', '(300자,팀성과포함)', '[최대300자,개인기여만]'):
            with self.subTest(semantic_note=semantic_note):
                changed_note = copy.deepcopy(app)
                changed_note['questions'] = self.raw_questions().replace(
                    self.questions[0]['question'], self.questions[0]['question'] + ' ' + semantic_note)
                summary = Writing(self.store, self.career).summary(changed_note)
                self.assertEqual([q['status'] for q in summary['questions']], ['stale', 'ready'])
                self.assertFalse(summary['ready_to_use'])
        changed = copy.deepcopy(app)
        changed['questions'] = self.raw_questions().replace(self.questions[0]['question'], '회사 지원동기를 설명하세요.')
        summary = Writing(self.store, self.career).summary(changed)
        self.assertEqual([q['status'] for q in summary['questions']], ['stale', 'ready'])
        self.assertFalse(summary['ready_to_use'])

    def test_save_uses_new_actual_form_text_instead_of_old_question_shell(self):
        plan, result = self.complete()
        changed = self.raw_questions().replace(self.questions[0]['question'], '회사 지원동기를 설명하세요.')
        saved = self.save(plan, result, questions=changed)
        self.assertEqual(saved['writing_quality']['status'], 'stale')
        self.assertFalse(saved['writing_quality']['ready_to_use'])
        app = self.store.get('applications', saved['application_id'])
        self.assertEqual(app['questions'], changed)
        # The actual form supplies the displayed title; preserve each body and
        # keep the previous question's review stale rather than blocking a draft.
        expected = copy.deepcopy(self.answers)
        expected[0]['question'] = '회사 지원동기를 설명하세요.'
        self.assertEqual(app['answers'], expected)
        self.assertIn('회사 지원동기를 설명하세요.', saved['copy_ready_markdown'])

    def test_duplicate_raw_question_numbers_reject_without_replacing_application(self):
        plan, result = self.complete()
        saved = self.save(plan, result)
        before = self.store.snapshot(('applications', 'application_versions'))
        duplicate = self.raw_questions() + '\n[문항 1] 중복된 문항입니다.'
        with self.assertRaisesRegex(ValueError, '중복'):
            self.save(plan, result, questions=duplicate,
                application_id=saved['application_id'], revision=1)
        self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertTrue(any(row['status'] == 'pending' and row['payload']['questions'] == duplicate
                            for row in self.store.list('career_inputs')))

    def test_saved_receipt_replay_rechecks_revoked_sources_but_preserves_version_and_body(self):
        plan, result = self.complete()
        request_id = self.request()
        saved = self.save(plan, result, request_id=request_id)
        before = self.store.snapshot(('applications', 'application_versions', 'writing_content_reviews'))
        self.store.update('memories', self.memories[0]['id'], scope='personal')
        replay = self.save(plan, result, request_id=request_id)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['version_id'], saved['version_id'])
        self.assertEqual(replay['writing_quality']['status'], 'stale')
        self.assertFalse(replay['writing_quality']['ready_to_use'])
        self.assertEqual(replay['writing_quality_by_question']['2']['status'], 'ready')
        self.assertEqual(replay['writing_quality_by_question']['2']['claims'], saved['writing_quality_by_question']['2']['claims'])
        for entry in [replay['writing_quality_by_question']['1']]:
            for field in ('claims', 'quality_checks', 'context_notes', 'episodes', 'gaps', 'coverage', 'issues'):
                self.assertEqual(entry[field], [])
        self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertEqual([{k:a[k] for k in ('number', 'question', 'text')}
                          for a in replay['answers']], self.answers)

    def test_completed_reader_descendant_stales_readiness_and_ancestor_cannot_attach(self):
        plan, result = self.complete()
        parent = self.reader()
        saved = self.save(plan, result, reader_review_id=parent)
        app = self.store.get('applications', saved['application_id'])
        self.assertTrue(saved['writing_quality']['ready_to_use'])
        child = self.career.reader_review(action='prepare', request_id=self.request(),
            job_id=self.job['id'], answers=self.answers, questions=self.raw_questions(), parent_review_id=parent)
        self.assertTrue(Writing(self.store, self.career).summary(app)['ready_to_use'])
        issues = [dict(number=1, quote='문의 유형', category='missing_context',
            reason='후속 합성 독자는 문의의 배경을 이해하지 못했다.', suggestion='문의 종류의 배경을 확인한다.')]
        self.career.reader_review(action='record', request_id=self.request(),
            review_id=child['review_id'], mode='self', issues=issues)
        summary = Writing(self.store, self.career).summary(app)
        self.assertEqual(summary['reader_status'], 'stale')
        self.assertFalse(summary['ready_to_use'])
        with self.assertRaises(ConflictError):
            self.save(plan, result, reader_review_id=parent)
        current = self.save(plan, result, reader_review_id=child['review_id'])
        self.assertEqual(current['writing_quality']['reader_status'], 'needs_confirmation')
        self.assertFalse(current['writing_quality']['ready_to_use'])


if __name__ == '__main__':
    unittest.main()
