"""Explicit, bounded import of local Codex user statements. No AI or network I/O."""
import hashlib
import json
import ntpath
import os
import posixpath
import re
import sqlite3
import stat
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from store import now


MAX_INVENTORY = 20000
MAX_SESSIONS = 5000
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_META_BYTES = 64 * 1024
MAX_LINES = 100000
MAX_TURNS = 4000
MAX_TEXT = 200000
MAX_CANDIDATES = 100
MAX_SECONDS = 10
LIMITATIONS = ('Codex의 과거 사용자 진술 원문입니다. 실제 완료, 본인 역할, 성과 또는 독립 증빙으로 '
               '확인한 내용이 아닙니다. 기억·프로필·대화를 자동 변경하지 않습니다.')
_ROOTS = ('sessions', 'archived_sessions')
_CONTROL_TAGS = ('in-app-browser-context', 'environment_context', 'INSTRUCTIONS', 'user_instructions',
                 'developer_instructions', 'subagent_instructions', 'subagent_notification',
                 'tool_callback', 'tool_result', 'tool_response', 'task-notification', 'turn_aborted',
                 'system-reminder', 'system_reminder', 'app-context', 'permissions',
                 'skills_instructions', 'collaboration_mode', 'local-command-caveat',
                 'command-name', 'command-args', 'command-message')


