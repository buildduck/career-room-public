"""Signed, explicit, whole-directory updates. No AI, credentials or publication.

The online channel is disabled until the publisher pins a repository and keys.
Offline ZIPs use exactly the same signature/asset verification. Recovery restores
code, never silently rewinds a user's SQLite database or imported originals.
"""
from __future__ import annotations
import base64
from contextlib import contextmanager, closing, ExitStack
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
import uuid
import zipfile

import release_info as release
from release_feed import FeedError, canonical_bytes, verify_index, select_release
from update_guard import UpdateBusy, active_in, file_lock, registry, install_registry, lease_active

MAX_PACKAGE = 512 * 1024 * 1024
MAX_UNPACKED = 1024 * 1024 * 1024
MAX_FILES = 20000
MAX_OFFLINE_UPLOAD = 128 * 1024 * 1024
CHECK_INTERVAL = 86400
MANUAL_CHECK_INTERVAL = 15
MANIFEST = 'update-manifest.json'
SIGNATURE = 'update-signature.json'
TERMINAL = {'complete', 'partial', 'rolled_back', 'error'}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ValueError('업데이트 기록이 링크라서 중단했어요.')
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.update-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
        sync_dir(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def sync_dir(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)


def load_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('중복된 JSON 항목입니다.')
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def safe_relative(name):
    if not isinstance(name, str) or not name or len(name) > 1000 or '\\' in name or '\x00' in name:
        raise ValueError('안전하지 않은 업데이트 파일 경로입니다.')
    parts = name.split('/')
    if any(p in ('', '.', '..') or ':' in p or p.endswith((' ', '.')) or
           re.fullmatch(r'(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?', p) for p in parts):
        raise ValueError('안전하지 않은 업데이트 파일 경로입니다.')
    if name.startswith('/') or any(ord(c) < 32 for c in name):
        raise ValueError('안전하지 않은 업데이트 파일 경로입니다.')
    return PurePosixPath(name)


def link_target(name, target):
    if not isinstance(target, str) or not target or '\\' in target or target.startswith('/') or ':' in target or '\x00' in target:
        raise ValueError('업데이트 링크가 앱 밖을 가리켜요.')
    stack = list(PurePosixPath(name).parent.parts)
    for part in target.split('/'):
        if part == '..':
            if not stack: raise ValueError('업데이트 링크가 앱 밖을 가리켜요.')
            stack.pop()
        elif part not in ('', '.'):
            stack.append(part)
    return '/'.join(stack)


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', value):
        raise ValueError('지원하지 않는 버전 형식입니다.')
    return tuple(map(int, value.split('.')))


def architecture():
    return {'aarch64': 'arm64', 'amd64': 'x86_64'}.get(platform.machine().lower(), platform.machine().lower())


def signature_check(manifest_bytes, signature_bytes, keys):
    info = load_json(signature_bytes)
    if not isinstance(info, dict) or set(info) != {'key_id', 'signature'}:
        raise ValueError('업데이트 서명 형식이 올바르지 않아요.')
    if not keys or info.get('key_id') not in keys:
        raise ValueError('신뢰할 수 있는 배포 서명키가 없어요. 공식 서명키가 포함된 전환 버전이 필요합니다.')
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise ValueError('업데이트 서명 검증에 cryptography가 필요해요. 현재 Python 환경에 설치한 뒤 다시 요청해 주세요. 기존 자료 조회·작성은 그대로 사용할 수 있어요.') from exc
    try:
        key = base64.b64decode(keys[info['key_id']], validate=True)
        signature = base64.b64decode(info['signature'], validate=True)
        if len(key) != 32 or len(signature) != 64: raise ValueError()
        Ed25519PublicKey.from_public_bytes(key).verify(signature, manifest_bytes)
    except Exception as exc:
        raise ValueError('업데이트 서명 검증에 실패했어요. 기존 설치는 바꾸지 않았습니다.') from exc


def verify_package(package, *, keys, installed, kind, system=None, arch=None):
    """Verify exact signed bytes and every payload member BEFORE any extraction."""
    package = Path(package)
    if package.is_symlink() or not package.is_file() or package.stat().st_size > MAX_PACKAGE:
        raise ValueError('업데이트 ZIP이 없거나 너무 커요.')
    with zipfile.ZipFile(package) as bundle:
        entries = bundle.infolist()
        if len(entries) > MAX_FILES + 2: raise ValueError('업데이트 파일이 너무 많아요.')
        if any(e.orig_filename != e.filename or e.flag_bits & 1 for e in entries):
            raise ValueError('변형된 경로 또는 암호화된 업데이트 파일은 사용할 수 없어요.')
        names = [e.filename for e in entries]
        if len(names) != len(set(n.casefold() for n in names)):
            raise ValueError('중복된 업데이트 파일 경로입니다.')
        if MANIFEST not in names or SIGNATURE not in names:
            raise ValueError('공식 업데이트 서명·명세가 없는 ZIP입니다. 일반 설치 ZIP은 업데이트 파일이 아니에요.')
        if bundle.getinfo(MANIFEST).file_size > 8 * 1024 * 1024 or bundle.getinfo(SIGNATURE).file_size > 4096:
            raise ValueError('업데이트 명세가 너무 커요.')
        raw = bundle.read(MANIFEST)
        signature_check(raw, bundle.read(SIGNATURE), keys)
        manifest = load_json(raw)
        if manifest.get('format') != release.UPDATE_FORMAT or manifest.get('kind') != kind or manifest.get('channel') != 'stable':
            raise ValueError('이 설치 방식에서 지원하지 않는 업데이트예요.')
        version_tuple(manifest.get('version'))
        if version_tuple(manifest['version']) <= version_tuple(installed['version']) or type(manifest.get('sequence')) is not int or manifest['sequence'] <= installed.get('sequence', 0):
            raise ValueError('같거나 이전 버전은 적용하지 않아요. 실패 복구는 별도 복구 기능을 사용하세요.')
        if not isinstance(manifest.get('release_id'), str) or not re.fullmatch(r'[a-zA-Z0-9._-]{1,100}', manifest['release_id']):
            raise ValueError('잘못된 배포 ID입니다.')
        for key in ('min_updater', 'data_schema', 'read_schema_min', 'read_schema_max', 'contract_version'):
            if type(manifest.get(key)) is not int: raise ValueError('호환성 정보가 없어요.')
        if manifest['min_updater'] > release.UPDATER_VERSION or manifest['contract_version'] != release.CONTRACT_VERSION or not manifest['read_schema_min'] <= installed['data_schema'] <= manifest['read_schema_max'] or manifest['data_schema'] != installed['data_schema']:
            raise ValueError('현재 자료 형식과 호환되지 않아요. 기존 자료는 변경하지 않았습니다.')
        if manifest.get('platform') not in ('any', system or sys.platform) or manifest.get('arch') not in ('any', arch or architecture()):
            raise ValueError('이 컴퓨터용 업데이트가 아니에요.')
        files = manifest.get('files')
        if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
            raise ValueError('업데이트 파일 목록이 올바르지 않아요.')
        if set(names) != {MANIFEST, SIGNATURE} | {'payload/' + name for name in files}:
            raise ValueError('서명 목록과 실제 업데이트 파일이 달라요.')
        folded = set(); total = 0
        for name, item in files.items():
            path = safe_relative(name)
            if name.casefold() in folded: raise ValueError('중복된 파일 경로입니다.')
            folded.add(name.casefold())
            if not isinstance(item, dict) or item.get('type') not in ('file', 'symlink') or type(item.get('size')) is not int or item['size'] < 0 or not re.fullmatch('[a-f0-9]{64}', item.get('sha256', '')):
                raise ValueError('파일 무결성 정보가 올바르지 않아요.')
            if type(item.get('mode')) is not int or item['mode'] & ~0o777:
                raise ValueError('업데이트 파일 권한이 올바르지 않아요.')
            entry = bundle.getinfo('payload/' + name)
            total += entry.file_size
            if entry.file_size != item['size'] or total > MAX_UNPACKED or entry.flag_bits & 1:
                raise ValueError('업데이트 압축 크기 또는 파일 크기가 올바르지 않아요.')
            if entry.file_size > 1024 * 1024 and entry.file_size > max(entry.compress_size, 1) * 1000:
                raise ValueError('비정상 압축률의 업데이트를 차단했어요.')
            raw_mode = entry.external_attr >> 16
            if stat.S_IFMT(raw_mode) not in (0, stat.S_IFREG, stat.S_IFLNK):
                raise ValueError('지원하지 않는 파일 형식입니다.')
            if (stat.S_ISLNK(raw_mode)) != (item['type'] == 'symlink'):
                raise ValueError('업데이트 링크 정보가 달라요.')
            if any(str(parent) in files for parent in path.parents if str(parent) != '.'):
                raise ValueError('파일 또는 링크 아래에 파일을 쓸 수 없어요.')
            digest = hashlib.sha256()
            with bundle.open(entry) as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''): digest.update(block)
            if digest.hexdigest() != item['sha256']:
                raise ValueError('업데이트 파일이 변조되었거나 다운로드가 불완전해요.')
            if item['type'] == 'symlink':
                if kind != 'app' or manifest['platform'] != 'darwin' or item['size'] > 4096:
                    raise ValueError('허용되지 않은 업데이트 링크예요.')
                target = bundle.read(entry).decode('utf-8')
                if target != item.get('target'): raise ValueError('링크 정보가 달라요.')
                link_target(name, target)
        if release.RELEASE_FILE not in files or files[release.RELEASE_FILE]['type'] != 'file':
            raise ValueError('설치 버전 정보가 없어요.')
        embedded = load_json(bundle.read('payload/' + release.RELEASE_FILE))
        for key in ('version', 'release_id', 'sequence', 'kind', 'data_schema', 'contract_version'):
            if embedded.get(key) != manifest.get(key): raise ValueError('서명된 버전과 실행 코드 버전 정보가 달라요.')
        return manifest


