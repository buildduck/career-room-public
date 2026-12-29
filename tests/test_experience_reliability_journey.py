"""Synthetic domain journey, not an evaluation of AI quality or live job sites.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests \
    -p 'test_experience_reliability_journey.py' -v
Only model responses and public-page reads are replaced. All writes, extraction
validation, grouping, usage policy, maps, applications, ranking and backups run
against real domains in a disposable project with an isolated CODEX_HOME.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backups
from career import Career
from career_discovery import CareerDiscovery
from career_experiences import CareerExperiences
from career_fit import CareerFit
from career_keywords import CareerKeywords
from career_pipeline import CareerPipeline
from experience_catalog import ExperienceCatalog, FACETS
from interviews import ConflictError
from materials_map import MaterialsMap
from store import Store
from update_guard import isolated_self_test
from workspace import Workspace


ACTION = '합성 아틀라스 서비스 운영 프로젝트에서 반복 문의를 분류하고 이용 안내 문서를 작성했습니다.'
PARAPHRASE = '합성 아틀라스 서비스 운영 프로젝트에서 이용 안내 문서를 만들고 반복 문의 유형을 정리했습니다.'
ADDED = '합성 아틀라스 서비스 운영 프로젝트에서 이용 안내 문서를 검토하고 문의 분류 기준을 보완했습니다.'
EXCLUDED = '제외할 합성 실험에서 Python으로 매출 예측 프로그램을 개발했습니다.'
USER_TITLE = '사용자가 고른 안내 문서 개선 경험'
USER_SUMMARY = '내가 직접 한 일은 반복 문의 분류와 이용 안내 문서 작성입니다.'


class ExperienceReliabilityJourney(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-reliability-journey-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.enterContext(patch.dict(os.environ, {'CODEX_HOME': str(self.root / 'codex-home')}))
        self.enterContext(isolated_self_test(self.root))
        # A missed job-page stub must fail without DNS or an outbound connection.
        self.dns = self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError('no network in synthetic journey')))
        self.network = self.enterContext(patch('socket.create_connection', side_effect=AssertionError('no network in synthetic journey')))
        self.store = self.new_store('source-data')
        self.project = self.root / 'synthetic-project'
        Workspace(self.store.directory, product='career', project_path=self.project).ensure()
        self.catalog = ExperienceCatalog(self.store)
        self.keywords = CareerKeywords(self.store)
        self.pipeline = CareerPipeline(self.store)
        self.career = Career(self.store)
        self.originals = {}
        self.events = []
        self.grouping_inputs = []
        self.target_id = ''

    def new_store(self, name):
        store = Store(self.root / name, recover=False)
        self.addCleanup(store.close)
        return store

    def document(self, name, text):
        folder = self.project / '합성 원본'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (name + '.md')
        raw = (text.replace('\n', '\r\n') + '\r\n').encode('utf-8')
        path.write_bytes(raw)
        self.originals[path] = raw
        return self.store.create('career_documents', title=name, text=text,
            path=str(path), scope='shared', status='active', source_type='user_document',
            sha256=hashlib.sha256(raw).hexdigest())

    def update(self, catalog=None, **changes):
        catalog = catalog or self.catalog
        identifier = changes.pop('id', self.target_id)
        revision = catalog.list()['revision']
        return catalog.mutate('update', revision, 'user-edit-' + str(revision),
                              id=identifier, changes=changes)

    def bridge_factory(self):
        owner = self

        class SyntheticBridge:
            def connect(self, **kwargs):
                return {'connected': True}

            def close(self):
                pass

            def experience_suggestions(self, chunk, model='', **kwargs):
                owner.events.append('extract')
                return {'candidates': [dict(content=text, quote=text, uncertainty='', aspect='action')
                    for text in (ACTION, PARAPHRASE, ADDED, EXCLUDED) if text in chunk['text']]}

            def experience_grouping(self, chunk, model='', **kwargs):
                owner.assertFalse(owner.store.db.in_transaction)
                owner.events.append('organize')
                owner.grouping_inputs.append(copy.deepcopy(chunk))
                groups = []
                for denied in (False, True):
                    claims = [c for c in chunk['claims'] if (c['content'] == EXCLUDED) == denied]
                    if not claims:
                        continue
                    ids = [c['id'] for c in claims]
                    groups.append(dict(experience_id='' if denied else owner.target_id,
                        decision='separate' if denied else 'same',
                        title='합성 제외 실험' if denied else '합성 아틀라스 서비스 운영',
                        claim_ids=ids, facets={key: '' for key in FACETS}, uncertainty='',
                        labels=[dict(term='Python' if denied else '서비스 운영',
                            category='skill' if denied else 'role', claim_ids=ids,
                            reason='합성 원문에 명시된 행동을 분류한 라벨입니다.')]))
                return {'groups': groups}

            def keyword_suggestions(self, sources, model='', **kwargs):
                owner.events.append('keywords')
                source = next((s for s in sources if ACTION in s['text'] or ADDED in s['text']), None)
                if source is None:
                    return {'candidates': []}
                quote = ACTION if ACTION in source['text'] else ADDED
                return {'candidates': [dict(term='서비스 운영', category='role',
                    reason='원문에 직접 적힌 서비스 운영 활동입니다.',
                    evidence=[dict(source_id=source['source_id'], quote=quote)])]}

        return SyntheticBridge()

    def initial_pipeline(self):
        mixed = self.document('혼합 활동 원문', ACTION + '\n\n' + EXCLUDED)
        corroborating = self.document('같은 활동 추가 근거', ACTION + '\n\n' + PARAPHRASE)
        documents = self.store.snapshot(('career_documents',))
        self.pipeline.enqueue([mixed['id'], corroborating['id']])
        result = self.pipeline.run(self.bridge_factory)
        self.assertEqual((result['status'], result['phase']), ('waiting', 'preferences'))
        self.assertEqual(self.events.count('extract'), 2)
        self.assertLess(self.events.index('organize'), self.events.index('keywords'))
        self.assertEqual(self.store.snapshot(('career_documents',)), documents)
        claims = {m['content']: m for m in self.store.active_memories()}
        self.assertEqual(set(claims), {ACTION, PARAPHRASE, EXCLUDED})
        # Exact duplicates retain one claim and both independent original links.
        self.assertEqual({e['document_id'] for e in claims[ACTION]['evidence']},
                         {mixed['id'], corroborating['id']})
        self.assertEqual(self.catalog.list()['total'], 2)
        groups = self.catalog.context_all(include_unused=True)['items']
        allowed = next(g for g in groups if claims[ACTION]['id'] in g['claim_ids'])
        denied = next(g for g in groups if claims[EXCLUDED]['id'] in g['claim_ids'])
        self.target_id = allowed['id']
        self.assertEqual(set(allowed['claim_ids']), {claims[ACTION]['id'], claims[PARAPHRASE]['id']})
        self.assertEqual(allowed['document_count'], 2)
        self.assertEqual({label['term'] for label in allowed['labels']}, {'서비스 운영'})
        self.assertEqual({label['term'] for label in denied['labels']}, {'Python'})
        self.assertEqual(allowed['importance_source'], 'default')
        self.update(title=USER_TITLE, summary=USER_SUMMARY, importance=5)
        self.update(id=denied['id'], use_for_applications=False)
        return mixed, corroborating, claims, denied['id']

    def assert_current_usage(self, store, job_id, mixed_id, allowed_id, denied_id):
        context = Career(store).context(job_id=job_id)
        encoded = json.dumps(context, ensure_ascii=False)
        for forbidden in (EXCLUDED, denied_id):
            self.assertNotIn(forbidden, encoded)
        # An explicit "excluded" keyword preference is a user instruction,
        # not permission to expose the excluded experience as factual evidence.
        factual = {key: value for key, value in context.items() if key != 'keyword_preferences'}
        self.assertNotIn('Python', json.dumps(factual, ensure_ascii=False))
        self.assertFalse(any(item['term'] == 'Python' and item['priority'] != 'excluded'
                             for item in context['keyword_preferences']['items']))
        self.assertIn(ACTION, encoded)
        self.assertEqual([g['id'] for g in context['experience_catalog']['items']], [allowed_id])
        evidence_id = next(key for key, value in context['evidence_catalog'].items()
                           if value.get('document_id') == mixed_id)
        evidence = context['evidence_catalog'][evidence_id]
        self.assertTrue(evidence['usage_restricted'])
        self.assertEqual(evidence['text'], ACTION)
        representative = next(e for e in context['evidence_catalog'].values()
                              if e.get('experience_id') == allowed_id)
        self.assertEqual(representative['importance'], 5)
        self.assertTrue(representative['source_evidence_ids'])
        return context, evidence_id

    def assert_originals(self):
        for path, raw in self.originals.items():
            self.assertEqual(path.read_bytes(), raw, str(path))
        self.dns.assert_not_called()
        self.network.assert_not_called()

    def test_sources_to_frozen_application_ranked_jobs_and_portable_restore(self):
        mixed, corroborating, claims, denied_id = self.initial_pipeline()
        preserved_claims = self.store.snapshot(('memories',))
        added = self.document('나중에 추가한 같은 활동', ADDED)
        self.pipeline.enqueue([added['id']])
        incremental = self.pipeline.run(self.bridge_factory)
        self.assertEqual((incremental['status'], incremental['phase']), ('waiting', 'preferences'))
        analysis = self.catalog.analysis(incremental['catalog_analysis_id'])
        self.assertEqual((analysis['selected_claims'], analysis['skipped_claims']), (1, 3))
        self.assertEqual([c['content'] for c in self.grouping_inputs[-1]['claims']], [ADDED])
        self.assertIn(self.target_id, [g['id'] for g in self.grouping_inputs[-1]['experiences']])
        detail = self.catalog.detail(self.target_id)
        self.assertEqual((detail['item']['title'], detail['item']['summary'],
                          detail['item']['importance'], detail['item']['importance_source']),
                         (USER_TITLE, USER_SUMMARY, 5, 'user'))
        self.assertEqual((detail['item']['claim_count'], detail['item']['document_count']), (3, 3))
        for original in preserved_claims['memories']:
            self.assertEqual(self.store.get('memories', original['id']), original)
        self.assertEqual(self.catalog.prepare('unchanged-incremental')['selected_claims'], 0)
        self.assertEqual(self.catalog.list()['total'], 2)

        graph = MaterialsMap(self.store)
        focused = graph.focus('experience:' + self.target_id)
        node = next(n for n in focused['nodes'] if n['id'] == 'experience:' + self.target_id)
        self.assertEqual((node['representative_id'], node['label'], node['importance'],
                          node['importance_source'], node['document_count']),
                         (self.target_id, USER_TITLE, 5, 'user', 3))
        self.assertEqual({e['target'] for e in focused['edges']
                          if e['source'] == node['id'] and e.get('relation') == 'evidence'},
                         {'document:' + d['id'] for d in (mixed, corroborating, added)})

        # Retain more than the historical 80-choice cap, including a user exclusion.
        choices = [dict(term='SQL', priority='high'), dict(term='서비스 운영', priority='normal'),
                   dict(term='Python', priority='excluded')]
        choices += [dict(term='합성 관심 ' + str(i), priority='normal') for i in range(83)]
        self.keywords.save(self.keywords.get()['revision'], choices, 'explicit-interests')
        self.assertEqual(self.keywords.get()['items'], choices)
        keyword_plan = self.keywords.extract()
        for index in range(keyword_plan['progress']['total']):
            chunk = self.keywords.chunk(keyword_plan['analysis_id'], index)
            self.assertNotIn(EXCLUDED, json.dumps(chunk['sources'], ensure_ascii=False))
            self.assertNotIn('Python', json.dumps(chunk['sources'], ensure_ascii=False))
            mixed_source = next((s for s in chunk['sources']
                                 if s['source_id'] == 'document:' + mixed['id']), None)
            if mixed_source:
                self.assertEqual(mixed_source['text'], ACTION)
                self.assertEqual(mixed_source['experience_ids'], [self.target_id])
            result = self.bridge_factory().keyword_suggestions(chunk['sources'])
            self.keywords.record(keyword_plan['analysis_id'], index, result['candidates'])
        merged = self.keywords.merge(keyword_plan['analysis_id'], 'merge-after-user-choices')
        self.assertEqual(merged['items'], choices)

        job = self.store.create('jobs', company='합성 지원 회사', title='서비스 운영',
                                description='이용 안내 문서와 문의 분류 업무', active=True)
        context, evidence_id = self.assert_current_usage(
            self.store, job['id'], mixed['id'], self.target_id, denied_id)
        before_invalid_save = self.store.snapshot(('applications', 'application_versions'))
        with self.assertRaises(ValueError):
            self.career.application_save('denied-evidence', job['id'],
                [dict(number=1, question='직접 한 행동', text=EXCLUDED)],
                context_id=context['context_id'], evidence_refs=[dict(evidence_id=evidence_id, quote=EXCLUDED)])
        self.assertEqual(self.store.snapshot(('applications', 'application_versions')), before_invalid_save)
        answers = [dict(number=1, question='직접 한 행동', text=ACTION),
                   dict(number=2, question='판단 이유', text='반복 문의를 먼저 분류해 이용 안내를 정리했습니다.')]
        first = self.career.application_save('save-two-answers', job['id'], answers,
            context_id=context['context_id'], evidence_refs=[dict(evidence_id=evidence_id, quote=ACTION)])
        first_version = copy.deepcopy(self.store.get('application_versions', first['version_id']))
        first_bytes = Path(first['path']).read_bytes()
        self.assertTrue(Path(first['path']).is_relative_to(self.project))
        fresh = self.career.context(application_id=first['application_id'])
        edit = dict(number=2, question='판단 이유', text='사용자 정정: 반복 문의 유형을 확인한 뒤 안내 문서를 작성했습니다.')
        kwargs = dict(application_id=first['application_id'], revision=first['revision'], context_id=fresh['context_id'])
        revised = self.career.application_save('revise-only-second', job['id'], [edit], **kwargs)
        self.assertEqual([a['text'] for a in revised['answers']], [answers[0]['text'], edit['text']])
        self.assertNotIn(ACTION, revised['copy_ready_markdown'])
        self.assertTrue(self.career.application_save('revise-only-second', job['id'], [edit], **kwargs)['replay'])
        self.assertEqual(self.store.get('application_versions', first['version_id']), first_version)
        self.assertEqual(Path(first['path']).read_bytes(), first_bytes)
        submitted = self.career.submitted_version(first['application_id'], 'freeze-submitted')
        frozen = copy.deepcopy(self.store.get('application_versions', submitted['id']))
        frozen_bytes = Path(submitted['path']).read_bytes()
        self.update(summary=USER_SUMMARY + ' 이후 분류 기준도 보완했습니다.')
        # A display summary change does not alter the selected original ACTION.
        revised = self.career.application_save('summary-only', job['id'], [edit],
            application_id=first['application_id'], revision=revised['revision'], context_id=fresh['context_id'])
        self.assertEqual(revised['answers'][0]['text'], answers[0]['text'])
        current = self.career.context(application_id=first['application_id'])
        later = self.career.application_save('post-submission-draft', job['id'],
            [dict(edit, text='제출 후 별도로 검토한 다음 초안입니다.')],
            application_id=first['application_id'], revision=revised['revision'], context_id=current['context_id'])
        self.assertEqual(later['answers'][0]['text'], answers[0]['text'])
        self.assertEqual(self.store.get('application_versions', submitted['id']), frozen)
        self.assertEqual(Path(submitted['path']).read_bytes(), frozen_bytes)

        CareerFit(self.store).save('confirmed-synthetic-criteria', 0, 'entry', 0, '서비스 운영', '서울')
        discovery = CareerDiscovery(self.store)
        plan = discovery.prepare('synthetic-job-search', self.keywords.get()['revision'])
        search = json.dumps(plan['search_context'], ensure_ascii=False)
        for forbidden in (EXCLUDED, ACTION, USER_TITLE, 'Python', self.target_id, denied_id):
            self.assertNotIn(forbidden, search)
        preference = next(p for p in plan['search_context']['experience_preferences'] if p['term'] == '서비스 운영')
        self.assertEqual((preference['importance'], preference['importance_source']), (5, 'user_preference'))
        page = '신입 지원 가능\n경력 2년 이상 필수\n서비스 운영\n서울 근무\nSQL 자료 정리 업무'

        def candidate(slug, terms, senior=False):
            return dict(company='합성 ' + slug, title=slug, location='서울',
                url='https://careers.example.org/' + slug, deadline='', availability='unknown',
                excerpt='서비스 운영 및 SQL 자료 정리 업무를 담당하며 서울에서 근무하는 합성 공고입니다.',
                reason='합성 관심 조건과 담당 업무를 비교합니다.', matched_terms=terms, cautions=[],
                requirements=dict(career=dict(track='experienced' if senior else 'entry',
                    min_months=24 if senior else 0, quote='경력 2년 이상 필수' if senior else '신입 지원 가능'),
                    role=dict(fit='match', quote='서비스 운영'), location=dict(fit='match', quote='서울 근무')))

        jobs = [candidate('senior', ['SQL', '서비스 운영'], True),
                candidate('experience-preference', ['서비스 운영']), candidate('user-priority', ['SQL'])]
        # Patch the checker, not ranking/eligibility; example.org is never fetched.
        with patch('job_pages.check_candidate', return_value=dict(status='readable', text=page)) as checker:
            found = discovery.record(plan['discovery_id'], jobs, ['합성 공고 확인기만 사용했습니다.'], [j['url'] for j in jobs])
        self.assertEqual(checker.call_count, 3)
        self.assertEqual(found['fit_counts'], dict(match=2, check=0, mismatch=1))
        ranked = [self.store.get('jobs', identifier) for identifier in found['job_ids']]
        self.assertEqual([j['title'] for j in ranked], ['user-priority', 'experience-preference', 'senior'])
        self.assertEqual(self.keywords.get()['items'], choices)

        projection = Path(self.catalog.export(self.target_id)['path'])
        manual = '사용자가 정리본에 직접 남긴 합성 메모\r\n두 번째 줄\r\n'.encode('utf-8')
        projection.write_bytes(manual)
        incoming = Path(self.catalog.export(self.target_id)['path'])
        self.assertNotEqual(incoming, projection)
        self.assertRegex(incoming.name, backups.PROJECTION_NAME)
        projection_bytes = {p.name: p.read_bytes() for p in projection.parent.glob('*.md')}
        snapshot = self.store.snapshot(backups.BACKUP_KINDS)
        expected = {kind: {r['id']: r for r in backups.portable_rows(kind, rows)}
                    for kind, rows in snapshot.items() if kind != 'profile'}
        exported = backups.export_file(self.store, self.root / 'synthetic-journey.zip')
        self.assertEqual(exported['sha256'], hashlib.sha256(Path(exported['path']).read_bytes()).hexdigest())
        restored = self.new_store('restored-data')
        Workspace(restored.directory, product='career', project_path=self.root / 'restored-project').ensure()
        receipt = backups.restore_file(restored, exported['path'])
        self.assertFalse(receipt.get('catalog_conflicts'))
        self.assertEqual(receipt['projection_files']['errors'], [])
        for kind, records in expected.items():
            self.assertEqual({r['id']: r for r in restored.list(kind)}, records, kind)
        for name, raw in projection_bytes.items():
            self.assertEqual((restored.directory / 'experience-catalog' / name).read_bytes(), raw)
        self.assertEqual(CareerKeywords(restored).get()['items'], choices)
        self.assertEqual(CareerFit(restored).get()['experience_months'], 0)
        self.assertEqual(restored.get('application_versions', submitted['id']), frozen)
        self.assertEqual(restored.get('applications', first['application_id'])['revision'], later['revision'])
        restored_catalog = ExperienceCatalog(restored)
        restored_item = restored_catalog.detail(self.target_id)['item']
        self.assertEqual((restored_item['title'], restored_item['importance'], restored_item['claim_count']),
                         (USER_TITLE, 5, 3))
        self.assertFalse(restored_catalog.detail(denied_id)['item']['use_for_applications'])
        self.assert_current_usage(restored, job['id'], mixed['id'], self.target_id, denied_id)
        restored_map = MaterialsMap(restored).focus('experience:' + self.target_id)
        self.assertIn('experience:' + self.target_id, [n['id'] for n in restored_map['nodes']])
        self.assertEqual([restored.get('jobs', i)['title'] for i in found['job_ids']], [j['title'] for j in ranked])
        repeat = backups.restore_file(restored, exported['path'])
        self.assertTrue(all(value == 0 for value in repeat['added'].values()))
        self.assertEqual(projection.read_bytes(), manual)
        self.assertEqual(Path(submitted['path']).read_bytes(), frozen_bytes)
        self.assert_originals()

    def test_abort_and_divergent_restore_do_not_reenable_user_exclusion(self):
        _, _, claims, _ = self.initial_pipeline()
        # Exact quotations cannot justify a fabricated metric or responsibility.
        probe = self.document('요약 검증 원문', ACTION)
        extraction = CareerExperiences(self.store)
        job_id = extraction.prepare([probe['id']], native=True)['prepared_ids'][0]
        before = self.store.snapshot(backups.BACKUP_KINDS)
        with self.assertRaises(ValueError):
            extraction.record(job_id, 0, [dict(content=ACTION + ' 매출을 90% 증가시켰습니다.', quote=ACTION, uncertainty='')])
        self.assertEqual(self.store.snapshot(backups.BACKUP_KINDS), before)
        self.assertFalse(extraction.chunk(job_id, 0)['already_recorded'])

        projection = Path(self.catalog.export(self.target_id)['path'])
        before_files = {p.name: p.read_bytes() for p in projection.parent.glob('*.md')}
        before = self.store.snapshot(backups.BACKUP_KINDS)
        with self.assertRaises(KeyboardInterrupt):
            with self.store.write_transaction():
                self.update(title='합성 중단되어야 할 사용자 수정', importance=1)
                self.store.create('jobs', title='커밋되면 안 되는 합성 공고')
                self.assertEqual({p.name: p.read_bytes() for p in projection.parent.glob('*.md')}, before_files)
                raise KeyboardInterrupt('synthetic outer transaction interruption')
        self.assertFalse(self.store.db.in_transaction)
        self.assertEqual(self.store.snapshot(backups.BACKUP_KINDS), before)
        self.store.put('settings', dict(id='unrelated-after-abort', value='synthetic'))
        for kind, rows in before.items():
            for row in rows:
                self.assertEqual(self.store.get(kind, row['id']), row)
        self.assertEqual({p.name: p.read_bytes() for p in projection.parent.glob('*.md')}, before_files)

        target = self.new_store('divergent-target')
        backups.restore_data(target, backups.export_backup(self.store, 'synthetic-before-split')[0])
        target_catalog = ExperienceCatalog(target)
        self.update(target_catalog, title='복원 대상의 사용자 제목', summary='이 기기에서 정정한 요약',
                    importance=4, use_for_applications=False)
        local = target.snapshot(backups.BACKUP_KINDS)
        split = self.catalog.mutate('split', self.catalog.list()['revision'], 'split-on-other-device',
            id=self.target_id, claim_ids=[claims[PARAPHRASE]['id']], title='다른 기기에서 분리한 합성 경험')
        child_id = split['item']['id']
        self.assertNotEqual(child_id, self.target_id)
        raw = backups.export_backup(self.store, 'synthetic-after-split')[0]
        result = backups.restore_data(target, raw)
        self.assertTrue(result['catalog_conflicts'])
        for kind, rows in local.items():
            for row in rows:
                self.assertEqual(target.get(kind, row['id']), row, (kind, row['id']))
        target_catalog.migrate()
        self.assertEqual(target.get('representative_experiences', child_id)['status'], 'restore_conflict')
        owners = [link['experience_id'] for link in target.list('experience_links')
                  if link['claim_id'] == claims[PARAPHRASE]['id'] and link['status'] == 'active']
        self.assertEqual(owners, [self.target_id])
        job = target.create('jobs', company='합성 회사', title='합성 검토', description='합성 업무')
        context = Career(target).context(job_id=job['id'])
        self.assertEqual(context['experience_catalog']['items'], [])
        for text in (ACTION, PARAPHRASE, EXCLUDED):
            self.assertNotIn(text, json.dumps(context, ensure_ascii=False))
        counts = {kind: len(target.list(kind)) for kind in backups.EXPERIENCE_BACKUP_KINDS}
        backups.restore_data(target, raw)
        self.assertEqual({kind: len(target.list(kind)) for kind in counts}, counts)
        self.assertEqual(target_catalog.detail(self.target_id)['item']['importance'], 4)
        self.assertFalse(target_catalog.detail(self.target_id)['item']['use_for_applications'])
        self.assert_originals()


if __name__ == '__main__':
    unittest.main()
