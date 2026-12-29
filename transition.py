"""Explicit, local installation transition. Inspection never opens a writable Store.

Backups contain the SQLite snapshot, original files and path/ownership pointers.
They are recovery points, not portable imports; no original is moved or restored.
"""
from contextlib import closing, contextmanager, ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import uuid

DATABASE = 'career.sqlite3'
PROJECT_POINTER = '.career-room-project.json'
DATA_POINTER = 'career-project.json'
MARKER = '.personal-assistant-workspace'
BACKUP_FORMAT = 'career-room-transition-backup/1'


def checked_path(value):
    """Check before resolving: a linked parent is as unsafe as a linked leaf."""
    path = Path(value).expanduser().absolute()
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('자료·프로젝트·백업 경로에는 링크를 사용할 수 없습니다. 실제 폴더를 선택하세요.')
    return path.resolve()


def _json_file(path, limit=1024 * 1024):
    path = checked_path(path)
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError('연결 설정이 올바른 일반 JSON 파일이 아닙니다.')
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (UnicodeError, ValueError) as exc:
        raise ValueError('연결 설정을 읽을 수 없습니다. 원래 설정을 보존하고 확인하세요.') from exc
    if not isinstance(value, dict):
        raise ValueError('연결 설정은 JSON 객체여야 합니다.')
    return value


def _absolute_pointer(value):
    if not isinstance(value, str) or not value.strip() or not Path(value).is_absolute():
        raise ValueError('연결 설정에 실제 폴더의 절대 경로가 필요합니다.')
    return checked_path(value)


def _summary(db):
    digest, counts = hashlib.sha256(), {}
    # Finalize even a partly-read query before the connection closes on failure.
    with closing(db.cursor()) as cursor:
        if cursor.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('기존 자료 DB 무결성 검사를 통과하지 못했습니다.')
        if not cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='records'").fetchone():
            raise ValueError('연결된 DB가 커리어룸 자료 저장소가 아닙니다.')
        columns = [row[1] for row in cursor.execute('PRAGMA table_info(records)')]
        if columns != ['kind', 'id', 'data']:
            raise ValueError('기존 자료 DB의 records 구조를 확인할 수 없습니다.')
        for kind, identifier, raw in cursor.execute('SELECT kind,id,data FROM records ORDER BY kind,id'):
            try:
                record = json.loads(raw)
            except (ValueError, TypeError) as exc:
                raise ValueError('기존 자료 DB에 읽을 수 없는 기록이 있습니다.') from exc
            if not isinstance(kind, str) or not isinstance(identifier, str) or not isinstance(record, dict):
                raise ValueError('기존 자료 DB의 기록 구조가 올바르지 않습니다.')
            counts[kind] = counts.get(kind, 0) + 1
            digest.update(json.dumps((kind, identifier, raw), ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    return {'fingerprint': digest.hexdigest(), 'counts': counts, 'record_count': sum(counts.values())}


def _identity(path):
    info = checked_path(path).stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def _read_database(data):
    """Do not let a read-only SQLite WAL open create sidecars in the original.

    A closed/checkpointed DB can be read immutable. A live WAL must be included,
    so copy the stable DB+WAL into a private temporary folder and read that copy.
    Changed files cause an error rather than a stale or partial diagnosis.
    """
    database, wal = data / DATABASE, data / (DATABASE + '-wal')
    journal = data / (DATABASE + '-journal')
    if journal.exists() and journal.stat().st_size:
        raise ValueError('자료 DB의 쓰기 작업이 진행 중입니다. 작업을 마친 뒤 다시 확인하세요.')
    before = _identity(database)
    wal_before = _identity(wal) if wal.exists() else None
    with ExitStack() as stack:
        if wal_before and wal_before[2]:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='career-transition-read-'))).resolve()
            _copy_file(database, root / DATABASE)
            _copy_file(wal, root / (DATABASE + '-wal'))
            uri = (root / DATABASE).as_uri() + '?mode=ro'
        else:
            uri = database.as_uri() + '?mode=ro&immutable=1'
        db = stack.enter_context(closing(sqlite3.connect(uri, uri=True, timeout=5)))
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        yield db
        wal_after = _identity(wal) if wal.exists() else None
        if before != _identity(database) or wal_before != wal_after:
            raise ValueError('자료를 읽는 동안 DB가 바뀌었습니다. 현재 작업을 마친 뒤 다시 확인하세요.')


