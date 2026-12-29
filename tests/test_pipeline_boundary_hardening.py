"""Synthetic import, native retry and verified job-fit boundary regressions."""
import copy
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career_discovery import CareerDiscovery
from career_experiences import CareerExperiences
from career_fit import CareerFit, assess
from career_keywords import CareerKeywords
from career_pipeline import CareerPipeline
from experience_catalog import ExperienceCatalog, FACETS
from interviews import ConflictError
from materials import Materials
from store import Store
from update_guard import isolated_self_test


BODY = '예약 서비스에서 이용 안내 문서를 작성하고 중복 예약 테스트를 담당했습니다.'
CORRECTION = '정정: 예약 서비스 개발에는 참여하지 않았으며 회의 자료만 열람했습니다.'


class BoundaryStoreCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-boundary-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(isolated_self_test(self.root))
        self.enterContext(patch.dict(os.environ, {'CODEX_HOME': str(self.root / 'empty-codex')}))
        self.store = Store(self.root / 'data', recover=False)
        self.addCleanup(self.store.close)
        self.materials = Materials(self.store)
        self.experiences = CareerExperiences(self.store)
        self.catalog = ExperienceCatalog(self.store)
        self.pipeline = CareerPipeline(self.store)

    def text(self, body=BODY, scope='shared', request_id='source'):
        result = self.materials.import_text(dict(text=body, title='합성 원문', scope=scope,
                                                request_id=request_id))
        return self.store.get('career_documents', result['document_ids'][0])

    def file(self, path, scope='shared'):
        scan = self.materials.scan_import_folder(path.parent)
        return self.materials.import_documents(dict(paths=[path.name], scope=scope,
                                                    scan_id=scan['scan_id']))

    def extract(self, document):
        job_id = self.experiences.prepare([document['id']])['prepared_ids'][0]
        self.experiences.record(job_id, 0, [dict(content=document['text'], quote=document['text'],
                                               uncertainty='')])
        return self.store.active_memories()[0]

    def groups(self, analysis_id, index=0):
        return [dict(experience_id='', title='예약 서비스 안내 경험',
                     claim_ids=[c['id'] for c in self.catalog.chunk(analysis_id, index)['claims']],
                     labels=[], facets={k: '' for k in FACETS}, uncertainty='', decision='same')]

    def native_organize(self, claim_count=1):
        document = self.text()
        state, _ = self.pipeline.enqueue([document['id']], native=True)
        self.extract(document)
        for index in range(claim_count - 1):
            self.store.save_memory(dict(content=f'합성 활동 {index}에서 이용 안내 문서를 작성했습니다.',
                                        kind='experience', scope='shared'))
        step = self.pipeline.advance(state['generation'])
        self.assertEqual(step['tool'], 'career_experience_catalog')
        return document, step


