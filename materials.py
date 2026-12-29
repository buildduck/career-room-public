"""Shared local material import/inspection, independent of GUI and AI execution."""
import json
import uuid
from pathlib import Path
import importers
from store import now

class Materials:
    def __init__(self, store):
        self.store = store

    def import_state(self):
        try:
            return self.store.get('settings', 'import')
        except KeyError:
            return {'id': 'import', 'status': 'idle', 'candidates': [], 'files': [], 'imported_hashes': []}

    def save_import_state(self, **fields):
        state = dict(self.import_state(), **fields, updated_at=now())
        self.store.put('settings', state)
        return state

    def scan_import_folder(self, folder):
        state = self.import_state()
        documents = self.store.list('career_documents')
        known = set(state.get('imported_hashes', [])) | {row.get('sha256') for row in documents if row.get('status') == 'active'}
        items = importers.scan_folder(folder, known)
        v04 = importers.find_v04(folder)
        root = Path(folder).expanduser().resolve()
        active_paths = {row.get('source', {}).get('path'): row for row in reversed(documents)
                        if row.get('status') == 'active' and row.get('source', {}).get('folder') == str(root)}
        for item in items:
            prior = active_paths.get(item['path'])
            if prior and item.get('status') == 'duplicate' and item.get('sha256') != prior.get('sha256'):
                item.update(status='ready', reason='같은 파일의 정정을 새 버전으로 저장할 수 있어요.')
        info = root.stat()
        scan_id = uuid.uuid4().hex
        self.save_import_state(folder=str(root), folder_identity=[info.st_dev, info.st_ino], files=items,
                               roots=[], status='scanned', error='', scan_id=scan_id)
        return {'scan_id': scan_id, 'files': items, 'ready': sum(1 for i in items if i['status'] == 'ready'), 'v04': str(v04) if v04 else ''}

    def scan_import_sources(self, folders, files):
        """Snapshot explicitly selected roots/files; never scan an unselected file's siblings."""
        if (not isinstance(folders, list) or not isinstance(files, list)
                or not 1 <= len(folders) + len(files) <= 40
                or any(not isinstance(p, str) or not p.strip() or len(p) > 2000 for p in folders + files)):
            raise ValueError('폴더와 파일을 합해 1~40개까지 선택해 주세요.')
        documents = self.store.list('career_documents')
        known = set(self.import_state().get('imported_hashes', [])) | {
            doc.get('sha256') for doc in documents if doc.get('status') == 'active'}
        items, roots, seen_paths, seen_hashes = [], {}, set(), set(known)
        canonical_folders, canonical_files = [], []

        def anchor(path):
            info = path.lstat()
            if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400 or not path.is_dir():
                raise ValueError('링크가 아닌 원본 폴더를 선택해 주세요.')
            path = path.resolve(strict=True)
            info = path.stat()
            roots[str(path)] = [info.st_dev, info.st_ino]
            return path

        def append(root, item):
            relative = item['path']
            identity = (str(root), relative)
            if identity in seen_paths:
                return
            seen_paths.add(identity)
            # IDs are stable when another root is added; paths supplied at save time are opaque keys.
            key = importers.sha((str(root) + '\0' + relative).encode('utf-8'))
            row = dict(item, path=key, name=relative, folder=str(root), source_path=relative)
            prior = next((doc for doc in documents if doc.get('status') == 'active'
                and doc.get('source', {}).get('folder') == str(root)
                and doc.get('source', {}).get('path') == relative), None)
            digest = row.get('sha256')
            if digest and row['status'] in ('ready', 'duplicate'):
                if digest in seen_hashes:
                    row.update(status='duplicate', reason='이미 가져왔거나 선택 목록에 같은 내용이 있어요.')
                if prior and digest != prior.get('sha256'):
                    row.update(status='ready', reason='같은 파일의 정정을 새 버전으로 저장할 수 있어요.')
                seen_hashes.add(digest)
            items.append(row)

        for raw in dict.fromkeys(folders):
            root = anchor(Path(raw).expanduser())
            if str(root) in canonical_folders:
                continue
            canonical_folders.append(str(root))
            remaining = importers.FOLDER_LIMIT - len(items)
            if remaining <= 0:
                append(root, {'path': '(이 폴더의 나머지 파일)', 'status': 'limit',
                    'reason': '전체 목록은 200개까지 확인해요. 먼저 저장한 뒤 이 폴더를 따로 골라 주세요.'})
                continue
            for item in importers.scan_folder(root, seen_hashes, limit=remaining):
                append(root, item)
        for raw in dict.fromkeys(files):
            path = Path(raw).expanduser()
            # Do not resolve away a selected symlink before validation.
            if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('링크가 아닌 원본 파일을 선택해 주세요.')
            root = anchor(path.parent)
            name = path.name
            if (str(root), name) in seen_paths:
                continue
            canonical_files.append(str(root / name))
            item = {'path': name, 'size': path.stat().st_size}
            if len(items) >= importers.FOLDER_LIMIT:
                item.update(status='limit', reason='전체 목록은 200개까지 확인해요. 먼저 저장한 뒤 이 파일을 따로 골라 주세요.')
            else:
                try:
                    raw_bytes = importers.read_scanned_bytes(root, name, snapshot=item, check_identity=True)
                    item.update(status='ready', size=len(raw_bytes), sha256=importers.sha(raw_bytes))
                except (ValueError, OSError) as exc:
                    item.update(status='unsafe', reason=str(exc))
            append(root, item)
        scan_id = uuid.uuid4().hex
        self.save_import_state(folder='', folder_identity=None, roots=roots, files=items,
            selections={'folders': canonical_folders, 'files': canonical_files},
            status='scanned', error='', scan_id=scan_id)
        return {'scan_id': scan_id, 'files': items, 'ready': sum(i['status'] == 'ready' for i in items),
            'folders': canonical_folders, 'selected_files': canonical_files, 'v04': ''}

    def preview_import_document(self, data):
        """Preview one explicitly requested member of the current scan without writes."""
        if (set(data) != {'scan_id', 'path'} or not isinstance(data.get('scan_id'), str)
                or not data['scan_id'] or len(data['scan_id']) > 256
                or not isinstance(data.get('path'), str) or not data['path'] or len(data['path']) > 4096):
            raise ValueError('확인할 스캔과 파일을 선택해 주세요.')
        scanned = self.import_state()
        if scanned.get('scan_id') != data['scan_id']:
            raise ValueError('폴더 목록이 바뀌었어요. 다시 스캔해 주세요.')
        roots = scanned.get('roots') or {}
        files = scanned.get('files') or []
        snapshot = next((item for item in files if item.get('path') == data['path']), None)
        if (not snapshot or snapshot.get('status') not in ('ready', 'duplicate')
                or not snapshot.get('file_identity')):
            raise ValueError('스캔에서 허용된 자료만 확인할 수 있어요. 목록을 다시 확인해 주세요.')
        folder = snapshot.get('folder') if roots else scanned.get('folder')
        source_path = snapshot.get('source_path') if roots else snapshot['path']
        identity = roots.get(folder) if roots else scanned.get('folder_identity')
        if not folder or not source_path or not identity:
            raise ValueError('스캔한 자료의 원본 위치를 확인할 수 없어요.')

        def check_root():
            try:
                root = Path(folder)
                info = root.lstat()
                if root.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400 or [info.st_dev, info.st_ino] != identity:
                    raise ValueError('스캔한 폴더가 변경됐어요. 목록을 다시 확인하세요.')
            except OSError as exc:
                raise ValueError('스캔한 폴더가 변경됐어요. 목록을 다시 확인하세요.') from exc

        check_root()
        raw = importers.read_scanned_bytes(folder, source_path, snapshot, check_identity=True)
        body = importers.extract_document(source_path, raw)
        # Extraction can take time: reject a replacement or mutation during it.
        importers.read_scanned_bytes(folder, source_path, snapshot, check_identity=True)
        check_root()
        current = self.import_state()
        if (current.get('scan_id') != scanned.get('scan_id') or current.get('folder') != scanned.get('folder')
                or (current.get('roots') or {}) != roots or current.get('files') != files):
            raise ValueError('폴더 목록이 바뀌었어요. 다시 스캔해 주세요.')
        return {'text': body[:importers.PREVIEW_TEXT_LIMIT], 'truncated': len(body) > importers.PREVIEW_TEXT_LIMIT,
                'limit': importers.PREVIEW_TEXT_LIMIT}

    def import_documents(self, data):
        """Explicit local document import; no AI calls, profile edits or personal fact registration."""
        paths = data.get('paths')
        scope = data.get('scope')
        if scope not in ('shared', 'personal'):
            raise ValueError('자료 사용 범위를 명시해 주세요: shared 또는 personal.')
        if not isinstance(paths, list) or not 1 <= len(paths) <= importers.DOCUMENT_BATCH_LIMIT or not all(isinstance(p, str) for p in paths):
            raise ValueError('스캔한 자료를 1개 이상, 한 번에 40개 이하로 선택하세요.')
        with self.store.lock:
            scanned = self.import_state()
            if data.get('scan_id') is not None and scanned.get('scan_id') != data['scan_id']:
                raise ValueError('폴더 목록이 바뀌었습니다. 다시 스캔한 scan_id로 가져오세요.')
            folder = scanned.get('folder')
            roots = scanned.get('roots') or {}
            if not folder and not roots:
                raise ValueError('먼저 폴더 목록을 확인하세요.')
            for directory, identity in (roots or {folder: scanned.get('folder_identity')}).items():
                root = Path(directory)
                info = root.lstat()
                if root.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400 or [info.st_dev, info.st_ino] != identity:
                    raise ValueError('스캔한 폴더가 변경됐어요. 목록을 다시 확인하세요.')
            files = {f['path']: f for f in scanned.get('files', [])}
            # Read and validate every source first. No DB write lock while extracting local files.
            prepared, total = [], 0
            for relative in dict.fromkeys(paths):
                snapshot = files.get(relative)
                if not snapshot or snapshot.get('status') not in ('ready', 'duplicate'):
                    raise ValueError('스캔에서 허용된 자료만 가져올 수 있어요. 목록을 다시 확인하세요.')
                source_folder = snapshot['folder'] if roots else folder
                source_path = snapshot['source_path'] if roots else relative
                if roots and source_folder not in roots:
                    raise ValueError('스캔한 자료의 원본 위치를 확인할 수 없어요.')
                raw = importers.read_scanned_bytes(source_folder, source_path, snapshot,
                    check_identity=bool(snapshot.get('file_identity')))
                total += len(raw)
                if total > importers.DOCUMENT_BATCH_BYTES:
                    raise ValueError('한 번에 가져오는 원본은 합계 80MB 이하로 선택하세요.')
                digest = importers.sha(raw)
                try:
                    body = importers.extract_document(source_path, raw)
                except ValueError as exc:
                    # A mixed batch stays atomic, but Codex needs the source name to
                    # explain the failure and retry the readable files without guessing.
                    raise ValueError(f'{source_path}: {exc}') from None
                prepared.append(dict(id=uuid.uuid4().hex, text=body, sha256=digest, scope=scope, status='active',
                    kind='reference', source_type='user_document', doc_type=importers.classify(source_path, body),
                    source=dict(folder=source_folder, path=source_path, sha256=digest), created_at=now(), updated_at=now(),
                    limitations='사용자가 선택한 범위로 보관한 참고자료 원문입니다. 개인 사실이나 본인 성과로 확인된 자료가 아닙니다.'))
            # RLock alone cannot serialize GUI and MCP processes. Recheck scope, versions and scan
            # under one SQLite writer transaction, after extraction and before saving any record.
            with self.store.db:
                self.store.db.execute('BEGIN IMMEDIATE')
                current = self.import_state()
                if (current.get('scan_id') != scanned.get('scan_id') or current.get('folder') != folder
                        or (current.get('roots') or {}) != roots):
                    raise ValueError('폴더 목록이 바뀌었습니다. 다시 스캔한 scan_id로 가져오세요.')
                result, active_hashes = self._save_documents(prepared)
                updated_files = [dict(item,status='duplicate',reason='이미 원문으로 저장한 자료예요.')
                    if item.get('sha256') in active_hashes else item for item in current.get('files',[])]
                current.update(read=result['saved'],files=updated_files,error='',updated_at=now())
                self.store.db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
                    ('settings','import',json.dumps(current,ensure_ascii=False)))
            return result

    def _save_documents(self, prepared):
        """Save validated sources inside the caller's SQLite writer transaction."""
        documents = self.store.list('career_documents')

        def active_hashes():
            result = {}
            for doc in documents:
                if doc.get('status') != 'active' or not doc.get('sha256'):
                    continue
                digest = doc['sha256']
                if digest not in result or doc.get('scope') == 'personal':
                    result[digest] = doc
            return result

        saved, already = [], []
        existing = active_hashes()
        for row in prepared:
            source, digest, requested_scope = row['source'], row['sha256'], row['scope']
            versions = [doc for doc in documents if doc.get('source', {}).get('folder') == source['folder']
                        and doc.get('source', {}).get('path') == source['path']]
            prior = next((doc for doc in versions if doc.get('status') == 'active'), None)
            # Even a superseded private original keeps its boundary on re-import.
            if any(doc.get('scope') == 'personal' for doc in versions) or any(
                    doc.get('scope') == 'personal' and doc.get('sha256') == digest for doc in documents):
                row['scope'] = 'personal'
            duplicates = [doc for doc in documents if doc.get('status') == 'active' and doc.get('sha256') == digest]
            tightening = row['scope'] == 'personal' and any(doc.get('scope') != 'personal' for doc in duplicates)
            if not tightening and digest in existing and (not prior or prior.get('sha256') == digest
                    or (requested_scope == 'shared' and existing[digest].get('scope') == 'personal')):
                # Deduplication still accepts a new version at this source path.
                # Retire its previous bytes without widening or rewriting the
                # existing private original returned by the duplicate receipt.
                for doc in versions:
                    if doc.get('status') == 'active' and doc.get('sha256') != digest:
                        doc.update(status='superseded', superseded_by=existing[digest]['id'], updated_at=now())
                        self.store.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?',
                            (json.dumps(doc, ensure_ascii=False), 'career_documents', doc['id']))
                already.append(existing[digest]['id'])
                existing = active_hashes()
                continue
            replaced = [doc for doc in documents if doc.get('status') == 'active' and
                        ((tightening and doc.get('sha256') == digest) or doc in versions)]
            if replaced:
                row['supersedes'] = (prior or replaced[0])['id']
                row['supersedes_ids'] = [doc['id'] for doc in replaced]
                for doc in replaced:
                    doc.update(status='superseded', superseded_by=row['id'], updated_at=now())
                    self.store.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?',
                        (json.dumps(doc, ensure_ascii=False), 'career_documents', doc['id']))
            self.store.db.execute('INSERT INTO records VALUES(?,?,?)',
                ('career_documents', row['id'], json.dumps(row, ensure_ascii=False)))
            documents.insert(0, row)
            existing = active_hashes()
            saved.append(row)
        actual_scopes = {row['scope'] for row in saved}
        actual_scopes.update(row['scope'] for row in existing.values() if row['id'] in already)
        if actual_scopes == {'personal'}:
            note = '원문을 개인 보관용으로 저장했습니다. 지원서와 면접의 기본 근거에서 제외됩니다.'
        elif actual_scopes == {'shared'}:
            note = '원문을 취업용 참고자료로 저장했습니다. 사실 등록과 작성은 Codex에서 검토 후 요청하세요.'
        else:
            note = '각 원문의 실제 사용 범위를 유지해 저장했습니다. personal 자료는 지원서와 면접의 기본 근거에서 제외됩니다.'
        return {'saved': len(saved), 'already': len(already),
                'documents': [{k: row[k] for k in ('id', 'scope', 'source', 'sha256')} for row in saved],
                'already_documents': [{k: existing[digest][k] for k in ('id', 'scope', 'source', 'sha256')}
                                      for digest in dict.fromkeys(row['sha256'] for row in prepared)
                                      if existing[digest]['id'] in already], 'note': note}, set(existing)

    def import_text(self, data):
        """Keep direct input verbatim as a reference, with an atomic retry receipt."""
        from interviews import Interviews
        if not isinstance(data, dict):
            raise ValueError('JSON object required')
        body, title, scope = data.get('text'), data.get('title', ''), data.get('scope')
        if not isinstance(body, str) or not body.strip() or len(body) > 200000:
            raise ValueError('text는 비어 있지 않은 200000자 이하 원문이어야 합니다.')
        if not isinstance(title, str) or len(title) > 200:
            raise ValueError('title은 200자 이하 텍스트여야 합니다.')
        if scope not in ('shared', 'personal'):
            raise ValueError('자료 사용 범위를 명시해 주세요: shared 또는 personal.')
        request_id = data.get('request_id')
        if (not isinstance(request_id, str) or not 1 <= len(request_id) <= 200
                or not request_id.strip() or any(ord(c) < 32 or ord(c) == 127 for c in request_id)):
            raise ValueError('request_id는 비어 있지 않은 200자 이하 문자열이어야 합니다.')
        if importers.SENSITIVE_TEXT.search(body) or importers.SENSITIVE_TEXT.search(title):
            raise ValueError('원문에 민감한 식별정보가 있어 가져오지 않았어요.')
        request_id = request_id.strip()
        digest = importers.sha(body.encode('utf-8'))
        domain = Interviews(self.store)
        with self.store.write_transaction() as db:
            replay, payload_hash = domain._check_idempotent(db, 'material_text_import', request_id,
                                                           dict(text=body, title=title, scope=scope))
            if replay:
                payload_hash.pop('replay', None)
                return payload_hash
            # Titles are display metadata, never implicit correction targets.
            source = dict(type='direct_text', folder='text://materials',
                          path='request:' + request_id,
                          title=title or '직접 입력한 자료', sha256=digest)
            row = dict(id=uuid.uuid4().hex, text=body, title=source['title'], sha256=digest,
                       scope=scope, status='active', kind='reference', source_type='user_document',
                       doc_type=importers.classify(title, body), source=source, created_at=now(), updated_at=now(),
                       limitations='사용자가 선택한 범위로 보관한 참고자료 원문입니다. 개인 사실이나 본인 성과로 확인된 자료가 아닙니다.')
            result, _ = self._save_documents([row])
            result.update(already_present=bool(result['already']), characters=len(body),
                          document_ids=[doc['id'] for doc in result['documents'] + result['already_documents']])
            domain._record_mutation(db, 'material_text_import', request_id, payload_hash, result)
            return result


    def summary(self):
        # Project metadata in SQLite; a polling web page must not deserialize all raw documents.
        with self.store.lock:
            rows = self.store.db.execute("""SELECT id, json_extract(data,'$.scope'),
                json_extract(data,'$.status'), json_extract(data,'$.doc_type'),
                json_extract(data,'$.source'), json_extract(data,'$.sha256'),
                json_extract(data,'$.supersedes'), length(COALESCE(json_extract(data,'$.text'),'')), json_extract(data,'$.title')
                FROM records WHERE kind='career_documents' ORDER BY rowid DESC""").fetchall()
        documents = [dict(zip(('id','scope','status','doc_type','source','sha256','supersedes','length','title'), row)) for row in rows]
        for doc in documents:
            doc['source'] = json.loads(doc['source']) if doc['source'] else {}
        active = [r for r in documents if r.get('status') == 'active']
        return {'documents': documents, 'counts': {'active': len(active),
                'shared': sum(r.get('scope') == 'shared' for r in active),
                'personal': sum(r.get('scope') == 'personal' for r in active),
                'superseded': sum(r.get('status') == 'superseded' for r in documents)},
                'structure': {'documents': '선택한 원문·출처·해시·사용 범위·이전 버전',
                              'memories': '확인한 이력·경험·목표·선호와 정정 연결',
                              'applications': '문항별 답변·근거 연결·초안·제출본',
                              'interviews': '지원서 기준 면접 준비 자료'},
                'note': '가져온 문서는 참고 원문이며 확인된 개인 사실이 아닙니다. 개인 범위 원문은 지원서에 자동 사용하지 않습니다.'}

    def has_shared_material(self):
        with self.store.lock:
            return self.store.db.execute("""SELECT 1 FROM records WHERE kind='career_documents'
                AND json_extract(data,'$.status')='active' AND json_extract(data,'$.scope')='shared'
                AND length(trim(COALESCE(json_extract(data,'$.text'),'')))>0 LIMIT 1""").fetchone() is not None

    def read(self, document_id, chunk_index=0, include_personal=False):
        row = self.store.get('career_documents', document_id)
        if row.get('scope') != 'shared' and not include_personal:
            raise ValueError('개인 자료는 명시적으로 요청한 경우에만 include_personal=true로 읽습니다.')
        from interviews import chunk_text
        chunks = chunk_text(row.get('text') or '')
        if not isinstance(chunk_index, int) or isinstance(chunk_index,bool) or not 0 <= chunk_index < len(chunks):
            raise ValueError('원문 조각 번호가 잘못됐습니다.')
        return {**{k: row.get(k) for k in ('id','scope','status','source','sha256','supersedes','limitations')},
                'chunk_index': chunk_index, 'chunk_count': len(chunks), 'text': chunks[chunk_index]}

    def call(self, action, **args):
        if action in ('status','list'): return self.summary()
        if action == 'read': return self.read(args['document_id'], args.get('chunk_index',0), args.get('include_personal',False))
        if action == 'scan':
            return self.scan_import_folder(args['folder'])
        if action == 'import':
            with self.store.lock:
                state = self.import_state()
                if not args.get('scan_id') or state.get('scan_id') != args['scan_id']:
                    raise ValueError('폴더 목록이 바뀌었습니다. 다시 스캔한 scan_id로 가져오세요.')
                return self.import_documents({'paths':args['paths'], 'scope':args['scope'], 'scan_id':args['scan_id']})
        if action == 'profile':
            fields = args.get('fields')
            allowed = {'name','role','location','preferences','resume','status','dealbreakers','culture','energizing','draining'}
            if not isinstance(fields,dict) or not fields or set(fields) - allowed:
                raise ValueError('사용자가 알려준 기본 정보 필드만 저장합니다.')
            if any(not isinstance(v,str) or len(v)>200000 for v in fields.values()):
                raise ValueError('기본 정보는 텍스트만 저장합니다.')
            self.store.save_profile(fields)
            return {'profile': self.store.profile(), 'saved': True}
        raise ValueError('Unknown materials action')
