import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import importers
from server import CareerApp
from career import Career


class BackupSafetyTests(unittest.TestCase):
    def archive(self, manifest):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('manifest.json', manifest)
        return buffer.getvalue()

    def test_compressed_manifest_bomb_is_rejected_before_decompression(self):
        data = self.archive(b'{}' + b' ' * (2 * 1024 * 1024))
        self.assertLess(len(data), 4096)
        with patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError('decompression started')):
            with self.assertRaisesRegex(ValueError, '관리 정보'):
                importers.read_backup(data)

    def test_total_size_is_rejected_before_reading_manifest(self):
        data = self.archive(b'{}')
        claimed = zipfile.ZipInfo('manifest.json')
        claimed.file_size = 301 * 1024 * 1024
        with patch.object(zipfile.ZipFile, 'infolist', return_value=[claimed]):
            with patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError('decompression started')):
                with self.assertRaisesRegex(ValueError, '너무 커요'):
                    importers.read_backup(data)

    def test_manifest_requires_an_object(self):
        for value in (b'[]', b'null', b'"unexpected"'):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, '형식'):
                    importers.read_backup(self.archive(value))


def v04_archive(root, use_db=True):
    """Fictional v0.4 archive: one corrected fact, one fact about another person."""
    memory = Path(root) / 'career-memory'; memory.mkdir(parents=True)
    data = {
        'sources': [{'id': 'S1', 'path': 'originals/resume.md', 'source_type': 'self_reported_document', 'checked_at': '2026-09-22', 'sha256': 'a' * 64}],
        'entities': [{'id': 'person:self', 'type': 'person', 'name': '사용자'}, {'id': 'person:ref', 'type': 'person', 'name': '추천인'},
                     {'id': 'project:app', 'type': 'project', 'name': '예시 앱'}],
        'facts': [
            {'id': 'F1', 'text': '예시대학 컴퓨터학부 3학년 재학', 'type': 'state', 'subject_id': 'person:self', 'evidence': [{'source_id': 'S1', 'locator': '학력'}], 'supersedes': []},
            {'id': 'F2', 'text': '예시대학 컴퓨터학부 4학년 재학', 'type': 'state', 'subject_id': 'person:self', 'evidence': [{'source_id': 'S1', 'locator': '학력'}], 'supersedes': ['F1']},
            {'id': 'F3', 'text': '예시 앱 프론트엔드 개발(4명 팀, 화면 담당)', 'type': 'fact', 'subject_id': 'person:self', 'project_ids': ['project:app'],
             'evidence': [{'source_id': 'S1', 'locator': '프로젝트'}], 'supersedes': []},
            {'id': 'F4', 'text': '추천인은 팀장이었다', 'type': 'fact', 'subject_id': 'person:ref', 'evidence': [{'source_id': 'S1', 'locator': '추천'}], 'supersedes': []},
            {'id': 'F5', 'text': '데이터 분석 직무로 취업하고 싶다', 'type': 'goal', 'subject_id': 'person:self', 'evidence': [{'source_id': 'S1', 'locator': '목표'}], 'supersedes': []}],
        'relations': []}
    if use_db:
        db = sqlite3.connect(memory / 'store.sqlite3')
        db.execute('CREATE TABLE records(kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id))')
        for kind, rows in data.items():
            for row in rows:
                db.execute('INSERT INTO records VALUES(?,?,?)', (kind, row['id'], json.dumps(row, ensure_ascii=False)))
        db.commit(); db.close()
    else:
        for kind, rows in data.items():
            (memory / f'{kind}.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    return memory


class Bridge:
    def __init__(self):
        self.calls = []
    def status(self):
        return {'connected': True, 'models': []}
    def connect(self):
        return self.status()
    def close(self):
        pass
    def propose_memories(self, documents, known, model=''):
        self.calls.append(documents)
        out = []
        for doc in documents:
            if doc['doc_type'] == 'posting':
                out.append({'doc': doc['doc'], 'quote': '자격요건: SQL 필수', 'content': 'SQL 필수', 'kind': 'fact', 'confidence': 'high'})
            else:
                out.append({'doc': doc['doc'], 'quote': '카페 아르바이트 2년 동안 재고를 엑셀로 정리했다', 'content': '카페 아르바이트 2년, 엑셀로 재고 정리', 'kind': 'experience', 'confidence': 'high'})
                out.append({'doc': doc['doc'], 'quote': '원문에 없는 문장입니다', 'content': '지어낸 경험', 'kind': 'fact', 'confidence': 'high'})
        return {'candidates': out}
    def cross_check(self, profile, memories, model=''):
        return {'conflicts': []}


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bridge = Bridge(); self.app = CareerApp(self.root / 'data', self.bridge); self.addCleanup(self.app.close)

    def wait(self, task_id):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            row = self.app.store.get('tasks', task_id)
            if row['status'] in ('done', 'error'):
                return row
            time.sleep(.01)
        self.fail('timeout')

    def test_v04_import_keeps_corrections_and_skips_other_people(self):
        for use_db in (True, False):
            with self.subTest(use_db=use_db):
                folder = self.root / f'old{use_db}'; v04_archive(folder, use_db)
                self.assertTrue(self.app.scan_import_folder(folder)['v04'])
                result = self.app.import_v04(folder)
                memories = {m['legacy_id']: m for m in self.app.store.list('memories') if m.get('legacy_id')}
                self.assertEqual(set(memories), {'F1', 'F2', 'F3', 'F5'})
                self.assertEqual(memories['F1']['status'], 'superseded')
                self.assertEqual(memories['F1']['superseded_by'], memories['F2']['id'])
                self.assertEqual(memories['F2']['supersedes'], memories['F1']['id'])
                self.assertEqual(memories['F5']['kind'], 'goal')
                self.assertEqual(memories['F3']['projects'], ['예시 앱'])
                self.assertEqual([s['id'] for s in result['skipped']], ['F4'])
                self.assertEqual(self.app.import_v04(folder)['imported'], 0)  # re-running never duplicates
                self.assertNotIn('F2', [m.get('legacy_id') for m in self.app.store.active_memories() if m.get('status') != 'active'])

    def test_folder_scan_skips_sensitive_duplicates_and_writes_nothing(self):
        folder = self.root / '취업'; (folder / '자소서').mkdir(parents=True); (folder / '.git').mkdir()
        (folder / '이력서.md').write_text('이력서\n카페 아르바이트 2년 동안 재고를 엑셀로 정리했다.\n' * 3, encoding='utf-8')
        (folder / '자소서' / '이력서 사본.md').write_text('이력서\n카페 아르바이트 2년 동안 재고를 엑셀로 정리했다.\n' * 3, encoding='utf-8')
        (folder / '성적증명서.pdf').write_bytes(b'%PDF-1.4 fake')
        (folder / '채용공고.txt').write_text('채용 공고\n자격요건: SQL 필수\n우대사항: 파이썬\n접수 기간 10월', encoding='utf-8')
        (folder / '.git' / 'config.md').write_text('ignored', encoding='utf-8')
        (folder / 'photo.png').write_bytes(b'x')
        before = sorted(p.name for p in folder.rglob('*'))
        items = {i['path']: i for i in self.app.scan_import_folder(folder)['files']}
        self.assertEqual(items['성적증명서.pdf']['status'], 'sensitive')
        self.assertEqual(sum(1 for i in items.values() if i['status'] == 'duplicate'), 1)
        self.assertNotIn('photo.png', items); self.assertFalse(any('.git' in p for p in items))
        self.assertEqual(sorted(p.name for p in folder.rglob('*')), before)
        ready = [p for p, i in items.items() if i['status'] == 'ready']
        code, result = self.app.post('/api/import/propose', {'paths': ready + ['../outside.md']})
        self.assertEqual((code, result['code']), (410, 'CODEX_ONLY'))
        self.assertEqual(self.bridge.calls, [])
        # Exercise the retained quote-validation/confirmation core, never the retired web AI route.
        result = self.app.propose_from_folder(ready + ['../outside.md'])
        self.assertEqual(result['read'], len(ready))
        candidates = self.app.import_state()['candidates']
        # Posting requirements are sent tagged as postings; invented quotes are dropped.
        self.assertIn('posting', [d['doc_type'] for batch in self.bridge.calls for d in batch])
        self.assertTrue(all('지어낸' not in c['content'] for c in candidates))
        self.assertTrue(all(c['confidence'] == 'low' for c in candidates if c['doc_type'] == 'posting'))
        keep = [c['id'] for c in candidates if '카페' in c['content']]
        drop = [c['id'] for c in candidates if c['id'] not in keep]
        self.assertEqual(self.app.post('/api/import/confirm', {'accept': keep, 'reject': drop, 'edits': {keep[0]: '카페 아르바이트 2년(엑셀 재고 관리)'}})[1]['saved'], 1)
        saved = [m for m in self.app.store.active_memories() if m.get('import_sha256')]
        self.assertEqual(saved[0]['content'], '카페 아르바이트 2년(엑셀 재고 관리)')
        self.assertIn('카페 아르바이트', saved[0]['source_quote'])
        rescan = {i['path']: i['status'] for i in self.app.scan_import_folder(folder)['files']}
        self.assertEqual(rescan['이력서.md'], 'duplicate')

    def test_native_document_import_keeps_raw_sources_and_respects_shared_scope(self):
        folder=self.root/'documents';folder.mkdir()
        shared='직접 작성한 개발 경험 원문입니다. 테스트와 문서 작업을 담당했습니다. '
        personal='개인 보관용 사생활 원문입니다. 지원서에 자동으로 가져오지 않습니다. '
        for name,body in [('career.md',shared),('personal.md',personal)]:
            (folder/name).write_text(body,encoding='utf-8')
        before={path.name:path.read_bytes() for path in folder.iterdir()}
        self.app.scan_import_folder(folder)
        code,saved=self.app.post('/api/import/documents',{'paths':['career.md'],'scope':'shared'})
        self.assertEqual((code,saved['saved']),(201,1))
        code,private=self.app.post('/api/import/documents',{'paths':['personal.md'],'scope':'personal'})
        self.assertEqual((code,private['saved']),(201,1))
        repeated=self.app.post('/api/import/documents',{'paths':['career.md'],'scope':'shared'})[1]
        self.assertEqual((repeated['saved'],repeated['already']),(0,1))
        self.assertEqual(len(self.app.store.list('career_documents')),2)
        self.assertEqual(self.app.store.list('memories'),[])
        self.assertEqual(self.app.store.profile()['resume'],'')
        self.assertEqual(self.bridge.calls,[])
        job=self.app.store.create('jobs',company='가상회사',title='개발자',description='공고')
        context=Career(self.app.store).call('career_context',{'job_id':job['id'],'query':'개발 경험'})
        serialized=json.dumps(context,ensure_ascii=False)
        self.assertIn(shared.strip(),serialized);self.assertNotIn(personal.strip(),serialized)
        document=self.app.store.get('career_documents',saved['documents'][0]['id'])
        self.assertEqual(document['source']['path'],'career.md')
        self.assertEqual(document['sha256'],importers.sha(before['career.md']))
        self.assertEqual({path.name:path.read_bytes() for path in folder.iterdir()},before)

    def test_native_document_import_rejects_changed_or_outside_source_atomically(self):
        folder=self.root/'atomic-documents';folder.mkdir()
        for name in ('first.md','second.md'):
            (folder/name).write_text(name+' 사용자 경험 원문을 보존하고 검사합니다. '*3,encoding='utf-8')
        self.app.scan_import_folder(folder)
        (folder/'second.md').write_text('스캔 이후 원문이 변경되었습니다. '*4,encoding='utf-8')
        with self.assertRaises(ValueError):self.app.post('/api/import/documents',{'paths':['first.md','second.md'],'scope':'shared'})
        self.assertEqual(self.app.store.list('career_documents'),[])
        self.assertEqual(self.app.store.list('memories'),[])
        self.app.scan_import_folder(folder)
        with self.assertRaises(ValueError):self.app.post('/api/import/documents',{'paths':['first.md','../outside.md'],'scope':'shared'})
        self.assertEqual(self.app.store.list('career_documents'),[])
        with self.assertRaises(ValueError):self.app.post('/api/import/documents',{'paths':['first.md']})
        self.assertEqual(self.app.store.list('career_documents'),[])

    def test_backup_roundtrip_never_overwrites(self):
        self.app.post('/api/profile', {'resume': '원래 이력', 'role': '마케팅'})
        self.app.store.save_memory({'kind': 'fact', 'scope': 'shared', 'content': '기억 A', 'supersedes': '', 'source': 'x'})
        self.app.post('/api/jobs', {'title': '마케터', 'company': '예시', 'description': 'd'})
        self.app.post('/api/credentials', {'saramin_key': 'SECRET-KEY'})
        raw, manifest = importers.export_backup(self.app.store, '0.9.0')
        self.assertNotIn(b'SECRET-KEY', raw)
        self.assertEqual(manifest['counts']['memories'], 1)
        other = CareerApp(self.root / 'other', Bridge()); self.addCleanup(other.close)
        other.store.save_memory({'kind': 'fact', 'scope': 'shared', 'content': '새 컴퓨터 기억', 'supersedes': '', 'source': 'x'})
        added = other.restore_backup(raw)['added']
        self.assertEqual((added['memories'], added['jobs'], added['profile']), (1, 1, 1))
        self.assertEqual(other.store.profile()['resume'], '원래 이력')
        self.assertEqual(len(other.store.list('memories')), 2)
        self.assertEqual(other.restore_backup(raw)['added']['memories'], 0)
        broken = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(broken, 'w') as dst:
            for n in src.namelist():
                dst.writestr(n, src.read(n) if n != 'memories.json' else b'[]')
        with self.assertRaisesRegex(ValueError, '손상'):
            other.restore_backup(broken.getvalue())
        with self.assertRaises(ValueError):
            other.restore_backup(b'not a zip')


if __name__ == '__main__':
    unittest.main()
