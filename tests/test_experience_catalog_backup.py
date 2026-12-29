"""Synthetic catalog backup contracts; no catalog migration or real user DB access."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import backups
from store import Store
from update_guard import isolated_self_test


def archive_bytes(records, format='career-room-backup/3'):
    entries = {kind + '.json': json.dumps(rows, ensure_ascii=False).encode()
               for kind, rows in records.items()}
    manifest = {'format': format, 'app_version': 'synthetic', 'created_at': 'synthetic',
                'counts': {kind: len(rows) for kind, rows in records.items()},
                'sha256': {kind: hashlib.sha256(entries[kind + '.json']).hexdigest() for kind in records}}
    entries['manifest.json'] = json.dumps(manifest).encode()
    return zip_bytes(entries)


def zip_bytes(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, raw in entries.items():
            archive.writestr(name, raw)
    return buffer.getvalue()


class ExperienceCatalogBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-catalog-backup-',
                                                dir='/private/tmp' if sys.platform == 'darwin' else None)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.enterContext(isolated_self_test(self.root))
        self.source = Store(self.root / 'source', recover=False)
        self.target = Store(self.root / 'target', recover=False)
        self.addCleanup(self.source.close)
        self.addCleanup(self.target.close)

    def seed_catalog(self):
        rows = {
            'representative_experiences': [
                {'id': 'experience-a', 'title': '합성 예약 서비스', 'revision': 4, 'scope': 'shared',
                 'importance': 5, 'importance_source': 'user', 'aliases': ['합성 좌석 예약'],
                 'statements': [{'memory_id': 'memory-a', 'role': '예약 처리'}]},
                {'id': 'experience-b', 'title': '합성 개인 활동', 'revision': 2, 'scope': 'personal'}],
            'experience_links': [
                {'id': 'link-a', 'experience_id': 'experience-a', 'memory_id': 'memory-a',
                 'document_id': 'document-a', 'quote': '합성 예약 처리를 맡았다', 'scope': 'shared'},
                {'id': 'link-b', 'experience_id': 'experience-b', 'document_id': 'document-b',
                 'quote': '합성 개인 활동', 'scope': 'personal'}],
            'experience_labels': [
                {'id': 'label-a', 'name': '오류 재현', 'experience_ids': ['experience-a'],
                 'status': 'excluded', 'origin': 'user', 'aliases': ['버그 재현']}],
            'experience_events': [
                {'id': 'event-a', 'action': 'split', 'before_revision': 3, 'after_revision': 4,
                 'id_map': {'old': ['experience-a', 'experience-b']}, 'undo': {'revision': 3}}],
            'experience_suggestions': [
                {'id': 'suggestion-a', 'kind': 'merge', 'status': 'pending',
                 'experience_ids': ['experience-a', 'experience-b'], 'reason': '합성 검토 후보'}],
            'settings': [
                {'id': 'experience_catalog', 'revision': 2, 'separate_pairs': [['experience-a', 'experience-b']]},
                {'id': 'experience_catalog:layout', 'positions': {'experience-a': {'x': 10, 'y': 20}}},
                {'id': 'experience_catalog_migration', 'status': 'done', 'source_ids': ['memory-a']},
                {'id': 'experience_catalog_request:synthetic', 'digest': 'synthetic-digest',
                 'result': {'analysis_id': 'synthetic-analysis', 'revision': 2}},
                {'id': 'career_map', 'importance': {'document-a': 5}},
                {'id': 'career_keywords', 'excluded': ['합성 제외 키워드']}],
            'memories': [{'id': 'memory-a', 'kind': 'experience', 'scope': 'shared',
                          'source_document_id': 'document-a', 'content': '합성 예약 처리', 'status': 'active'}],
            'career_documents': [
                {'id': 'document-a', 'scope': 'shared', 'text': '합성 예약 처리를 맡았다', 'status': 'active'},
                {'id': 'document-b', 'scope': 'personal', 'text': '합성 개인 활동', 'status': 'active'}],
            'applications': [{'id': 'application-a', 'answers': [{'number': 1, 'text': '합성 이전 지원서'}]}],
            'application_versions': [{'id': 'submitted-a', 'application_id': 'application-a',
                                      'kind': 'submitted', 'markdown': '합성 제출본', 'catalog_revision': 3}],
        }
        for kind, values in rows.items():
            for row in values:
                self.source.put(kind, row)
        return rows

    def test_v3_file_roundtrip_keeps_catalog_and_previous_user_records(self):
        self.seed_catalog()
        original = self.source.snapshot(backups.BACKUP_KINDS)
        original_file = self.root / 'original.md'
        original_file.write_text('합성 원본 파일', encoding='utf-8')
        path = self.root / 'catalog.zip'
        receipt = backups.export_file(self.source, path)
        self.assertEqual(receipt['manifest']['format'], 'career-room-backup/3')
        self.assertEqual(set(receipt['manifest']['counts']), set(backups.BACKUP_KINDS))
        with zipfile.ZipFile(path) as archive:
            for kind in backups.EXPERIENCE_BACKUP_KINDS:
                raw = archive.read(kind + '.json')
                self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt['manifest']['sha256'][kind])
        result = backups.restore_file(self.target, path)
        restored = self.target.snapshot(backups.BACKUP_KINDS)
        for kind in backups.BACKUP_KINDS:
            self.assertEqual(sorted(restored[kind], key=lambda row: row['id']),
                             sorted(original[kind], key=lambda row: row['id']), kind)
        self.assertTrue(all(result['added'][kind] > 0 for kind in backups.EXPERIENCE_BACKUP_KINDS))
        repeated = backups.restore_file(self.target, path)
        self.assertTrue(all(value == 0 for value in repeated['added'].values()))
        self.assertEqual(self.source.snapshot(backups.BACKUP_KINDS), original)
        self.assertEqual(original_file.read_text(encoding='utf-8'), '합성 원본 파일')

    def test_existing_catalog_titles_importance_settings_and_submitted_answers_win(self):
        self.seed_catalog()
        existing = {
            'representative_experiences': {'id': 'experience-a', 'title': '현재 제목', 'importance': 1, 'revision': 8},
            'experience_labels': {'id': 'label-a', 'status': 'deleted', 'origin': 'user'},
            'experience_events': {'id': 'event-a', 'action': 'user-correction'},
            'settings': {'id': 'experience_catalog', 'revision': 9, 'separate_pairs': [['a', 'c']]},
            'applications': {'id': 'application-a', 'answers': [{'text': '현재 지원서'}]},
            'application_versions': {'id': 'submitted-a', 'markdown': '현재 제출본'},
            'career_documents': {'id': 'document-a', 'scope': 'personal', 'text': '현재 원문'},
            'memories': {'id': 'memory-a', 'content': '현재 정정 진술'},
        }
        for kind, row in existing.items():
            self.target.put(kind, row)
        result = backups.restore_data(self.target, backups.export_backup(self.source, 'synthetic')[0])
        for kind, row in existing.items():
            self.assertEqual(self.target.get(kind, row['id']), row)
        self.assertEqual(result['added']['representative_experiences'], 1)
        self.assertEqual(self.target.get('career_documents', 'document-b')['scope'], 'personal')

    def test_incomplete_catalog_requests_are_inert_and_ownership_is_not_portable(self):
        requests = [{'id': 'experience_catalog_analysis:' + status, 'status': status,
                     'owner': 'synthetic-old-process', 'attempt_nonce': 'synthetic-old-attempt',
                     'request_id': 'request-' + status, 'document_ids': ['document-a'], 'cursor': 2}
                    for status in ('queued', 'running', 'prepared', 'pending', 'ready', 'done', 'error')]
        for row in requests:
            self.source.put('settings', row)
        source_before = self.source.snapshot(backups.BACKUP_KINDS)
        _, exported = backups.read_backup(backups.export_backup(self.source, 'synthetic')[0])
        # Even an unsanitized archive supplied by another app is made inert on read.
        raw = archive_bytes({'settings': requests, 'experience_suggestions': [
            {'id': 'suggestion-a', 'status': 'pending', 'experience_ids': ['a', 'b']}]})
        backups.restore_data(self.target, raw)
        for row in requests:
            restored = self.target.get('settings', row['id'])
            exported_row = next(value for value in exported['settings'] if value['id'] == row['id'])
            self.assertEqual(restored, exported_row)
            self.assertNotIn('owner', restored)
            self.assertNotIn('attempt_nonce', restored)
            self.assertEqual(restored['cursor'], 2)
            self.assertEqual(restored['document_ids'], ['document-a'])
            self.assertEqual(restored['request_id'], row['request_id'])
            self.assertEqual(restored['status'], row['status'] if row['status'] in ('ready', 'done', 'error') else 'error')
        self.assertEqual(self.target.get('experience_suggestions', 'suggestion-a')['status'], 'pending')
        self.assertEqual(self.source.snapshot(backups.BACKUP_KINDS), source_before)

    def test_device_connections_and_existing_runtime_policies_stay_excluded(self):
        for identifier in ('codex_connection', 'codex_history_scan', 'codex_history_projects'):
            self.source.put('settings', {'id': identifier, 'status': 'observed'})
        for kind in ('career_practice_bindings', 'interview_runtime'):
            self.source.put(kind, {'id': 'synthetic-runtime', 'owner': 'synthetic-device'})
        self.source.put('settings', {'id': 'career_experience:document-a', 'status': 'running', 'owner': 'old'})
        self.source.put('settings', {'id': 'career_material_pipeline', 'status': 'prepared', 'owner': 'old'})
        self.source.put('settings', {'id': 'career_keyword_analysis:pending', 'status': 'pending'})
        self.source.put('interview_requests', {'id': 'request-a', 'status': 'queued', 'attempt_nonce': 'old'})
        backups.restore_data(self.target, backups.export_backup(self.source, 'synthetic')[0])
        self.assertEqual({row['id'] for row in self.target.list('settings')},
                         {'career_experience:document-a', 'career_material_pipeline', 'career_keyword_analysis:pending'})
        for row in self.target.list('settings'):
            self.assertEqual(row['status'], 'pending' if row['id'].endswith(':pending') else 'error')
            self.assertNotIn('owner', row)
        self.assertEqual(self.target.list('career_practice_bindings'), [])
        self.assertEqual(self.target.list('interview_runtime'), [])
        self.assertEqual(self.target.get('interview_requests', 'request-a')['status'], 'error')
        self.assertEqual(self.target.get('interview_requests', 'request-a')['attempt_nonce'], '')

    def test_v1_and_v2_with_no_catalog_still_restore_without_overwriting_profile(self):
        self.target.save_profile({'name': '현재 이름'})
        for version in ('1', '2'):
            rows = {'memories': [{'id': 'legacy-' + version, 'content': '합성 예전 진술'}],
                    'profile': [{'id': 'current', 'name': '예전 이름', 'role': '합성 역할'}]}
            result = backups.restore_data(self.target, archive_bytes(rows, 'career-room-backup/' + version))
            self.assertEqual(result['added']['memories'], 1)
            self.assertEqual(self.target.get('memories', 'legacy-' + version), rows['memories'][0])
            self.assertEqual(self.target.profile()['name'], '현재 이름')
            self.assertEqual(self.target.profile()['role'], '합성 역할')
        self.assertEqual(self.target.list('representative_experiences'), [])

    def test_manifest_limits_are_checked_before_decompression(self):
        raw = zip_bytes({'manifest.json': b'{}' + b' ' * (2 * 1024 * 1024)})
        with patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError('decompression started')):
            with self.assertRaisesRegex(ValueError, '관리 정보'):
                backups.read_backup(raw)
        raw = zip_bytes({'manifest.json': b'{}'})
        claimed = zipfile.ZipInfo('manifest.json')
        claimed.file_size = backups.MAX_BACKUP_BYTES + 1
        with patch.object(zipfile.ZipFile, 'infolist', return_value=[claimed]):
            with patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError('decompression started')):
                with self.assertRaisesRegex(ValueError, '너무 커요'):
                    backups.read_backup(raw)

    def test_catalog_corruption_missing_declared_data_and_unknown_format_write_nothing(self):
        self.seed_catalog()
        raw = backups.export_backup(self.source, 'synthetic')[0]
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        cases = []
        missing = dict(entries)
        del missing['experience_events.json']
        cases.append(zip_bytes(missing))
        cases.append(zip_bytes(dict(entries, **{'experience_links.json': b'[]'})))
        manifest = json.loads(entries['manifest.json'])
        manifest['counts']['representative_experiences'] += 1
        cases.append(zip_bytes(dict(entries, **{'manifest.json': json.dumps(manifest).encode()})))
        cases.append(archive_bytes({'representative_experiences': [{'id': 'same'}, {'id': 'same'}]}))
        cases.append(archive_bytes({'experience_labels': [{'id': 42}]}))
        cases.append(archive_bytes({'unknown_collection': [{'id': 'future'}]}))
        cases.append(archive_bytes({'memories': [{'id': 'future'}]}, 'career-room-backup/4'))
        before = self.target.snapshot(backups.BACKUP_KINDS)
        for number, invalid in enumerate(cases):
            with self.subTest(case=number), self.assertRaises(ValueError):
                backups.restore_data(self.target, invalid)
            self.assertEqual(self.target.snapshot(backups.BACKUP_KINDS), before)

    def test_profile_failure_and_outer_rollback_preserve_all_catalog_collections(self):
        self.seed_catalog()
        self.source.save_profile({'name': '합성 이름'})
        raw = backups.export_backup(self.source, 'synthetic')[0]
        before = self.target.snapshot(backups.BACKUP_KINDS)
        with patch.object(self.target, 'save_profile', side_effect=RuntimeError('synthetic failure')):
            with self.assertRaisesRegex(RuntimeError, 'synthetic failure'):
                backups.restore_data(self.target, raw)
        self.assertEqual(self.target.snapshot(backups.BACKUP_KINDS), before)
        with self.assertRaisesRegex(RuntimeError, 'outer rollback'):
            with self.target.write_transaction():
                backups.restore_data(self.target, raw)
                raise RuntimeError('outer rollback')
        self.assertEqual(self.target.snapshot(backups.BACKUP_KINDS), before)

    def projection_fixture(self):
        identifier = 'a' * 32
        self.source.put('representative_experiences', {'id': identifier, 'title': '합성 대표경험',
                                                       'scope': 'shared', 'importance': 5, 'revision': 4})
        self.source.put('settings', {'id': 'experience_catalog_export:' + identifier, 'revision': 4,
                                     'sha256': hashlib.sha256(b'generated before manual edit').hexdigest()})
        folder = self.source.directory / 'experience-catalog'
        folder.mkdir()
        files = {identifier + '.md': '# 합성 수동 수정\r\n직접 바꾼 문장입니다.\r\n'.encode('utf-8'),
                 identifier + '.incoming-4.md': '# 합성 새 정리본\n'.encode('utf-8')}
        for name, raw in files.items():
            (folder / name).write_bytes(raw)
        return files

    def test_manual_and_incoming_projections_roundtrip_as_exact_bytes(self):
        files = self.projection_fixture()
        before = self.source.snapshot(backups.BACKUP_KINDS)
        raw, manifest = backups.export_backup(self.source, 'synthetic')
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for name, expected in files.items():
                member = 'experience-catalog/' + name
                self.assertEqual(archive.read(member), expected)
                self.assertEqual(manifest['projection_files'][member],
                                 {'size': len(expected), 'sha256': hashlib.sha256(expected).hexdigest()})
        result = backups.restore_data(self.target, raw)
        self.assertEqual(result['projection_files']['restored'], 2)
        self.assertEqual(result['projection_files']['errors'], [])
        self.assertEqual(result['projection_files']['conflicts'], [])
        for name, expected in files.items():
            self.assertEqual((self.target.directory / 'experience-catalog' / name).read_bytes(), expected)
            self.assertEqual((self.source.directory / 'experience-catalog' / name).read_bytes(), expected)
        self.assertEqual(self.source.snapshot(backups.BACKUP_KINDS), before)
        self.assertEqual(self.target.get('settings', 'experience_catalog_export:' + 'a' * 32), before['settings'][0])
        self.assertEqual(backups.restore_data(self.target, raw)['projection_files']['unchanged'], 2)
        self.assertEqual(backups.export_backup(self.target, 'synthetic')[1]['projection_files'], manifest['projection_files'])

    def test_projection_conflicts_never_clobber_current_or_previously_restored_files(self):
        files = self.projection_fixture()
        folder = self.target.directory / 'experience-catalog'
        folder.mkdir()
        for name in files:
            (folder / name).write_bytes(b'current manual edit')
        raw = backups.export_backup(self.source, 'synthetic')[0]
        receipt = backups.restore_data(self.target, raw)['projection_files']
        self.assertEqual(receipt['restored'], 2)
        self.assertEqual(len(receipt['conflicts']), 2)
        for conflict in receipt['conflicts']:
            name = Path(conflict['source']).name
            self.assertEqual((folder / name).read_bytes(), b'current manual edit')
            self.assertEqual(Path(conflict['path']).read_bytes(), files[name])
        names = {path.name for path in folder.iterdir()}
        self.assertEqual(backups.restore_data(self.target, raw)['projection_files']['unchanged'], 2)
        self.assertEqual({path.name for path in folder.iterdir()}, names)
        first = Path(receipt['conflicts'][0]['path'])
        first.write_bytes(b'manually edited restored copy')
        again = backups.restore_data(self.target, raw)['projection_files']
        self.assertEqual(first.read_bytes(), b'manually edited restored copy')
        self.assertEqual(again['restored'], 1)
        after = {path.name for path in folder.iterdir()}
        backups.restore_data(self.target, raw)
        self.assertEqual({path.name for path in folder.iterdir()}, after)
        # Alternate files must remain portable through the next backup, too.
        _, manifest = backups.export_backup(self.target, 'synthetic')
        self.assertEqual(set(manifest['projection_files']), {'experience-catalog/' + name for name in after})

    def test_projection_corruption_and_path_traversal_fail_before_db_writes(self):
        self.projection_fixture()
        raw = backups.export_backup(self.source, 'synthetic')[0]
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        member = next(name for name in entries if name.startswith('experience-catalog/'))
        corrupt = dict(entries)
        corrupt[member] = b'changed bytes'
        missing = dict(entries)
        del missing[member]
        traversal = dict(entries)
        metadata = json.loads(traversal['manifest.json'])
        invalid = 'experience-catalog/../outside.md'
        metadata['projection_files'][invalid] = metadata['projection_files'].pop(member)
        traversal[invalid] = traversal.pop(member)
        traversal['manifest.json'] = json.dumps(metadata).encode()
        for invalid in (corrupt, missing, traversal):
            with self.subTest(files=list(invalid)), self.assertRaises(ValueError):
                backups.restore_data(self.target, zip_bytes(invalid))
            self.assertEqual(self.target.list('representative_experiences'), [])
            self.assertFalse((self.target.directory / 'experience-catalog').exists())
        self.assertFalse((self.target.directory / 'outside.md').exists())

    def test_projection_links_and_file_failures_preserve_db_and_report_file_receipts(self):
        files = self.projection_fixture()
        raw = backups.export_backup(self.source, 'synthetic')[0]
        outside = self.root / 'outside'
        outside.mkdir()
        linked = self.target.directory / 'experience-catalog'
        linked.symlink_to(outside, target_is_directory=True)
        receipt = backups.restore_data(self.target, raw)
        self.assertEqual(receipt['added']['representative_experiences'], 1)
        self.assertTrue(receipt['projection_files']['errors'])
        self.assertEqual(list(outside.iterdir()), [])
        linked.unlink()
        with patch.object(backups, '_write_new_file', side_effect=OSError('synthetic file failure')):
            receipt = backups.restore_data(self.target, raw)
        self.assertEqual(len(receipt['projection_files']['errors']), len(files))
        self.assertEqual(self.target.get('representative_experiences', 'a' * 32)['importance'], 5)
        source_path = self.source.directory / 'experience-catalog' / next(iter(files))
        source_path.unlink()
        source_path.symlink_to(outside / 'not-read.md')
        with self.assertRaisesRegex(ValueError, '링크'):
            backups.export_file(self.source, self.root / 'linked-backup.zip')
        self.assertFalse((self.root / 'linked-backup.zip').exists())
        source_path.unlink()
        if hasattr(os, 'mkfifo'):
            os.mkfifo(source_path)
            with self.assertRaisesRegex(ValueError, '일반 ZIP'):
                backups.export_backup(self.source, 'synthetic')

    def test_outer_transaction_does_not_write_projections_before_commit(self):
        self.projection_fixture()
        raw = backups.export_backup(self.source, 'synthetic')[0]
        with self.assertRaisesRegex(RuntimeError, 'outer rollback'):
            with self.target.write_transaction():
                receipt = backups.restore_data(self.target, raw)
                self.assertTrue(receipt['projection_files']['errors'])
                raise RuntimeError('outer rollback')
        self.assertEqual(self.target.list('representative_experiences'), [])
        self.assertFalse((self.target.directory / 'experience-catalog').exists())

    def test_backup_does_not_truncate_1000_groups_and_10000_claims(self):
        groups = [{'id': 'group-' + str(i), 'title': '합성 경험', 'scope': 'shared'} for i in range(1000)]
        claims = [{'id': 'claim-' + str(i), 'content': '합성 진술', 'scope': 'shared'} for i in range(10000)]
        links = [{'id': 'link-' + str(i), 'experience_id': groups[i % 1000]['id'], 'claim_id': claim['id']}
                 for i, claim in enumerate(claims)]
        with self.source.write_transaction() as db:
            for kind, rows in [('representative_experiences', groups), ('memories', claims), ('experience_links', links)]:
                db.executemany('INSERT INTO records VALUES(?,?,?)',
                               ((kind, row['id'], json.dumps(row, ensure_ascii=False)) for row in rows))
        raw, manifest = backups.export_backup(self.source, 'synthetic')
        self.assertEqual(manifest['counts']['representative_experiences'], 1000)
        self.assertEqual(manifest['counts']['memories'], 10000)
        self.assertEqual(manifest['counts']['experience_links'], 10000)
        receipt = backups.restore_data(self.target, raw)
        self.assertEqual(receipt['added']['representative_experiences'], 1000)
        self.assertEqual(receipt['added']['memories'], 10000)
        self.assertEqual(receipt['added']['experience_links'], 10000)
        self.assertEqual(self.target.get('experience_links', 'link-9999'), links[-1])


if __name__ == '__main__':
    unittest.main()
