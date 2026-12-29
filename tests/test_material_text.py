"""Direct material input uses the same source, privacy and transaction boundaries as files."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career import Career
from demo import DemoApp, DemoHandler
import importers
from interviews import ConflictError
from materials import Materials
from server import CareerApp, LocalServer, MAX_BODY
from store import Store


class MaterialStoreCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'data')
        self.addCleanup(self.store.close)
        self.materials = Materials(self.store)

    def payload(self):
        return dict(text='[가상] 프로젝트에서 테스트와 문서 작성을 담당했습니다.',
                    title='경험.md', scope='shared', request_id=uuid.uuid4().hex)

    def save(self, **fields):
        data = self.payload()
        data.update(fields)
        return self.materials.import_text(data)

    def records(self):
        return self.store.db.execute('SELECT kind,id,data FROM records ORDER BY kind,id').fetchall()

    def document(self, result):
        return self.store.get('career_documents', result['document_ids'][0])


class MaterialTextTest(MaterialStoreCase):
    def test_raw_reference_has_provenance_and_never_changes_profile_or_memories(self):
        self.store.save_profile({'resume': '[가상] 기존 이력 원문'})
        profile = self.store.profile()
        body = '  [가상 개인 원문]\r\n공백과 줄바꿈, 😀 이모지를 보존합니다.\n'
        with patch.object(Path, 'open', side_effect=AssertionError('no source file I/O')), \
             patch.object(importers, 'extract_document', side_effect=AssertionError('keep raw text')):
            result = self.save(text=body, scope='personal')
        self.assertEqual((result['saved'], result['already'], result['already_present']), (1, 0, False))
        self.assertEqual(result['characters'], len(body))
        row = self.document(result)
        self.assertEqual(row['text'], body)
        self.assertEqual(row['scope'], 'personal')
        self.assertEqual((row['kind'], row['source_type'], row['status']), ('reference', 'user_document', 'active'))
        self.assertEqual(row['source']['type'], 'direct_text')
        self.assertEqual(row['title'], '경험.md')
        self.assertEqual(row['sha256'], importers.sha(body.encode('utf-8')))
        self.assertEqual(row['source']['sha256'], row['sha256'])
        self.assertTrue(row['limitations'])
        self.assertEqual(self.store.profile(), profile)
        self.assertEqual(self.store.list('profile_revisions'), [dict(profile, id=str(profile['revision']))])
        self.assertEqual(self.store.list('memories'), [])
        self.assertEqual(self.store.list('settings'), [])

    def test_invalid_fields_are_rejected_before_any_write(self):
        invalid = {'text': [None, '', ' \n\t', False, 123, [], {}, 'x' * 200001],
                   'title': [None, False, [], {}, 't' * 201],
                   'scope': [None, '', 'private', 'Shared', False, [], {}],
                   'request_id': [None, '', '  ', False, 123, [], {}, 'r' * 201,
                                  ' r' + ' ' * 200, 'bad\0id', 'bad\nid', 'bad\x7fid']}
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, type=type(value).__name__):
                    data = self.payload()
                    data[field] = value
                    with self.assertRaises(ValueError):
                        self.materials.import_text(data)
                    self.assertEqual(self.records(), [])
        for field in ('text', 'scope', 'request_id'):
            data = self.payload()
            del data[field]
            with self.assertRaises(ValueError):
                self.materials.import_text(data)
        for data in (None, [], 'text'):
            with self.assertRaises(ValueError):
                self.materials.import_text(data)
        self.assertEqual(self.records(), [])

    def test_limits_and_uuid_or_opaque_request_ids(self):
        result = self.save(text='한' * 200000, title='제' * 200, request_id='r' * 200)
        self.assertEqual(result['characters'], 200000)
        self.assertEqual(len(self.document(result)['text']), 200000)
        data = self.payload()
        del data['title']
        data['request_id'] = str(uuid.uuid4())
        self.assertEqual(self.materials.import_text(data)['saved'], 1)

    def test_sensitive_identifiers_in_body_or_title_are_rejected_in_both_scopes(self):
        for scope in ('shared', 'personal'):
            for field in ('text', 'title'):
                for value in ('가상 식별번호 900101-1234567', '계좌번호: 가상 데이터'):
                    data = self.payload()
                    data.update(scope=scope)
                    data[field] = value
                    with self.subTest(scope=scope, field=field, value=value):
                        with self.assertRaisesRegex(ValueError, '민감'):
                            self.materials.import_text(data)
                        self.assertEqual(self.records(), [])

    def test_retry_returns_identical_receipt_from_another_connection(self):
        data = self.payload()
        first = self.materials.import_text(data)
        before = self.records()
        other = Store(self.store.directory, create=False)
        self.addCleanup(other.close)
        self.assertEqual(Materials(other).import_text(data), first)
        self.assertEqual(self.records(), before)
        # Client mutation of a response cannot alter the stored retry receipt.
        first['document_ids'].clear()
        self.assertEqual(len(self.materials.import_text(data)['document_ids']), 1)

    def test_same_id_with_changed_body_title_or_scope_conflicts_without_mutation(self):
        data = self.payload()
        first = self.materials.import_text(data)
        before = self.records()
        for change in ({'text': data['text'] + '\n'}, {'title': '다른 제목'}, {'scope': 'personal'}):
            with self.subTest(change=change):
                with self.assertRaises(ConflictError):
                    self.materials.import_text(dict(data, **change))
                self.assertEqual(self.records(), before)
        self.assertEqual(self.materials.import_text(data), first)

    def test_hash_duplicate_under_a_different_title_returns_existing_document(self):
        first = self.save()
        duplicate = self.save(title='같은 원문의 사본.txt')
        self.assertEqual((duplicate['saved'], duplicate['already'], duplicate['already_present']), (0, 1, True))
        self.assertEqual(duplicate['document_ids'], first['document_ids'])
        self.assertEqual(len(self.store.list('career_documents')), 1)
        self.assertEqual(self.document(first)['title'], '경험.md')

    def test_untitled_inputs_are_independent_sources(self):
        first = self.save(title='', text='[가상] 첫 번째 경험')
        second = self.save(title='', text='[가상] 두 번째 경험')
        self.assertNotEqual(first['document_ids'], second['document_ids'])
        self.assertEqual(self.materials.summary()['counts']['active'], 2)

    def test_same_title_with_different_text_preserves_independent_notes(self):
        for title in ('직접 적은 경험', '동일한 업로드 파일명.md'):
            first = self.save(text='[가상] 첫 번째 독립 원문 ' + title, title=title)
            second = self.save(text='[가상] 두 번째 독립 원문 ' + title, title=title)
            self.assertNotEqual(first['document_ids'], second['document_ids'])
            for result in (first, second):
                row = self.document(result)
                self.assertEqual(row['status'], 'active')
                self.assertNotIn('supersedes', row)
                self.assertEqual(row['source']['title'], title)
        self.assertEqual(self.materials.summary()['counts']['active'], 4)

    def test_new_shared_note_with_same_title_does_not_change_private_original(self):
        old_data = self.payload()
        old_data['scope'] = 'personal'
        first = self.materials.import_text(old_data)
        old = self.document(first)
        new = self.document(self.save(text='[가상] 별개의 공유 원문', scope='shared'))
        self.assertEqual(new['scope'], 'shared')
        self.assertNotIn('supersedes', new)
        self.assertEqual(self.document(first), old)
        before = self.records()
        self.assertEqual(self.materials.import_text(old_data), first)
        self.assertEqual(self.records(), before)

    def test_narrowing_all_shared_copies_keeps_versions_and_excludes_personal_context(self):
        first = self.save()
        original = self.document(first)
        copy = dict(original, id=uuid.uuid4().hex, source=dict(original['source'], path='legacy-copy'))
        self.store.put('career_documents', copy)
        narrowed = self.save(scope='personal', title='개인 원문')
        private = self.document(narrowed)
        self.assertEqual(private['scope'], 'personal')
        self.assertEqual(set(private['supersedes_ids']), {original['id'], copy['id']})
        for identifier in private['supersedes_ids']:
            self.assertEqual(self.store.get('career_documents', identifier)['status'], 'superseded')
        duplicate = self.save(scope='shared', title='공유 사본')
        self.assertEqual(duplicate['document_ids'], narrowed['document_ids'])
        self.assertEqual(self.document(duplicate)['scope'], 'personal')
        self.assertFalse(self.materials.has_shared_material())
        job = self.store.create('jobs', company='가상 회사', title='개발자', description='가상 공고')
        context = Career(self.store).context(job_id=job['id'])
        self.assertNotIn(private['text'], json.dumps(context, ensure_ascii=False))
        self.assertEqual(self.store.profile()['resume'], '')
        with self.assertRaises(ValueError):
            self.materials.read(private['id'])
        self.assertEqual(self.materials.read(private['id'], include_personal=True)['text'], private['text'])

    def test_private_file_correction_to_existing_shared_hash_narrows_that_hash(self):
        folder = Path(self.temp.name) / 'private-source'
        folder.mkdir()
        original = folder / '경험.md'
        original.write_text('[가상] 개인 보관용 파일에서 이전 경험의 원문을 보존합니다.', encoding='utf-8')
        scan = self.materials.scan_import_folder(folder)
        self.materials.import_documents(dict(paths=['경험.md'], scope='personal', scan_id=scan['scan_id']))
        shared_body = '[가상] 다른 공유 자료에서 문서와 테스트 업무를 수행한 경험입니다.'
        shared = self.save(text=shared_body, title='다른 자료')
        original.write_text(shared_body, encoding='utf-8')
        scan = self.materials.scan_import_folder(folder)
        corrected = self.materials.import_documents(dict(paths=['경험.md'], scope='shared', scan_id=scan['scan_id']))
        self.assertEqual(corrected['documents'][0]['scope'], 'personal')
        self.assertEqual(self.document(shared)['status'], 'superseded')
        self.assertFalse(self.materials.has_shared_material())

    def test_superseded_private_hash_cannot_be_reintroduced_as_shared(self):
        folder = Path(self.temp.name) / 'private-history'
        folder.mkdir()
        original = folder / '경험.md'
        original.write_text(self.payload()['text'], encoding='utf-8')
        scan = self.materials.scan_import_folder(folder)
        old = self.materials.import_documents(dict(paths=['경험.md'], scope='personal', scan_id=scan['scan_id']))['documents'][0]
        original.write_text('[가상] 새 개인 파일 원문으로 이전 경험에 관한 설명을 정정합니다.', encoding='utf-8')
        scan = self.materials.scan_import_folder(folder)
        self.materials.import_documents(dict(paths=['경험.md'], scope='shared', scan_id=scan['scan_id']))
        reimported = self.save(title='옛 원문의 사본', scope='shared')
        self.assertEqual(self.document(reimported)['scope'], 'personal')
        previous = self.store.get('career_documents', old['id'])
        self.assertEqual(previous['status'], 'superseded')
        self.assertEqual(previous['text'], self.payload()['text'])
        self.assertFalse(self.materials.has_shared_material())

    def test_file_and_text_imports_share_dedup_and_scope_rules(self):
        folder = Path(self.temp.name) / 'sources'
        folder.mkdir()
        data = self.payload()
        original = folder / 'source.md'
        original.write_text(data['text'], encoding='utf-8')
        raw = original.read_bytes()
        scan = self.materials.scan_import_folder(folder)
        imported = self.materials.import_documents(dict(paths=['source.md'], scope='shared', scan_id=scan['scan_id']))
        duplicate = self.materials.import_text(data)
        self.assertEqual(duplicate['document_ids'], [imported['documents'][0]['id']])
        self.assertEqual((duplicate['saved'], duplicate['already_present']), (0, True))
        private = self.save(scope='personal')
        scan = self.materials.scan_import_folder(folder)
        repeated = self.materials.import_documents(dict(paths=['source.md'], scope='shared', scan_id=scan['scan_id']))
        self.assertEqual(repeated['saved'], 0)
        self.assertEqual(repeated['already_documents'][0]['id'], private['document_ids'][0])
        self.assertEqual(repeated['already_documents'][0]['scope'], 'personal')
        self.assertEqual(original.read_bytes(), raw)

    def test_failed_receipt_write_rolls_back_document_and_scope_changes(self):
        first = self.save()
        before = self.records()
        self.store.db.execute("""CREATE TEMP TRIGGER fail_receipt BEFORE INSERT ON records
            WHEN NEW.kind='interview_mutations' BEGIN SELECT RAISE(ABORT, 'receipt failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'receipt failure'):
            self.save(scope='personal')
        self.assertEqual(self.records(), before)
        self.assertEqual(self.document(first)['status'], 'active')

    def test_nested_import_does_not_commit_its_owners_transaction(self):
        with self.assertRaisesRegex(RuntimeError, 'owner rollback'):
            with self.store.write_transaction():
                self.save()
                raise RuntimeError('owner rollback')
        self.assertEqual(self.records(), [])

    def race(self, first, second):
        other = Store(self.store.directory, create=False)
        self.addCleanup(other.close)
        barrier = threading.Barrier(2, timeout=5)

        def save(store, payload):
            barrier.wait()
            try:
                return Materials(store).import_text(payload)
            except ConflictError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(save, store, data) for store, data in
                       ((self.store, first), (other, second))]
            return [future.result(timeout=10) for future in futures]

    def test_concurrent_identical_request_has_one_document_and_identical_results(self):
        data = self.payload()
        results = self.race(data, data)
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(self.store.list('career_documents')), 1)
        self.assertEqual(len(self.store.list('interview_mutations')), 1)

    def test_concurrent_id_collision_has_one_winner_and_one_conflict(self):
        first = self.payload()
        results = self.race(first, dict(first, text='[가상] 다른 요청 내용'))
        self.assertEqual(sum(isinstance(result, ConflictError) for result in results), 1)
        self.assertEqual(len(self.store.list('career_documents')), 1)
        self.assertEqual(len(self.store.list('interview_mutations')), 1)

    def test_concurrent_different_requests_deduplicate_under_the_writer_lock(self):
        results = self.race(self.payload(), self.payload())
        self.assertEqual(sorted(result['saved'] for result in results), [0, 1])
        self.assertEqual(results[0]['document_ids'], results[1]['document_ids'])
        self.assertEqual(len(self.store.list('career_documents')), 1)

    def test_concurrent_shared_and_personal_inputs_finish_private(self):
        shared, private = self.payload(), self.payload()
        private['scope'] = 'personal'
        self.race(shared, private)
        active = [doc for doc in self.store.list('career_documents') if doc['status'] == 'active']
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]['scope'], 'personal')


