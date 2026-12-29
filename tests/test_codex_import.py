"""Synthetic-only local document ingestion, portable backups and Codex evidence safety."""
import io
import json
import os
import subprocess
import threading
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import importers
from career import Career
from interviews import ConflictError, validate_source_refs
from server import CareerApp, LocalServer


class CodexImportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / 'documents'
        self.folder.mkdir()
        self.app = CareerApp(self.root / 'data', None)
        self.api = Career(self.app.store)
        self.second_stores = []
        self.job = self.app.store.create('jobs', company='Fixture', title='Role', description='Original posting', active=True)

    def tearDown(self):
        for store in self.second_stores: store.close()
        self.app.close()
        self.temp.cleanup()

    def file(self, name='resume.txt', body='A fictional project with local extraction and source preservation.'):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')
        return path

    def scan(self):
        status, result = self.app.post('/api/import/scan', {'folder': str(self.folder)})
        self.assertEqual(status, 200)
        return result

    def load(self, paths=None, scope='shared'):
        status, result = self.app.post('/api/import/documents', {'paths': paths or ['resume.txt'], 'scope': scope})
        self.assertEqual(status, 201)
        return result

    def test_import_raw_source_no_ai_no_facts_original_unchanged(self):
        path = self.file()
        before = path.read_bytes(), path.stat().st_mtime_ns
        memories = self.app.store.list('memories')
        profile = self.app.store.profile()
        self.scan()
        with patch.object(self.app, 'submit', side_effect=AssertionError('No AI tasks')):
            result = self.load()
        self.assertEqual(result['saved'], 1)
        row = self.app.store.get('career_documents', result['documents'][0]['id'])
        self.assertRegex(row['id'], r'^[a-f0-9]{32}$')
        self.assertEqual(row['source'], {'folder': str(self.folder.resolve()), 'path': 'resume.txt', 'sha256': importers.sha(before[0])})
        self.assertEqual(row['text'], path.read_text(encoding='utf-8'))
        self.assertEqual(row['kind'], 'reference')
        self.assertEqual(row['scope'], 'shared')
        self.assertEqual(self.app.store.list('memories'), memories)
        self.assertEqual(self.app.store.profile(), profile)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_unreadable_file_names_failure_and_readable_files_can_be_retried(self):
        good = self.file('경험.md')
        bad = self.folder / '스캔 이력서.pdf'
        bad.write_bytes(b'%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF')
        originals = {path.name: path.read_bytes() for path in (good, bad)}
        scan = self.scan()
        with self.assertRaisesRegex(ValueError, '스캔 이력서.pdf:'):
            self.app.post('/api/import/documents', dict(
                paths=['경험.md', '스캔 이력서.pdf'], scope='shared', scan_id=scan['scan_id']))
        self.assertEqual(self.app.store.list('career_documents'), [])
        status, imported = self.app.post('/api/import/documents', dict(
            paths=['경험.md'], scope='shared', scan_id=scan['scan_id']))
        self.assertEqual(status, 201)
        self.assertEqual(imported['saved'], 1)
        self.assertEqual(imported['documents'][0]['source']['path'], '경험.md')
        self.assertEqual({path.name: path.read_bytes() for path in (good, bad)}, originals)

    def test_gui_read_chunks_scopes_and_metadata_without_raw_state(self):
        from materials import Materials
        raw = '가상 문서의 프로젝트 목적과 본인 역할을 확인합니다.\n' * 1400
        self.file('long.md', raw)
        self.scan()
        imported = self.load(['long.md'], scope='personal')
        identifier = imported['documents'][0]['id']
        with self.assertRaises(ValueError):
            self.app.post('/api/materials/read', {'document_id':identifier})
        chunks = []
        first = self.app.post('/api/materials/read', dict(document_id=identifier,include_personal=True))[1]
        for index in range(first['chunk_count']):
            result = self.app.post('/api/materials/read', dict(document_id=identifier,include_personal=True,chunk_index=index))[1]
            chunks.append(result['text'])
        self.assertEqual(''.join(chunks), raw.strip())
        with patch.object(self.app.store, 'list', side_effect=AssertionError('Metadata must not load full documents')):
            summary = Materials(self.app.store).summary()
            self.assertFalse(Materials(self.app.store).has_shared_material())
        self.assertEqual(summary['documents'][0]['length'], len(raw.strip()))
        self.assertNotIn('text',summary['documents'][0])
        self.assertNotIn(raw,json.dumps(summary,ensure_ascii=False))
        self.assertEqual(self.app.store.list('memories'), [])

    def test_gui_stale_scan_cannot_import_same_name_from_another_folder(self):
        self.file()
        scanned = self.scan()
        other = self.root / 'other'; other.mkdir()
        (other/'resume.txt').write_text('A different fictional document with the same filename.', encoding='utf-8')
        self.app.scan_import_folder(str(other))
        with self.assertRaisesRegex(ValueError,'scan_id'):
            self.app.post('/api/import/documents',dict(paths=['resume.txt'],scope='shared',scan_id=scanned['scan_id']))
        self.assertEqual(self.app.store.list('career_documents'), [])

    def test_two_connections_preserve_private_scope_and_single_active_revision(self):
        from materials import Materials
        from store import Store
        self.file()
        scan = self.scan()
        other = Store(self.root/'data',recover=False)
        self.second_stores.append(other)
        barrier = threading.Barrier(2); personal_done = threading.Event()
        extraction = importers.extract_document
        results, errors = {}, []
        def paused_extract(name, raw):
            body = extraction(name,raw)
            barrier.wait(timeout=5)
            if threading.current_thread().name == 'shared':
                if not personal_done.wait(5): raise TimeoutError('Personal import not completed')
            return body
        def worker(scope, store):
            try: results[scope] = Materials(store).call('import',scan_id=scan['scan_id'],paths=['resume.txt'],scope=scope)
            except Exception as exc: errors.append(exc)
            finally:
                if scope == 'personal': personal_done.set()
        with patch.object(importers,'extract_document',side_effect=paused_extract):
            threads=[threading.Thread(name=scope,target=worker,args=(scope,store))
                for scope,store in [('personal',self.app.store),('shared',other)]]
            for thread in threads: thread.start()
            for thread in threads: thread.join(8)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(errors,[])
        rows=self.app.store.list('career_documents')
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['scope'],'personal')
        self.assertEqual(results['shared']['saved'],0)
        self.file(body='A corrected fictional experience with its purpose and individual actions.')
        scan=self.scan();barrier=threading.Barrier(2);personal_done.clear();results.clear()
        with patch.object(importers,'extract_document',side_effect=paused_extract):
            threads=[threading.Thread(name=scope,target=worker,args=(scope,store))
                for scope,store in [('personal',self.app.store),('shared',other)]]
            for thread in threads: thread.start()
            for thread in threads: thread.join(8)
        self.assertEqual(errors,[])
        rows=self.app.store.list('career_documents');active=[r for r in rows if r['status']=='active']
        self.assertEqual(len(active),1)
        previous=next(r for r in rows if r['status']=='superseded')
        self.assertEqual(active[0]['supersedes'],previous['id'])
        self.assertEqual(previous['superseded_by'],active[0]['id'])

    def test_scan_during_extraction_cannot_mix_folders_or_partially_save(self):
        from materials import Materials
        from store import Store
        self.file();scan=self.scan()
        other=Store(self.root/'data',recover=False);self.second_stores.append(other)
        ready,release=threading.Event(),threading.Event();errors=[]
        extraction=importers.extract_document
        def paused(name,raw):
            body=extraction(name,raw);ready.set()
            if not release.wait(5): raise TimeoutError('Scanner not released')
            return body
        def run():
            try: Materials(self.app.store).call('import',scan_id=scan['scan_id'],paths=['resume.txt'],scope='shared')
            except Exception as exc: errors.append(exc)
        with patch.object(importers,'extract_document',side_effect=paused):
            thread=threading.Thread(target=run);thread.start();self.assertTrue(ready.wait(5))
            folder=self.root/'new-folder';folder.mkdir();(folder/'new.txt').write_text('New synthetic folder with independent source material.', encoding='utf-8')
            latest=Materials(other).scan_import_folder(str(folder));release.set();thread.join(8)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors),1);self.assertIsInstance(errors[0],ValueError)
        state=Materials(other).import_state()
        self.assertEqual(state['scan_id'],latest['scan_id'])
        self.assertEqual([f['path'] for f in state['files']],['new.txt'])
        self.assertEqual(self.app.store.list('career_documents'),[])

    def test_duplicates_retry_and_rescan(self):
        self.file()
        self.file('same.txt')
        scan = self.scan()
        self.assertEqual(sorted(f['status'] for f in scan['files']), ['duplicate', 'ready'])
        first = self.load(['resume.txt', 'same.txt'])
        self.assertEqual((first['saved'], first['already']), (1, 1))
        again = self.load()
        self.assertEqual((again['saved'], again['already']), (0, 1))
        self.assertEqual(len(self.app.store.list('career_documents')), 1)
        self.assertTrue(all(f['status'] == 'duplicate' for f in self.scan()['files']))

    def test_requires_scan_selection_and_explicit_scope(self):
        self.file()
        with self.assertRaises(ValueError): self.load()
        self.scan()
        for data in ({'paths': ['resume.txt']}, {'paths': ['resume.txt'], 'scope': 'all'},
                     {'paths': ['outside.txt'], 'scope': 'shared'}, {'paths': [], 'scope': 'shared'},
                     {'paths': ['resume.txt'] * 41, 'scope': 'shared'}):
            with self.assertRaises(ValueError): self.app.post('/api/import/documents', data)
        self.assertEqual(self.app.store.list('career_documents'), [])

    def test_sensitive_filename_and_content(self):
        self.file('성적증명서.txt')
        self.file('innocent.txt', '원문에 주민등록번호: 900101-1234567 이 포함된 가상 테스트 문서입니다.')
        statuses = {f['path']: f['status'] for f in self.scan()['files']}
        self.assertEqual(statuses['성적증명서.txt'], 'sensitive')
        for name in statuses:
            with self.assertRaises(ValueError): self.load([name])
        self.assertEqual(self.app.store.list('career_documents'), [])

    def test_symlinks_traversal_and_replacement(self):
        outside = self.root / 'outside.txt'
        outside.write_text('Outside document must not be imported. ' * 2, encoding='utf-8')
        (self.folder / 'linked.txt').symlink_to(outside)
        (self.folder / 'linked-dir').symlink_to(self.root, target_is_directory=True)
        real = self.file('nested/real.txt')
        scan = self.scan()
        self.assertEqual(next(f['status'] for f in scan['files'] if f['path'] == 'linked.txt'), 'unsafe')
        self.assertFalse(any(f['path'].startswith('linked-dir/') for f in scan['files']))
        for name in ['linked.txt', '../outside.txt', str(outside), 'linked-dir/outside.txt']:
            with self.assertRaises(ValueError): self.load([name])
        real.unlink()
        real.symlink_to(outside)
        with self.assertRaises(ValueError): self.load(['nested/real.txt'])
        self.assertEqual(self.app.store.list('career_documents'), [])

    def test_nested_directory_link_swap(self):
        self.file('nested/real.txt')
        self.scan()
        (self.folder / 'nested').rename(self.folder / 'old')
        (self.folder / 'nested').symlink_to(self.folder / 'old', target_is_directory=True)
        with self.assertRaises(ValueError): self.load(['nested/real.txt'])

    def test_changed_hash_same_size_atomic_batch(self):
        self.file()
        second = self.file('second.txt', 'B' * 80)
        self.scan()
        second.write_text('C' * 80, encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '해시'): self.load(['resume.txt', 'second.txt'])
        self.assertEqual(self.app.store.list('career_documents'), [])

    def test_size_and_batch_limits(self):
        self.file('large.txt', 'Z' * 101)
        with patch.object(importers, 'MAX_FILE', 100):
            self.assertEqual(self.scan()['files'][0]['status'], 'too_large')
            with self.assertRaises(ValueError): self.load(['large.txt'])
        self.scan()
        with patch.object(importers, 'DOCUMENT_BATCH_BYTES', 100):
            with self.assertRaises(ValueError): self.load(['large.txt'])
        self.assertEqual(self.app.store.list('career_documents'), [])

    def test_personal_excluded_without_silent_share_upgrade(self):
        self.file()
        self.scan()
        self.load(scope='personal')
        context = self.api.context(job_id=self.job['id'])
        self.assertFalse(any(e['source_type'] == 'user_document' for e in context['evidence_catalog'].values()))
        self.load(scope='shared')
        self.assertEqual(self.app.store.list('career_documents')[0]['scope'], 'personal')

    def test_full_long_tail_chunks_and_refs(self):
        original = 'Start text.\n\n' + 'Paragraph of fictional reference.\n\n' * 8000 + 'TAIL evidence after 200k.'
        self.file(body=original)
        self.scan()
        self.load()
        row = self.app.store.list('career_documents')[0]
        self.assertEqual(row['text'], original.strip())
        context = self.api.context(job_id=self.job['id'])
        eid, evidence = next((eid, ev) for eid, ev in context['evidence_catalog'].items() if ev['source_type'] == 'user_document')
        self.assertIsNone(evidence['text'])
        with self.assertRaisesRegex(ValueError, '미조회'): self.api._check_context(self.app.store.get('career_contexts', context['context_id']), self.job['id'])
        chunks = [self.api.evidence_chunk(context['context_id'], eid, i)['text'] for i in range(evidence['chunk_count'])]
        self.assertEqual(''.join(chunks), row['text'])
        self.assertTrue(all(len(c) <= 24000 for c in chunks))
        raw = self.app.store.get('career_contexts', context['context_id'])
        self.api._check_context(raw, self.job['id'])
        self.assertTrue(validate_source_refs([{'evidence_id': eid, 'quote': 'TAIL evidence after 200k.'}], raw['evidence_catalog'])[0])

    def test_same_source_revision_keeps_prior_backup_and_rejects_stale_context(self):
        source = self.file(body='First original fictional reference with an old detail.')
        self.scan()
        first_id = self.load()['documents'][0]['id']
        context = self.api.context(job_id=self.job['id'])
        old_context = self.app.store.get('career_contexts', context['context_id'])
        self.assertEqual(old_context['document_signature'], old_context['documents_signature'])
        source.write_text('Second corrected fictional reference with the latest detail.', encoding='utf-8')
        self.assertEqual(self.scan()['files'][0]['status'], 'ready')
        second_id = self.load()['documents'][0]['id']
        prior = self.app.store.get('career_documents', first_id)
        latest = self.app.store.get('career_documents', second_id)
        self.assertEqual(prior['status'], 'superseded')
        self.assertEqual(prior['text'], 'First original fictional reference with an old detail.')
        self.assertEqual(latest['supersedes'], first_id)
        with self.assertRaises(ConflictError): self.api._check_context(old_context, self.job['id'])
        fresh = self.api.context(job_id=self.job['id'])
        docs = [ev for ev in fresh['evidence_catalog'].values() if ev['source_type'] == 'user_document']
        self.assertEqual([ev['document_id'] for ev in docs], [second_id])
        raw, _ = importers.export_backup(self.app.store, 'test')
        versions = {r['id']: r for r in importers.read_backup(raw)[1]['career_documents']}
        self.assertEqual(versions[first_id], prior)
        self.assertEqual(versions[second_id], latest)
        # Reverting to historical content is also a new version, not a resurrection of the old row.
        source.write_text(prior['text'], encoding='utf-8')
        self.assertEqual(self.scan()['files'][0]['status'], 'ready')
        reverted = self.app.store.get('career_documents', self.load()['documents'][0]['id'])
        self.assertEqual(reverted['supersedes'], second_id)
        self.assertEqual(reverted['text'], prior['text'])
        self.assertEqual(self.app.store.get('career_documents', first_id)['status'], 'superseded')

    def test_readiness_shared_materials_and_native_semantics(self):
        before = self.app.readiness(self.app.store.profile())
        self.assertFalse(before['has_materials'])
        self.assertEqual(before['codex'], {'state': 'native', 'message': 'AI 작업은 Codex 앱에서 진행합니다. 웹 로그인은 필요하지 않습니다.'})
        self.file()
        self.scan()
        self.load()
        ready = self.app.readiness(self.app.store.profile())
        self.assertTrue(ready['has_materials'])
        self.assertTrue(ready['steps'][0]['done'])
        self.assertEqual(ready['codex']['state'], 'native')
        self.assertNotIn('Plus', json.dumps(ready, ensure_ascii=False))
        self.app.store.save_profile({'role': 'Engineer'})
        self.assertTrue(self.app.readiness(self.app.store.profile())['complete'])
        doc = self.app.store.list('career_documents')[0]
        self.app.store.update('career_documents', doc['id'], status='superseded')
        self.assertFalse(self.app.readiness(self.app.store.profile())['has_materials'])
        self.app.store.update('career_documents', doc['id'], status='active', scope='personal')
        self.assertFalse(self.app.readiness(self.app.store.profile())['has_materials'])

    def test_document_signature_rejects_change_removal_or_new_shared(self):
        self.file()
        self.scan()
        self.load()
        context = self.api.context(job_id=self.job['id'])
        raw = self.app.store.get('career_contexts', context['context_id'])
        self.api._check_context(raw, self.job['id'])
        document = self.app.store.list('career_documents')[0]
        self.app.store.update('career_documents', document['id'], text='Corrected source text')
        with self.assertRaises(ConflictError): self.api._check_context(raw, self.job['id'])
        fresh = self.app.store.get('career_contexts', self.api.context(job_id=self.job['id'])['context_id'])
        self.app.store.update('career_documents', document['id'], status='superseded')
        with self.assertRaises(ConflictError): self.api._check_context(fresh, self.job['id'])
        new = self.app.store.get('career_contexts', self.api.context(job_id=self.job['id'])['context_id'])
        self.app.store.create('career_documents', text='New shared reference', scope='shared', status='active')
        with self.assertRaises(ConflictError): self.api._check_context(new, self.job['id'])

    def test_workstyle_evidence_and_revision_guard(self):
        fields = dict(status='졸업 예정', dealbreakers='교대근무 제외', culture='수평적 소통', energizing='설계', draining='단순 반복')
        self.app.store.save_profile(fields)
        context = self.api.context(job_id=self.job['id'])
        for key, value in fields.items():
            self.assertEqual(context['profile'][key], value)
            ev = next(e for e in context['evidence_catalog'].values() if e['source_locator'] == 'profile:' + key)
            self.assertEqual((ev['kind'], ev['source_type'], ev['text']), ('user_claim', 'profile', value))
        self.assertIn('이름·연락처', context['instructions'])
        self.app.store.save_profile({'culture': '정정'})
        with self.assertRaises(ConflictError): self.api._check_context(self.app.store.get('career_contexts', context['context_id']), self.job['id'])

    def test_backup_v2_documents_portable_connection_excluded_both_directions(self):
        self.file()
        self.scan()
        self.load()
        self.app.store.put('settings', {'id': 'codex_connection', 'confirmed': True})
        for kind in ('interview_runtime', 'career_practice_bindings'):
            self.app.store.put(kind, {'id': 'fixture-runtime'})
        raw, manifest = importers.export_backup(self.app.store, 'test')
        self.assertEqual(manifest['format'], 'career-room-backup/3')
        m, records = importers.read_backup(raw)
        self.assertEqual(len(records['career_documents']), 1)
        self.assertFalse(any(r['id'] == 'codex_connection' for r in records['settings']))
        self.assertNotIn('interview_runtime', records)
        self.assertNotIn('career_practice_bindings', records)
        # Older/foreign ZIPs may still contain connection proof. Validate hash, then discard it.
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            content = {name: z.read(name) for name in z.namelist()}
        settings = records['settings'] + [{'id': 'codex_connection', 'confirmed': True}]
        content['settings.json'] = json.dumps(settings).encode()
        m['sha256']['settings'] = importers.sha(content['settings.json'])
        m['counts']['settings'] = len(settings)
        for format_name in ('career-room-backup/1', 'career-room-backup/2', 'career-room-backup/3'):
            with self.subTest(format=format_name):
                content['manifest.json'] = json.dumps(dict(m, format=format_name)).encode()
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, 'w') as z:
                    for name, body in content.items(): z.writestr(name, body)
                foreign = buffer.getvalue()
                self.assertFalse(any(r['id'] == 'codex_connection' for r in importers.read_backup(foreign)[1]['settings']))
                other = CareerApp(self.root / ('restored-' + format_name.rsplit('/', 1)[1]), None)
                try:
                    other.restore_backup(foreign)
                    self.assertEqual(other.store.list('career_documents')[0]['text'], self.app.store.list('career_documents')[0]['text'])
                    with self.assertRaises(KeyError): other.store.get('settings', 'codex_connection')
                finally: other.close()

    def test_scan_keeps_old_candidates(self):
        self.app.save_import_state(candidates=[{'id': 'old-candidate', 'status': 'pending', 'content': 'Historical candidate'}])
        self.file()
        self.scan()
        self.load()
        self.assertEqual(self.app.import_state()['candidates'][0]['id'], 'old-candidate')


    @unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER') == '1', 'opt-in Chrome / local HTTP fixture')
    def test_browser_scan_import_shared_personal_and_old_archive(self):
        # The legacy conversation archive is available in the space product.
        # Its import panel and application reader use the same redesigned UI.
        self.app.product = 'space'
        self.file('nested/resume.txt', 'Fictional reference source with a tail.\n\nLocal extraction without AI.')
        self.app.store.create('conversations', message='Historical fixture input', text='Historical fixture response', status='done')
        self.app.store.create('applications', job_id=self.job['id'], status='done', markdown='## 문항 1\nExact answer', questions='[문항 1] First question', answers=[{'number': 1, 'question': 'First question', 'text': 'Exact answer'}])
        self.app.save_import_state(candidates=[{'id': 'old', 'status': 'pending', 'content': 'Historical candidate', 'quote': 'Historical quote', 'doc': 'old.txt', 'doc_type': 'resume', 'confidence': 'high'}])
        profile_before = self.app.store.save_profile({'role': 'Edited fixture role'})
        server = LocalServer(0, self.app)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        script = r"""
const {chromium}=require('playwright');const assert=require('assert'),fs=require('fs');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
try{const page=await browser.newPage({viewport:{width:1280,height:900}});const errors=[];
page.on('pageerror',e=>errors.push(e.message));
await page.goto(process.argv[1]);await page.evaluate(()=>location.hash='applications');
await page.locator('.application-list-link').waitFor();
assert.equal(await page.locator('.answer-title').count(),0);
await page.locator('.application-list-link').click();
assert.equal(new URL(page.url()).hash,'#applications');
const question=page.locator('.application-preview .application-preview-question');
await question.waitFor({state:'visible'});
assert.equal(await page.locator('.answer-title').count(),0);
await question.click();
await page.waitForURL(url=>url.hash.startsWith('#applications?application=')&&url.hash.endsWith('&question=1'));
await page.locator('.answer-title').waitFor();assert.equal(await page.locator('.answer-title').innerText(),'문항 1 · First question');
assert.equal(await page.locator('.answer-body').textContent(),'Exact answer');
async function openLegacyImport(){
  await page.evaluate(()=>location.hash='profile?tab=files');
  await page.locator('#library-files').waitFor({state:'visible'});
  if(!await page.locator('.legacy-import').evaluate(node=>node.open))
    await page.locator('.legacy-import > summary').click();
  await page.locator('#import-folder').waitFor({state:'visible'});
}
await openLegacyImport();
async function saveSelected(){
  const [response]=await Promise.all([
    page.waitForResponse(r=>new URL(r.url()).pathname==='/api/import/documents'&&r.request().method()==='POST'),
    page.getByRole('button',{name:'선택 자료 불러오기',exact:true}).click(),
  ]);
  assert.equal(response.status(),201);
  const result=await response.json();
  assert.equal(result.saved,1);
  await page.waitForFunction(()=>document.querySelector('#notice').textContent.includes('참고자료 원문 1개 저장'));
  await page.waitForFunction(()=>!document.querySelector('.import-files input:checked'));
}
await page.locator('#import-folder').fill(process.argv[2]);
await page.locator('#import-folder-form button[type=submit]').click();
await page.getByRole('button',{name:'선택 자료 불러오기',exact:true}).waitFor();
assert.equal(await page.locator('#import-document-scope').inputValue(),'shared');
assert.equal(await page.locator('.import-candidates').count(),1);
await saveSelected();
assert.equal(await page.locator('.import-candidates').count(),1);
const afterFirstImport=await page.request.get(new URL('/api/state',page.url()).href).then(r=>r.json());
assert.equal(afterFirstImport.materials.counts.shared,1);
assert.equal(afterFirstImport.profile.role,'Edited fixture role');
await page.locator('#main-nav a[data-view=home]').click();
await page.locator('#start-panel').waitFor({state:'visible'});
await page.locator('#start-resume.done').waitFor({state:'visible'});
await page.locator('#main-nav a[data-view=assistant]').click();
await page.locator('#view-assistant').waitFor({state:'visible'});
assert((await page.locator('#conversations-list').innerText()).includes('Historical fixture input'));
await openLegacyImport();
fs.writeFileSync(process.argv[2]+'/private.txt','Personal reference should never be included in career shared context.');
await page.locator('#import-folder-form button[type=submit]').click();
await page.waitForFunction(()=>document.querySelectorAll('.import-files input:not([disabled])').length===2);
assert.equal(await page.locator('.import-file').filter({hasText:'nested/resume.txt'}).locator('input').isChecked(),false);
await page.locator('#import-document-scope').selectOption('personal');
await saveSelected();
// Existing shared bytes can be narrowed without deleting their original version.
await page.locator('#import-folder-form button[type=submit]').click();
await page.waitForFunction(()=>document.querySelectorAll('.import-files input:not([disabled])').length===2);
await page.locator('.import-file').filter({hasText:'nested/resume.txt'}).locator('input').check();
await page.locator('#import-document-scope').selectOption('personal');
await saveSelected();
await page.setViewportSize({width:390,height:844});
await page.screenshot({path:'/tmp/career-import-mobile.png',fullPage:true});
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
assert.deepEqual(errors,[]);
console.log('Actual local HTTP UI: scan -> reviewed shared/personal raw import; old candidates/archive preserved; mobile passed');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
"""
        try:
            subprocess.run(['node', '-e', script, f'http://127.0.0.1:{server.server_address[1]}', str(self.folder)], check=True, timeout=60)
            rows = self.app.store.list('career_documents')
            self.assertEqual(sorted(row['scope'] for row in rows if row['status']=='active'), ['personal', 'personal'])
            self.assertEqual([(row['scope'],row['status']) for row in rows if row['scope']=='shared'], [('shared','superseded')])
            self.assertEqual(self.app.store.list('memories'), [])
            self.assertEqual(self.app.store.profile(), profile_before)
            self.assertEqual(self.app.import_state()['candidates'][0]['content'], 'Historical candidate')
            context = self.api.context(job_id=self.job['id'])
            self.assertEqual(sum(e['source_type'] == 'user_document' for e in context['evidence_catalog'].values()), 0)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