class MaterialVersionBoundaryTests(BoundaryStoreCase):
    def test_same_path_private_duplicate_retires_old_source_and_keeps_manual_history(self):
        path = self.root / 'experience.md'
        path.write_text(BODY, encoding='utf-8')
        old_id = self.file(path)['documents'][0]['id']
        original = self.store.get('career_documents', old_id)
        derived = self.extract(original)
        corrected = self.store.save_memory(dict(content='저는 이용 안내 문서 작성만 담당했습니다.',
            kind='experience', scope='shared', supersedes=derived['id']))
        private = self.text(CORRECTION, scope='personal', request_id='private')
        memories = self.store.snapshot(('memories',))
        before_sources, _ = CareerKeywords(self.store)._sources()
        self.assertIn('document:' + old_id, [s[0] for s in before_sources])

        path.write_text(CORRECTION, encoding='utf-8')
        result = self.file(path)
        self.assertEqual((result['saved'], result['already']), (0, 1))
        self.assertEqual(result['already_documents'][0]['id'], private['id'])
        retired = self.store.get('career_documents', old_id)
        self.assertEqual((retired['status'], retired['superseded_by']), ('superseded', private['id']))
        for key in ('text', 'source', 'sha256', 'scope', 'created_at'):
            self.assertEqual(retired[key], original[key])
        self.assertEqual(self.store.get('career_documents', private['id']), private)
        self.assertEqual(self.store.snapshot(('memories',)), memories)
        self.assertEqual(self.store.get('memories', corrected['id'])['content'], corrected['content'])
        self.assertEqual(self.store.active_memories(True), [])
        sources, _ = CareerKeywords(self.store)._sources()
        self.assertNotIn('document:' + old_id, [s[0] for s in sources])
        self.assertNotIn('memory:' + corrected['id'], [s[0] for s in sources])
        self.assertFalse(self.materials.has_shared_material())
        self.assertEqual(self.experiences.status()['jobs'], [])
        self.assertEqual(path.read_text(encoding='utf-8'), CORRECTION)
        peer = Store(self.store.directory, create=False, recover=False)
        self.addCleanup(peer.close)
        self.assertEqual(peer.get('career_documents', old_id), retired)
        self.assertEqual(peer.get('career_documents', private['id']), private)

    def test_normal_duplicates_keep_unchanged_sources_in_their_original_scope(self):
        for scope in ('shared', 'personal'):
            with self.subTest(scope=scope):
                folder = self.root / scope
                folder.mkdir()
                path = folder / 'source.md'
                body = BODY + ' 원문의 사용 범위는 ' + scope + '입니다.'
                path.write_text(body, encoding='utf-8')
                document_id = self.file(path, scope)['documents'][0]['id']
                before = self.store.get('career_documents', document_id)
                repeated = self.file(path, 'shared')
                duplicate = self.materials.import_text(dict(text=body, title='다른 제목', scope='shared',
                                                           request_id='duplicate-' + scope))
                for result in (repeated, duplicate):
                    self.assertEqual((result['saved'], result['already']), (0, 1))
                    self.assertEqual(result['already_documents'][0]['id'], document_id)
                    self.assertEqual(result['already_documents'][0]['scope'], scope)
                self.assertEqual(self.store.get('career_documents', document_id), before)
                self.assertEqual(path.read_text(encoding='utf-8'), body)

    def test_shared_duplicate_correction_keeps_source_lineage_and_existing_copy(self):
        path = self.root / 'source.md'
        path.write_text(BODY, encoding='utf-8')
        old_id = self.file(path)['documents'][0]['id']
        existing = self.text(CORRECTION, request_id='shared-copy')
        path.write_text(CORRECTION, encoding='utf-8')
        result = self.file(path)
        replacement = self.store.get('career_documents', result['documents'][0]['id'])
        self.assertEqual(replacement['scope'], 'shared')
        self.assertIn(old_id, replacement['supersedes_ids'])
        self.assertEqual(self.store.get('career_documents', old_id)['status'], 'superseded')
        self.assertEqual(self.store.get('career_documents', existing['id']), existing)

    def test_duplicate_retirement_rolls_back_if_import_receipt_cannot_be_saved(self):
        path = self.root / 'source.md'
        path.write_text(BODY, encoding='utf-8')
        old_id = self.file(path)['documents'][0]['id']
        self.extract(self.store.get('career_documents', old_id))
        self.text(CORRECTION, scope='personal', request_id='private')
        path.write_text(CORRECTION, encoding='utf-8')
        scan = self.materials.scan_import_folder(path.parent)
        before = self.store.snapshot(('career_documents', 'memories', 'settings'))
        self.store.db.execute("""CREATE TEMP TRIGGER reject_import_receipt BEFORE INSERT ON records
            WHEN NEW.kind='settings' AND NEW.id='import'
            BEGIN SELECT RAISE(ABORT, 'synthetic receipt failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'synthetic receipt failure'):
            self.materials.import_documents(dict(paths=[path.name], scope='shared', scan_id=scan['scan_id']))
        self.assertEqual(self.store.snapshot(('career_documents', 'memories', 'settings')), before)
        self.assertEqual(self.store.get('career_documents', old_id)['status'], 'active')
        self.assertEqual(len(self.store.active_memories(True)), 1)


class PipelineRetirementNotificationTests(BoundaryStoreCase):
    def bridge(self):
        owner = self

        class Bridge:
            def connect(self, **kwargs): return dict(connected=True)
            def close(self): pass
            def experience_suggestions(self, chunk, model='', **kwargs):
                owner.events.append(('experience', chunk['document_id']))
                return dict(candidates=[dict(content=chunk['text'], quote=chunk['text'], uncertainty='')])
            def experience_grouping(self, chunk, model='', **kwargs):
                owner.events.append(('organize', None))
                return dict(groups=[dict(experience_id='', title='합성 예약 서비스 경험',
                    claim_ids=[c['id'] for c in chunk['claims']], labels=[],
                    facets={k: '' for k in FACETS}, uncertainty='', decision='same')])
            def keyword_suggestions(self, sources, model='', **kwargs):
                owner.events.append(('keywords', None))
                return dict(candidates=[dict(term='문서 작성', category='skill',
                    reason='본인의 안내 문서 작성 행동을 근거로 제안합니다.',
                    evidence=[dict(source_id=sources[0]['source_id'], quote=sources[0]['text'][:100])])])

        return Bridge()

    def finish_native(self):
        from workspace import call_tool

        def call(tool, **args):
            return call_tool(self.store, tool, args, observe_connection=False)

        bridge = self.bridge()
        generation = self.pipeline.status()['generation']
        for _ in range(12):
            step = call('career_pipeline', action='advance', generation=generation)
            if step['pipeline']['phase'] == 'preferences': return step['pipeline']
            if step.get('tool') == 'career_experiences':
                for job_id in step['job_ids']:
                    first = call('career_experiences', action='chunk', job_id=job_id, index=0)
                    for index in range(first['total']):
                        chunk = call('career_experiences', action='chunk', job_id=job_id, index=index)
                        call('career_experiences', action='record', job_id=job_id, index=index,
                             **bridge.experience_suggestions(chunk))
            elif step.get('tool') in ('career_experience_catalog', 'career_keywords'):
                tool, analysis = step['tool'], step['analysis']
                total = analysis['total'] if tool == 'career_experience_catalog' else analysis['progress']['total']
                for index in range(total):
                    if index in analysis['completed_indices']: continue
                    chunk = call(tool, action='chunk', analysis_id=analysis['analysis_id'], index=index)
                    result = (bridge.experience_grouping(chunk) if tool == 'career_experience_catalog'
                              else bridge.keyword_suggestions(chunk['sources']))
                    call(tool, action='record', analysis_id=analysis['analysis_id'], index=index, **result)
            else:
                self.fail('예상하지 못한 native 작업: ' + str(step))
        self.fail('native 연결 작업이 제한된 단계 안에 끝나지 않았습니다.')

    def duplicate_retirement(self, native, processed):
        from server import CareerApp
        from workspace import call_tool

        app = CareerApp.__new__(CareerApp)
        app.store = self.store
        launches = self.enterContext(patch.object(app, 'launch_pipeline'))
        keywords = CareerKeywords(self.store)
        keywords.save(0, [dict(term='사용자 선택', priority='high'),
                          dict(term='사용자 제외', priority='excluded')], 'manual-keywords')
        self.events = []

        def notify(path, scope):
            if native:
                scan = call_tool(self.store, 'career_materials', dict(action='scan', folder=str(path.parent)),
                                 observe_connection=False)
                return call_tool(self.store, 'career_materials', dict(action='import', scan_id=scan['scan_id'],
                                 paths=[path.name], scope=scope), observe_connection=False)
            scan = self.materials.scan_import_folder(path.parent)
            return app.import_documents(dict(scan_id=scan['scan_id'], paths=[path.name], scope=scope))

        def finish():
            return self.finish_native() if native else self.pipeline.run(self.bridge)

        shared = self.root / 'shared'
        shared.mkdir()
        path = shared / 'A.md'
        path.write_text(BODY, encoding='utf-8')
        a_id = notify(path, 'shared')['documents'][0]['id']
        finish()
        a_before = self.store.get('career_documents', a_id)
        private = self.root / 'private'
        private.mkdir()
        b_path = private / 'B.md'
        b_path.write_text(CORRECTION, encoding='utf-8')
        b_id = (notify(b_path, 'personal') if processed else self.file(b_path, 'personal'))['documents'][0]['id']
        if processed: finish()

        # Keep real user corrections and catalog preferences on completed work.
        for document_id in ([a_id, b_id] if processed else [a_id]):
            derived = next(m for m in self.store.active_memories() if m.get('source_document_id') == document_id)
            corrected = self.store.save_memory(dict(content=derived['content'] + ' 직접 확인한 수정입니다.',
                kind='experience', scope=derived['scope'], supersedes=derived['id']))
            self.catalog.migrate()
            item = self.catalog.context_for_claims([corrected['id']], include_personal=True)['items'][0]
            self.catalog.mutate('update', self.catalog.list(include_personal=True)['revision'], 'manual-' + document_id,
                include_personal=True, id=item['id'],
                changes=dict(title='직접 정리한 경험', summary='직접 작성한 설명', importance=5))
        analysis, _ = keywords.begin('before-replacement', native=True)
        for index in range(analysis['progress']['total']):
            sources = keywords.chunk(analysis['analysis_id'], index)['sources']
            keywords.record(analysis['analysis_id'], index, self.bridge().keyword_suggestions(sources)['candidates'])
        old_analysis = keywords.analysis(analysis['analysis_id'])
        self.assertEqual(old_analysis['status'], 'ready')
        self.assertTrue(old_analysis['candidates'])
        self.assertEqual((self.pipeline.status()['status'], self.pipeline.status()['phase']), ('waiting', 'preferences'))
        before = self.pipeline._row()
        self.assertEqual(b_id in before['document_ids'], processed)
        b_before = self.store.get('career_documents', b_id)
        memories = self.store.snapshot(('memories',))
        groups = self.store.snapshot(('representative_experiences',))
        jobs = self.experiences._jobs()
        choices = keywords.get()
        launch_count = launches.call_count
        self.events.clear()

        path.write_text(CORRECTION, encoding='utf-8')
        result = notify(path, 'shared')
        self.assertEqual((result['saved'], result['already']), (0, 1))
        self.assertEqual(result['already_documents'][0]['id'], b_id)
        state = result['pipeline'] if native else result['experiences']['pipeline']
        self.assertEqual(state['generation'], before['generation'] + 1)
        self.assertEqual((state['status'], state['phase']), ('prepared' if native else 'queued', 'experiences'))
        self.assertEqual(self.pipeline._row()['document_ids'], [b_id])
        self.assertEqual(launches.call_count - launch_count, 0 if native else 1)
        with self.assertRaises(ConflictError): self.pipeline.advance(before['generation'])
        notify(path, 'shared')
        self.assertEqual(self.pipeline.status()['generation'], state['generation'])
        self.assertEqual(launches.call_count - launch_count, 0 if native else 1)
        retired = self.store.get('career_documents', a_id)
        self.assertEqual((retired['status'], retired['superseded_by']), ('superseded', b_id))
        for key in ('text', 'source', 'sha256', 'scope', 'created_at'):
            self.assertEqual(retired[key], a_before[key])
        self.assertEqual(self.store.get('career_documents', b_id), b_before)
        self.assertEqual(self.store.snapshot(('memories',)), memories)
        self.assertEqual(self.store.snapshot(('representative_experiences',)), groups)
        self.assertEqual(self.store.active_memories(True), [])
        self.assertEqual(self.catalog.context_all()['total'], 0)
        self.assertFalse(any(j['document_id'] == a_id for j in self.experiences.status()['jobs']))
        self.assertEqual(keywords._sources()[0], [])
        self.assertEqual(keywords.analysis(old_analysis['analysis_id'])['candidates'], [])
        self.assertEqual(keywords.analysis(old_analysis['analysis_id'])['status'], 'error')
        for job in jobs:
            if job['document_id'] == a_id:
                with self.assertRaises(ValueError): self.experiences.chunk(job['id'], 0)
        with self.assertRaises(ValueError): keywords.chunk(old_analysis['analysis_id'], 0)
        with self.assertRaises(ValueError): keywords.merge(old_analysis['analysis_id'], 'revoked-merge')

        final = finish()
        self.assertEqual((final['status'], final['phase']), ('waiting', 'preferences'))
        self.assertEqual(self.events, [] if processed else [('experience', b_id)])
        for job in jobs:
            self.assertEqual(self.store.get('settings', job['id']), job)
        for row in memories['memories']:
            self.assertEqual(self.store.get('memories', row['id']), row)
        for row in groups['representative_experiences']:
            self.assertEqual(self.store.get('representative_experiences', row['id']), row)
        self.assertEqual(self.store.get('career_documents', b_id), b_before)
        self.assertEqual(b_path.read_text(encoding='utf-8'), CORRECTION)
        self.assertEqual(keywords.get(), choices)
        self.assertEqual(keywords.latest()['status'], 'ready')
        self.assertEqual(keywords.latest()['candidates'], [])
        self.assertEqual(self.store.active_memories(True), [])
        notify(path, 'shared')
        self.assertEqual(self.pipeline.status()['generation'], state['generation'])
        self.assertEqual(launches.call_count - launch_count, 0 if native else 1)

    def test_gui_processed_private_duplicate_retires_source_and_schedules_once(self):
        self.duplicate_retirement(native=False, processed=True)

    def test_native_processed_private_duplicate_retires_source_and_advances_once(self):
        self.duplicate_retirement(native=True, processed=True)

    def test_gui_untracked_private_duplicate_retires_source_and_schedules_once(self):
        self.duplicate_retirement(native=False, processed=False)

    def test_native_untracked_private_duplicate_retires_source_and_advances_once(self):
        self.duplicate_retirement(native=True, processed=False)


class NativeOrganizeBoundaryTests(BoundaryStoreCase):
    def test_prepare_after_manual_edit_returns_current_work_and_preserves_edits(self):
        document, step = self.native_organize()
        old_id = step['analysis']['analysis_id']
        old_request = self.pipeline._row()['catalog_request_id']
        old_groups = self.groups(old_id)
        item = self.catalog.list()['items'][0]
        self.catalog.mutate('update', self.catalog.list()['revision'], 'manual-edit', id=item['id'],
            changes=dict(title='직접 정리한 예약 경험', summary='직접 보존한 경험 설명', importance=5))
        memories = self.store.snapshot(('memories',))
        extraction = self.experiences.status()
        with self.assertRaises(ConflictError):
            self.catalog.record(old_id, 0, old_groups)

        retry = self.pipeline.call(action='prepare', document_ids=[document['id']])
        new_id = retry['analysis']['analysis_id']
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(retry['pipeline']['generation'], step['pipeline']['generation'])
        self.assertEqual(retry['analysis']['revision'], self.catalog.list()['revision'])
        self.assertNotEqual(self.pipeline._row()['catalog_request_id'], old_request)
        self.assertEqual(self.catalog.prepare(old_request)['analysis_id'], old_id)
        again = self.pipeline.call(action='prepare', document_ids=[document['id']])
        self.assertEqual(again['analysis']['analysis_id'], new_id)
        self.assertEqual(self.catalog.record(new_id, 0, self.groups(new_id))['status'], 'ready')
        current = self.catalog.detail(item['id'])['item']
        self.assertEqual((current['title'], current['summary'], current['importance']),
                         ('직접 정리한 예약 경험', '직접 보존한 경험 설명', 5))
        self.assertEqual(self.store.snapshot(('memories',)), memories)
        self.assertEqual(self.store.get('career_documents', document['id']), document)
        self.assertEqual(self.experiences.status(), extraction)
        next_step = self.pipeline.advance(retry['pipeline']['generation'])
        self.assertEqual(next_step['tool'], 'career_keywords')

    def test_partial_analysis_after_manual_edit_only_reissues_unprocessed_claims(self):
        document, step = self.native_organize(claim_count=61)
        old_id = step['analysis']['analysis_id']
        completed = {c['id'] for c in self.catalog.chunk(old_id, 0)['claims']}
        self.catalog.record(old_id, 0, self.groups(old_id))
        item = self.catalog.context_for_claims(list(completed))['items'][0]
        self.catalog.mutate('update', self.catalog.list()['revision'], 'manual-partial', id=item['id'],
                            changes=dict(title='완료된 경험의 직접 수정', importance=5))
        memories = self.store.snapshot(('memories',))
        with self.assertRaises(ConflictError):
            self.catalog.record(old_id, 1, self.groups(old_id, 1))

        retry = self.pipeline.call(action='prepare', document_ids=[document['id']])
        new_id = retry['analysis']['analysis_id']
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(retry['analysis']['selected_claims'], 61 - len(completed))
        self.assertEqual(retry['analysis']['skipped_claims'], len(completed))
        pending = {c['id'] for index in range(retry['analysis']['total'])
                   for c in self.catalog.chunk(new_id, index)['claims']}
        self.assertFalse(pending.intersection(completed))
        self.assertEqual(len(pending | completed), 61)
        for index in range(retry['analysis']['total']):
            self.catalog.record(new_id, index, self.groups(new_id, index))
        self.assertEqual(self.catalog.analysis(new_id)['status'], 'ready')
        self.assertEqual(self.catalog.analysis(old_id)['completed_indices'], [0])
        current = self.catalog.detail(item['id'])['item']
        self.assertEqual((current['title'], current['importance']), ('완료된 경험의 직접 수정', 5))
        self.assertEqual(self.store.snapshot(('memories',)), memories)

    def test_completed_safe_analysis_is_reused_after_manual_edit_and_pipeline_retry(self):
        document, step = self.native_organize()
        analysis_id = step['analysis']['analysis_id']
        self.catalog.record(analysis_id, 0, self.groups(analysis_id))
        item = self.catalog.list()['items'][0]
        self.catalog.mutate('update', self.catalog.list()['revision'], 'manual-completed', id=item['id'],
                            changes=dict(title='완료 후 직접 수정', importance=4))
        before = self.store.snapshot(('experience_events',))
        self.pipeline.fail('합성 중단', step['pipeline']['generation'])
        retry = self.pipeline.call(action='prepare', document_ids=[document['id']])
        self.assertEqual(retry['tool'], 'career_keywords')
        self.assertGreater(retry['pipeline']['generation'], step['pipeline']['generation'])
        self.assertEqual(retry['pipeline']['catalog_analysis_id'], analysis_id)
        self.assertEqual(self.store.snapshot(('experience_events',)), before)
        self.assertEqual(self.catalog.detail(item['id'])['item']['title'], '완료 후 직접 수정')
        self.assertEqual(self.catalog.detail(item['id'])['item']['importance'], 4)
        self.assertEqual(self.experiences.status()['completed'], 1)

    def test_claim_correction_refreshes_conflicting_request_without_reviving_old_claim(self):
        document, step = self.native_organize()
        old_id = step['analysis']['analysis_id']
        memory = self.store.active_memories()[0]
        corrected = self.store.save_memory(dict(content='저는 이용 안내 문서 작성만 담당했습니다.',
            kind='experience', scope='shared', supersedes=memory['id']))
        retry = self.pipeline.call(action='prepare', document_ids=[document['id']])
        new_id = retry['analysis']['analysis_id']
        self.assertNotEqual(new_id, old_id)
        claims = self.catalog.chunk(new_id, 0)['claims']
        self.assertEqual([c['id'] for c in claims], [corrected['id']])
        self.assertEqual(self.catalog.record(new_id, 0, self.groups(new_id))['status'], 'ready')
        self.assertEqual(self.store.active_memories()[0]['content'], corrected['content'])
        self.assertEqual(self.store.get('memories', memory['id'])['status'], 'superseded')


class CompoundCareerBoundaryTests(BoundaryStoreCase):
    def requirements(self, quote, minimum=30, track='experienced'):
        return dict(career=dict(track=track, min_months=minimum, quote=quote),
                    role=dict(fit='match', quote='서비스 기획 담당'),
                    location=dict(fit='match', quote='서울 근무'))

    def fit(self, quote, months=12, minimum=30, track='experienced', page=None):
        requirements = self.requirements(quote, minimum, track)
        criteria = dict(career_level='experienced' if months else 'entry', experience_months=months,
                        role='서비스 기획', location='서울')
        text = '\n'.join(row['quote'] for row in requirements.values()) if page is None else page
        return assess(criteria, requirements, text)

    def test_compound_minimum_uses_sum_of_years_and_months(self):
        for quote in ('관련 직무 경력 2년 6개월 이상', '관련 직무 경력 2년6개월 이상'):
            for months, status in ((12, 'mismatch'), (29, 'mismatch'), (30, 'match'),
                                   (36, 'match'), (None, 'check')):
                with self.subTest(quote=quote, months=months):
                    result = self.fit(quote, months=months)
                    self.assertEqual(result['status'], status)
                    if status == 'mismatch':
                        self.assertIn('2년 6개월', result['reasons'][0])

    def test_compound_proof_preserves_preferred_alternatives_and_simple_ranges(self):
        cases = [
            ('경력: 무관, 관련 직무 경력 2년 6개월 이상 필수', 12, 'any', 'mismatch'),
            ('관련 직무 경력 2년 6개월 이상 우대', 12, 'experienced', 'check'),
            ('경력: 무관, 관련 직무 경력 2년 6개월 이상 우대', 12, 'any', 'match'),
            ('신입 또는 경력 2년 6개월 이상', 0, 'entry_or_experienced', 'match'),
            ('학사 경력 2년 6개월 이상 또는 석사 경력 1년 6개월 이상', 60, 'experienced', 'check'),
            ('관련 경력 2~3년', 30, 'experienced', 'match'),
            ('관련 경력 2~3년', 48, 'experienced', 'mismatch'),
            ('관련 경력 2년 6개월 내외', 60, 'experienced', 'check'),
            ('at least 2 years of relevant experience', 12, 'experienced', 'mismatch'),
        ]
        for quote, months, track, expected in cases:
            with self.subTest(quote=quote, months=months):
                self.assertEqual(self.fit(quote, months, track=track)['status'], expected)

    def test_zero_components_and_fractional_compounds_do_not_truncate_the_minimum(self):
        for quote, months, expected in (
                ('경력 2년 0개월 이상', 12, 'mismatch'),
                ('경력 2년 0개월 이상', 24, 'match'),
                ('경력 0년 6개월 이상', 5, 'mismatch'),
                ('경력 0년 6개월 이상', 6, 'match'),
                ('경력 0년 0개월 이상', 12, 'check'),
                ('경력 2.5년 6개월 이상', 60, 'check'),
                ('경력 2년 6.5개월 이상', 60, 'check'),
                ('경력: 무관, 관련 경력 2.5년 6개월 이상 필수', 12, 'check')):
            with self.subTest(quote=quote, months=months):
                self.assertEqual(self.fit(quote, months, track='any')['status'], expected)

    def test_quote_proof_controls_minimum_instead_of_the_model_supplied_number(self):
        quote = '필수 경력: 관련 직무 경력 2년 6개월 이상'
        self.assertEqual(self.fit(quote, months=12, minimum=6)['status'], 'mismatch')
        self.assertEqual(self.fit(quote, months=30, minimum=600)['status'], 'match')
        self.assertEqual(self.fit(quote, page='관련 직무 경력 30개월 이상\n서비스 기획 담당\n서울 근무')['status'], 'check')

    def test_discovery_saves_mismatch_and_retries_once_with_unchanged_criteria(self):
        criteria = CareerFit(self.store).save('fit', 0, 'experienced', 12, '서비스 기획', '서울')
        CareerKeywords(self.store).save(0, [dict(term='서비스 기획', priority='high')], 'keywords')
        requirements = self.requirements('필수 경력: 관련 직무 경력 2년 6개월 이상')
        page = '\n'.join(row['quote'] for row in requirements.values())
        candidate = dict(company='합성 회사', title='서비스 기획', location='서울',
            url='https://careers.example.org/jobs/compound', deadline='',
            excerpt='서비스 기획을 담당하며 관련 직무 경력 2년 6개월 이상이 필수입니다. 서울 근무입니다.',
            availability='open', reason='서비스 기획 업무와 관심 직무가 연결됩니다.',
            matched_terms=['서비스 기획'], cautions=[], requirements=requirements)
        calls = []

        class Bridge:
            def connect(self, **kwargs): return dict(connected=True)
            def close(self): pass
            def discover_jobs(self, context, model, opened):
                calls.append(copy.deepcopy(context))
                opened.append(candidate['url'])
                return dict(jobs=[candidate], notes=['합성 원문'])

        discovery = CareerDiscovery(self.store)
        plan, _ = discovery.begin('discovery', 1)
        with patch('job_pages.check_candidate', return_value=dict(status='readable', text=page)):
            result = discovery.run(plan['discovery_id'], Bridge())
        saved = self.store.list('jobs')[0]['recommendation']
        self.assertEqual(saved['eligibility']['status'], 'mismatch')
        self.assertEqual(saved['requirements']['career'], requirements['career'])
        self.assertEqual(result['fit_counts'], dict(match=0, check=0, mismatch=1))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]['criteria'], calls[1]['criteria'])
        self.assertEqual(CareerFit(self.store).get(), criteria)
        self.assertIn(candidate['url'], calls[1]['excluded_urls'])


if __name__ == '__main__':
    unittest.main()
