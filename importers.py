"""Bring existing material into the app: v0.4 skill archives, personal history folders, and app backups.

Originals are only read. Nothing is written into the chosen folder. Folder candidates are proposals the
user confirms; a v0.4 archive is already user-reviewed structured data and is imported directly.
"""
import hashlib
import io
import json
import os
import re
import sqlite3
import stat
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from extract import ExtractError, MAX_FILE, extract_text
import extract
import backups

FOLDER_LIMIT = 200
WALK_LIMIT = 20000
TEXT_SUFFIXES = ('.pdf', '.hwp', '.hwpx', '.docx', '.txt', '.md')
SKIP_DIRS = {'.git', 'node_modules', '__pycache__', '.venv', 'venv', '.data', '.personal-backups', '.career-kit', 'Library', 'AppData'}
# Files that usually hold data the app should not keep (grades, IDs, income, bank, medical). Skipped with a reason.
SENSITIVE = re.compile(r'성적증명|성적표|주민|등본|초본|가족관계|소득|원천징수|건강보험|통장|계좌|진단서|의료|병원|재직증명|여권|신분증|transcript|passport', re.I)
FACT_KIND = {'fact': 'fact', 'state': 'fact', 'goal': 'goal', 'preference': 'preference', 'decision': 'context',
             'interpretation': 'context', 'proposal': 'context', 'reference': 'context'}
BACKUP_KINDS = backups.BACKUP_KINDS
BACKUP_FORMAT = backups.BACKUP_FORMAT
DOCUMENT_BATCH_LIMIT = 40
DOCUMENT_BATCH_BYTES = 80 * 1024 * 1024
PREVIEW_TEXT_LIMIT = 4000
SENSITIVE_TEXT = re.compile(r'(?<!\d)\d{6}\s*-\s*[1-4]\d{6}(?!\d)|(?:주민등록번호|계좌번호|여권번호|소득금액증명|진단서)\s*[:：]')


def portable_rows(kind, rows):
    """Keep the existing import API on the shared portable-backup policy."""
    return backups.portable_rows(kind, rows)