class MaterialTextHTTPTest(MaterialStoreCase):
    def start_server(self, app_type=CareerApp, handler=None):
        # Exercise routing without creating a workspace, MCP config or background workers.
        self.app = app_type.__new__(app_type)
        self.app.store, self.app.token = self.store, 'synthetic-test-token'
        self.server = LocalServer(0, self.app)
        if handler:
            self.server.RequestHandlerClass = handler
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(5)
        self.server.server_close()

    def request(self, data=None, *, token=True, headers=None, raw=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        hdr = {'Content-Type': 'application/json'}
        if token:
            hdr['X-Career-Token'] = self.app.token
        hdr.update(headers or {})
        body = raw if raw is not None else json.dumps(data if data is not None else self.payload(), ensure_ascii=False).encode('utf-8')
        try:
            connection.request('POST', '/api/materials/text', body=body, headers=hdr)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_http_success_retry_and_conflict(self):
        self.start_server()
        data = self.payload()
        status, first = self.request(data)
        self.assertEqual(status, 201)
        self.assertEqual(first['saved'], 1)
        self.assertEqual(self.request(data), (201, first))
        status, error = self.request(dict(data, scope='personal'))
        self.assertEqual(status, 409)
        self.assertIn('error', error)
        self.assertNotIn(data['text'], json.dumps(error, ensure_ascii=False))
        self.assertEqual(len(self.store.list('career_documents')), 1)

    def test_http_auth_host_origin_and_fetch_site_reject_before_import(self):
        self.start_server()
        with patch.object(Materials, 'import_text', side_effect=AssertionError('must reject before import')):
            for options in ({'token': False}, {'headers': {'X-Career-Token': 'wrong'}},
                            {'headers': {'Host': 'evil.example'}},
                            {'headers': {'Origin': 'https://evil.example'}},
                            {'headers': {'Sec-Fetch-Site': 'cross-site'}}):
                with self.subTest(options=options):
                    self.assertEqual(self.request(**options)[0], 403)
        self.assertEqual(self.records(), [])

    def test_http_json_size_and_field_validation(self):
        self.start_server()
        for raw in (b'{', b'[]', b'null', b'"text"', b'\xff'):
            self.assertEqual(self.request(raw=raw)[0], 400)
        for field in ('text', 'scope', 'request_id'):
            data = self.payload()
            del data[field]
            self.assertEqual(self.request(data)[0], 400)
        self.assertEqual(self.request(headers={'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.request(raw=b'', headers={'Content-Length': str(MAX_BODY + 1)})[0], 413)
        self.assertEqual(self.request(headers={'Transfer-Encoding': 'chunked'})[0], 400)
        self.assertEqual(self.request(raw=b'', headers={'Content-Length': 'invalid'})[0], 411)
        self.assertEqual(self.records(), [])

    def test_existing_demo_does_not_bypass_its_synthetic_only_allowlist(self):
        self.start_server(DemoApp, DemoHandler)
        with patch.object(Materials, 'import_text', side_effect=AssertionError('no arbitrary text in demo')):
            status, result = self.request()
            self.assertEqual(status, 403)
            self.assertEqual(result['code'], 'DEMO_ONLY')
            self.assertEqual(self.app.post('/api/materials/text', self.payload())[0], 403)
        self.assertEqual(self.records(), [])


if __name__ == '__main__':
    unittest.main()