class MultipleMaterialSelectionTest(unittest.TestCase):
    def setUp(self):
        from materials import Materials
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = CareerApp(self.root / 'data'); self.addCleanup(self.app.close)
        self.materials = Materials(self.app.store)

    def write(self, relative, content):
        p = self.root / relative; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding='utf-8'); return p

    def save(self, scan, scope='shared', chosen=None):
        return self.materials.import_documents(dict(scope=scope, scan_id=scan['scan_id'],
            paths=chosen if chosen is not None else [f['path'] for f in scan['files'] if f['status'] == 'ready']))

    def test_multiple_folders_and_files_keep_sources_originals_and_skip_unselected_siblings(self):
        a = self.write('폴더 A/경험.md', '서로 다른 첫 번째 가상 프로젝트에서 화면 기획을 했습니다.')
        b = self.write('폴더 B/경험.md', '두 번째 가상 프로젝트에서 데이터 검증을 했습니다.')
        c = self.write('흩어진 자료/별도 이력서.md', '개별 선택한 가상 이력서에서 수업 프로젝트의 활동과 역할을 기록했습니다.')
        self.write('흩어진 자료/선택하지 않은 기록.md', '읽거나 가져오면 안 되는 가상 형제 파일입니다.')
        duplicate = self.write('폴더 B/사본.md', a.read_text(encoding='utf-8'))
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (a,b,c,duplicate)}
        with patch.object(importers, 'read_scanned_bytes', wraps=importers.read_scanned_bytes) as reader:
            scan = self.materials.scan_import_sources([str(a.parent), str(b.parent)], [str(c), str(a)])
            self.assertEqual(len(scan['files']), 4)
            self.assertEqual(sum(f['status'] == 'duplicate' for f in scan['files']), 1)
            self.assertFalse(any('선택하지 않은' in str(call) for call in reader.call_args_list))
        profile = self.app.store.profile(); memories = self.app.store.list('memories')
        with patch.object(self.app, 'submit', side_effect=AssertionError('No AI')):
            result = self.save(scan)
        self.assertEqual(result['saved'], 3)
        rows = self.app.store.list('career_documents')
        self.assertEqual({(r['source']['folder'],r['source']['path']) for r in rows},
            {(str(p.parent.resolve()),p.name) for p in (a,b,c)})
        self.assertEqual(before, {p:(p.read_bytes(),p.stat().st_mtime_ns) for p in before})
        self.assertEqual(self.app.store.profile(),profile); self.assertEqual(self.app.store.list('memories'),memories)
        repeated = self.materials.scan_import_sources([str(a.parent), str(b.parent)], [str(c)])
        self.assertTrue(all(f['status'] == 'duplicate' for f in repeated['files']))

    def test_mixed_failure_and_mutation_are_atomic_and_use_server_snapshot_keys(self):
        good = self.write('A/good.md','Unverified fictional original source.')
        bad = self.root / 'B/unreadable.pdf'; bad.parent.mkdir(); bad.write_bytes(b'%PDF-1.4\n%%EOF')
        scan = self.materials.scan_import_sources([str(good.parent)], [str(bad)])
        with self.assertRaisesRegex(ValueError,'unreadable.pdf'):
            self.save(scan)
        self.assertEqual(self.app.store.list('career_documents'),[])
        with self.assertRaisesRegex(ValueError,'허용된'):
            self.save(scan,chosen=[str(good)])
        good.write_text('changed after scan', encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'변경'):
            self.save(scan,chosen=[scan['files'][0]['path']])
        self.assertEqual(self.app.store.list('career_documents'),[])

    def test_existing_personal_boundary_and_changed_file_versions_survive_multi_import(self):
        a=self.write('A/experience.md','Original fictional experience in a private source.')
        first=self.materials.scan_import_sources([], [str(a)])
        old=self.save(first,scope='personal')['documents'][0]['id']
        copy=self.write('B/copy.md',a.read_text(encoding='utf-8'))
        second=self.materials.scan_import_sources([], [str(copy)])
        result=self.save(second,chosen=[second['files'][0]['path']])
        self.assertEqual(result['saved'],0)
        self.assertEqual(result['already_documents'][0]['scope'],'personal')
        a.write_text('Corrected fictional experience, private scope must remain.', encoding='utf-8')
        third=self.materials.scan_import_sources([str(a.parent)], [str(copy)])
        result=self.save(third)
        self.assertEqual(result['saved'],1)
        new=self.app.store.get('career_documents',result['documents'][0]['id'])
        self.assertEqual(new['scope'],'personal'); self.assertEqual(new['supersedes'],old)
        self.assertEqual(self.app.store.get('career_documents',old)['status'],'superseded')

    def test_sensitive_links_stale_scan_and_limits_do_not_expand_read_scope(self):
        a=self.write('A/experience.md','Fictional source to be explicitly selected.')
        sensitive=self.write('B/주민등록번호.txt','Sensitive-name synthetic fixture')
        scan=self.materials.scan_import_sources([], [str(sensitive)])
        self.assertEqual(scan['ready'],0)
        with self.assertRaisesRegex(ValueError,'허용된'):
            self.save(scan,chosen=[scan['files'][0]['path']])
        link=self.root/'linked.md'; link.symlink_to(a)
        with self.assertRaisesRegex(ValueError,'원본 파일'):
            self.materials.scan_import_sources([], [str(link)])
        old=self.materials.scan_import_sources([], [str(a)])
        self.materials.scan_import_folder(a.parent)
        with self.assertRaisesRegex(ValueError,'목록이 바뀌'):
            self.save(old)
        for folders,files in [(None,[]),([],[]),([str(a.parent)]*41,[]),([],['']),(str(a.parent),[])]:
            with self.subTest(folders=folders,files=files),self.assertRaises(ValueError):
                self.materials.scan_import_sources(folders,files)
        self.assertEqual(self.app.store.list('career_documents'),[])

    def test_aggregate_scan_has_one_file_budget_and_legacy_scan_clears_multi_roots(self):
        dirs=[]
        for i in range(3):
            p=self.root/f'folder{i}';p.mkdir();dirs.append(str(p))
        calls=[]
        def scan(folder,known,limit):
            calls.append(limit)
            return [{'path':f'doc{i}.md','status':'ready','sha256':f'{len(calls):02d}{i:062d}'} for i in range(min(limit,150))]
        with patch.object(importers,'scan_folder',side_effect=scan):
            result=self.materials.scan_import_sources(dirs,[])
        self.assertEqual(calls,[200,50]); self.assertEqual(result['ready'],200)
        self.assertTrue(any(f['status']=='limit' for f in result['files']))
        self.materials.scan_import_folder(dirs[0])
        self.assertEqual(self.materials.import_state()['roots'],[])


if __name__ == '__main__': unittest.main()