def extract_verified(package, manifest, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    with zipfile.ZipFile(package) as bundle:
        # Symlinks last. No write ever traverses an archive-created symlink.
        for name, item in sorted(manifest['files'].items(), key=lambda pair: pair[1]['type'] == 'symlink'):
            target = destination.joinpath(*safe_relative(name).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            if item['type'] == 'symlink':
                target.symlink_to(item['target'])
            else:
                with bundle.open('payload/' + name) as source, target.open('xb') as output:
                    shutil.copyfileobj(source, output)
                    output.flush(); os.fsync(output.fileno())
                target.chmod(item['mode'] & 0o755)
    for path in destination.rglob('*'):
        if path.is_symlink() and (not path.resolve().is_relative_to(destination.resolve()) or not path.resolve().exists()):
            raise ValueError('앱 외부 또는 존재하지 않는 위치의 링크예요.')
    sync_dir(destination)


def regular_size(path):
    total = 0
    for directory, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = [n for n in dirs if n not in ('.updates', '.git') and not n.startswith('.careerroom-update-') and not (Path(directory) / n).is_symlink()]
        for name in files:
            file = Path(directory) / name
            if not file.is_symlink(): total += file.stat().st_size
    return total


def copy_private(source, target, exclude=()):
    """No external symlinks followed; no original moved or deleted."""
    excluded = {Path(p).resolve() for p in exclude}
    def ignore(directory, names):
        return [n for n in names if n in ('.updates', '.git', '__pycache__') or n.startswith('.careerroom-update-') or
                (Path(directory)/n).resolve() in excluded]
    if Path(source).is_dir(): shutil.copytree(source, target, symlinks=True, ignore=ignore)


def db_fingerprint(data_dir):
    database = Path(data_dir) / 'career.sqlite3'
    if database.is_symlink() or not database.is_file(): raise ValueError('연결된 기존 자료 DB가 없어요. 빈 DB는 만들지 않습니다.')
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok': raise ValueError('자료 DB 무결성 검사를 통과하지 못했어요.')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='records' AND type='table'").fetchone(): raise ValueError('커리어룸 DB가 아니에요.')
        digest = hashlib.sha256()
        for row in db.execute('SELECT kind,id,data FROM records ORDER BY kind,id'):
            digest.update(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode())
        return digest.hexdigest()


class OfficialRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        check_official_url(newurl)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def check_official_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443) or parsed.hostname not in ('api.github.com', 'github.com', 'raw.githubusercontent.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'):
        raise ValueError('공식 배포 주소가 아니에요.')
    if parsed.hostname == 'raw.githubusercontent.com' and not re.fullmatch(r'/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/[a-f0-9]{40}/stable/release-index(?:-signature)?\.json', parsed.path):
        raise ValueError('서명된 공식 업데이트 목록 주소가 아니에요.')


def fetch(url, maximum):
    check_official_url(url)
    request = Request(url, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'CareerRoom-Updater/1'})
    with build_opener(ProxyHandler({}), OfficialRedirects()).open(request, timeout=15) as response:
        check_official_url(response.url)
        length = response.headers.get('Content-Length')
        if length and int(length) > maximum: raise ValueError('다운로드 파일이 너무 커요.')
        raw = response.read(maximum + 1)
        if len(raw) > maximum: raise ValueError('다운로드 파일이 너무 커요.')
        return raw