def _sha(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _cwd(value):
    # Pure string normalization: never inspect the original project filesystem.
    if not isinstance(value, str) or not value or len(value) > 4096 or '\x00' in value:
        raise ValueError('잘못된 프로젝트 메타데이터입니다.')
    if ntpath.splitdrive(value)[0]:
        if not ntpath.isabs(value):
            raise ValueError('프로젝트 경로는 절대 경로여야 합니다.')
        return ntpath.normpath(value)
    # cwd is metadata, including sessions copied from another OS. Host path rules
    # must not reject POSIX roots on Windows or rewrite them as drive-relative paths.
    if not posixpath.isabs(value):
        raise ValueError('프로젝트 경로는 절대 경로여야 합니다.')
    return posixpath.normpath(value)


def _subagent(source):
    raw = json.dumps(source, ensure_ascii=True).lower()
    return any(term in raw for term in ('subagent', 'thread_spawn', 'spawn_agent', 'agent_spawn'))


def _clock(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
        except (ValueError, OverflowError):
            return 0


def _identity(info):
    return [info.st_dev, info.st_ino]


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


class _Report:
    def __init__(self):
        self.warnings = []
        self.limited = False
        self.bytes = 0
        self.deadline = time.monotonic() + MAX_SECONDS

    def warn(self, message, limited=False):
        self.limited |= limited
        if message not in self.warnings:
            if len(self.warnings) < 99:
                self.warnings.append(message)
            elif len(self.warnings) == 99:
                self.warnings.append('warning_limit: 추가 오류·제한 경고는 생략했습니다.')
                self.limited = True

    def budget(self):
        if time.monotonic() > self.deadline:
            self.warn('time_limit: 작업 시간 한도에 도달했습니다. 범위를 나누어 다시 확인하세요.', True)
            return False
        if self.bytes >= MAX_TOTAL_BYTES:
            self.warn('total_bytes_limit: 전체 읽기 바이트 한도에 도달했습니다.', True)
            return False
        return True


class CodexHistory:
    def __init__(self, store, home=None):
        self.store = store
        # home exists solely for synthetic-fixture injection; call() exposes no path fields.
        self._home = Path(os.path.abspath(home if home is not None else
                          (os.environ.get('CODEX_HOME') or Path.home() / '.codex')))

    @staticmethod
    def limits():
        return dict(inventory_entries=MAX_INVENTORY, metadata_sessions=MAX_SESSIONS,
                    sessions_per_scan=50, file_bytes=MAX_FILE_BYTES, total_bytes=MAX_TOTAL_BYTES,
                    line_bytes=MAX_LINE_BYTES, metadata_line_bytes=MAX_META_BYTES,
                    lines_per_session=MAX_LINES, turns_per_session=MAX_TURNS,
                    message_characters=MAX_TEXT, candidates=MAX_CANDIDATES, preview_characters=500,
                    import_candidates=40, seconds=MAX_SECONDS, sqlite_timeout_seconds=0.25,
                    query_characters=200,
                    sqlite_snapshot='read-only immutable main database; uncheckpointed WAL is not read')

    def _checked(self, path, directory=False):
        path = Path(path)
        for part in (*reversed(path.parents), path):
            info = part.lstat()
            if _linked(info):
                raise ValueError('symlink/reparse: 링크 경로를 읽을 수 없습니다.')
            if part != path and not stat.S_ISDIR(info.st_mode):
                raise ValueError('경로의 상위 폴더가 변경됐습니다.')
        if directory and not stat.S_ISDIR(info.st_mode):
            raise ValueError('폴더가 아닙니다.')
        if not directory and not stat.S_ISREG(info.st_mode):
            raise ValueError('일반 파일이 아닙니다.')
        return info

    @contextmanager
    def _open(self, path):
        """Reject parent links too; openat/no-follow closes parent-swap races on POSIX."""
        before = self._checked(path)
        descriptors = []
        try:
            flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
            if os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW'):
                parts = Path(path).parts
                fd = os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                descriptors.append(fd)
                for name in parts[1:-1]:
                    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    descriptors.append(fd)
                    if _linked(os.fstat(fd)):
                        raise ValueError('symlink/reparse: 상위 링크를 읽을 수 없습니다.')
                fd = os.open(parts[-1], flags, dir_fd=fd)
            else:
                fd = os.open(path, flags)
            descriptors.append(fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or _linked(info) or _identity(info) != _identity(before):
                raise ValueError('원본 파일이 변경됐습니다.')
            self._checked(path)
            with os.fdopen(descriptors.pop(), 'rb') as stream:
                yield stream, info
        finally:
            for fd in reversed(descriptors):
                os.close(fd)

    def _locator(self, raw):
        if not isinstance(raw, str) or not raw or len(raw) > 8192 or '\x00' in raw:
            raise ValueError('잘못된 세션 경로입니다.')
        if '..' in Path(raw).parts or (os.name != 'nt' and ntpath.splitdrive(raw)[0]):
            raise ValueError('traversal: 허용하지 않는 세션 경로입니다.')
        path = Path(raw) if os.path.isabs(raw) else self._home / raw
        try:
            relative = path.relative_to(self._home)
        except ValueError:
            raise ValueError('outside_roots: 세션은 sessions/archived_sessions 안에 있어야 합니다.') from None
        if len(relative.parts) < 2 or relative.parts[0] not in _ROOTS or path.suffix != '.jsonl':
            raise ValueError('outside_roots: 허용하지 않는 세션 경로입니다.')
        self._checked(path)
        return str(relative)

    def _entries(self, root, report):
        """Capped directory enumeration; do not follow links or open unrelated files."""
        self._checked(root, directory=True)
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_INVENTORY or not report.budget():
                    report.warn('inventory_limit: 디렉터리 항목 수 또는 시간 한도에 도달했습니다.', True)
                    break
                yield entry

    def _metadata_rows(self, report):
        databases = []
        for entry in self._entries(self._home, report):
            match = re.fullmatch(r'state_([0-9]+)\.sqlite', entry.name)
            if match:
                try:
                    info = self._checked(Path(entry.path))
                    databases.append((int(match[1]), info.st_mtime_ns, Path(entry.path)))
                except (OSError, ValueError) as exc:
                    report.warn(f'metadata_path: {entry.name}: {exc}', True)
        if not databases:
            return None
        database = max(databases)[2]
        try:
            before = self._checked(database)
            # immutable avoids SQLite creating -shm/-wal files in the user's history.
            if Path(str(database) + '-wal').exists():
                report.warn('sqlite_wal: 미체크포인트 WAL은 읽지 않습니다. 최근 세션이 목록에서 빠질 수 있습니다.', True)
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro&immutable=1', uri=True, timeout=0.25)) as db:
                db.set_progress_handler(lambda: int(time.monotonic() > report.deadline), 1000)
                columns = {row[1] for row in db.execute('PRAGMA table_info(threads)')}
                if not {'id', 'cwd', 'rollout_path'} <= columns:
                    raise ValueError('threads의 id/cwd/rollout_path 열을 찾을 수 없습니다.')
                optional = ('title', 'updated_at', 'archived', 'source')
                missing = [name for name in optional if name not in columns]
                if missing:
                    report.warn('metadata_columns: 사용할 수 없는 열: ' + ', '.join(missing))
                names = ('id', 'cwd', 'rollout_path') + optional
                caps = dict(id=257, cwd=4097, rollout_path=8193, title=201, updated_at=101,
                            archived=10, source=8193)
                fields = ','.join(f'substr("{name}",1,{caps[name]})' if name in columns else 'NULL'
                                  for name in names)
                order = 'ORDER BY updated_at DESC' if 'updated_at' in columns else ''
                raw = db.execute(f'SELECT {fields} FROM threads {order} LIMIT ?', (MAX_SESSIONS + 1,)).fetchall()
            after = self._checked(database)
            if (_identity(before), before.st_size, before.st_mtime_ns) != (_identity(after), after.st_size, after.st_mtime_ns):
                raise ValueError('메타데이터 DB가 조회 중 변경됐습니다.')
            if len(raw) > MAX_SESSIONS:
                report.warn('metadata_limit: 세션 메타데이터 개수 한도에 도달했습니다.', True)
            return [dict(zip(names, row)) for row in raw[:MAX_SESSIONS]]
        except (OSError, ValueError, sqlite3.Error) as exc:
            report.warn(f'metadata_error: {database.name}: {exc}; 제한된 메타데이터 파일 목록으로 대체합니다.', True)
            return None

    def _first_meta(self, stream, report):
        raw = stream.readline(min(MAX_META_BYTES + 1, MAX_TOTAL_BYTES - report.bytes + 1))
        report.bytes += len(raw)
        if len(raw) > MAX_META_BYTES or report.bytes > MAX_TOTAL_BYTES:
            raise ValueError('metadata_line_limit: 첫 session_meta 줄이 한도를 초과합니다.')
        try:
            row = json.loads(raw)
            payload = row['payload']
            if row.get('type') != 'session_meta' or not isinstance(payload, dict):
                raise ValueError()
        except (ValueError, KeyError, TypeError, UnicodeError):
            raise ValueError('session_meta: 첫 줄의 세션 메타데이터를 확인할 수 없습니다.') from None
        if _subagent(payload.get('source')) or payload.get('parent_thread_id'):
            raise ValueError('subagent: 하위 에이전트 세션은 제외합니다.')
        return payload, _sha(raw)

    def _fallback_rows(self, report):
        report.warn('fallback: session_index 제목과 JSONL 첫 session_meta 줄만 읽는 제한된 목록입니다.')
        titles = {}
        index = self._home / 'session_index.jsonl'
        if index.exists() or index.is_symlink():
            try:
                with self._open(index) as (stream, _):
                    for number in range(MAX_SESSIONS + 1):
                        if not report.budget():
                            break
                        raw = stream.readline(MAX_META_BYTES + 1)
                        report.bytes += len(raw)
                        if not raw:
                            break
                        if number == MAX_SESSIONS or len(raw) > MAX_META_BYTES:
                            report.warn('index_limit: session_index의 줄 수/크기 한도에 도달했습니다.', True)
                            break
                        try:
                            item = json.loads(raw)
                            sid = item.get('id')
                            if isinstance(sid, str) and len(sid) <= 256:
                                titles[sid] = str(item.get('thread_name') or item.get('title') or '')[:200]
                        except (ValueError, AttributeError, UnicodeError):
                            report.warn('index_error: 잘못된 session_index JSON 줄을 제외했습니다.', True)
            except (OSError, ValueError) as exc:
                report.warn(f'index_error: {exc}', True)
        rows, visited = [], 0
        for name in _ROOTS:
            root = self._home / name
            if not root.exists() and not root.is_symlink():
                continue
            stack = [root]
            while stack and report.budget():
                directory = stack.pop()
                try:
                    for entry in self._entries(directory, report):
                        visited += 1
                        if visited > MAX_INVENTORY or len(rows) >= MAX_SESSIONS:
                            report.warn('fallback_inventory_limit: 전체 폴더/세션 목록 한도에 도달했습니다.', True)
                            return rows
                        info = entry.stat(follow_symlinks=False)
                        if _linked(info):
                            report.warn('fallback_path: symlink/reparse 항목을 제외했습니다.', True)
                        elif stat.S_ISDIR(info.st_mode):
                            stack.append(Path(entry.path))
                        elif entry.name.endswith('.jsonl') and stat.S_ISREG(info.st_mode):
                            path = self._locator(entry.path)
                            try:
                                with self._open(self._home / path) as (stream, _):
                                    meta, _ = self._first_meta(stream, report)
                                sid = meta.get('id')
                                rows.append(dict(id=sid, cwd=meta.get('cwd'), rollout_path=path,
                                                 title=titles.get(sid, ''), updated_at=meta.get('timestamp', ''),
                                                 source=meta.get('source'), archived=name == 'archived_sessions'))
                            except (OSError, ValueError, TypeError) as exc:
                                report.warn(f'fallback_session: {path}: {exc}', True)
                except (OSError, ValueError) as exc:
                    report.warn(f'fallback_directory: {directory.name}: {exc}', True)
        return rows

    def projects(self):
        report = _Report()
        roster = {}
        available = False
        try:
            self._checked(self._home, directory=True)
            available = True
            rows = self._metadata_rows(report)
            if rows is None:
                rows = self._fallback_rows(report)
            seen = set()
            for row in rows:
                if not report.budget():
                    break
                try:
                    if _subagent(row.get('source')):
                        report.warn('subagent_excluded: 하위 에이전트 메타데이터를 제외했습니다.')
                        continue
                    sid = row.get('id')
                    if not isinstance(sid, str) or not sid or len(sid) > 256:
                        raise ValueError('세션 ID 형식 오류')
                    project = _cwd(row.get('cwd'))
                    path = self._locator(row.get('rollout_path'))
                    if sid in seen:
                        report.warn('duplicate_session: 중복 세션 ID를 제외했습니다.', True)
                        continue
                    seen.add(sid)
                    pid = _sha(project)
                    session = dict(session_id=sid, project=project, path=path,
                                   title=str(row.get('title') or 'Codex 사용자 메시지')[:200],
                                   timestamp=str(row.get('updated_at') or '')[:100])
                    roster.setdefault(pid, dict(project=project, sessions=[]))['sessions'].append(session)
                except (OSError, ValueError) as exc:
                    report.warn(f'metadata_session: {exc}', True)
        except (OSError, ValueError) as exc:
            report.warn(f'history_unavailable: {exc}', True)
        projects = []
        for pid, row in roster.items():
            row['sessions'].sort(key=lambda s: (_clock(s['timestamp']), s['session_id']), reverse=True)
            projects.append(dict(project_id=pid, project=row['project'],
                                 label=ntpath.basename(row['project'].rstrip('/\\')) or row['project'],
                                 sessions=len(row['sessions']), last_updated=row['sessions'][0]['timestamp']))
        projects.sort(key=lambda p: (_clock(p['last_updated']), p['project_id']), reverse=True)
        self.store.put('settings', dict(id='codex_history_projects', home_hash=_sha(str(self._home)),
                                       projects=roster, updated_at=now()))
        return dict(available=available, projects=projects, warnings=report.warnings, limits=self.limits())

    @staticmethod
    def _text(row):
        payload = row.get('payload')
        if not isinstance(payload, dict):
            return None, None
        if row.get('type') == 'event_msg' and payload.get('type') == 'user_message':
            text = payload.get('message')
            return ('event', text) if isinstance(text, str) else ('event', None)
        if (row.get('type') != 'response_item' or payload.get('type') != 'message'
                or payload.get('role') != 'user'):
            return None, None
        content = payload.get('content')
        if not isinstance(content, list):
            return 'response', None
        key = 'internal_chat_message_metadata_passthrough'
        metadata = payload.get(key, row.get(key))
        kinds = None
        if key in payload or key in row:
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except ValueError:
                    return 'response', None
            kinds = metadata.get('content_item_kinds') if isinstance(metadata, dict) else None
            if not isinstance(kinds, list) or len(kinds) != len(content) or not all(isinstance(k, str) for k in kinds):
                return 'response', None
        parts = []
        for index, part in enumerate(content):
            if kinds is not None and not kinds[index].startswith('user.'):
                continue
            if isinstance(part, dict) and part.get('type') in ('input_text', 'text') and isinstance(part.get('text'), str):
                parts.append(part['text'])
        return 'response', '\n'.join(parts)

    @staticmethod
    def _clean(text):
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            return ''
        if re.match(r'^\s*#\s*AGENTS\.md instructions for', text, re.I) and not re.search(r'</INSTRUCTIONS\s*>', text, re.I):
            return ''
        pattern = r'<(/?)(' + '|'.join(map(re.escape, _CONTROL_TAGS)) + r')\b[^>]*>'
        pieces, stack, offset = [], [], 0
        for match in re.finditer(pattern, text, re.I):
            if not stack:
                pieces.append(text[offset:match.start()])
            name = match[2].lower()
            if match[1]:
                if name in stack:
                    del stack[len(stack) - 1 - stack[::-1].index(name):]
            elif not match[0].endswith('/>'):
                stack.append(name)
            offset = match.end()
        if not stack:
            pieces.append(text[offset:])
        text = ''.join(pieces)
        text = re.sub(r'^\s*#\s*AGENTS\.md instructions for[^\n]*(?:\n|$)', '', text, flags=re.I)
        text = text.strip()
        if re.match(r'^(?:You are (?:an? )?[^\n.]*subagent\b|Bounded implementation authorized by root AGENTS|'
                    r'\[?(?:tool callback|subagent instructions|agent task)\b|'
                    r'(?:Chunk ID:|Original token count:|Process exited with code)|'
                    r'The user interrupted the previous turn)', text, re.I):
            return ''
        return text

    @staticmethod
    def _mirror_hash(row):
        """Hash the whole input envelope for mirror matching, never for import."""
        payload = row.get('payload', {})
        if row.get('type') == 'event_msg':
            text = payload.get('message', '')
        else:
            content = payload.get('content', [])
            if not isinstance(content, list):
                return ''
            text = '\n'.join(part['text'] for part in content if isinstance(part, dict)
                             and part.get('type') in ('input_text', 'text') and isinstance(part.get('text'), str))
        return _sha(text) if isinstance(text, str) else ''

    def _parse(self, session, report, query):
        path = self._home / session['path']
        messages, excluded = [], 0
        self._locator(session['path'])
        with self._open(path) as (stream, info):
            if info.st_size > MAX_FILE_BYTES:
                raise ValueError('file_bytes_limit: 세션 파일이 64MB 한도를 초과합니다.')
            meta, meta_hash = self._first_meta(stream, report)
            if meta.get('id') != session['session_id'] or _cwd(meta.get('cwd')) != session['project']:
                raise ValueError('session_metadata_changed: 세션 ID/프로젝트가 목록과 다릅니다.')
            current_turn, pending = '', []
            for number in range(2, MAX_LINES + 2):
                if not report.budget():
                    break
                offset = stream.tell()
                remaining = MAX_TOTAL_BYTES - report.bytes
                raw = stream.readline(min(MAX_LINE_BYTES + 1, remaining + 1))
                report.bytes += len(raw)
                if not raw:
                    break
                if (number > MAX_LINES or len(raw) > MAX_LINE_BYTES or report.bytes > MAX_TOTAL_BYTES
                        or offset + len(raw) > MAX_FILE_BYTES):
                    report.warn('session_line_limit: 세션 줄 수/줄 크기/전체 바이트 한도에 도달했습니다.', True)
                    break
                try:
                    row = json.loads(raw)
                    if not isinstance(row, dict):
                        raise ValueError()
                except (ValueError, UnicodeError):
                    report.warn('jsonl_error: 잘못된 세션 JSON 줄을 제외했습니다.', True)
                    excluded += 1
                    continue
                payload = row.get('payload') if isinstance(row.get('payload'), dict) else {}
                if row.get('type') == 'turn_context' or (row.get('type') == 'event_msg' and payload.get('type') == 'task_started'):
                    next_turn = str(payload.get('turn_id') or payload.get('id') or f'offset:{offset}')[:256]
                    if next_turn != current_turn:
                        pending = [i for i in pending if messages[i]['turn']]
                    current_turn = next_turn
                source_type, raw_text = self._text(row)
                if source_type is None:
                    if payload.get('role') or payload.get('type') in ('agent_message', 'task_complete'):
                        # Explicit turn IDs can pair mirrors even across assistant/control events.
                        pending = [i for i in pending if messages[i]['turn']]
                        if payload.get('type') == 'task_complete':
                            current_turn = ''
                        excluded += 1
                    continue
                text = self._clean(raw_text)
                if isinstance(raw_text, str) and len(raw_text) > MAX_TEXT:
                    report.warn('message_limit: 메시지 문자 수 한도를 초과한 사용자 입력을 제외했습니다.', True)
                elif raw_text is None:
                    report.warn('message_format: 사용자 메시지/부분 메타데이터 형식을 확인할 수 없어 제외했습니다.', True)
                turn = str(payload.get('turn_id') or current_turn)[:256]
                item = dict(session, offset=offset, line=number, byte_length=len(raw),
                            record_sha256=_sha(raw), sha256=_sha(text), length=len(text), preview=text[:500],
                            session_meta_sha256=meta_hash, file_identity=_identity(info),
                            mirror_sha256=self._mirror_hash(row),
                            turn=turn, message_type=source_type,
                            timestamp=str(row.get('timestamp') or meta.get('timestamp') or session['timestamp'])[:100],
                            match=bool(text) and (not query or query.casefold() in text.casefold()))
                # Pair one event with one response. Counts, rather than a set of text hashes,
                # preserve repeated identical user turns. A rejected response still suppresses its event.
                opposite = [i for i in pending if messages[i]['message_type'] != source_type
                            and messages[i]['turn'] == turn]
                pair = next((i for i in opposite if messages[i]['sha256'] == item['sha256']
                             or messages[i]['mirror_sha256'] == item['mirror_sha256']), None)
                if pair is None and opposite and turn:
                    pair = opposite[0]
                if pair is not None:
                    if source_type == 'response':
                        messages[pair] = item
                    pending.remove(pair)
                    excluded += 1
                else:
                    pending.append(len(messages))
                    messages.append(item)
                if len(messages) >= MAX_TURNS:
                    report.warn('turn_limit: 세션 사용자 입력 개수 한도에 도달했습니다.', True)
                    break
        return messages, excluded

    def _setting(self, identifier):
        try:
            return self.store.get('settings', identifier)
        except KeyError:
            raise ValueError('먼저 프로젝트 목록/메시지를 명시적으로 조회하세요.') from None

    def scan(self, project_id, query='', limit=30):
        if (not isinstance(project_id, str) or not re.fullmatch('[0-9a-f]{64}', project_id)
                or not isinstance(query, str) or len(query) > 200 or '\x00' in query
                or type(limit) is not int or not 1 <= limit <= 50):
            raise ValueError('프로젝트 ID, 검색어(200자 이하), 세션 limit(1~50)을 확인하세요.')
        listing = self._setting('codex_history_projects')
        if listing.get('home_hash') != _sha(str(self._home)) or project_id not in listing.get('projects', {}):
            raise ValueError('실제 목록에 있는 project_id만 선택할 수 있습니다.')
        sessions = listing['projects'][project_id]['sessions']
        report, candidates, descriptors, scanned, excluded = _Report(), [], [], 0, 0
        if len(sessions) > limit:
            report.warn('session_limit: 선택 프로젝트의 최근 limit개 세션만 확인합니다.', True)
        known = {doc.get('sha256') for doc in self.store.list('career_documents') if doc.get('status') == 'active'}
        for session in sessions[:limit]:
            if not report.budget():
                break
            scanned += 1
            try:
                messages, dropped = self._parse(session, report, query)
                excluded += dropped
                for message in messages:
                    if not message['match']:
                        excluded += 1
                        continue
                    if len(candidates) >= MAX_CANDIDATES:
                        report.warn('candidate_limit: 검색 결과는 최대 100개입니다. 검색어를 좁혀 주세요.', True)
                        break
                    identifier = _sha(session['session_id'] + '\0' + message['turn'] + '\0' +
                                      str(message['offset']) + '\0' + message['sha256'])
                    candidates.append(dict(id=identifier, title=session['title'], session_id=session['session_id'],
                                           project=session['project'], timestamp=message['timestamp'],
                                           preview=message['preview'], length=message['length'],
                                           source_type='codex_user_message',
                                           status='duplicate' if message['sha256'] in known else 'ready'))
                    known.add(message['sha256'])
                    descriptors.append({**{k: v for k, v in message.items() if k not in ('preview', 'match')}, 'id': identifier})
            except (OSError, ValueError) as exc:
                report.warn(f'session_error: {session["path"]}: {exc}', True)
        scan_id = uuid.uuid4().hex
        self.store.put('settings', dict(id='codex_history_scan', scan_id=scan_id, project_id=project_id,
                                       home_hash=_sha(str(self._home)), candidates=descriptors, updated_at=now()))
        return dict(scan_id=scan_id, candidates=candidates, scanned_sessions=scanned,
                    excluded_count=excluded, warnings=report.warnings, limited=report.limited)

    def _snapshot(self, scan_id):
        if not isinstance(scan_id, str) or not re.fullmatch('[0-9a-f]{32}', scan_id):
            raise ValueError('유효한 scan_id가 필요합니다.')
        snapshot = self._setting('codex_history_scan')
        if snapshot.get('scan_id') != scan_id or snapshot.get('home_hash') != _sha(str(self._home)):
            raise ValueError('stale_scan: 메시지 목록이 바뀌었습니다. 다시 조회하세요.')
        return snapshot

    def _reread(self, descriptor, report):
        if not report.budget():
            raise ValueError('읽기 시간/전체 바이트 한도를 초과합니다.')
        try:
            path = self._home / self._locator(descriptor['path'])
            with self._open(path) as (stream, info):
                if _identity(info) != descriptor['file_identity']:
                    raise ValueError('원본 파일이 교체됐습니다.')
                meta, meta_hash = self._first_meta(stream, report)
                if (meta_hash != descriptor['session_meta_sha256'] or meta.get('id') != descriptor['session_id']
                        or _cwd(meta.get('cwd')) != descriptor['project']):
                    raise ValueError('세션 메타데이터가 변경됐습니다.')
                offset, size = descriptor['offset'], descriptor['byte_length']
                if not (0 <= offset < MAX_FILE_BYTES and 0 < size <= MAX_LINE_BYTES):
                    raise ValueError('메시지 위치/크기가 잘못됐습니다.')
                stream.seek(offset)
                raw = stream.read(size)
                report.bytes += len(raw)
                if _sha(raw) != descriptor['record_sha256']:
                    raise ValueError('선택한 메시지가 변경됐거나 사라졌습니다.')
                row = json.loads(raw)
                message_type, raw_text = self._text(row)
                text = self._clean(raw_text)
                if not text or message_type != descriptor['message_type'] or _sha(text) != descriptor['sha256']:
                    raise ValueError('선택한 사용자 메시지의 전체 해시가 다릅니다.')
        except (OSError, ValueError, UnicodeError) as exc:
            raise ValueError(f'source_changed: {descriptor["path"]}: {exc}') from None
        source = {k: descriptor[k] for k in ('title', 'session_id', 'project', 'timestamp', 'path',
                                            'offset', 'line', 'turn', 'sha256', 'session_meta_sha256')}
        source.update(locator=f'{descriptor["path"]}#byte={offset}', record_sha256=descriptor['record_sha256'])
        return dict(id=descriptor['id'], text=text, source=source, limitations=LIMITATIONS)

    @staticmethod
    def _candidate(snapshot, identifier):
        if not isinstance(identifier, str) or not re.fullmatch('[0-9a-f]{64}', identifier):
            raise ValueError('유효한 candidate_id가 필요합니다.')
        candidate = next((c for c in snapshot.get('candidates', []) if c['id'] == identifier), None)
        if candidate is None:
            raise ValueError('선택한 스캔 목록에 없는 사용자 입력입니다.')
        return candidate

    def read(self, scan_id, candidate_id):
        snapshot = self._snapshot(scan_id)
        return self._reread(self._candidate(snapshot, candidate_id), _Report())

    def import_messages(self, scan_id, candidate_ids, scope, confirmed):
        if scope not in ('shared', 'personal') or confirmed is not True:
            raise ValueError('scope(shared/personal)와 confirmed=true를 명시해 주세요.')
        if (not isinstance(candidate_ids, list) or not candidate_ids or len(candidate_ids) > MAX_CANDIDATES
                or not all(isinstance(c, str) for c in candidate_ids)):
            raise ValueError('candidate_ids 목록으로 최대 40개의 고유 입력을 선택하세요.')
        identifiers = list(dict.fromkeys(candidate_ids))
        if len(identifiers) > 40:
            raise ValueError('한 번에 최대 40개의 고유 입력을 가져올 수 있습니다.')
        snapshot = self._snapshot(scan_id)
        report = _Report()
        # Every ID/source is validated before obtaining a writer transaction.
        selected = [self._candidate(snapshot, identifier) for identifier in identifiers]
        prepared = [self._reread(candidate, report) for candidate in selected]
        saved, already, actual_scopes = [], [], set()
        with self.store.write_transaction():
            if self._snapshot(scan_id) != snapshot:
                raise ValueError('stale_scan: 검증 중 메시지 목록이 변경됐습니다.')
            documents = self.store.list('career_documents')
            for item in prepared:
                digest = item['source']['sha256']
                duplicates = [d for d in documents if d.get('status') == 'active' and d.get('sha256') == digest]
                personal = next((d for d in duplicates if d.get('scope') == 'personal'), None)
                tightening = scope == 'personal' and any(d.get('scope') != 'personal' for d in duplicates)
                if duplicates and not tightening:
                    existing = personal or duplicates[0]
                    if existing['id'] not in already:
                        already.append(existing['id'])
                    actual_scopes.add(existing.get('scope'))
                    continue
                timestamp = now()
                row = dict(id=uuid.uuid4().hex, text=item['text'], source=item['source'], sha256=digest,
                           scope='personal' if personal else scope, kind='reference', status='active',
                           source_type='codex_user_message', doc_type='codex_history', limitations=LIMITATIONS,
                           created_at=timestamp, updated_at=timestamp)
                if tightening:
                    row.update(supersedes=duplicates[0]['id'], supersedes_ids=[d['id'] for d in duplicates])
                    for previous in duplicates:
                        previous.update(status='superseded', superseded_by=row['id'], updated_at=timestamp)
                        self.store.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?',
                                              (json.dumps(previous, ensure_ascii=False), 'career_documents', previous['id']))
                self.store.db.execute('INSERT INTO records VALUES(?,?,?)',
                                      ('career_documents', row['id'], json.dumps(row, ensure_ascii=False)))
                documents.insert(0, row)
                actual_scopes.add(row['scope'])
                saved.append({k: v for k, v in row.items() if k != 'text'})
        return dict(documents=saved, count=len(saved), already=already,
                    scope_respected=all(s == scope or s == 'personal' for s in actual_scopes),
                    note='선택한 사용자 진술만 참고 원문으로 저장했습니다. 기존 personal 범위를 유지합니다. ' + LIMITATIONS)

    def call(self, action, **args):
        fields = {'projects': (set(), set()),
                  'scan': ({'project_id'}, {'project_id', 'query', 'limit'}),
                  'read': ({'scan_id', 'candidate_id'}, {'scan_id', 'candidate_id'}),
                  'import': ({'scan_id', 'candidate_ids', 'scope', 'confirmed'},
                             {'scan_id', 'candidate_ids', 'scope', 'confirmed'})}
        if not isinstance(action, str) or action not in fields:
            raise ValueError('지원하지 않는 Codex 기록 작업입니다.')
        required, allowed = fields[action]
        if not required <= args.keys() or args.keys() - allowed:
            raise ValueError('작업의 필수/허용 필드를 확인하세요. home/path 입력은 지원하지 않습니다.')
        return {'projects': self.projects, 'scan': self.scan, 'read': self.read,
                'import': self.import_messages}[action](**args)
