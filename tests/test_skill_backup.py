"""Synthetic portable backup contracts, including a ZIP-only helper and stdio MCP."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import backups
import build_skill
from store import Store


class BackupDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-backup-test-', dir='/private/tmp' if sys.platform == 'darwin' else None)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = Store(self.root / 'source', recover=False)
        self.target = Store(self.root / 'target', recover=False)
        self.addCleanup(self.source.close)
        self.addCleanup(self.target.close)

    def raw(self):
        return backups.export_backup(self.source, '0.12.0')[0]

    def test_merge_preserves_existing_records_scopes_refs_and_profile_history(self):
        self.source.save_profile({'name': '합성 원래 이름', 'role': '합성 개발자', 'resume': '합성 이력', 'culture': '합성 협업'})
        historical = self.source.get('profile_revisions', '1')
        shared = {'id': 'shared', 'scope': 'shared', 'status': 'active', 'text': '합성 공유 원문'}
        personal = {'id': 'personal', 'scope': 'personal', 'status': 'active', 'text': '합성 개인 원문'}
        self.source.put('career_documents', shared)
        self.source.put('career_documents', personal)
        application = {'id': 'application', 'answers': [{'number': 1, 'question': '역할', 'text': '합성 본문'}],
                       'evidence_refs': [{'evidence_id': 'shared', 'quote': shared['text']}]}
        self.source.put('applications', application)
        submitted = {'id': 'submitted', 'application_id': 'application', 'kind': 'submitted', 'markdown': '합성 제출본'}
        self.source.put('application_versions', submitted)
        for status in ('queued', 'running', 'done'):
            self.source.put('interview_requests', {'id': status, 'status': status, 'attempt_nonce': 'old', 'application_id': 'application'})
        self.source.put('settings', {'id': 'codex_connection', 'status': 'observed'})
        self.source.put('career_practice_bindings', {'id': 'old-device', 'active': True})
        self.source.put('interview_runtime', {'id': 'old-owner', 'owner': 'old-device'})
        self.target.save_profile({'name': '현재 합성 이름', 'role': '현재 역할', 'resume': ' ', 'culture': '현재 협업'})
        current_history = self.target.get('profile_revisions', '1')
        existing_app = dict(application, answers=[{'number': 1, 'text': '현재 합성 본문'}])
        self.target.put('applications', existing_app)
        existing_doc = dict(shared, scope='personal', text='현재 개인 원문')
        self.target.put('career_documents', existing_doc)
        result = backups.restore_data(self.target, self.raw())
        self.assertEqual(set(result), {'added', 'backup_version', 'created_at'})
        self.assertEqual(result['added']['applications'], 0)
        self.assertEqual(self.target.get('applications', 'application'), existing_app)
        self.assertEqual(self.target.get('career_documents', 'shared'), existing_doc)
        self.assertEqual(self.target.get('career_documents', 'personal'), personal)
        self.assertEqual(self.target.get('application_versions', 'submitted'), submitted)
        self.assertEqual(self.target.profile()['name'], '현재 합성 이름')
        self.assertEqual(self.target.profile()['role'], '현재 역할')
        self.assertEqual(self.target.profile()['culture'], '현재 협업')
        self.assertEqual(self.target.profile()['resume'], '합성 이력')
        self.assertEqual(self.target.get('profile_revisions', '1'), current_history)
        for status in ('queued', 'running'):
            row = self.target.get('interview_requests', status)
            self.assertEqual(row['status'], 'error')
            self.assertEqual(row['attempt_nonce'], '')
            self.assertEqual(row['application_id'], 'application')
        self.assertEqual(self.target.get('interview_requests', 'done')['status'], 'done')
        self.assertEqual(self.target.list('settings'), [])
        self.assertEqual(self.target.list('career_practice_bindings'), [])
        self.assertEqual(self.target.list('interview_runtime'), [])
        repeat = backups.restore_data(self.target, self.raw())
        self.assertTrue(all(value == 0 for value in repeat['added'].values()))
        # On a fresh store all imported historical revisions survive the profile fill.
        fresh = Store(self.root / 'fresh', recover=False)
        try:
            backups.restore_data(fresh, self.raw())
            self.assertEqual(fresh.get('profile_revisions', '1'), historical)
            self.assertEqual(fresh.profile()['revision'], 2)
        finally:
            fresh.close()

    def test_hash_failure_and_profile_failure_do_not_partially_restore(self):
        self.source.save_profile({'name': '가상 이름'})
        self.source.put('career_documents', {'id': 'new', 'scope': 'personal', 'text': '합성 원문'})
        before = self.target.snapshot(backups.BACKUP_KINDS)
        raw = self.raw()
        broken = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(broken, 'w') as target:
            for name in source.namelist():
                target.writestr(name, b'[]' if name == 'career_documents.json' else source.read(name))
        with self.assertRaises(ValueError):
            backups.restore_data(self.target, broken.getvalue())
        self.assertEqual(self.target.snapshot(backups.BACKUP_KINDS), before)
        with patch.object(self.target, 'save_profile', side_effect=RuntimeError('synthetic failure')):
            with self.assertRaisesRegex(RuntimeError, 'synthetic failure'):
                backups.restore_data(self.target, raw)
        self.assertEqual(self.target.snapshot(backups.BACKUP_KINDS), before)

    def test_nested_transaction_does_not_commit_its_owner(self):
        self.source.save_profile({'name': '합성 이름'})
        self.source.put('career_documents', {'id': 'new', 'scope': 'shared', 'text': '합성 원문'})
        before = self.target.snapshot(backups.BACKUP_KINDS)
        with self.assertRaisesRegex(RuntimeError, 'outer rollback'):
            with self.target.write_transaction():
                backups.restore_data(self.target, self.raw())
                raise RuntimeError('outer rollback')
        self.assertEqual(self.target.snapshot(backups.BACKUP_KINDS), before)

    def test_concurrent_restores_read_existing_ids_under_writer_lock(self):
        self.source.put('career_documents', {'id': 'once', 'scope': 'shared', 'text': '합성 원문'})
        raw = self.raw()
        other = Store(self.target.directory, recover=False, create=False)
        self.addCleanup(other.close)
        barrier = threading.Barrier(2)
        results, errors = [], []
        def restore(store):
            try:
                barrier.wait(timeout=5)
                results.append(backups.restore_data(store, raw))
            except Exception as exc:
                errors.append(exc)
        workers = [threading.Thread(target=restore, args=(store,)) for store in (self.target, other)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10)
            self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(sorted(result['added']['career_documents'] for result in results), [0, 1])

    def test_file_receipt_roundtrip_no_clobber_and_no_implicit_parent(self):
        self.source.put('career_documents', {'id': 'new', 'scope': 'personal', 'text': '합성 원문'})
        path = self.root / 'backup.zip'
        receipt = backups.export_file(self.source, path)
        self.assertEqual(receipt['manifest']['format'], 'career-room-backup/3')
        self.assertEqual(receipt['path'], str(path))
        self.assertEqual(receipt['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(receipt['manifest'], json.loads(archive.read('manifest.json')))
        self.assertEqual(backups.restore_file(self.target, path)['added']['career_documents'], 1)
        frozen = path.read_bytes()
        with self.assertRaises(FileExistsError):
            backups.export_file(self.source, path)
        self.assertEqual(path.read_bytes(), frozen)
        missing = self.root / 'missing' / 'new.zip'
        with self.assertRaisesRegex(ValueError, '보관 폴더'):
            backups.export_file(self.source, missing)
        self.assertFalse(missing.parent.exists())

    def test_links_nonregular_files_and_oversize_inputs_are_rejected(self):
        path = self.root / 'backup.zip'
        backups.export_file(self.source, path)
        link = self.root / 'linked.zip'
        link.symlink_to(path)
        for operation in (backups.export_file, backups.restore_file):
            with self.assertRaisesRegex(ValueError, '링크'):
                operation(self.target, link)
        folder_link = self.root / 'folder-link'
        folder_link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, '링크'):
            backups.export_file(self.target, folder_link / 'new.zip')
        with self.assertRaises((ValueError, OSError)):
            backups.restore_file(self.target, self.root)
        with patch.object(backups, 'MAX_BACKUP_BYTES', 8):
            with self.assertRaisesRegex(ValueError, '300MB'):
                backups.restore_file(self.target, path)
            with self.assertRaisesRegex(ValueError, '300MB'):
                backups.restore_data(self.target, b'x' * 9)
        if hasattr(os, 'mkfifo'):
            fifo = self.root / 'pipe.zip'
            os.mkfifo(fifo)
            with self.assertRaisesRegex(ValueError, '일반 ZIP'):
                backups.restore_file(self.target, fifo)


class StandaloneSkillBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-backup-standalone-', dir='/private/tmp' if sys.platform == 'darwin' else None)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        archive = self.root / 'CareerRoom-skill.zip'
        build_skill.build(archive)
        with zipfile.ZipFile(archive) as bundle:
            self.assertIn('career-room/scripts/runtime/backups.py', bundle.namelist())
            bundle.extractall(self.root / 'bootstrap')
        self.bootstrap = self.root / 'bootstrap/career-room/scripts/career_room.py'
        self.project = self.root / '커리어룸'
        self.helper = self.bootstrap
        self.cli('setup', '--project', self.project)
        self.helper = self.project / '.agents/skills/career-room/scripts/career_room.py'
        self.assertTrue((self.helper.parent / 'runtime/backups.py').is_file())
        # All later helpers use the copied runtime. The bootstrap disappears; repo is not on sys.path.
        (self.root / 'bootstrap').rename(self.root / 'bootstrap-held')
        self.counter = 0

    def process(self, args, stdin=''):
        env = os.environ.copy()
        for key in ('PYTHONPATH', 'PYTHONHOME', 'OPENAI_API_KEY', 'OPENAI_ADMIN_KEY', 'CODEX_API_KEY', 'CODEX_AUTH_TOKEN', 'OPENAI_ACCESS_TOKEN'):
            env.pop(key, None)
        return subprocess.run([sys.executable, '-I', *map(str, args)], input=stdin, cwd=self.root,
                              env=env, capture_output=True, encoding='utf-8', timeout=20)

    def cli(self, *args, ok=True):
        result = self.process([self.helper, *args])
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return json.loads(result.stdout if ok else result.stderr)

    def call(self, project, tool, **args):
        self.counter += 1
        path = self.root / f'input-{self.counter}.json'
        path.write_text(json.dumps(args, ensure_ascii=False), encoding='utf-8')
        return self.cli('call', '--project', project, '--tool', tool, '--input', path)

    def mcp_backup(self, project, action, path):
        pointer = json.loads((project / '.career-room-project.json').read_text(encoding='utf-8'))
        connector = project / '.agents/skills/career-room/scripts/runtime/workspace.py'
        requests = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'career_backup', 'arguments': {'action': action, 'path': str(path)}}},
        ]
        result = self.process([connector, '--mcp', '--data-dir', pointer['data_dir'], '--require-data'],
                              ''.join(json.dumps(request) + '\n' for request in requests))
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = {value['id']: value for value in map(json.loads, result.stdout.splitlines())}
        self.assertEqual(set(replies), {1, 2, 3})
        self.assertIn('career_backup', {tool['name'] for tool in replies[2]['result']['tools']})
        called = replies[3]['result']
        self.assertFalse(called.get('isError'), called)
        return json.loads(called['content'][0]['text'])

    def test_cli_and_mcp_roundtrip_documents_scope_answers_and_submitted_basis(self):
        folder = self.root / '합성 원본'
        folder.mkdir()
        original = '가상 예약 프로젝트에서 예약 API를 맡고 중복 예약 테스트를 작성했습니다.'
        private = '가상 개인 자료입니다. 지원서에 자동으로 사용하지 않습니다.'
        (folder / '경험.md').write_text(original, encoding='utf-8')
        (folder / '개인.md').write_text(private, encoding='utf-8')
        original_bytes = {path.name: path.read_bytes() for path in folder.iterdir()}
        scan = self.call(self.project, 'career_materials', action='scan', folder=str(folder))
        shared = self.call(self.project, 'career_materials', action='import', scan_id=scan['scan_id'], paths=['경험.md'], scope='shared')['documents'][0]
        personal = self.call(self.project, 'career_materials', action='import', scan_id=scan['scan_id'], paths=['개인.md'], scope='personal')['documents'][0]
        self.call(self.project, 'career_materials', action='profile', fields={'name': '합성 원래 이름', 'role': '합성 개발자'})
        job = self.call(self.project, 'career_job_save', request_id='backup-job', fields={'company': '합성 회사', 'title': '개발자', 'description': '본인 역할을 설명해 주세요.'})
        context = self.call(self.project, 'career_context', job_id=job['job_id'], query='예약 경험')
        evidence = next(row for row in context['evidence_catalog'].values() if row.get('document_id') == shared['id'])
        saved = self.call(self.project, 'career_application_save', request_id='backup-app', job_id=job['job_id'], context_id=context['context_id'],
                          questions='1. 본인 역할', answers=[{'number': 1, 'question': '본인 역할', 'text': original}],
                          evidence_refs=[{'evidence_id': evidence['id'], 'quote': original}])
        submitted = self.call(self.project, 'career_submitted_version', application_id=saved['application_id'], request_id='backup-submit')
        source_submitted = Path(submitted['path']).read_bytes()
        archive = self.root / 'first-backup.zip'
        receipt = self.cli('backup', '--project', self.project, '--output', archive)
        self.assertEqual(receipt['sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
        restored = self.root / '복원 프로젝트'
        self.cli('setup', '--project', restored)
        self.call(restored, 'career_materials', action='profile', fields={'name': '현재 합성 이름'})
        result = self.mcp_backup(restored, 'restore', archive)
        self.assertEqual(result['added']['career_documents'], 2)
        self.assertEqual(result['added']['applications'], 1)
        from release_info import VERSION
        self.assertEqual(result['backup_version'], VERSION)
        self.assertEqual(self.call(restored, 'career_materials', action='read', document_id=shared['id'])['text'], original)
        self.assertEqual(self.call(restored, 'career_materials', action='read', document_id=personal['id'], include_personal=True)['text'], private)
        self.counter += 1
        denied_input = self.root / f'input-{self.counter}.json'
        denied_input.write_text(json.dumps({'action': 'read', 'document_id': personal['id']}))
        denied = self.cli('call', '--project', restored, '--tool', 'career_materials', '--input', denied_input, ok=False)
        self.assertIn('include_personal=true', denied['error'])
        prepared = self.call(restored, 'career_context', application_id=saved['application_id'], query='복원한 지원서')
        self.assertEqual(prepared['profile']['name'], '현재 합성 이름')
        self.assertEqual(prepared['profile']['role'], '합성 개발자')
        self.assertEqual(prepared['application']['answers'][0]['text'], original)
        self.assertEqual(prepared['basis_type'], 'submitted')
        self.assertEqual(prepared['basis_version_id'], submitted['id'])
        self.assertNotIn(private, json.dumps(prepared, ensure_ascii=False))
        second_archive = self.root / 'second-backup.zip'
        second_receipt = self.mcp_backup(restored, 'export', second_archive)
        self.assertEqual(second_receipt['sha256'], hashlib.sha256(second_archive.read_bytes()).hexdigest())
        again = self.root / '다시 복원'
        self.cli('setup', '--project', again)
        self.assertEqual(self.cli('restore', '--project', again, '--input', second_archive)['added']['applications'], 1)
        repeat = self.cli('restore', '--project', again, '--input', second_archive)
        self.assertTrue(all(value == 0 for value in repeat['added'].values()))
        self.assertEqual(Path(submitted['path']).read_bytes(), source_submitted)
        self.assertEqual({path.name: path.read_bytes() for path in folder.iterdir()}, original_bytes)

    def test_extracted_helper_and_mcp_preserve_catalog_without_restarting_analysis(self):
        identifier = 'b' * 32
        rows = {
            'representative_experiences': {'id': identifier, 'title': '합성 대표경험',
                                           'importance': 5, 'scope': 'shared', 'revision': 4},
            'experience_links': {'id': 'link-a', 'experience_id': identifier, 'claim_id': 'claim-a',
                                 'scope': 'shared', 'status': 'active'},
            'experience_labels': {'id': 'label-a', 'experience_id': identifier, 'term': '합성 기술',
                                  'status': 'excluded'},
            'experience_events': {'id': 'event-a', 'action': 'split', 'changes': [{'kind': 'experience_links'}]},
            'experience_suggestions': {'id': 'separation-a', 'kind': 'separation', 'status': 'active',
                                       'left': ['claim-a'], 'right': ['claim-b']},
            'memories': {'id': 'claim-a', 'kind': 'experience', 'scope': 'shared', 'status': 'active',
                         'content': '합성 직접 수행 경험', 'origin': 'user'},
        }
        fixture = Store(self.root / 'fixture-data', recover=False)
        archive = self.root / 'catalog-input.zip'
        projection = '# 합성 수동 수정 정리본\r\n'.encode('utf-8')
        try:
            for kind, row in rows.items():
                fixture.put(kind, row)
            fixture.put('settings', {'id': 'experience_catalog', 'revision': 4, 'initialized': True})
            fixture.put('settings', {'id': 'experience_catalog_analysis:synthetic', 'status': 'prepared',
                                      'owner': 'synthetic-owner', 'attempt_nonce': 'synthetic-attempt',
                                      'chunks': [['claim-a']], 'results': {}})
            folder = fixture.directory / 'experience-catalog'
            folder.mkdir()
            (folder / (identifier + '.md')).write_bytes(projection)
            backups.export_file(fixture, archive)
        finally:
            fixture.close()
        restored = self.cli('restore', '--project', self.project, '--input', archive)
        self.assertTrue(all(restored['added'][kind] == 1 for kind in backups.EXPERIENCE_BACKUP_KINDS))
        self.assertEqual(restored['projection_files']['restored'], 1)
        data = Path(json.loads((self.project / '.career-room-project.json').read_text(encoding='utf-8'))['data_dir'])
        self.assertEqual((data / 'experience-catalog' / (identifier + '.md')).read_bytes(), projection)
        exported = self.root / 'catalog-output.zip'
        receipt = self.mcp_backup(self.project, 'export', exported)
        self.assertEqual(receipt['manifest']['format'], 'career-room-backup/3')
        with zipfile.ZipFile(exported) as bundle:
            self.assertEqual(bundle.read('experience-catalog/' + identifier + '.md'), projection)
        _, records = backups.read_backup(exported.read_bytes())
        for kind, row in rows.items():
            self.assertEqual(records[kind], [row])
        meta = next(row for row in records['settings'] if row['id'] == 'experience_catalog')
        self.assertEqual(meta, {'id': 'experience_catalog', 'revision': 4, 'initialized': True})
        analysis = next(row for row in records['settings'] if row['id'] == 'experience_catalog_analysis:synthetic')
        self.assertEqual(analysis['status'], 'error')
        self.assertEqual(analysis['chunks'], [['claim-a']])
        self.assertEqual(analysis['results'], {})
        self.assertNotIn('owner', analysis)
        self.assertNotIn('attempt_nonce', analysis)
        repeated = self.cli('restore', '--project', self.project, '--input', archive)
        self.assertTrue(all(value == 0 for value in repeated['added'].values()))

    def test_missing_database_never_creates_a_replacement_for_backup_or_restore(self):
        archive = self.root / 'backup.zip'
        self.cli('backup', '--project', self.project, '--output', archive)
        data = Path(json.loads((self.project / '.career-room-project.json').read_text(encoding='utf-8'))['data_dir'])
        data.rename(self.root / 'displaced-data')
        for action, option, path in [('backup', '--output', self.root / 'new.zip'), ('restore', '--input', archive)]:
            failure = self.cli(action, '--project', self.project, option, path, ok=False)
            self.assertFalse(failure['saved'])
            self.assertIn('빈 DB는 만들지 않습니다', failure['error'])
            self.assertFalse(data.exists())
        self.assertFalse((self.root / 'new.zip').exists())
        pointer = self.project / '.career-room-project.json'
        value = json.loads(pointer.read_text())
        for invalid in ('relative-data', '', None):
            value['data_dir'] = invalid
            pointer.write_text(json.dumps(value))
            failure = self.cli('backup', '--project', self.project, '--output', self.root / 'new.zip', ok=False)
            self.assertIn('절대 경로', failure['error'])
            self.assertFalse((self.root / 'new.zip').exists())


if __name__ == '__main__':
    unittest.main()
