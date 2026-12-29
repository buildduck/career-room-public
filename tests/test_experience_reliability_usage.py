"""Synthetic usage boundaries; no user DB, model, web or global settings."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career import Career
from career_discovery import CareerDiscovery
from career_keywords import CareerKeywords
from experience_catalog import ExperienceCatalog
from experience_usage import ExperienceUsage, EXCERPT
from interviews import ConflictError
from store import Store
from update_guard import isolated_self_test

ALLOWED = '합성 안내 프로젝트에서 반복 문의를 분류하고 안내 문서를 작성했습니다.'
EXCLUDED = '제외할 합성 실험에서 Python으로 매출 예측 프로그램을 개발했습니다.'


class UsageReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-usage-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        isolated = isolated_self_test(self.root)
        isolated.__enter__(); self.addCleanup(isolated.__exit__, None, None, None)
        self.store = Store(self.root / 'data', recover=False)
        self.addCleanup(self.store.close)
        self.catalog = ExperienceCatalog(self.store)
        self.career = Career(self.store)
        self.keywords = CareerKeywords(self.store)
        self.job = self.store.create('jobs', company='합성기업', title='서비스 운영',
                                     description='안내와 자료 검토 업무', active=True)

    def document(self, body, **fields):
        return self.store.create('career_documents', **dict(dict(text=body, scope='shared',
            status='active', title='합성 자료', source_type='user_document',
            sha256=hashlib.sha256(body.encode()).hexdigest()), **fields))

    def claim(self, body, document=None, **fields):
        source = {}
        if document:
            source = dict(source_document_id=document['id'], source_sha256=document['sha256'],
                source_text_sha256=hashlib.sha256(document['text'].encode()).hexdigest(),
                source_quote=body, evidence=[dict(document_id=document['id'], quote=body,
                    sha256=document['sha256'], text_sha256=hashlib.sha256(document['text'].encode()).hexdigest())])
        return self.store.create('memories', **dict(dict(content=body, scope='shared', status='active',
            kind='experience', origin='user', **source), **fields))

    def group(self, claim):
        self.catalog.migrate()
        return next(g for g in self.catalog.context_all(include_unused=True)['items']
                    if claim['id'] in g['claim_ids'])

    def update(self, group, **changes):
        return self.catalog.mutate('update', self.catalog.list()['revision'],
            'edit-' + str(self.catalog.list()['revision']), id=group['id'], changes=changes)

    def label(self, group, term):
        return self.store.create('experience_labels', experience_id=group['id'], term=term,
            category='skill', claim_ids=group['claim_ids'], scope='shared', status='active',
            reason='정확한 합성 행동에 연결한 검토용 라벨입니다.')

    def mixed(self):
        doc = self.document(ALLOWED + '\n\n' + EXCLUDED + '\n\n정리하지 않은 기타 활동입니다.')
        allow = self.claim(ALLOWED, doc); deny = self.claim(EXCLUDED, doc)
        allow_group = self.group(allow); deny_group = self.group(deny)
        self.label(allow_group, 'SQL'); self.label(deny_group, 'Python')
        self.update(deny_group, use_for_applications=False)
        return doc, allow, deny, allow_group, deny_group

    def context(self):
        return self.career.context(job_id=self.job['id'])

    def save(self, ctx, refs=None, body=ALLOWED, request='draft', **extra):
        return self.career.application_save(request, self.job['id'],
            [dict(number=1, question='직접 한 일', text=body)], context_id=ctx['context_id'],
            evidence_refs=refs, **extra)

    def test_exclusion_removes_claim_original_and_labels_from_all_consumers(self):
        doc = self.document(EXCLUDED); claim = self.claim(EXCLUDED, doc)
        group = self.group(claim); self.label(group, 'Python')
        self.update(group, use_for_applications=False)
        original = self.store.snapshot(('career_documents', 'memories'))
        ctx = self.context()
        self.assertEqual(ctx['experience_catalog']['items'], [])
        self.assertNotIn(EXCLUDED, json.dumps(ctx, ensure_ascii=False))
        self.assertEqual(self.keywords._sources()[0], [])
        self.assertEqual(CareerDiscovery(self.store)._experience_signals({'items': []}, {}), [])
        self.assertEqual(original, self.store.snapshot(('career_documents', 'memories')))

    def test_mixed_document_keeps_only_exact_allowed_spans_and_membership(self):
        doc, allow, deny, allowed_group, _ = self.mixed()
        ctx = self.context(); encoded = json.dumps(ctx, ensure_ascii=False)
        self.assertIn(ALLOWED, encoded); self.assertNotIn(EXCLUDED, encoded)
        self.assertNotIn('정리하지 않은 기타 활동', encoded)
        self.assertNotIn('Python', encoded)
        ev = next(e for e in ctx['evidence_catalog'].values() if e.get('document_id') == doc['id'])
        self.assertTrue(ev['usage_restricted']); self.assertEqual(ev['text'], ALLOWED)
        self.assertEqual(ev['usage_allowed_spans'][0]['claim_ids'], [allow['id']])
        self.assertEqual(ctx['experience_catalog']['items'][0]['id'], allowed_group['id'])
        plan = self.keywords.extract(); chunk = self.keywords.chunk(plan['analysis_id'], 0)
        source = next(s for s in chunk['sources'] if s['source_id'] == 'document:' + doc['id'])
        self.assertEqual(source['text'], ALLOWED)
        self.assertEqual(source['experience_ids'], [allowed_group['id']])
        candidate = dict(term='업무 문서화', category='strength', reason='허용된 안내 문서 작성 행동에 근거합니다.',
                         evidence=[dict(source_id=source['source_id'], quote=ALLOWED)])
        ready = self.keywords.record(plan['analysis_id'], 0, [candidate])
        self.assertEqual(ready['candidates'][0]['experience_ids'], [allowed_group['id']])

    def test_allowed_mixed_document_reference_saves_and_excluded_reference_cannot(self):
        doc, _, _, _, _ = self.mixed(); ctx = self.context()
        eid = next(i for i, e in ctx['evidence_catalog'].items() if e.get('document_id') == doc['id'])
        saved = self.save(ctx, [dict(evidence_id=eid, quote=ALLOWED)])
        self.assertTrue(saved['application_id'])
        with self.assertRaises(ValueError):
            self.save(ctx, [dict(evidence_id=eid, quote=EXCLUDED)], request='blocked')
        self.assertEqual(len(self.store.list('applications')), 1)

    def test_legacy_raw_evidence_cannot_bypass_current_save_policy(self):
        doc, _, denied, _, _ = self.mixed(); ctx = self.context()
        stored = self.store.get('career_contexts', ctx['context_id'])
        for eid, locator, fields in [('legacy_doc', 'document:' + doc['id'], {'document_id': doc['id']}),
                                      ('legacy_mem', 'memory:' + denied['id'], {'memory_id': denied['id']})]:
            stored['evidence_catalog'][eid] = dict(id=eid, text=EXCLUDED, source_locator=locator,
                                                   source_type='user_document', **fields)
        self.store.put('career_contexts', stored)
        for eid in ('legacy_doc', 'legacy_mem'):
            with self.assertRaisesRegex(ValueError, '제외|허용'):
                self.save(ctx, [dict(evidence_id=eid, quote=EXCLUDED)], request=eid)
        self.assertEqual(self.store.list('applications'), [])

    def test_an_excerpt_boundary_cannot_be_used_as_an_original_quote(self):
        doc, _, _, _, _ = self.mixed()
        second = '합성 안내 프로젝트에서 교육 일정과 담당자 확인표도 직접 정리했습니다.'
        body = ALLOWED + '\n' + second + '\n' + EXCLUDED
        # Build a fresh source so existing claim hashes stay meaningful.
        doc2 = self.document(body); a = self.claim(ALLOWED, doc2); b = self.claim(second, doc2)
        d = self.claim(EXCLUDED, doc2); self.group(a); self.group(b)
        self.update(self.group(d), use_for_applications=False)
        ctx = self.context()
        eid, ev = next((i, e) for i, e in ctx['evidence_catalog'].items() if e.get('document_id') == doc2['id'])
        self.assertIn(EXCERPT, ev['text'])
        with self.assertRaisesRegex(ValueError, '인용 범위'):
            self.save(ctx, [dict(evidence_id=eid, quote=ev['text'])], request='boundary')

    def test_duplicate_and_profile_channels_do_not_reintroduce_excluded_body(self):
        doc, _, _, _, _ = self.mixed()
        clone = self.document(doc['text'])
        self.store.save_profile(dict(resume=ALLOWED + '\n\n' + EXCLUDED,
                                     status=EXCLUDED, preferences='안내 업무를 희망합니다.'))
        ctx = self.context()
        self.assertNotIn(EXCLUDED, json.dumps(ctx, ensure_ascii=False))
        self.assertFalse(any(e.get('document_id') == clone['id'] for e in ctx['evidence_catalog'].values()))
        self.assertIn(ALLOWED, json.dumps(ctx, ensure_ascii=False))
        self.assertNotIn(EXCLUDED, json.dumps(self.keywords._sources(), ensure_ascii=False))

    def test_previous_context_chunks_and_cached_keywords_are_rejected_after_exclusion(self):
        claim = self.claim(EXCLUDED); group = self.group(claim)
        ctx = self.context(); eid = next(i for i, e in ctx['evidence_catalog'].items() if e.get('memory_id') == claim['id'])
        plan = self.keywords.extract()
        self.update(group, use_for_applications=False)
        with self.assertRaises(ConflictError): self.career.evidence_chunk(ctx['context_id'], eid)
        self.assertTrue(self.save(ctx)['application_id'])  # The draft uses only unrelated ALLOWED text.
        with self.assertRaises((ConflictError, ValueError)):
            self.save(ctx, [dict(evidence_id=eid, quote=EXCLUDED)], request='excluded-reference')
        with self.assertRaisesRegex(ValueError, '제외'):
            self.save(ctx, body=EXCLUDED, request='excluded-body')
        with self.assertRaises(ValueError): self.keywords.chunk(plan['analysis_id'], 0)

    def test_new_answer_cannot_reuse_excluded_body_without_references_or_context(self):
        claim = self.claim(EXCLUDED); self.update(self.group(claim), use_for_applications=False)
        with self.assertRaisesRegex(ValueError, '제외'):
            self.career.application_save('no-context', self.job['id'],
                [dict(number=1, question='경험', text=EXCLUDED)])

    def test_exclusion_survives_a_correction_before_catalog_migration(self):
        claim = self.claim(EXCLUDED); self.update(self.group(claim), use_for_applications=False)
        corrected = self.store.save_memory(dict(content='정정된 합성 실험에서는 기획 검토만 담당했습니다.',
            kind='experience', scope='shared', supersedes=claim['id']))
        usage = ExperienceUsage(self.store)
        self.assertIn(corrected['id'], usage.denied)
        self.assertNotIn(corrected['id'], usage.allowed)

    def test_source_version_change_does_not_reenable_an_excluded_document(self):
        doc = self.document(EXCLUDED); claim = self.claim(EXCLUDED, doc)
        self.update(self.group(claim), use_for_applications=False)
        body = EXCLUDED + '\n새로 붙은 합성 문장입니다.'
        self.store.update('career_documents', doc['id'], text=body, sha256=hashlib.sha256(body.encode()).hexdigest())
        self.assertIsNone(ExperienceUsage(self.store).document(self.store.get('career_documents', doc['id'])))
        self.assertNotIn(EXCLUDED, json.dumps(self.context(), ensure_ascii=False))

    def test_submitted_version_is_frozen_while_new_evidence_obeys_exclusion(self):
        claim = self.claim(EXCLUDED); group = self.group(claim)
        ctx = self.context(); saved = self.save(ctx, body=EXCLUDED)
        submitted = self.career.submitted_version(saved['application_id'], 'submit-snapshot')
        before = copy.deepcopy(self.store.get('application_versions', submitted['id']))
        raw = Path(submitted['path']).read_bytes()
        self.update(group, use_for_applications=False)
        fresh = self.career.context(application_id=saved['application_id'])
        self.assertNotIn(EXCLUDED, json.dumps(fresh['evidence_catalog'], ensure_ascii=False))
        self.assertEqual(self.store.get('application_versions', submitted['id']), before)
        self.assertEqual(Path(submitted['path']).read_bytes(), raw)

    def test_every_experience_keeps_preferences_and_relationships_beyond_twenty(self):
        claims = [self.claim(f'합성 개별 업무 {i}: 안내 자료를 검토하고 절차 문서를 정리했습니다.') for i in range(43)]
        self.catalog.migrate(); target = self.group(claims[-1])
        self.update(target, importance=1); self.label(target, 'SQL')
        ctx = self.context()
        self.assertEqual(len(ctx['experience_catalog']['items']), 20)
        self.assertEqual(ctx['experience_catalog']['total'], 43)
        self.assertEqual(ctx['experience_catalog']['next_offset'], 20)
        self.assertNotIn(target['id'], [g['id'] for g in ctx['experience_catalog']['items']])
        index = ctx['experience_catalog']['relation_index']
        self.assertIsNone(ctx['evidence_catalog'][index['evidence_id']]['text'])
        relations = json.loads(''.join(self.career.evidence_chunk(ctx['context_id'], index['evidence_id'], i)['text']
                                      for i in range(index['chunk_count'])))
        self.assertEqual(len(relations), 43)
        target_metadata = next(item for item in relations if item['id'] == target['id'])
        self.assertEqual(target_metadata['importance'], 1)
        self.assertEqual(target_metadata['claim_ids'], [claims[-1]['id']])
        self.assertEqual(target_metadata['labels'][0]['term'], 'SQL')
        pages = []
        offset = 0
        while offset is not None:
            page = self.catalog.context(query=self.job['title']+' '+self.job['description'], offset=offset)
            pages.extend(page['items']); offset = page['next_offset']
        self.assertEqual(len(pages), 43)
        self.assertEqual(next(g for g in pages if g['id'] == target['id'])['importance'], 1)
        plan = self.keywords.extract(); found = None
        for index in range(plan['progress']['total']):
            chunk = self.keywords.chunk(plan['analysis_id'], index)
            found = next((s for s in chunk['sources'] if s['source_id'] == 'memory:' + claims[-1]['id']), found)
        self.assertEqual(found['experience_ids'], [target['id']])
        self.assertEqual(found['experiences'][0]['importance'], 1)
        signals = CareerDiscovery(self.store)._experience_signals({'items': []}, {'role': '다른 직무'})
        self.assertEqual(signals[0]['term'], 'SQL')
        self.assertEqual(signals[0]['experience_ids'], [target['id']])

    def test_metadata_index_is_not_a_fact_and_does_not_require_all_index_reads(self):
        self.claim(ALLOWED); ctx = self.context()
        stored = self.store.get('career_contexts', ctx['context_id'])
        eid = 'metadata_index'
        stored['evidence_catalog'][eid] = dict(id=eid, text='metadata ' * 4000,
            source_type='experience_catalog_index', source_locator='experience_index:shared', fact_usage=False)
        self.store.put('career_contexts', stored)
        self.career._check_context(stored, self.job['id'])
        saved = self.save(ctx, request='actual-only')
        self.assertTrue(saved['application_id'])
        ref = dict(evidence_id=eid, quote='metadata')
        with self.assertRaisesRegex(ValueError, '색인|메타데이터'):
            self.save(ctx, [ref], request='metadata-ref')
        with self.assertRaisesRegex(ValueError, '색인|메타데이터'):
            ExperienceUsage(self.store).validate_plan({'core_answers': {'one': {'source_refs': [ref]}}},
                                                       stored['evidence_catalog'])

    def test_partial_group_masks_project_identity_and_derived_metadata(self):
        allowed = self.claim(ALLOWED); denied = self.claim(EXCLUDED)
        keep = self.group(allowed); excluded = self.group(denied)
        self.store.create('experience_links', experience_id=keep['id'], claim_id=denied['id'], status='active')
        self.store.update('representative_experiences', keep['id'], title='SECRET_PROJECT',
            aliases=['SECRET_ALIAS'], facets={'project': 'SECRET_PROJECT'})
        self.update(excluded, use_for_applications=False)
        result = ExperienceUsage(self.store).context_all()['items'][0]
        self.assertEqual(result['title'], '작성 허용된 일부 경험')
        self.assertEqual(result['aliases'], []); self.assertEqual(result['facets'], {})
        self.assertEqual(result['claim_ids'], [allowed['id']])
        self.assertNotIn('SECRET', json.dumps(result))

    def test_personal_scope_and_keyword_exclusions_still_take_precedence(self):
        public = self.claim(ALLOWED); self.label(self.group(public), 'SQL')
        private = self.claim('PRIVATE 합성 개인 프로젝트 경험입니다.', scope='personal')
        self.label(self.group(public), 'Python')
        self.catalog.migrate()
        private_group = next(g for g in self.catalog.context_all(include_personal=True)['items']
                             if private['id'] in g['claim_ids'])
        self.label(private_group, 'React')
        self.assertNotIn('PRIVATE', json.dumps(self.context(), ensure_ascii=False))
        signals = CareerDiscovery(self.store)._experience_signals(
            {'items': [dict(term='Python', priority='excluded')], 'dismissed_terms': ['sql']}, {})
        self.assertEqual(signals, [])

    def test_actual_conditions_rank_before_keyword_and_experience_preferences(self):
        row = dict(keywords=[dict(term='SQL', priority='high')],
                   experience_signals=[dict(term='SQL', importance=5)])
        match = dict(matched_terms=[], eligibility=dict(status='match'))
        mismatch = dict(matched_terms=['SQL'], eligibility=dict(status='mismatch'))
        self.assertLess(CareerDiscovery._rank(row, match), CareerDiscovery._rank(row, mismatch))

    def test_long_evidence_can_be_read_before_all_chunks_are_complete(self):
        doc = self.document('허용된 합성 장문 자료입니다. ' * 2500)
        ctx = self.context(); eid = next(i for i, e in ctx['evidence_catalog'].items() if e.get('document_id') == doc['id'])
        self.assertIsNone(ctx['evidence_catalog'][eid]['text'])
        with self.assertRaisesRegex(ValueError, '미조회'):
            self.career._check_context(self.store.get('career_contexts', ctx['context_id']), self.job['id'])
        for index in range(ctx['evidence_catalog'][eid]['chunk_count']):
            self.career.evidence_chunk(ctx['context_id'], eid, index)
        self.career._check_context(self.store.get('career_contexts', ctx['context_id']), self.job['id'])


if __name__ == '__main__': unittest.main()