def inspect_data(data_dir):
    """Validate the actual DB folder, read-only; never guess its data/ child."""
    data = checked_path(data_dir)
    database = checked_path(data / DATABASE)
    if not data.is_dir() or not database.is_file():
        raise ValueError('연결된 자료 DB를 찾을 수 없습니다. career.sqlite3가 있는 실제 폴더를 선택하세요. 빈 DB는 만들지 않습니다.')
    for ending in ('-wal', '-shm', '-journal'):
        checked_path(data / (DATABASE + ending))
    try:
        with _read_database(data) as db:
            summary = _summary(db)
    except sqlite3.Error as exc:
        raise ValueError('연결된 DB가 유효한 커리어룸 자료 저장소가 아닙니다. 빈 DB는 만들지 않습니다.') from exc
    return dict(summary, data_dir=str(data), database=str(database), valid=True, read_only=True)


def _check_project(project, data):
    project = checked_path(project)
    if project.exists() and not project.is_dir():
        raise ValueError('프로젝트는 폴더를 선택하세요.')
    marker = checked_path(project / MARKER)
    if marker.exists() and not marker.is_file():
        raise ValueError('기존 프로젝트 표시 파일을 확인하세요.')
    if project.exists() and any(project.iterdir()) and not marker.is_file():
        raise ValueError('기존 프로젝트를 덮어쓰지 않습니다. 표시된 기존 프로젝트나 비어 있는 폴더를 선택하세요.')
    pointer = checked_path(project / PROJECT_POINTER)
    if pointer.exists():
        value = _json_file(pointer)
        if value.get('format') != 'career-room-project/1' or _absolute_pointer(value.get('data_dir')) != data:
            raise ValueError('프로젝트의 기존 자료 경로가 다릅니다. 원래 연결을 유지하세요.')
    return project


def diagnose(data_dir, project=None):
    """Read-only installation diagnosis. Conflicting/stale pointers fail closed."""
    info = inspect_data(data_dir)
    data = Path(info['data_dir'])
    pointer = checked_path(data / DATA_POINTER)
    registered = None
    if pointer.exists():
        registered = _absolute_pointer(_json_file(pointer).get('project'))
        if not registered.is_dir() or not checked_path(registered / MARKER).is_file():
            raise ValueError('기존 커리어룸 프로젝트 연결이 끊겼습니다. 원래 프로젝트 경로를 복구하세요.')
        _check_project(registered, data)
    chosen = _check_project(project if project is not None else registered or data / '커리어룸', data)
    if registered is not None and chosen != registered:
        raise ValueError('이미 연결된 커리어룸 프로젝트를 재사용하세요. 같은 자료에 두 프로젝트를 등록하지 않습니다.')
    legacy = checked_path(data / '나의 비서')
    if legacy.is_dir() and checked_path(legacy / MARKER).is_file():
        _check_project(legacy, data)
    return dict(info, project=str(chosen), project_exists=chosen.exists(),
                registered_project=str(registered) if registered else None,
                legacy_project=str(legacy) if legacy.is_dir() else None,
                mcp_connection_verified=False, trust_verified=False)


