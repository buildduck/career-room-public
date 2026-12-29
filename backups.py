"""GUI-free portable backups. No model calls, recovery workers or workspace changes."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import zipfile
from datetime import datetime, timezone

from release_info import VERSION as APP_VERSION
MAX_BACKUP_BYTES = 300 * 1024 * 1024
LEGACY_BACKUP_KINDS = (
    'profile', 'profile_revisions', 'memories', 'jobs', 'applications',
    'conversations', 'settings', 'sources', 'application_versions',
    'interview_plans', 'interview_sessions', 'interview_turns',
    'interview_requests', 'interview_mutations', 'career_contexts',
    'career_inputs', 'career_documents', 'application_reader_reviews',
)
EXPERIENCE_BACKUP_KINDS = (
    'representative_experiences', 'experience_links', 'experience_labels',
    'experience_events', 'experience_suggestions',
)
WRITING_BACKUP_KINDS = ('writing_plans', 'writing_content_reviews', 'writing_feedback')
BACKUP_KINDS = LEGACY_BACKUP_KINDS + EXPERIENCE_BACKUP_KINDS + WRITING_BACKUP_KINDS
# /2 readers must reject the whole archive rather than silently omit the catalog.
BACKUP_FORMAT = 'career-room-backup/3'
READABLE_BACKUP_FORMATS = ('career-room-backup/1', 'career-room-backup/2', BACKUP_FORMAT)
PROJECTION_DIRECTORY = 'experience-catalog'
PROJECTION_NAME = re.compile(r'[a-f0-9]{32}(?:\.incoming-[0-9]+(?:-[a-f0-9]{8})?)?(?:\.restored-[a-f0-9]{64}(?:-[0-9]+)?)*\.md')
PROFILE_FIELDS = ('name', 'role', 'location', 'preferences', 'resume',
                  'status', 'dealbreakers', 'culture', 'energizing', 'draining')


def portable_rows(kind, rows):
    """Keep user records, excluding device proof and resumable analysis ownership."""
    result = []
    for original in rows:
        row = dict(original)
        if kind == 'settings':
            identifier = row.get('id', '')
            if identifier in ('codex_connection', 'codex_history_scan', 'codex_history_projects'):
                continue
            catalog = identifier == 'experience_catalog' or identifier.startswith(
                ('experience_catalog:', 'experience_catalog_'))
            owned = identifier.startswith('career_experience:') or identifier == 'career_material_pipeline'
            if owned or catalog:
                row.pop('owner', None)
            if catalog:
                row.pop('attempt_nonce', None)
            analysis = (owned or catalog or identifier.startswith(
                ('career_keyword_analysis:', 'career_job_discovery:')))
            if analysis and (row.get('status') in ('queued', 'running', 'prepared')
                             or catalog and row.get('status') == 'pending'):
                row.update(status='error', error='백업에서 가져온 미완료 분석이에요. 기존 선택을 확인한 뒤 다시 분석해 주세요.')
        result.append(row)
    return result


def export_backup(store, version):
    """Serialize one consistent snapshot; never edit source rows or original files."""
    snapshot = store.snapshot(BACKUP_KINDS)
    records = {kind: portable_rows(kind, snapshot[kind]) for kind in BACKUP_KINDS}
    projections = _projection_files(store)
    manifest = {'format': BACKUP_FORMAT, 'app_version': version,
                'created_at': datetime.now(timezone.utc).isoformat(),
                'counts': {kind: len(rows) for kind, rows in records.items()}, 'sha256': {},
                'projection_files': {name: {'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}
                                     for name, raw in projections.items()}}
    buffer = io.BytesIO()
    size = sum(len(raw) for raw in projections.values())
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for kind, rows in records.items():
            raw = json.dumps(rows, ensure_ascii=False).encode('utf-8')
            size += len(raw)
            if size > MAX_BACKUP_BYTES:
                raise ValueError('백업 파일이 너무 커요.')
            archive.writestr(kind + '.json', raw)
            manifest['sha256'][kind] = hashlib.sha256(raw).hexdigest()
        for name, raw in projections.items():
            archive.writestr(name, raw)
        metadata = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
        if len(metadata) > 1024 * 1024 or size + len(metadata) > MAX_BACKUP_BYTES:
            raise ValueError('백업의 관리 정보나 전체 자료가 너무 커요.')
        archive.writestr('manifest.json', metadata)
    raw = buffer.getvalue()
    if len(raw) > MAX_BACKUP_BYTES:
        raise ValueError('백업 파일이 300MB를 초과합니다.')
    return raw, manifest


def read_backup(data):
    manifest, records, _ = _read_backup(data)
    return manifest, records


def _read_backup(data):
    """Validate every supported collection before any restore transaction begins."""
    if not isinstance(data, bytes) or len(data) > MAX_BACKUP_BYTES:
        raise ValueError('백업은 300MB 이하의 ZIP 파일이어야 합니다.')
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError('백업 파일이 아니거나 손상됐어요.') from None
    try:
        with archive:
            entries = archive.infolist()
            if sum(entry.file_size for entry in entries) > MAX_BACKUP_BYTES:
                raise ValueError('백업 파일이 너무 커요.')
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError('백업 파일에 중복된 자료가 있어요.')
            if 'manifest.json' not in names:
                raise ValueError('나의 공간 백업 파일이 아니에요.')
            if archive.getinfo('manifest.json').file_size > 1024 * 1024:
                raise ValueError('백업의 관리 정보가 너무 커요.')
            manifest = json.loads(archive.read('manifest.json'))
            if not isinstance(manifest, dict):
                raise ValueError('백업 파일 형식이 올바르지 않아요.')
            if manifest.get('format') not in READABLE_BACKUP_FORMATS:
                raise ValueError('지원하지 않는 백업 형식이에요.')
            hashes, counts = manifest.get('sha256', {}), manifest.get('counts', {})
            if not isinstance(hashes, dict) or not isinstance(counts, dict):
                raise ValueError('백업 파일 형식이 올바르지 않아요.')
            if manifest['format'] == BACKUP_FORMAT and (set(hashes) | set(counts)) - set(BACKUP_KINDS):
                raise ValueError('지원하지 않는 백업 자료 종류가 있어요.')
            records = {}
            for kind in BACKUP_KINDS:
                name = kind + '.json'
                if name not in names:
                    if kind in hashes or kind in counts:
                        raise ValueError('백업 파일에 선언된 자료가 누락됐어요: ' + name)
                    continue  # /1 and /2 may predate this collection.
                raw = archive.read(name)
                if hashes.get(kind) != hashlib.sha256(raw).hexdigest():
                    raise ValueError('백업 파일 내용이 손상됐어요.')
                rows = json.loads(raw)
                if not isinstance(rows, list) or not all(
                        isinstance(row, dict) and isinstance(row.get('id'), str) for row in rows):
                    raise ValueError('백업 파일 형식이 올바르지 않아요.')
                if kind in counts and (type(counts[kind]) is not int or counts[kind] != len(rows)):
                    raise ValueError('백업 파일의 자료 개수가 맞지 않아요.')
                if len({row['id'] for row in rows}) != len(rows):
                    raise ValueError('백업 파일에 중복된 자료 ID가 있어요.')
                records[kind] = portable_rows(kind, rows)
            declared = manifest.get('projection_files', {})
            if not isinstance(declared, dict) or declared and manifest['format'] != BACKUP_FORMAT:
                raise ValueError('경험 정리본의 백업 형식이 올바르지 않아요.')
            members = {name for name in names if name.startswith(PROJECTION_DIRECTORY + '/')}
            if members != set(declared):
                raise ValueError('백업의 경험 정리본 파일 목록이 맞지 않아요.')
            projections = {}
            for name, metadata in declared.items():
                if (not _projection_member(name) or not isinstance(metadata, dict)
                        or type(metadata.get('size')) is not int
                        or metadata['size'] != archive.getinfo(name).file_size):
                    raise ValueError('경험 정리본의 백업 형식이 올바르지 않아요.')
                raw = archive.read(name)
                if metadata.get('sha256') != hashlib.sha256(raw).hexdigest():
                    raise ValueError('백업의 경험 정리본 내용이 손상됐어요.')
                projections[name] = raw
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError('백업 파일이 아니거나 손상됐어요.') from None
    return manifest, records, projections


def _catalog_restore_conflicts(store, records):
    """Preserve incoming evidence, but never reactivate a conflicting branch.

    Existing rows always win. Held rows retain their original status and content;
    receipts contain only IDs/reason codes, never private titles or quotations.
    """
    kinds = ('memories', 'representative_experiences', 'experience_links', 'experience_suggestions')
    current = {kind: {row['id']: row for row in rows}
               for kind, rows in store.snapshot(kinds).items()}
    combined = {kind: {**{row['id']: row for row in records.get(kind, [])}, **current[kind]}
                for kind in kinds}
    memories = combined['memories']
    ancestry = {}

    def lineage(mid):
        if mid not in ancestry:
            found, cursor = set(), mid
            while cursor and cursor not in found:
                found.add(cursor)
                cursor = memories.get(cursor, {}).get('supersedes')
            ancestry[mid] = found
        return ancestry[mid]

    owners, decided_pairs, excluded = {}, set(), set()
    group_claims = {}
    for link in current['experience_links'].values():
        mid, gid = link.get('claim_id'), link.get('experience_id')
        if not mid or not gid:
            continue
        if link.get('status') == 'active':
            owners.setdefault(mid, set()).add(gid)
            group_claims.setdefault(gid, set()).update(lineage(mid))
        else:
            decided_pairs.add((gid, mid))
        if current['representative_experiences'].get(gid, {}).get('use_for_applications') is False:
            excluded.update(lineage(mid))
    current_group_claims = {gid: set(mids) for gid, mids in group_claims.items()}

    memory_conflicts = {}
    for row in records.get('memories', []):
        if row['id'] in current['memories'] or row.get('kind') != 'experience' or row.get('status') != 'active':
            continue
        chain = lineage(row['id'])
        for mid in chain - {row['id']}:
            prior = current['memories'].get(mid, {})
            if prior.get('status') == 'active' or prior.get('superseded_by') and prior['superseded_by'] not in chain:
                memory_conflicts[row['id']] = 'current_correction'
                break

    incoming, incoming_owners = [], {}
    for link in records.get('experience_links', []):
        if link['id'] in current['experience_links'] or link.get('status') != 'active' or not link.get('claim_id'):
            continue
        incoming.append(link)
        mid, gid = link['claim_id'], link.get('experience_id')
        incoming_owners.setdefault(mid, set()).add(gid)
        group_claims.setdefault(gid, set()).update(lineage(mid))
    separations = [row for row in current['experience_suggestions'].values()
                   if row.get('kind') == 'separation' and row.get('status') == 'active']
    separated = {gid for gid, mids in group_claims.items()
                 if any(mids.intersection(row.get('left', [])) and mids.intersection(row.get('right', []))
                        for row in separations)}
    held, held_groups = {}, set()
    for link in incoming:
        mid, gid = link['claim_id'], link.get('experience_id')
        chain = lineage(mid)
        current_owners = set().union(*(owners.get(ancestor, set()) for ancestor in chain))
        group = current['representative_experiences'].get(gid, {})
        reason = None
        if mid in memory_conflicts or mid in current['memories'] and current['memories'][mid].get('status') != 'active':
            reason = 'current_claim_decision'
        elif current_owners - {gid}:
            reason = 'current_membership'
        elif (gid, mid) in decided_pairs or group and group.get('status') not in ('active', 'pending'):
            reason = 'current_group_decision'
        elif chain.intersection(excluded) and group.get('use_for_applications') is not False:
            reason = 'current_exclusion'
        elif gid in separated:
            reason = 'current_separation'
        elif len(incoming_owners[mid]) > 1:
            reason = 'backup_membership_conflict'
        if reason:
            held[link['id']] = reason
            if gid not in current['representative_experiences']:
                held_groups.add(gid)
    # A new group is reviewed as a whole; its remaining new evidence must not
    # bypass quarantine through the next additive catalog migration.
    for link in incoming:
        if link.get('experience_id') in held_groups:
            held.setdefault(link['id'], 'linked_evidence_conflict')
    accepted_claims = {link['claim_id'] for link in incoming if link['id'] not in held}
    held_claims = {link['claim_id'] for link in incoming if link['id'] in held}
    for mid in held_claims - accepted_claims - set(owners):
        if mid not in current['memories']:
            memory_conflicts.setdefault(mid, 'linked_evidence_conflict')
    suggestion_conflicts = {}
    for row in records.get('experience_suggestions', []):
        if row['id'] in current['experience_suggestions'] or row.get('kind') != 'separation' or row.get('status') != 'active':
            continue
        if any(mids.intersection(row.get('left', [])) and mids.intersection(row.get('right', []))
               for mids in current_group_claims.values()):
            suggestion_conflicts[row['id']] = 'current_membership'
    conflicts, result = [], dict(records)
    for kind, reasons in (('experience_links', held),
                          ('representative_experiences', {gid: 'linked_evidence_conflict' for gid in held_groups}),
                          ('memories', memory_conflicts),
                          ('experience_suggestions', suggestion_conflicts)):
        rows = []
        for row in records.get(kind, []):
            reason = reasons.get(row['id'])
            if reason and row['id'] not in current[kind]:
                conflicts.append({'kind': kind, 'id': row['id'], 'reason': reason})
                row = dict(row, status='restore_conflict',
                           restore_conflict={'reason': reason, 'original_status': row.get('status')})
            rows.append(row)
        if kind in records:
            result[kind] = rows
    return result, conflicts


def restore_data(store, raw: bytes):
    """Merge validated records, preserving existing IDs and nonempty profile fields."""
    if not isinstance(raw, bytes) or len(raw) > MAX_BACKUP_BYTES:
        raise ValueError('백업은 300MB 이하의 ZIP 파일이어야 합니다.')
    manifest, records, projections = _read_backup(raw)
    added = {}
    with store.write_transaction() as db:
        # Read after acquiring the writer lock, including other CLI/MCP processes.
        records, conflicts = _catalog_restore_conflicts(store, records)
        existing = {kind: {row['id'] for row in store.list(kind)} for kind in records}
        for kind, rows in records.items():
            if kind == 'profile':
                continue
            count_new = 0
            for row in rows:
                if row['id'] in existing[kind]:
                    continue
                if kind == 'interview_requests' and row.get('status') in ('queued', 'running'):
                    row = dict(row, status='error', attempt_nonce='',
                               error='복원된 미완료 요청입니다. Codex에서 다시 요청하세요.')
                db.execute('INSERT INTO records VALUES(?,?,?)',
                           (kind, row['id'], json.dumps(row, ensure_ascii=False)))
                count_new += 1
            added[kind] = count_new

        profile = next(iter(records.get('profile', [])), None)
        updates = {}
        current = store.profile()
        if profile:
            for field in PROFILE_FIELDS:
                value, previous = profile.get(field), current.get(field, '')
                if (isinstance(value, str) and value.strip()
                        and (previous is None or isinstance(previous, str) and not previous.strip())):
                    updates[field] = value
        if updates:
            # Imported historical revisions must not be overwritten by save_profile's next ID.
            revisions = [current['revision']]
            revisions.extend(int(row['id']) for row in store.list('profile_revisions')
                             if row['id'].isascii() and row['id'].isdecimal())
            revision = max(revisions)
            if revision != current['revision']:
                current = dict(current, id='current', revision=revision)
                db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
                           ('profile', 'current', json.dumps(current, ensure_ascii=False)))
            store.save_profile(updates)
        added['profile'] = int(bool(updates))
    result = {'added': added, 'backup_version': manifest.get('app_version'),
              'created_at': manifest.get('created_at')}
    if conflicts:
        result['catalog_conflicts'] = conflicts
    if projections:
        # DB records are the source of truth. Preserve projection failures as an
        # explicit receipt, without undoing a successful DB merge or executing AI.
        if store.db.in_transaction:
            result['projection_files'] = {'restored': 0, 'unchanged': 0, 'conflicts': [], 'errors': [
                {'path': PROJECTION_DIRECTORY, 'error': '상위 자료 작업을 완료한 뒤 정리본을 다시 복원해 주세요.'}]}
        else:
            result['projection_files'] = _restore_projections(store, projections)
    return result


def _projection_member(name):
    prefix = PROJECTION_DIRECTORY + '/'
    return isinstance(name, str) and name.startswith(prefix) and PROJECTION_NAME.fullmatch(name[len(prefix):]) is not None


def _projection_files(store):
    directory = getattr(store, 'directory', None)
    if directory is None:
        return {}
    folder = _checked_path(Path(directory).resolve() / PROJECTION_DIRECTORY)
    if not folder.exists():
        return {}
    files, size = {}, 0
    for path in sorted(folder.iterdir()):
        if path.suffix != '.md':
            continue
        name = PROJECTION_DIRECTORY + '/' + path.name
        if not _projection_member(name):
            raise ValueError('경험 정리본의 파일명을 확인해 주세요: ' + path.name)
        raw = _read_regular_file(path)
        size += len(raw)
        if size > MAX_BACKUP_BYTES:
            raise ValueError('경험 정리본의 백업 자료가 너무 커요.')
        files[name] = raw
    return files


def _restore_projections(store, projections):
    receipt = {'restored': 0, 'unchanged': 0, 'conflicts': [], 'errors': []}
    try:
        folder = _checked_path(Path(store.directory).resolve() / PROJECTION_DIRECTORY)
        folder.mkdir(exist_ok=True, mode=0o700)
    except (OSError, ValueError) as exc:
        receipt['errors'].append({'path': PROJECTION_DIRECTORY, 'error': str(exc)})
        return receipt
    receipt['directory'] = str(folder)
    for name, raw in sorted(projections.items()):
        filename = name.removeprefix(PROJECTION_DIRECTORY + '/')
        stem = filename[:-3].split('.restored-', 1)[0]
        digest = hashlib.sha256(raw).hexdigest()
        index, attempted = 0, set()
        try:
            while True:
                alternate = stem + '.restored-' + digest + (('-' + str(index - 1)) if index > 1 else '') + '.md'
                target = folder / (filename if index == 0 else alternate)
                index += 1
                if target.name in attempted:
                    continue
                attempted.add(target.name)
                try:
                    _write_new_file(target, raw)
                    receipt['restored'] += 1
                    break
                except FileExistsError:
                    try:
                        if _read_regular_file(target) == raw:
                            receipt['unchanged'] += 1
                            break
                    except OSError:
                        pass
            if target.name != filename:
                receipt['conflicts'].append({'source': name, 'path': str(target)})
        except (OSError, ValueError) as exc:
            receipt['errors'].append({'source': name, 'error': str(exc)})
    return receipt


def _checked_path(value):
    path = Path(value).expanduser().absolute()
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('백업 경로에는 심볼릭 링크를 사용할 수 없습니다.')
    return path


def _write_new_file(path, raw):
    path = _checked_path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(path, flags, 0o600)
    identity = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        final = _checked_path(path).stat()
        if (final.st_dev, final.st_ino, final.st_size) != (identity.st_dev, identity.st_ino, len(raw)):
            raise ValueError('백업을 쓰는 동안 파일 경로가 변경됐습니다.')
    except BaseException:
        try:
            final = path.lstat()
            if (final.st_dev, final.st_ino) == (identity.st_dev, identity.st_ino):
                path.unlink()
        except FileNotFoundError:
            pass
        raise


def export_file(store, output_path):
    """Create a new owner-only ZIP and return its path, byte hash and manifest."""
    path = _checked_path(output_path)
    if path.exists():
        raise FileExistsError('기존 백업을 덮어쓰지 않습니다. 새 ZIP 경로를 선택하세요.')
    if not path.parent.is_dir():
        raise ValueError('백업 보관 폴더를 먼저 준비한 뒤 새 ZIP 경로를 지정하세요.')
    raw, manifest = export_backup(store, APP_VERSION)
    if len(raw) > MAX_BACKUP_BYTES:
        raise ValueError('백업 파일이 300MB를 초과합니다.')
    _write_new_file(path, raw)
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'manifest': manifest}


def _read_regular_file(input_path):
    """Read one bounded regular file without following links."""
    path = _checked_path(input_path)
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, 'rb') as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BACKUP_BYTES:
            raise ValueError('백업은 300MB 이하의 일반 ZIP 파일이어야 합니다.')
        raw = handle.read(MAX_BACKUP_BYTES + 1)
        after = os.fstat(handle.fileno())
    final = _checked_path(path).stat()
    if (len(raw) > MAX_BACKUP_BYTES or len(raw) != before.st_size
            or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
            or (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns)
            != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
        raise ValueError('백업을 읽는 동안 파일이나 경로가 변경됐습니다.')
    return raw


def restore_file(store, input_path):
    """Read one bounded regular ZIP without following links, then merge its records."""
    return restore_data(store, _read_regular_file(input_path))