class UpdateManager:
    def __init__(self, data_dir, project=None, *, install_root=None, kind=None, keys=None, feed=None):
        if Path(data_dir).is_symlink() or (project and Path(project).is_symlink()):
            raise ValueError('자료·프로젝트 폴더 자체의 링크는 업데이트하지 않아요.')
        self.data = Path(data_dir).resolve()
        self.project = Path(project).resolve() if project else None
        self.kind = kind or ('app' if getattr(sys, 'frozen', False) else 'skill')
        if install_root is not None:
            self.target = Path(install_root).absolute()
        elif self.kind == 'app':
            executable = Path(sys.executable).absolute()
            self.target = next((p for p in executable.parents if p.suffix == '.app'), executable.parent)
        elif self.project:
            self.target = self.project / '.agents/skills/career-room'
        else:
            self.target = Path(__file__).resolve().parents[2]
        self.root = registry(self.data)
        self.keys = release.TRUSTED_UPDATE_KEYS if keys is None else keys
        self.feed = release.OFFICIAL_RELEASE_REPO if feed is None else feed
        self.latest_file = self.root / ('latest-' + sha(str(self.target.resolve()).encode())[:20] + '.json')
        self.feed_file = self.root / ('feed-' + sha((self.kind + ':' + str(self.feed) + ':' + sys.platform + ':' + architecture()).encode())[:20] + '.json')
        # Shared across app/skill and OS: a signed index can never move backward.
        self.trust_file = self.root / ('index-' + sha(str(self.feed).encode())[:20] + '.json')

    def cached_feed(self):
        try: return load_json(self.feed_file.read_bytes())
        except (OSError, ValueError): return {}

    def previous_index(self):
        message = '저장된 업데이트 검증 기록을 읽거나 확인할 수 없어 업데이트를 중단했어요. 기존 기록을 삭제하지 말고 복구해 주세요. 기존 설치와 자료는 유지합니다.'
        try:
            info = self.trust_file.lstat()
        except FileNotFoundError:
            return None  # Only absence before opening is a first-use checkpoint.
        except (OSError, UnicodeError):
            raise FeedError('checkpoint_invalid', message) from None
        try:
            if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError()
            previous = load_json(self.trust_file.read_bytes().decode('utf-8'))
            canonical_bytes(previous)  # Reject nonfinite JSON and invalid Unicode.
            if not isinstance(previous, dict) or type(previous.get('index_sequence')) is not int or previous['index_sequence'] <= 0:
                raise ValueError()
            if previous.get('repository', self.feed) != self.feed:
                raise ValueError()
            digests = [previous[key] for key in ('_sha256', 'sha256') if key in previous]
            if any(not isinstance(value, str) or not re.fullmatch('[a-f0-9]{64}', value) for value in digests) or len(set(digests)) > 1:
                raise ValueError()
            for field in ('revoked_key_ids', 'withdrawn_release_ids'):
                identifiers = previous.get(field, [])
                if (not isinstance(identifiers, list) or
                        any(not isinstance(value, str) or value in ('.', '..') or not re.fullmatch(r'[A-Za-z0-9._-]{1,100}', value) for value in identifiers) or
                        len(set(identifiers)) != len(identifiers)):
                    raise ValueError()
            return previous
        except (OSError, UnicodeError, ValueError, RecursionError):
            # An existing but unreadable/invalid checkpoint must never reset trust.
            raise FeedError('checkpoint_invalid', message) from None

    def installed(self):
        path = self.target / release.RELEASE_FILE
        info = load_json(path.read_bytes()) if path.is_file() and not path.is_symlink() else release.metadata(self.kind)
        return dict(info, path=str(self.target))

    def supported(self):
        if not self.target.is_dir() or self.target.is_symlink(): return False
        if any((p / '.git').exists() for p in (self.target, *self.target.parents)): return False
        if not (self.target / release.RELEASE_FILE).is_file(): return False
        if any(p.is_symlink() for p in (self.target, *self.target.parents)): return False
        # Data may not live inside an executable directory that will be replaced.
        if self.data.resolve().is_relative_to(self.target.resolve()): return False
        return True

    def current(self):
        try:
            transaction_id = load_json(self.latest_file.read_bytes())['id']
            if not re.fullmatch('[a-f0-9]{32}', transaction_id): raise ValueError()
            return load_json((self.root / 'transactions' / transaction_id / 'journal.json').read_bytes())
        except (OSError, ValueError, KeyError): return None

    def status(self):
        transaction = self.current()
        cached = self.cached_feed()
        message = ('업데이트 파일을 선택해 검증할 수 있어요.' if self.supported() else
                   '소스 체크아웃 또는 전환 전 설치입니다. 이 경로의 코드는 자동 교체하지 않아요.')
        if cached.get('error'):
            message = '새 버전을 조회하지 못했어요. 기존 자료 작업은 계속할 수 있으며 나중에 다시 확인해 주세요.'
        if cached.get('error_code') == 'not_published':
            message = '공식 배포가 아직 공개되지 않았어요. 기존 자료 작업과 서명된 업데이트 파일 선택은 사용할 수 있어요.'
        status = transaction['status'] if transaction else ('available' if cached.get('available') else 'idle')
        installed=self.installed()
        runtime=release.runtime_identity()
        connection=None
        try:
            with closing(sqlite3.connect((self.data/'career.sqlite3').resolve().as_uri()+'?mode=ro',uri=True,timeout=.1)) as db:
                row=db.execute("SELECT data FROM records WHERE kind='settings' AND id='codex_connection'").fetchone()
                if row: connection=load_json(row[0])
        except (sqlite3.Error,OSError,ValueError): pass
        runtime_matches=runtime['release_id']==installed['release_id'] and Path(runtime['runtime_path']).is_relative_to(self.target)
        connected=bool(connection and lease_active(self.data,connection.get('lease_id')) and
                       (connection.get('runtime') or {}).get('release_id')==installed['release_id'] and
                       connection.get('data_dir')==str(self.data.resolve()) and
                       Path((connection.get('runtime') or {}).get('runtime_path','/')).is_relative_to(self.target))
        fresh = bool(cached.get('verified_at') and time.time() - cached['verified_at'] < CHECK_INTERVAL and
                     cached.get('expires_at_epoch', 0) > time.time() and not cached.get('error'))
        source = cached.get('source_state', 'not_configured' if not self.feed or not self.keys else 'unchecked')
        return dict(installed=installed, runtime=runtime, runtime_matches_installed=runtime_matches,
                    mcp_version_verified=connected,reconnect_required=not connected,enabled=self.supported(),
                    feed_configured=bool(self.feed), signature_configured=bool(self.keys),
                    status=status, message=(transaction or {}).get('message') or message,
                    available=cached.get('available'), feed_error=cached.get('error'), transaction=transaction,
                    feed_error_code=cached.get('error_code'), retryable=cached.get('retryable', True),
                    next_action=cached.get('next_action', '공식 새 버전을 확인하거나 서명된 업데이트 ZIP을 선택하세요.'),
                    checked_at=cached.get('checked_at'), retry_after=cached.get('retry_after'),
                    online_available=bool(fresh and cached.get('available')), source_state=source,
                    max_offline_bytes=MAX_OFFLINE_UPLOAD, index_sequence=cached.get('index_sequence'),
                    publication_state=source if source in ('not_published','not_configured','offline','rate_limited') or fresh else 'unknown',
                    can_apply=self.supported() and bool(self.keys) and status == 'verified')

    def check(self, force=False):
        if not self.feed or not self.keys: return self.status()
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', self.feed): raise ValueError('공식 배포 설정이 올바르지 않아요.')
        cached = self.cached_feed()
        now = time.time()
        interval = MANUAL_CHECK_INTERVAL if force else CHECK_INTERVAL
        if cached.get('retry_after', 0) and cached['retry_after'] > now: return self.status()
        if now - cached.get('checked_at', 0) < interval: return self.status()
        self.refresh_index()
        return self.status()

    def refresh_index(self):
        """Fresh signed lookup; no SQLite lease or installation mutation held here.

        Pin both metadata files to one immutable Git commit to avoid mixing two
        publication commits. No account token is ever read by a product client.
        """
        cached = self.cached_feed()
        now = time.time()
        if not self.feed or not self.keys or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', self.feed):
            raise ValueError('공식 배포 주소·서명키 설정이 올바르지 않아요.')
        if cached.get('retry_after', 0) and cached['retry_after'] > now:
            raise ValueError('조회 제한이 끝난 뒤 다시 확인해 주세요. 기존 설치는 유지합니다.')
        try:
            commit = load_json(fetch('https://api.github.com/repos/' + self.feed + '/commits/' + release.RELEASE_INDEX_BRANCH, 2 * 1024 * 1024))
            revision = commit.get('sha')
            if not isinstance(revision, str) or not re.fullmatch('[a-f0-9]{40}', revision):
                raise ValueError('공식 배포 목록의 커밋 정보가 올바르지 않아요.')
            base = 'https://raw.githubusercontent.com/' + self.feed + '/' + revision + '/'
            raw = fetch(base + release.RELEASE_INDEX_PATH, 2 * 1024 * 1024)
            signatures = fetch(base + release.RELEASE_INDEX_SIGNATURE_PATH, 16384)
            # Serialize the high-water mark across app and skill; networking was
            # done before this short local file lock, never inside a DB lock.
            with file_lock(self.root / 'index.lock'):
                previous = self.previous_index()
                index = verify_index(raw, signatures, keys=self.keys, repository=self.feed, previous=previous)
                selection = select_release(index, installed=self.installed(), kind=self.kind,
                                           system=sys.platform, arch=architecture(), trusted_keys=self.keys)
                write_json(self.trust_file, dict(index, _sha256=sha(raw)))
            from datetime import datetime
            expiry = datetime.fromisoformat(index['expires_at'].replace('Z', '+00:00')).timestamp()
            available = selection['available']
            result = dict(checked_at=now, verified_at=now, available=available,
                          index_sequence=index['index_sequence'], commit=revision,
                          expires_at_epoch=expiry, source_state='available' if available else {'up_to_date':'current', 'incompatible':'compatible_version_unavailable'}.get(selection['reason_code'], selection['reason_code']),
                          next_action=selection['message'], error=None, error_code=None, retry_after=None, retryable=True)
            write_json(self.feed_file, result)
            return index, available
        except Exception as exc:
            code, message, backoff = 'invalid_index', '공식 배포 목록 검증에 실패했어요. 기존 설치를 유지합니다.', 60
            if isinstance(exc, HTTPError):
                if exc.code == 404:
                    code, message, backoff = 'not_published', '공식 업데이트 배포가 아직 공개되지 않았어요.', 60
                elif exc.code in (403, 429):
                    code, message, backoff = 'rate_limited', '배포 서버의 조회 제한에 도달했어요. 잠시 뒤 다시 확인해 주세요.', 3600
                    try: backoff = max(60, min(86400, int(exc.headers.get('Retry-After', 3600))))
                    except (TypeError, ValueError): pass
                else: code, message = 'network_error', '배포 서버에 연결하지 못했어요. 잠시 뒤 다시 확인해 주세요.'
            elif isinstance(exc, (TimeoutError, URLError, ConnectionError, OSError)):
                code, message = 'offline', '인터넷 연결을 확인해 주세요. 기존 자료와 설치는 그대로 사용할 수 있어요.'
            elif isinstance(exc, FeedError):
                code = exc.code
                message = str(exc)
            write_json(self.feed_file, dict(cached, checked_at=now, error=message, error_code=code,
                                          source_state=code, retry_after=now+backoff, retryable=True,
                                          next_action='기존 자료 작업을 계속하거나 잠시 뒤 다시 확인하세요.'))
            return None, None

    def assert_online_candidate(self, journal):
        expected = journal.get('online_candidate')
        if not expected: return
        index, current = self.refresh_index()
        if not index or not current:
            raise ValueError('최신 배포 목록을 확인하지 못했거나 배포가 철회되었어요. 적용하지 않고 기존 설치를 유지합니다.')
        if any(current.get(key) != expected.get(key) for key in ('release_id', 'version', 'sequence', 'sha256', 'size', 'signing_key_id')):
            raise ValueError('준비 후 공식 배포가 바뀌었어요. 새 버전을 다시 확인하고 검증해 주세요.')

    @contextmanager
    def locked(self):
        # Install lock also serializes two data folders pointing at one app.
        key = sha(str(self.target.resolve()).encode())[:20]
        with file_lock(self.root / 'update.lock'), file_lock(self.target.parent / ('.careerroom-update-' + key + '.lock')):
            yield

    def save(self, journal, **changes):
        journal.update(changes, updated_at=time.time())
        write_json(self.root / 'transactions' / journal['id'] / 'journal.json', journal)
        write_json(self.latest_file, {'id': journal['id']})
        return journal

    def stage_path(self,journal):
        base=Path(journal['work'])/'new'
        return base/self.target.name if self.kind=='app' else base

    @contextmanager
    def registry_locks(self):
        with ExitStack() as stack:
            roots=[self.root,install_registry(self.target)]
            for root in sorted(roots):stack.enter_context(file_lock(root/'registry.lock',timeout=5))
            yield roots

    def clear_maintenance(self,journal):
        for root in (self.root,install_registry(self.target)):
            path=root/'maintenance.json'
            if path.exists() and load_json(path.read_bytes()).get('transaction')==journal['id']:
                path.unlink()

    def ensure_runner(self,journal):
        work=Path(journal['work'])
        runner=work/'recovery-runner'
        if not runner.exists():
            temporary=work/('runner-'+uuid.uuid4().hex)
            temporary.mkdir()
            try:
                if getattr(sys,'frozen',False):
                    shutil.copytree(self.target,temporary/self.target.name,symlinks=True)
                else:
                    for name in ('updates.py','update_guard.py','update_runner.py','release_info.py','release_feed.py'):
                        shutil.copy2(Path(__file__).parent/name,temporary/name)
                os.replace(temporary,runner)
            finally:
                if temporary.exists():shutil.rmtree(temporary)
        if getattr(sys,'frozen',False):
            executable=runner/self.target.name/('Contents/MacOS/CareerRoom' if sys.platform=='darwin' else 'CareerRoom.exe')
            command=[str(executable),'--update-runner']
        else:command=[sys.executable,str(runner/'update_runner.py')]
        command+=['--data-dir',str(self.data),'--transaction',journal['id']]
        # This entry point remains available even between the two directory renames.
        home=self.project if self.project else self.target.parent
        home.mkdir(parents=True,exist_ok=True)
        recovery=home/('CareerRoom-update-recovery-'+journal['id']+('.cmd' if os.name=='nt' else '.command'))
        if not recovery.exists():
            args=command+['--recover']
            if os.name=='nt':
                text=('@echo off\r\nsetlocal DisableDelayedExpansion\r\nchcp 65001 >nul\r\n'
                      +' '.join('"'+a.replace('%','%%')+'"' for a in args)
                      +'\r\nset "careerroom_update_exit_code=%errorlevel%"\r\npause\r\n'
                       'endlocal & exit /b %careerroom_update_exit_code%\r\n')
            else:text='#!/bin/sh\nexec '+shlex.join(args)+'\n'
            with recovery.open('x',encoding='utf-8',newline='') as stream:
                stream.write(text);stream.flush();os.fsync(stream.fileno())
            recovery.chmod(0o700)
        self.save(journal,runner_command=command,recovery_path=str(recovery))
        return command

    def assert_package_policy(self, package, manifest, online_candidate=None):
        previous_index = self.previous_index() or {}
        with zipfile.ZipFile(package) as archive:
            package_key = load_json(archive.read(SIGNATURE))['key_id']
        if package_key in previous_index.get('revoked_key_ids', []) or manifest['release_id'] in previous_index.get('withdrawn_release_ids', []):
            raise ValueError('철회된 배포 또는 폐기된 키로 서명한 업데이트는 적용하지 않아요.')
        if online_candidate:
            if (sha(Path(package).read_bytes()) != online_candidate['sha256'] or
                    Path(package).stat().st_size != online_candidate['size'] or
                    package_key != online_candidate['signing_key_id'] or
                    any(manifest.get(key) != online_candidate.get(key) for key in ('version','release_id','sequence','data_schema','read_schema_min','read_schema_max','contract_version','min_updater','kind','platform','arch'))):
                raise ValueError('공식 배포 목록과 실제 업데이트 파일이 달라요. 기존 설치는 유지했습니다.')

    def prepare(self, package, *, online_candidate=None):
        if not self.supported(): raise ValueError('소스 체크아웃·사용자 자료가 실행 코드 안에 있는 설치는 자동 교체하지 않아요. 전환 배포본을 사용해 주세요.')
        with self.locked():
            previous = self.current()
            if previous and previous['status'] not in TERMINAL | {'verified'}:
                raise UpdateBusy('진행 중인 업데이트를 먼저 복구하거나 마쳐 주세요.')
            installed = self.installed()
            manifest = verify_package(package, keys=self.keys, installed=installed, kind=self.kind)
            self.assert_package_policy(package, manifest, online_candidate)
            wanted = sum(f['size'] for f in manifest['files'].values()) + regular_size(self.target) * 2 + regular_size(self.data) * 2
            if self.project and not self.project.resolve().is_relative_to(self.data.resolve()): wanted += regular_size(self.project)
            if shutil.disk_usage(self.target.parent).free < wanted + 32 * 1024 * 1024 or shutil.disk_usage(self.data).free < regular_size(self.data) * 2 + 32 * 1024 * 1024:
                raise ValueError('업데이트와 복구 지점을 만들 디스크 공간이 부족해요. 기존 자료와 백업은 삭제하지 않았습니다.')
            identifier = uuid.uuid4().hex
            work = self.target.parent / ('.careerroom-update-' + identifier)
            work.mkdir(mode=0o700)
            package_copy = work / 'package.zip'
            shutil.copyfile(package, package_copy)
            # Reverify the private copy, preventing source-file replacement during preparation.
            manifest = verify_package(package_copy, keys=self.keys, installed=installed, kind=self.kind)
            self.assert_package_policy(package_copy, manifest, online_candidate)
            journal = dict(id=identifier, status='verified', target=str(self.target), data_dir=str(self.data),
                           project=str(self.project) if self.project else None, kind=self.kind, work=str(work),
                           installed=installed, manifest=manifest, package_sha256=sha(package_copy.read_bytes()),
                           message='서명과 파일 검증을 마쳤어요. 적용하면 사용 중인 앱·Codex 연결이 종료되기를 기다려요.',
                           source='online' if online_candidate else 'offline', online_candidate=online_candidate,
                           offline_notice=None if online_candidate else '파일 서명은 확인했지만 최신 배포 철회 여부는 온라인 조회 없이는 확인할 수 없어요.',
                           preserved_files=[], reconnect_required=True, backup_path=None,
                           created_at=time.time(), data_schema=installed['data_schema'])
            extract_verified(package_copy,manifest,self.stage_path(journal))
            self.save(journal)
            self.ensure_runner(journal)
        return self.status()

    def download(self):
        if not self.feed or not self.keys: raise ValueError('공식 배포 주소와 서명키가 포함된 전환 버전이 필요해요.')
        index, available = self.refresh_index()
        if not index or not available: raise ValueError('최신 공식 업데이트를 확인하지 못했어요. 기존 설치는 변경하지 않았습니다.')
        raw = fetch(available['url'], MAX_PACKAGE)
        if len(raw) != available['size'] or sha(raw) != available['sha256']:
            raise ValueError('다운로드가 불완전하거나 공식 배포 목록과 달라요. 기존 설치는 유지합니다.')
        self.root.mkdir(parents=True, exist_ok=True)
        # Windows cannot reopen a still-open NamedTemporaryFile for validation.
        with tempfile.TemporaryDirectory(dir=self.root, prefix='download-') as directory:
            path=Path(directory)/'update.zip'
            path.write_bytes(raw)
            return self.prepare(path, online_candidate=available)

    def snapshot(self, journal):
        backup = Path(journal['work']) / 'snapshot'
        backup.mkdir(mode=0o700)
        copy_private(self.data, backup / 'data', exclude=[journal['work']])
        source = self.data / 'career.sqlite3'
        for ending in ('-wal', '-shm'): (backup / 'data' / ('career.sqlite3' + ending)).unlink(missing_ok=True)
        with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as db, closing(sqlite3.connect(backup / 'data' / 'career.sqlite3')) as destination:
            db.backup(destination)
        if self.project and not self.project.resolve().is_relative_to(self.data.resolve()):
            copy_private(self.project, backup / 'project', exclude=[self.data, journal['work']])
        # Native launcher preferences live immediately above its DB folder.
        for name in ('launcher.json', 'career-project.json'):
            path = self.data.parent / name
            if path.is_file() and not path.is_symlink(): shutil.copy2(path, backup / name)
        write_json(backup / 'snapshot.json', dict(data_fingerprint=db_fingerprint(self.data), data_schema=journal['data_schema'],
                   restore_policy='code_only_no_automatic_database_restore', created_at=time.time()))
        return backup

    def preserve_skill(self, journal):
        """Preserve unowned/edited files; keep reviewed upstream alternatives separately."""
        if self.kind != 'skill': return
        stage = Path(journal['work']) / 'new'
        try: ownership = load_json((self.project / '.career-room-owned.json').read_bytes()) if self.project else {}
        except (OSError, ValueError): ownership = {}
        if isinstance(ownership, dict) and 'files' in ownership: ownership = ownership['files']
        if not isinstance(ownership, dict): ownership = {}
        try: manifest = load_json((self.target / 'SKILL_RELEASE_MANIFEST.json').read_bytes()).get('files', {})
        except (OSError, ValueError): manifest = {}
        proposals = self.root / 'proposals' / journal['id']
        preserved = []
        for path in self.target.rglob('*'):
            relative = path.relative_to(self.target).as_posix()
            if path.is_symlink(): raise ValueError('스킬의 사용자 링크는 자동으로 교체하지 않아요.')
            if not path.is_file() or '__pycache__' in path.parts or relative == release.RELEASE_FILE: continue
            expected = ownership.get('.agents/skills/career-room/' + relative)
            if not expected:
                entry = manifest.get(relative, {})
                expected = entry.get('sha256') if isinstance(entry, dict) else entry
            if expected and sha(path.read_bytes()) == expected: continue
            incoming = stage / relative
            if incoming.is_dir() or any(parent.is_file() for parent in incoming.parents if parent.is_relative_to(stage)):
                raise ValueError('기존 사용자 파일과 새 폴더의 경로가 충돌해요. 이전 설치를 유지했습니다: '+relative)
            if incoming.is_file() and incoming.read_bytes() == path.read_bytes(): continue
            if incoming.is_file():
                proposal = proposals / relative
                proposal.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(incoming, proposal)
            incoming.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, incoming)
            preserved.append(relative)
        self.save(journal, preserved_files=preserved, proposals_path=str(proposals) if preserved else None)

    def health(self, target, journal):
        # Tests and packages use the actual entry point; never a shell command from a manifest.
        if self.kind == 'skill':
            entry = Path(target) / 'scripts' / 'career_room.py'
            command = [sys.executable, '-I', str(entry), 'self-test']
        else:
            entry = Path(target) / ('Contents/MacOS/CareerRoom' if sys.platform == 'darwin' else 'CareerRoom.exe')
            output_file = Path(journal['work']) / 'native-self-test.json'
            output_file.unlink(missing_ok=True)
            command = [str(entry), '--self-test', '--self-test-output', str(output_file)]
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=90, cwd=target)
        if result.returncode != 0:
            raise ValueError('새 실행 코드 자체 검사가 실패했어요. 개인 자료로 AI를 실행하지 않았습니다.')
        # Native windowed builds may have no stdout; their nonzero exit still fails.
        if self.kind == 'skill':
            try: output = load_json(result.stdout)
            except ValueError as exc: raise ValueError('새 스킬이 정상 검사 결과를 반환하지 않았어요.') from exc
            if not output.get('ok') or output.get('release_id') != journal['manifest']['release_id']:
                raise ValueError('새 스킬 실행 버전이 배포 버전과 달라요.')
        else:
            try: output = load_json(output_file.read_bytes())
            except (OSError, ValueError) as exc: raise ValueError('새 앱의 자체 검사 결과를 확인하지 못했어요.') from exc
            if not output.get('ok') or output.get('release_id') != journal['manifest']['release_id']:
                raise ValueError('새 앱 실행 버전이 배포 버전과 달라요.')
        db_fingerprint(self.data)

    def refresh_project(self, journal):
        if not self.project:return {'preserved_files':[]}
        if self.kind == 'skill':
            command = [sys.executable, '-I', str(self.target / 'scripts/career_room.py'), 'refresh-project', '--project', str(self.project)]
            result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=60)
            if result.returncode: raise ValueError('스킬은 갱신했지만 프로젝트 규칙 갱신을 확인하지 못했어요.')
            return load_json(result.stdout)
        output = Path(journal['work']) / 'project-refresh.json'
        executable = self.target / ('Contents/MacOS/CareerRoom' if sys.platform == 'darwin' else 'CareerRoom.exe')
        result = subprocess.run([str(executable), '--refresh-project', str(self.project), '--data-dir', str(self.data), '--self-test-output', str(output)],
                                capture_output=True, timeout=60)
        if result.returncode or not output.is_file(): raise ValueError('앱은 갱신했지만 프로젝트 스킬 갱신을 확인하지 못했어요.')
        return load_json(output.read_bytes())

    def schedule(self, transaction_id, *, wait_pid=None, restart=False):
        pending = self.current()
        if pending and pending['id'] == transaction_id: self.assert_online_candidate(pending)
        with self.locked():
            journal = self.current()
            if not journal or journal['id'] != transaction_id or journal['status'] != 'verified': raise ValueError('검증을 마친 현재 업데이트를 선택해 주세요.')
            self.save(journal, status='waiting_for_idle', message='앱과 Codex 연결이 종료되면 적용해요. 작성 중인 작업은 강제 종료하지 않습니다.', restart=bool(restart))
            try:
                command=self.ensure_runner(journal)+['--wait-pid',str(wait_pid or os.getpid())]
                with (Path(journal['work'])/'runner-output.txt').open('ab') as log:
                    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     # A Windows process locks its current directory. The
                                     # caller may be running from the app/skill being moved.
                                     cwd=journal['work'],
                                     start_new_session=os.name != 'nt', creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0)
            except Exception:
                self.save(journal, status='verified', message='업데이트 도구를 실행하지 못했어요. 기존 설치는 보존했습니다.')
                raise
        return self.status()

    def apply_pending(self, transaction_id, *, timeout=60, checkpoint=None):
        """Called only by an external runner after its parent process exits."""
        with self.locked():
            journal = self.current()
            if not journal or journal['id'] != transaction_id or journal['status'] not in ('verified', 'waiting_for_idle'):
                raise ValueError('적용할 업데이트 기록이 없어요.')
            end = time.monotonic() + timeout
            online_checked = None
            while True:
                # Do not perform network operations while holding registry/DB
                # maintenance locks. A long wait must refresh withdrawal state.
                if journal.get('online_candidate') and (online_checked is None or time.monotonic()-online_checked > 15):
                    try: self.assert_online_candidate(journal)
                    except ValueError as exc:
                        self.save(journal, status='verified', message=str(exc), online_check_required=True)
                        return self.status()
                    online_checked = time.monotonic()
                with self.registry_locks() as roots:
                    active = any(active_in(root) for root in roots)
                    if not active:
                        for root in roots:write_json(root/'maintenance.json',{'transaction':journal['id']})
                        break
                self.save(journal, status='waiting_for_idle', message='자료 작업 또는 Codex MCP 연결이 사용 중이에요. 작업을 마친 뒤 연결을 종료하고 다시 적용해 주세요.')
                if time.monotonic() >= end:
                    self.save(journal, status='verified', message='기다리는 동안 연결이 종료되지 않아 적용을 보류했어요. Codex 연결을 종료한 뒤 다시 적용해 주세요.')
                    return self.status()
                time.sleep(.2)
            try:
                if self.installed()['release_id'] != journal['installed']['release_id']: raise ValueError('준비 후 설치 버전이 달라졌어요. 다시 검증해 주세요.')
                package = Path(journal['work']) / 'package.zip'
                if sha(package.read_bytes()) != journal['package_sha256']: raise ValueError('검증 이후 업데이트 ZIP이 바뀌었어요.')
                manifest = verify_package(package, keys=self.keys, installed=journal['installed'], kind=self.kind)
                self.assert_package_policy(package, manifest, journal.get('online_candidate'))
                stage = self.stage_path(journal)
                # A crashed/prepared stage is not trusted; recreate it from verified bytes.
                if stage.exists(): shutil.rmtree(stage)
                extract_verified(package, journal['manifest'], stage)
                self.health(stage, journal)
                try: ownership_before=load_json((self.project/'.career-room-owned.json').read_bytes()) if self.project else {}
                except (OSError,ValueError): ownership_before={}
                self.preserve_skill(journal)
                backup = self.snapshot(journal)
                self.save(journal, status='backed_up', backup_path=str(backup), before_fingerprint=db_fingerprint(self.data))
                if checkpoint: checkpoint('backed_up')
                self.save(journal, status='applying', message='실행 코드를 교체하고 있어요.')
                previous = Path(journal['work']) / 'previous'
                os.replace(self.target, previous); sync_dir(self.target.parent)
                if checkpoint: checkpoint('old_moved')
                os.replace(stage, self.target); sync_dir(self.target.parent)
                self.save(journal, status='validating')
                if checkpoint: checkpoint('new_moved')
                self.health(self.target, journal)
                try:
                    project_result=self.refresh_project(journal)
                    project_preserved=project_result.get('preserved_files',[])
                    proposal_paths=[p for p in (journal.get('proposals_path'),project_result.get('proposals_path')) if p]
                    if proposal_paths:
                        journal['proposal_paths']=sorted(set(proposal_paths))
                        journal['proposals_path']=proposal_paths[0]
                    if self.kind=='skill' and self.project:
                        ownership_path=self.project/'.career-room-owned.json'
                        ownership_after=load_json(ownership_path.read_bytes())
                        for relative in journal['preserved_files']:
                            key='.agents/skills/career-room/'+relative
                            if key in ownership_before: ownership_after[key]=ownership_before[key]
                            else: ownership_after.pop(key,None)
                        write_json(ownership_path,ownership_after)
                    journal['preserved_files'] = sorted(set(journal['preserved_files'] + project_preserved))
                except Exception as exc:
                    # Code has passed validation. A project customization/refresh failure
                    # is partial, never a reason to overwrite user files or rewind data.
                    self.save(journal, status='partial', message=str(exc)[:1000], project_refresh_required=True)
                    return self.status()
                self.save(journal, status='partial' if journal['preserved_files'] else 'complete',
                          message=('업데이트했어요. 직접 수정한 파일을 유지했으니 새 제안본을 확인해 주세요.' if journal['preserved_files'] else '실행 코드 업데이트를 마쳤어요. Codex를 다시 연결해 실제 실행 버전을 확인해 주세요.'))
                return self.status()
            except Exception as exc:
                self.save(journal, error=str(exc)[:1000])
                return self._recover(journal)
            finally:
                if journal['status'] in TERMINAL:self.clear_maintenance(journal)

    def _recover(self, journal):
        previous = Path(journal['work']) / 'previous'
        if previous.is_dir():
            current_fingerprint = db_fingerprint(self.data)
            if current_fingerprint != journal.get('before_fingerprint') or journal.get('data_schema') != journal['manifest'].get('data_schema'):
                self.save(journal, status='recovery_required', message='업데이트 이후 자료 변경을 감지했어요. 현재 자료와 두 버전을 보존했으며 자동으로 과거 자료를 덮어쓰지 않았습니다.')
                return self.status()
            if self.target.exists():
                failed = Path(journal['work']) / ('failed-' + uuid.uuid4().hex)
                os.replace(self.target, failed)
            os.replace(previous, self.target); sync_dir(self.target.parent)
            self.save(journal, status='rolled_back', message='새 버전 검사를 통과하지 못해 이전 실행 코드를 복구했어요. 기존 자료와 수정 설정은 유지했습니다.')
        else:
            self.save(journal, status='error', message='업데이트를 적용하지 못했어요. 기존 설치와 자료는 변경하지 않았습니다.')
        self.clear_maintenance(journal)
        return self.status()

    def recover(self):
        with self.locked(), self.registry_locks() as roots:
            journal = self.current()
            if not journal: return self.status()
            if any(active_in(root) for root in roots): raise UpdateBusy('앱과 Codex 자료 연결을 종료한 뒤 복구해 주세요.')
            if journal['status'] in TERMINAL | {'verified'}:
                self.clear_maintenance(journal)
                return self.status()
            for root in roots:write_json(root/'maintenance.json',{'transaction':journal['id']})
            return self._recover(journal)