def _sha_file(path):
    digest = hashlib.sha256()
    with checked_path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _copy_file(source, target):
    source = checked_path(source)
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(source, flags), 'rb') as incoming:
        before = os.fstat(incoming.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('일반 파일만 전환 백업에 보관할 수 있습니다.')
        with target.open('xb') as outgoing:
            os.chmod(target, 0o600)
            digest = hashlib.sha256()
            for block in iter(lambda: incoming.read(1024 * 1024), b''):
                digest.update(block)
                outgoing.write(block)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        after = os.fstat(incoming.fileno())
    final = checked_path(source).stat()
    identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
    if identity(before) != identity(after) or identity(after) != identity(final):
        raise ValueError('백업 중 원본 파일이 바뀌었습니다. 작업을 마친 뒤 다시 시도하세요.')
    return {'size': after.st_size, 'sha256': digest.hexdigest(), 'mode': stat.S_IMODE(before.st_mode), 'source': str(source)}


def default_backup_path(data_dir, project):
    data, project = checked_path(data_dir), checked_path(project)
    parent = data.parent
    while any(parent.is_relative_to(root) for root in (data, project)):
        if parent == parent.parent:
            raise ValueError('자료·프로젝트 밖에 백업을 보관할 폴더를 선택하세요.')
        parent = parent.parent
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    return parent / ('careerroom-transition-' + stamp + '-' + uuid.uuid4().hex[:8])


def backup_transition(data_dir, project, output, *, launcher_dir=None):
    """Create a new verified recovery directory before changing any installation file."""
    diagnosis = diagnose(data_dir, project)
    data, project, output = Path(diagnosis['data_dir']), Path(diagnosis['project']), checked_path(output)
    if output.exists():
        raise FileExistsError('기존 백업을 덮어쓰지 않습니다. 새 백업 경로를 선택하세요.')
    if not output.parent.is_dir() or any(output.is_relative_to(root) or root.is_relative_to(output) for root in (data, project)):
        raise ValueError('백업은 자료·프로젝트 밖의 기존 폴더 안에 새 경로로 지정하세요.')
    roots = {'data': str(data)}
    if project.exists() and not project.is_relative_to(data):
        roots['project'] = str(project)
    extras = {}
    for parent in dict.fromkeys([data.parent] + ([checked_path(launcher_dir)] if launcher_dir is not None else [])):
        for name in ('launcher.json', DATA_POINTER):
            path = checked_path(parent / name)
            if path.exists() and not any(path.is_relative_to(Path(root)) for root in roots.values()):
                extras['config-' + str(len(extras)) + '-' + name] = str(path)
    output.mkdir(mode=0o700)
    files, excluded = {}, []

    def copy_tree(source, target):
        source = checked_path(source)
        target.mkdir(mode=0o700)
        for child in sorted(source.iterdir()):
            child = checked_path(child)
            # Live SQLite/lease files are not recoverable state. SQLite.backup below
            # includes committed WAL records without copying a changing WAL file.
            if child == data / DATABASE or child in [data / (DATABASE + ending) for ending in ('-wal', '-shm', '-journal')]:
                continue
            if child == data / '.updates' or child == data and source != data:
                excluded.append(str(child))
                continue
            destination = target / child.name
            if child.is_dir():
                copy_tree(child, destination)
            else:
                files[destination.relative_to(output).as_posix()] = _copy_file(child, destination)

    for relative, source in roots.items():
        copy_tree(Path(source), output / relative)
    for relative, source in extras.items():
        files[relative] = _copy_file(Path(source), output / relative)
    snapshot = output / 'data' / DATABASE
    try:
        with _read_database(data) as db, closing(sqlite3.connect(snapshot)) as destination:
            db.backup(destination)
            # The private snapshot is a single self-contained recovery file.
            destination.execute('PRAGMA journal_mode=DELETE')
    except sqlite3.Error as exc:
        raise ValueError('기존 자료 DB의 복구 지점을 만들지 못했습니다. 전환은 진행하지 않습니다.') from exc
    os.chmod(snapshot, 0o600)
    snapshot_info = inspect_data(output / 'data')
    if snapshot_info['fingerprint'] != diagnosis['fingerprint']:
        raise ValueError('백업 중 자료가 바뀌었습니다. 원래 자료는 유지되며 전환을 진행하지 않습니다.')
    files['data/' + DATABASE] = {'size': snapshot.stat().st_size, 'sha256': _sha_file(snapshot), 'source': str(data / DATABASE), 'mode': 0o600}
    metadata = dict(format=BACKUP_FORMAT, created_at=datetime.now(timezone.utc).isoformat(),
                    data_dir=str(data), project=str(project), project_existed=diagnosis['project_exists'],
                    roots=roots, extra_files=extras, excluded=excluded, files=files,
                    database_fingerprint=snapshot_info['fingerprint'], counts=snapshot_info['counts'],
                    restore_policy='restore_to_new_paths_only_no_automatic_restore',
                    missing_before=[str(p) for p in (project, project / PROJECT_POINTER, data / DATA_POINTER) if not p.exists()])
    from workspace import atomic_write
    atomic_write(output / 'transition.json', json.dumps(metadata, ensure_ascii=False, indent=2))
    return verify_backup(output)


def verify_backup(output):
    """Read the saved manifest, every file and SQLite snapshot back from disk."""
    output = checked_path(output)
    manifest = output / 'transition.json'
    metadata = _json_file(manifest, limit=32 * 1024 * 1024)
    if metadata.get('format') != BACKUP_FORMAT or not isinstance(metadata.get('files'), dict):
        raise ValueError('전환 백업 형식을 확인할 수 없습니다.')
    actual = set()
    for path in output.rglob('*'):
        path = checked_path(path)
        if path.is_file() and path != manifest:
            actual.add(path.relative_to(output).as_posix())
    if actual != set(metadata['files']):
        raise ValueError('전환 백업의 파일 목록이 다릅니다.')
    for relative, info in metadata['files'].items():
        path = checked_path(output / relative)
        if not path.is_relative_to(output) or path.stat().st_size != info['size'] or _sha_file(path) != info['sha256']:
            raise ValueError('전환 백업의 파일 검증에 실패했습니다.')
    snapshot = inspect_data(output / 'data')
    if snapshot['fingerprint'] != metadata['database_fingerprint'] or snapshot['counts'] != metadata['counts']:
        raise ValueError('전환 백업의 DB 검증에 실패했습니다.')
    return {'path': str(output), 'verified': True, 'manifest_sha256': _sha_file(manifest),
            'database_fingerprint': snapshot['fingerprint'], 'file_count': len(actual), 'metadata': metadata}


def transition(project, data_dir, backup_output=None, *, launcher_dir=None):
    """Validate → verified recovery point → preserve owned edits → real tool readback."""
    diagnosis = diagnose(data_dir, project)
    project, data = Path(diagnosis['project']), Path(diagnosis['data_dir'])
    output = backup_output if backup_output is not None else default_backup_path(data, project)
    backup = backup_transition(data, project, output, launcher_dir=launcher_dir)
    current = diagnose(data, project)
    if current['fingerprint'] != backup['database_fingerprint']:
        raise ValueError('백업 후 자료가 바뀌었습니다. 원본을 유지하고 전환을 다시 시도하세요.')
    from store import Store
    from workspace import Workspace, call_tool
    # No create=True path exists in a transition, including missing/corrupt stores.
    store = Store(data, recover=False, create=False)
    try:
        info = Workspace(data, product='career', project_path=project).ensure(report=False, offer_proposals=True)
        readback = diagnose(data, project)
        if readback['registered_project'] != str(project):
            raise ValueError('프로젝트 연결 설정을 다시 읽어 확인하지 못했습니다.')
        materials = call_tool(store, 'career_materials', {'action': 'status'}, observe_connection=False)
    finally:
        store.close()
    return {'project': str(project), 'data_dir': str(data), 'backup': backup, 'workspace': info,
            'materials': materials, 'local_access_verified': True,
            'mcp_connection_verified': False, 'trust_verified': False,
            'note': '기존 자료와 나의 비서 프로젝트를 보존했습니다. Codex 프로젝트·MCP·훅 신뢰는 직접 확인하세요.'}
