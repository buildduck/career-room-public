"""Small transactional SQLite store; one connection guarded across worker threads."""
import json
import hashlib
import re
import unicodedata
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager, closing, suppress
from update_guard import RuntimeLease, file_lock, registry, active_leases


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return uuid.uuid4().hex


class AfterCommitError(RuntimeError):
    """The DB is committed; only follow-up callbacks failed. Never retry the write."""
    committed = True

    def __init__(self, errors):
        self.errors = tuple(errors)
        super().__init__('자료 저장은 완료됐지만 후속 작업 일부가 실패했습니다.')


class Store:
    def __init__(self, directory, recover=True, create=True):
        directory = Path(directory)
        self.directory = directory
        if create:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self._after_commit_callbacks = None
        database = directory / 'career.sqlite3'
        if not create and (database.is_symlink() or not database.is_file()):
            raise ValueError('연결된 자료 DB를 찾을 수 없습니다. 원래 자료 경로를 복구하세요. 빈 DB는 만들지 않습니다.')
        if not create:
            # Reject an unrelated/empty/missing store without creating lock folders,
            # SQLite sidecars or a replacement DB at the broken location.
            try:
                with closing(sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True)) as probe:
                    valid=probe.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='records'").fetchone()
                if not valid: raise ValueError('연결된 DB가 커리어룸 자료 저장소가 아닙니다.')
            except sqlite3.Error as exc:
                raise ValueError(f'자료 저장소 연결을 확인하지 못했습니다. 기존 자료는 변경하지 않았습니다. SQLite {getattr(exc, "sqlite_errorname", type(exc).__name__)}: {exc}') from exc
        from release_info import installation_root
        self.runtime_lease = RuntimeLease(directory,installation_root())
        self.db = None
        try:
            target = database if create else database.resolve().as_uri() + '?mode=rw'
            self.db = sqlite3.connect(target, uri=not create, check_same_thread=False)
            if not create and not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='records'").fetchone():
                raise ValueError('연결된 DB가 커리어룸 자료 저장소가 아닙니다.')
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('PRAGMA busy_timeout = 5000')
            self.db.create_function('content_sha',1,lambda text:hashlib.sha256((text or '').encode()).hexdigest(),deterministic=True)
            self.db.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id))')
            self.db.commit()
            # A second GUI/MCP reader is not a restart of the first process.
            # Keep peer work intact; only an otherwise idle store may recover
            # genuinely interrupted records. New leases use this same gate.
            with file_lock(registry(directory)/'registry.lock',timeout=5), self.lock, self.db:
                self.recovery_permitted = not any(identifier != self.runtime_lease.identifier for identifier in active_leases(directory))
                for kind in (('tasks', 'applications', 'conversations') if recover and self.recovery_permitted else ()):
                    for row in self.list(kind):
                        if row.get('status') in ('queued', 'running'):
                            self.update(kind, row['id'], status='error', error='Interrupted by server restart')
                        if kind == 'conversations' and row.get('memory_status') in (None, 'pending'):
                            self.update(kind, row['id'], memory_status='error', memory_error='미처리 대화입니다. 기억 처리 재시도로 이어갈 수 있습니다.')
        except BaseException:
            # A failed constructor has no owner to close it; retain its original error.
            if self.db is not None:
                with suppress(BaseException):
                    self.db.close()
            with suppress(BaseException):
                self.runtime_lease.close()
            raise

    def list(self, kind):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute('SELECT data FROM records WHERE kind=? ORDER BY rowid DESC', (kind,))]

    def snapshot(self, kinds):
        """Read related collections from one SQLite statement snapshot, including other processes."""
        kinds=tuple(kinds)
        result={kind:[] for kind in kinds}
        if not kinds:return result
        placeholders=','.join('?' for _ in kinds)
        with self.lock:
            # Finish the read before serialization; do not hold a write lock while building the ZIP.
            raw=self.db.execute(f'SELECT kind,data FROM records WHERE kind IN ({placeholders}) ORDER BY rowid DESC',kinds).fetchall()
        for kind,data in raw:result[kind].append(json.loads(data))
        return result

    def get(self, kind, identifier):
        with self.lock:
            row = self.db.execute('SELECT data FROM records WHERE kind=? AND id=?', (kind, identifier)).fetchone()
            if not row:
                raise KeyError(identifier)
            return json.loads(row[0])

    def put(self, kind, data):
        with self.write_transaction():
            self.db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
                            (kind, data['id'], json.dumps(data, ensure_ascii=False)))
        return data

    def create(self, collection, **fields):
        return self.put(collection, dict(fields, id=uid(), created_at=now(), updated_at=now()))

    def update(self, kind, identifier, **fields):
        with self.write_transaction():
            row = self.get(kind, identifier)
            row.update(fields, updated_at=now())
            self.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?',
                            (json.dumps(row, ensure_ascii=False), kind, identifier))
            return row

    @contextmanager
    def write_transaction(self):
        """Own the outer commit; nested failures roll back their savepoint and callbacks."""
        callbacks = []
        with self.lock:
            owner = not self.db.in_transaction
            if owner:
                self.db.execute('BEGIN IMMEDIATE')
                self._after_commit_callbacks = []
            savepoint = None if owner else 'store_' + uid()
            if savepoint:
                self.db.execute('SAVEPOINT ' + savepoint)
            checkpoint = len(self._after_commit_callbacks or ())
            try:
                yield self.db
                if owner:
                    self.db.commit()
                    callbacks = self._after_commit_callbacks
                else:
                    self.db.execute('RELEASE SAVEPOINT ' + savepoint)
            except BaseException:
                if owner:
                    with suppress(BaseException):
                        self.db.rollback()
                else:
                    with suppress(BaseException):
                        self.db.execute('ROLLBACK TO SAVEPOINT ' + savepoint)
                        self.db.execute('RELEASE SAVEPOINT ' + savepoint)
                if self._after_commit_callbacks is not None:
                    del self._after_commit_callbacks[checkpoint:]
                raise
            finally:
                if owner:
                    self._after_commit_callbacks = None
        # Callback errors occur outside both the DB transaction and its write lock.
        self._run_after_commit(callbacks)

    @staticmethod
    def _run_after_commit(callbacks):
        errors = []
        for callback in callbacks:
            try:
                callback()
            except BaseException as exc:
                errors.append(exc)
        if errors:
            raise AfterCommitError(errors) from None

    def after_commit(self, callback):
        """Defer to the owning write_transaction, or run now outside the write lock.

        Rollback discards callbacks. Failures raise AfterCommitError(committed=True,
        errors=...), after all callbacks run; they never roll back committed data.
        Use write_transaction(), not a raw sqlite connection, as the commit boundary.
        """
        if not callable(callback):
            raise TypeError('after_commit callback must be callable')
        with self.lock:
            if self.db.in_transaction:
                if self._after_commit_callbacks is None:
                    raise RuntimeError('after_commit requires Store.write_transaction()')
                self._after_commit_callbacks.append(callback)
                return
        self._run_after_commit([callback])

    def classify_practice(self, turn):
        """Use the same DB snapshot as capture/commit to enforce the practice boundary."""
        if str(turn.get('purpose','')).startswith('interview'):
            return turn
        native = turn.get('session_id', '')
        if turn.get('origin') != 'codex' or not native or native == 'unknown':
            return turn
        key = hashlib.sha256(native.encode()).hexdigest()[:32]
        row = self.db.execute('SELECT data FROM records WHERE kind=? AND id=?',
                              ('career_practice_bindings', key)).fetchone()
        binding = json.loads(row[0]) if row else {}
        def timestamp(value):
            try:
                parsed=datetime.fromisoformat(value)
                return parsed if parsed.tzinfo is not None else None
            except (TypeError,ValueError):
                return None
        arrived=timestamp(turn.get('captured_at') or turn.get('created_at'))
        periods=list(binding.get('periods',[]))
        if binding.get('active'):
            periods.append(dict(started_at=binding.get('started_at') or binding.get('updated_at'),
                                application_id=binding['application_id']))
        for period in reversed(periods):
            start=timestamp(period.get('started_at'))
            end=timestamp(period.get('ended_at'))
            if ((arrived is not None and (start is None or arrived >= start)
                 and (end is None or arrived <= end)) or
                    (arrived is None and binding.get('active') and not period.get('ended_at'))):
                return dict(turn,purpose='interview_practice',
                            practice_application_id=period['application_id'],memory_status='excluded')
        return turn

    def profile(self):
        try:
            return self.get('profile', 'current')
        except KeyError:
            return dict(name='', role='', location='', preferences='', resume='', revision=0)

    def save_profile(self, fields):
        with self.write_transaction():
            current = self.profile()
            row = dict(current, **fields)
            revisions = [current['revision']]
            revisions.extend(int(identifier) for (identifier,) in self.db.execute(
                'SELECT id FROM records WHERE kind=?', ('profile_revisions',))
                if identifier.isascii() and identifier.isdecimal())
            row.update(id='current', revision=max(revisions) + 1, updated_at=now())
            # Both rows belong to the same profile revision and owning transaction.
            for kind, identifier in [('profile', 'current'), ('profile_revisions', str(row['revision']))]:
                data = dict(row, id=identifier)
                self.db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
                                (kind, identifier, json.dumps(data, ensure_ascii=False)))
            return row

    def save_memory(self, fields):
        with self.write_transaction():
            previous = self.get('memories', fields['supersedes']) if fields.get('supersedes') else None
            if previous and previous.get('status') != 'active':
                raise ValueError('이미 정정된 기억입니다. 최신 기억을 선택해 주세요.')
            row = dict(fields, id=uid(), created_at=now(), updated_at=now(), status='active', origin='user')
            if previous and previous.get('source_document_id'):
                for key in ('source_document_id','source_sha256','source_text_sha256','source_chunk','source_quote','evidence','limitations'):
                    if key in previous: row[key] = previous[key]
                row['verification'] = 'user_corrected'
                # A correction is not permission to widen a private original.
                if previous.get('scope') == 'personal' and row.get('scope') == 'shared':
                    raise ValueError('개인 보관 원문에서 정리한 경험은 지원서 범위로 자동 확대할 수 없어요.')
            if previous:
                previous.update(status='superseded', superseded_by=row['id'], updated_at=now())
                self.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?',
                                (json.dumps(previous, ensure_ascii=False), 'memories', previous['id']))
            self.db.execute('INSERT INTO records VALUES(?,?,?)', ('memories', row['id'], json.dumps(row, ensure_ascii=False)))
            return row

    def memory_records(self, rows=None, *, _persisted=False):
        """Derived claims cease to be usable when their original is changed/revoked."""
        rows = self.list('memories') if rows is None else rows
        if _persisted:
            # Internal callers just decoded these persisted rows. Reuse their
            # links instead of parsing every large memory JSON twice in SQL.
            sources={r['source_document_id'] for r in rows if r.get('source_document_id')}
            sources.update(e['document_id'] for r in rows for e in r.get('evidence',[]) if e.get('document_id'))
            clause="id IN (SELECT value FROM json_each(?))"
            args=(json.dumps(sorted(sources)),)
        else:
            # Arbitrary supplied rows retain the original persisted-link gate;
            # a caller cannot introduce a different document by editing a row.
            selected=json.dumps([r['id'] for r in rows])
            clause="""(id IN (
                    SELECT json_extract(data,'$.source_document_id') FROM records WHERE kind='memories'
                        AND id IN (SELECT value FROM json_each(?)))
                    OR id IN (SELECT json_extract(e.value,'$.document_id') FROM records m,
                        json_each(m.data,'$.evidence') e WHERE m.kind='memories'
                        AND m.id IN (SELECT value FROM json_each(?))))"""
            args=(selected,selected)
        with self.lock:
            docs = {r[0]: r[1:] for r in self.db.execute("""SELECT id,json_extract(data,'$.status'),
                json_extract(data,'$.scope'),json_extract(data,'$.sha256'),content_sha(json_extract(data,'$.text')),
                json_extract(data,'$.doc_type'),json_extract(data,'$.source_type')
                FROM records WHERE kind='career_documents' AND """+clause,args)}
        for row in rows:
            # Repeated sources are independent links. Revoking a secondary source
            # must remove its quotation too, even when the primary remains valid.
            evidence=[]
            for item in row.get('evidence',[]):
                if not item.get('document_id'):
                    evidence.append(item)
                    continue
                source=docs.get(item['document_id'])
                if (source and source[0]=='active' and source[1] in ('shared','personal')
                        and (row.get('scope')=='personal' or source[1]=='shared')
                        and source[4]!='posting' and source[5] not in ('assistant','ai_generated','ai','interview_practice')
                        and item.get('sha256')==source[2]
                        and (not item.get('text_sha256') or item['text_sha256']==source[3])):
                    evidence.append(item)
            if 'evidence' in row: row['evidence']=evidence
            identifier = row.get('source_document_id')
            if not identifier: continue
            doc = docs.get(identifier)
            stale = (not doc or doc[0] != 'active' or doc[1] not in ('personal','shared')
                     or doc[4]=='posting' or doc[5] in ('assistant','ai_generated','ai','interview_practice')
                     or (row.get('scope')=='shared' and doc[1]!='shared')
                     or row.get('source_sha256') != doc[2] or
                     (row.get('source_text_sha256') and row['source_text_sha256'] != doc[3]))
            if stale:
                row.update(source_stale=True,source_note='원문이나 사용 범위가 바뀌어 자동 활용을 멈췄어요.')
                if row.get('status') == 'active': row['status']='source_stale'
        return rows

    def memory_page(self, query='', offset=0, limit=100, assignment='all', include_personal=None, record_id=None):
        """Read a bounded page; None scope preserves the legacy state snapshot."""
        if not isinstance(query,str) or len(query)>300 or type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=200:
            raise ValueError('기록 검색은 한 번에 1~200개씩 조회하세요.')
        if assignment not in ('all','unassigned') or (include_personal is not None and type(include_personal) is not bool):
            raise ValueError('기록 조회 범위를 확인해 주세요.')
        if record_id is not None and (not isinstance(record_id,str) or not record_id.strip() or len(record_id)>200):
            raise ValueError('조회할 기록 ID를 확인해 주세요.')
        with self.lock:
            # SQL performs metadata/content matching; only the chosen page is
            # decoded and accompanied by currently permitted source quotations.
            clause="m.kind='memories'";args=[]
            if include_personal is not None:
                clause+=" AND json_extract(m.data,'$.scope') IN " + ("('shared','personal')" if include_personal else "('shared')")
            if record_id is not None:
                clause+=' AND m.id=?';args.append(record_id)
            if query.strip():
                clause+=" AND instr(lower(m.data),lower(?))>0";args.append(query.strip())
            if assignment=='unassigned':
                # Stale sources and unusable memberships stay visible for review.
                # Match all three scopes; an invalid/private link cannot hide a
                # shared record. Goals/preferences never belong to this catalog.
                # Build eligible IDs once in SQLite, rather than rescanning all
                # links for each memory. No original/group JSON leaves the DB.
                clause+=""" AND (m.id IS NULL OR m.id NOT IN (
                    SELECT c.id FROM records l JOIN records c
                        ON c.kind='memories' AND c.id=json_extract(l.data,'$.claim_id')
                    JOIN records g
                        ON g.kind='representative_experiences' AND g.id=json_extract(l.data,'$.experience_id')
                    WHERE l.kind='experience_links' AND c.id IS NOT NULL
                    AND json_extract(l.data,'$.status')='active'
                    AND json_extract(g.data,'$.status') IN ('active','pending')
                    AND json_extract(g.data,'$.scope') IN ('shared','personal')
                    AND json_extract(g.data,'$.scope')=json_extract(c.data,'$.scope')
                    AND json_extract(l.data,'$.scope')=json_extract(c.data,'$.scope')
                    AND json_extract(c.data,'$.kind')='experience' AND json_extract(c.data,'$.status')='active'
                    AND coalesce(json_extract(c.data,'$.origin'),'') NOT IN ('ai','assistant','ai_generated','interview_practice')
                    AND coalesce(json_extract(c.data,'$.purpose'),'')!='interview_practice'"""
                if include_personal is False:
                    clause+=" AND json_extract(c.data,'$.scope')='shared'"
                if record_id is not None:
                    clause+=' AND c.id=?';args.append(record_id)
                clause+=""" AND (coalesce(json_extract(c.data,'$.source_document_id'),'')='' OR EXISTS (
                        SELECT 1 FROM records d WHERE d.kind='career_documents'
                        AND d.id=json_extract(c.data,'$.source_document_id')
                        AND json_extract(d.data,'$.status')='active'
                        AND json_extract(d.data,'$.scope') IN ('shared','personal')
                        AND (json_extract(c.data,'$.scope')='personal' OR json_extract(d.data,'$.scope')='shared')
                        AND coalesce(json_extract(d.data,'$.doc_type'),'')!='posting'
                        AND coalesce(json_extract(d.data,'$.source_type'),'') NOT IN ('assistant','ai_generated','ai','interview_practice')
                        AND json_extract(c.data,'$.source_sha256') IS json_extract(d.data,'$.sha256')
                        AND (coalesce(json_extract(c.data,'$.source_text_sha256'),'')=''
                            OR json_extract(c.data,'$.source_text_sha256')=content_sha(json_extract(d.data,'$.text')))))))"""
            # One read snapshot keeps counts, memberships, scope and provenance
            # consistent with peer writers, without committing a caller's writes.
            owner=not self.db.in_transaction
            if owner: self.db.execute('BEGIN')
            try:
                total=self.db.execute('SELECT count(*) FROM records m WHERE '+clause,args).fetchone()[0]
                data=self.db.execute('SELECT m.data FROM records m WHERE '+clause+
                    " ORDER BY json_extract(m.data,'$.updated_at') DESC,m.id LIMIT ? OFFSET ?",args+[limit,offset]).fetchall()
                rows=self.memory_records([json.loads(r[0]) for r in data])
            finally:
                if owner: self.db.rollback()
        return dict(memories=rows,total=total,offset=offset,limit=limit,has_more=offset+len(rows)<total)

    def active_memories(self, shared_only=False):
        return [m for m in self.memory_records() if m.get('status') == 'active'
                and (not shared_only or m.get('scope') == 'shared')]

    def retrieve_memories(self, query, shared_only=False, limit=60, budget=24000):
        """Bounded lexical recall; all active memories remain durably stored."""
        def tokens(value):
            value = unicodedata.normalize('NFKC', value).casefold()
            words = re.findall(r'[\w]+', value)
            return set(words) | {w[i:i+2] for w in words for i in range(len(w)-1)}
        query_tokens = tokens(query)
        rows = self.active_memories(shared_only)
        rows.sort(key=lambda m: (len(query_tokens & tokens(m['content'])), m.get('kind') in ('goal','preference'), m['created_at']), reverse=True)
        result = []
        for row in rows:
            size = len(json.dumps(row, ensure_ascii=False))
            if len(result) >= limit: break
            if size > budget: continue
            result.append(row); budget -= size
        return result

    def apply_extraction(self, conversation_id, candidates):
        """Validate first, then commit source links/corrections and processing receipt atomically."""
        if not isinstance(candidates, list) or len(candidates) > 20:
            raise ValueError('기억 추출 형식 또는 개수 오류')
        with self.write_transaction():
            turn = self.classify_practice(self.get('conversations', conversation_id))
            if str(turn.get('purpose', '')).startswith('interview'):
                raise ValueError('면접 연습 원문은 일반 기억으로 저장할 수 없습니다. 실제 경험 확인 도구를 사용하세요.')
            if turn.get('memory_status') == 'done': return turn.get('memory_ids', [])
            rows = {r['id']: r for r in self.list('memories')}
            changed, ids = {}, []
            def normalized(value):
                return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value)).casefold()
            for index, candidate in enumerate(candidates):
                if not isinstance(candidate, dict): raise ValueError('기억 항목 형식 오류')
                quote = candidate.get('source_quote')
                kind, scope = candidate.get('kind'), candidate.get('scope')
                if (not isinstance(quote, str) or not quote.strip() or len(quote)>4000
                    or quote not in turn['message'] or candidate.get('subject') != 'self'
                    or kind not in ('fact','experience','goal','preference','context')
                    or scope not in ('shared','personal')):
                    raise ValueError('사용자 원문·주체·기억 유형 검증 실패')
                # Canonical content is a verbatim claim, never an AI-created biography.
                quote = quote.strip()
                supersedes = candidate.get('supersedes', '')
                duplicate = candidate.get('duplicate_of', '')
                if not isinstance(supersedes,str) or not isinstance(duplicate,str) or (supersedes and duplicate):
                    raise ValueError('정정·중복 연결 오류')
                evidence = dict(conversation_id=conversation_id, source_quote=quote, created_at=turn['created_at'])
                previous = rows.get(supersedes or duplicate) if (supersedes or duplicate) else None
                if (supersedes or duplicate) and (not previous or previous.get('status') != 'active'):
                    raise ValueError('최신 기억과 충돌합니다. 기억 처리를 다시 시도해 주세요.')
                if previous and previous['created_at'] > turn['created_at']:
                    raise ValueError('과거 대화는 더 최근 기억을 변경할 수 없습니다. 현재 대화에서 정정해 주세요.')
                if not supersedes and not duplicate:
                    previous = next((r for r in rows.values() if r.get('status')=='active' and normalized(r['content'])==normalized(quote)), None)
                    duplicate = previous['id'] if previous else ''
                if duplicate:
                    row = dict(previous)
                    row['evidence'] = list(row.get('evidence', []))
                    if evidence not in row['evidence']: row['evidence'].append(evidence)
                    # A private boundary can tighten, but automatic duplication cannot widen it.
                    if scope == 'personal': row['scope'] = 'personal'
                    row['updated_at'] = now()
                else:
                    identifier = uuid.uuid5(uuid.NAMESPACE_URL, 'personal-memory:'+conversation_id+':'+str(index)).hex
                    if previous and previous.get('scope') == 'personal': scope = 'personal'
                    row = dict(id=identifier, content=quote, kind=kind, scope=scope, source='비서 대화 · 사용자 원문',
                               origin='conversation', subject='self', source_quote=quote, conversation_id=conversation_id,
                               evidence=[evidence], created_at=turn['created_at'], updated_at=now(), status='active', supersedes=supersedes)
                    if previous:
                        old = dict(previous, status='superseded', superseded_by=identifier, updated_at=now())
                        changed[old['id']] = rows[old['id']] = old
                changed[row['id']] = rows[row['id']] = row
                if row['id'] not in ids: ids.append(row['id'])
            for identifier, row in changed.items():
                self.db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
                                ('memories', identifier, json.dumps(row, ensure_ascii=False)))
            turn.update(memory_status='done', memory_ids=ids, memory_error='', updated_at=now(), memory_processed_at=now())
            self.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?',
                            (json.dumps(turn,ensure_ascii=False),'conversations',conversation_id))
            return ids

    def sync_jobs(self, source, jobs):
        with self.write_transaction():
            old = {j['external_id']: j for j in self.list('jobs') if j.get('source_id') == source['id']}
            for job in jobs:
                previous = old.pop(job['external_id'], None)
                row = dict(job, id=previous['id'] if previous else uid(), created_at=previous['created_at'] if previous else now(), updated_at=now(), fetched_at=now())
                # Keep the Codex fit review only while the posting content is unchanged.
                if previous and previous.get('ai') and all(previous.get(k) == job.get(k) for k in ('title', 'company', 'location', 'description', 'deadline')):
                    row['ai'] = previous['ai']
                self.db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data', ('jobs', row['id'], json.dumps(row, ensure_ascii=False)))
            for row in old.values():
                row.update(active=False, updated_at=now())
                self.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?', (json.dumps(row, ensure_ascii=False), 'jobs', row['id']))
        return len(jobs)

    def close(self):
        with self.lock:
            self.db.close()
            self.runtime_lease.close()