def file_identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def read_scanned_bytes(folder, relative, expected=None, *, snapshot=None, check_identity=False):
    """Read a bounded regular file below an anchored root, without following links."""
    root = Path(folder).expanduser()
    rel = Path(relative)
    if not relative or rel.is_absolute() or any(p in ('.', '..') for p in rel.parts) or '\\' in relative or ':' in relative:
        raise ValueError('폴더 밖 파일이나 잘못된 상대 경로는 읽지 않아요.')
    if root.is_symlink() or getattr(root.lstat(), 'st_file_attributes', 0) & 0x400:
        raise ValueError('심볼릭 링크 폴더는 읽지 않아요.')
    root = root.resolve(strict=True)
    if SENSITIVE.search(relative):
        raise ValueError('민감한 서류는 가져오지 않아요.')
    if rel.suffix.lower() not in TEXT_SUFFIXES:
        raise ValueError('지원하지 않는 문서 형식이에요.')
    descriptors = []
    try:
        if os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW'):
            current = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            descriptors.append(current)
            for component in rel.parts[:-1]:
                current = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                descriptors.append(current)
            descriptor = os.open(rel.name, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0), dir_fd=current)
        else:  # Windows: reject symlinks/reparse points and compare the opened file identity.
            path = root
            for component in rel.parts:
                path /= component
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    raise ValueError('심볼릭 링크는 읽지 않아요.')
            if not path.resolve(strict=True).is_relative_to(root):
                raise ValueError('폴더 밖 파일은 읽지 않아요.')
            descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_BINARY', 0))
        descriptors.append(descriptor)
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_FILE:
            raise ValueError('일반 문서 파일만, 20MB 이하로 가져올 수 있어요.')
        if expected and before.st_size != expected.get('size'):
            raise ValueError('스캔 후 파일이 변경됐어요. 목록을 다시 확인하세요.')
        with os.fdopen(descriptor, 'rb', closefd=False) as handle:
            data = handle.read(MAX_FILE + 1)
        after = os.fstat(descriptor)
        if (len(data) > MAX_FILE or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
                or check_identity and file_identity(before) != file_identity(after)):
            raise ValueError('읽는 동안 파일이 변경됐거나 크기 제한을 초과했어요.')
        # A renamed path/link must not silently substitute a scanned file.
        path = root / rel
        for parent in [path, *list(path.parents)[:len(rel.parts)-1]]:
            if parent.is_symlink() or getattr(parent.lstat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('심볼릭 링크는 읽지 않아요.')
        final = path.stat()
        if (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) or not path.resolve(strict=True).is_relative_to(root):
            raise ValueError('읽는 동안 파일 경로가 변경됐어요.')
        if expected and sha(data) != expected.get('sha256'):
            raise ValueError('스캔 후 파일 해시가 변경됐어요. 목록을 다시 확인하세요.')
        if check_identity and expected and expected.get('file_identity') and file_identity(before) != expected['file_identity']:
            raise ValueError('스캔 후 파일이 변경됐어요. 목록을 다시 확인하세요.')
        if snapshot is not None:
            snapshot['file_identity'] = file_identity(after)
        return data
    except OSError as exc:
        raise ValueError('파일이 사라졌거나 경로가 변경됐어요. 링크가 아닌 원본으로 목록을 다시 확인하세요.') from exc
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def extract_document(name, data):
    """Reuse local extractors, retaining the tail beyond the single-file profile limit."""
    body = extract_text(name, data)
    if len(body) == extract.MAX_TEXT:
        suffix = Path(name).suffix.lower()
        reader = {'.txt': extract.decode_plain, '.md': extract.decode_plain, '.docx': extract.docx_text,
                  '.hwpx': extract.hwpx_text, '.hwp': extract.hwp_text, '.pdf': extract.pdf_text}[suffix]
        body = extract.clean(reader(data))
    if SENSITIVE_TEXT.search(body):
        raise ValueError('원문에 민감한 식별정보가 있어 가져오지 않았어요.')
    return body


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(data):
    return hashlib.sha256(data).hexdigest()


# ---- 1. v0.4 Codex skill archive -------------------------------------------------------------------------

def find_v04(folder):
    folder = Path(folder)
    for candidate in (folder, folder / 'career-memory'):
        base = candidate if candidate.name == 'career-memory' else candidate / 'career-memory'
        if (base / 'store.sqlite3').is_file() or (base / 'facts.json').is_file():
            return base
    return None


def read_v04(memory_dir):
    """Prefer the canonical SQLite store; fall back to the exported JSON copies."""
    memory_dir = Path(memory_dir)
    data = {'sources': [], 'facts': [], 'entities': [], 'relations': []}
    db_path = memory_dir / 'store.sqlite3'
    if db_path.is_file():
        db = sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            for kind, raw in db.execute('SELECT kind, data FROM records'):
                if kind in data:
                    data[kind].append(json.loads(raw))
        finally:
            db.close()
    else:
        for kind in data:
            path = memory_dir / f'{kind}.json'
            if path.is_file():
                value = json.loads(path.read_text(encoding='utf-8'))
                data[kind] = value if isinstance(value, list) else []
    return data


def convert_v04(data):
    """Map v0.4 facts to memory rows. Corrections become superseded rows so history is kept."""
    people = {e.get('id') for e in data['entities'] if e.get('type') == 'person'}
    self_ids = {'person:self'} | {e['id'] for e in data['entities'] if e.get('type') == 'person' and e.get('name') in ('사용자', '나', 'self')}
    sources = {s.get('id'): s for s in data['sources']}
    names = {e.get('id'): e.get('name', '') for e in data['entities']}
    replaced = {old: f['id'] for f in data['facts'] for old in f.get('supersedes') or []}
    rows, skipped = [], []
    for fact in data['facts']:
        text = str(fact.get('text') or '').strip()
        if not text:
            continue
        if fact.get('subject_id') not in self_ids:
            # Facts about other people (referees, teammates) are never stored as the user's own memory.
            skipped.append({'id': fact.get('id'), 'reason': '본인이 아닌 사람에 관한 기록'})
            continue
        evidence = []
        for ev in fact.get('evidence') or []:
            source = sources.get(ev.get('source_id'), {})
            evidence.append({'source': source.get('path') or source.get('url') or ev.get('source_id'), 'locator': ev.get('locator', '')})
        projects = [names[p] for p in fact.get('project_ids') or [] if names.get(p)]
        rows.append({'legacy_id': fact['id'], 'content': text, 'kind': FACT_KIND.get(fact.get('type'), 'context'),
                     'scope': 'shared', 'source': 'v0.4 자료실 가져오기', 'origin': 'import_v04',
                     'valid_time': fact.get('valid_time'), 'limitations': fact.get('limitations', ''), 'fact_scope': fact.get('scope', ''),
                     'projects': projects, 'evidence': evidence,
                     'legacy_supersedes': list(fact.get('supersedes') or []), 'legacy_replaced_by': replaced.get(fact['id'])})
    return rows, skipped, {'people': len(people)}


# ---- 2. Personal history folder ---------------------------------------------------------------------------

def scan_folder(folder, known_hashes=(), limit=FOLDER_LIMIT):
    """List readable files without writing anything. Returns items with a status the UI can show."""
    folder = Path(folder).expanduser()
    if folder.is_symlink() or (folder.exists() and getattr(folder.lstat(), 'st_file_attributes', 0) & 0x400):
        raise ValueError('심볼릭 링크 폴더는 읽지 않아요.')
    if not folder.is_dir():
        raise ValueError('폴더를 찾지 못했어요. 경로를 다시 확인해 주세요.')
    items, seen, visited = [], set(), [0]

    def walk():
        # Prune skipped/hidden folders before descending and stop early: picking a whole home folder must stay fast.
        for base, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith('.')
                             and not (Path(base) / d).is_symlink()
                             and not getattr((Path(base) / d).lstat(), 'st_file_attributes', 0) & 0x400)
            visited[0] += len(files)
            if visited[0] > WALK_LIMIT:
                return
            for name in sorted(files):
                yield Path(base) / name

    for path in walk():
        if path.name.startswith(('.', '~$')) or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if len(items) >= limit:
            items.append({'path': path.relative_to(folder).as_posix(), 'status': 'limit', 'reason': f'한 번에 {FOLDER_LIMIT}개까지만 가져와요. 더 좁은 폴더를 골라 주세요.'})
            break
        rel = path.relative_to(folder).as_posix()
        info = path.lstat()
        item = {'path': rel, 'size': info.st_size}
        if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400 or not stat.S_ISREG(info.st_mode):
            item.update(status='unsafe', reason='심볼릭 링크나 일반 파일이 아닌 항목은 읽지 않아요.')
        elif SENSITIVE.search(rel):
            item.update(status='sensitive', reason='성적·신분·소득·의료 서류로 보여 기본으로 뺐어요.')
        elif item['size'] > MAX_FILE:
            item.update(status='too_large', reason='20MB가 넘는 파일이에요.')
        else:
            try:
                raw = read_scanned_bytes(folder, rel, snapshot=item, check_identity=True)
                item['size'] = len(raw)
                digest = sha(raw)
            except (ValueError, OSError) as exc:
                item.update(status='unsafe', reason=str(exc))
                items.append(item)
                continue
            item['sha256'] = digest
            if digest in known_hashes or digest in seen:
                item.update(status='duplicate', reason='이미 가져온 파일이에요.')
            else:
                item['status'] = 'ready'
            seen.add(digest)
        items.append(item)
    if visited[0] > WALK_LIMIT and not any(i['status'] == 'limit' for i in items):
        items.append({'path': '(나머지 파일)', 'status': 'limit', 'reason': '파일이 너무 많은 폴더라 일부만 확인했어요. 이력서를 모아 둔 더 좁은 폴더를 골라 주세요.'})
    return items


def read_folder_file(folder, relative):
    path = (Path(folder).expanduser() / relative).resolve()
    if not path.is_relative_to(Path(folder).expanduser().resolve()):
        raise ValueError('폴더 밖 파일은 읽지 않아요.')
    data = path.read_bytes()
    return extract_text(path.name, data), sha(data)


def classify(relative, text):
    """Rough document type so the model knows how to treat it (a posting is not the user's history)."""
    head = (relative + ' ' + text[:1500]).casefold()
    if re.search(r'모집\s*요강|채용\s*공고|자격\s*요건|우대\s*사항|접수\s*기간|job description', head):
        return 'posting'
    if re.search(r'자기\s*소개서|자소서|지원\s*동기|입사\s*후\s*포부|cover letter', head):
        return 'past_application'
    if re.search(r'이력서|resume|curriculum|경력\s*사항|학력\s*사항', head):
        return 'resume'
    return 'other'


# ---- 3. App backup / move -------------------------------------------------------------------------------

def export_backup(store, version):
    """Use the same archive format as skill and headless exports."""
    return backups.export_backup(store, version)


def read_backup(data):
    """Retain the two-value API while accepting the shared /1, /2 and /3 formats."""
    return backups.read_backup(data)
