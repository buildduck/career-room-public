#!/usr/bin/env python3
"""Prepare a NEW offline release candidate directory. Publication is impossible.

Inputs are already-built Mac, Windows and standalone skill installation ZIPs,
plus optional reviewed public source. Existing files are never overwritten.
Both prepare() and refresh_index() require operational feed/key pins. Tests use
synthetic keys with an isolated release_info configuration, never a bypass flag.
"""
import argparse
import ast
import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_update
import publisher
import release_info

INDEX_NAME = 'release-index.json'
SIGNATURE_NAME = 'release-index-signature.json'
INDEX_FORMAT = 'career-room-release-index/1'
VERSION = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
REPOSITORY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*')
MAX_INDEX_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class SigningKey:
    key_id: str
    key_path: Path
    password: bytes | None = field(default=None, repr=False)
    keychain_service: str | None = None
    keychain_account: str | None = None


@dataclass(frozen=True)
class BaselineInstaller:
    platform: str
    arch: str
    path: Path


def _feed():
    # No unsigned/legacy fallback if the runtime feed implementation is absent.
    import release_feed
    return release_feed


def _json(raw):
    if len(raw) > MAX_INDEX_BYTES:
        raise ValueError('Release metadata is too large')
    return json.loads(raw.decode('utf-8'), object_pairs_hook=build_update._unique_object)


def _version(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError('Version must be a canonical stable major.minor.patch')
    return tuple(int(part) for part in value.split('.'))


def _sequence(value):
    if type(value) is not int or not 0 < value < 2 ** 53:
        raise ValueError('index_sequence must be a positive integer below 2**53')


def _dates(now, expires_days):
    if type(expires_days) is not int or not 0 < expires_days <= 366:
        raise ValueError('Expiry must be between 1 and 366 days')
    now = datetime.now(timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() != timedelta(0):
        raise ValueError('Publication time must be timezone-aware UTC')
    now = now.replace(microsecond=0)
    stamp = lambda value: value.isoformat().replace('+00:00', 'Z')
    return now, stamp(now), stamp(now + timedelta(days=expires_days))


def _configured(repository, *, no_publish, test_only):
    if no_publish is not True:
        raise ValueError('no_publish is mandatory and cannot be disabled')
    if test_only is not False:
        raise ValueError('Test-key flags are forbidden for release candidates')
    if not isinstance(repository, str) or not REPOSITORY.fullmatch(repository):
        raise ValueError('Missing or invalid official repository')
    if not release_info.OFFICIAL_RELEASE_REPO or release_info.OFFICIAL_RELEASE_REPO != repository:
        raise ValueError('Official repository is not pinned in release_info')
    keys = dict(release_info.TRUSTED_UPDATE_KEYS)
    if not keys:
        raise ValueError('Operational public keys are not pinned in release_info')
    return keys


def _signers(signing_keys, keys):
    if not isinstance(signing_keys, (list, tuple)) or not 0 < len(signing_keys) <= 32:
        raise ValueError('At least one explicitly supplied operational signer is required')
    resolved, seen = [], set()
    for spec in signing_keys:
        if not isinstance(spec, SigningKey):
            raise ValueError('Use SigningKey objects for explicit signer inputs')
        publisher.check_key_id(spec.key_id)
        if spec.key_id in seen:
            raise ValueError('Duplicate signing key ID')
        seen.add(spec.key_id)
        password = spec.password
        if spec.keychain_service is not None or spec.keychain_account is not None:
            if password is not None:
                raise ValueError('Choose one signing passphrase source')
            password = publisher.read_password(keychain_service=spec.keychain_service,
                                               keychain_account=spec.keychain_account)
        key, material = build_update._signer(spec.key_path, spec.key_id, keys, False, password=password)
        resolved.append((SigningKey(spec.key_id, spec.key_path, password), key, material))
    metadata = [publisher.public_metadata(key, spec.key_id) for spec, key, _ in resolved]
    diagnosis = publisher.diagnose_keys(metadata, trusted_keys=keys)
    if not diagnosis['source_trust_store_matches']:
        raise ValueError('Signer public keys are not embedded in the source trust store')
    return resolved, metadata, diagnosis


def _verify(index, envelope, *, repository, keys, now, previous=None):
    return _feed().verify_index(index, envelope, repository=repository, keys=keys, now=now, previous=previous)


def _previous(index, signatures, *, repository, keys, now, index_sequence, allow_expired=False):
    if (index is None) != (signatures is None):
        raise ValueError('Previous index and signatures must be supplied together')
    if index is None:
        return None
    raw, envelope = _read_file(index, MAX_INDEX_BYTES), _read_file(signatures, 65536)
    try:
        verified = _verify(raw, envelope, repository=repository, keys=keys, now=now)
    except _feed().FeedError as exc:
        if not allow_expired or exc.code != 'expired':
            raise
        # Re-signing an expired authenticated ledger is a recovery operation.
        # The NEW index is still verified at the actual current time below.
        historical = datetime.fromisoformat(_json(raw)['expires_at'].replace('Z', '+00:00')) - timedelta(seconds=1)
        verified = _verify(raw, envelope, repository=repository, keys=keys, now=historical)
    if index_sequence <= verified['index_sequence']:
        raise ValueError('index_sequence must increase, independently of app sequence')
    return verified


def _read_file(path, limit):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError('Input must be a nonempty regular file within its size limit')
    with path.open('rb') as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Input exceeds size limit')
    return raw


def _new_index(previous, repository, index_sequence, published, expires):
    if previous is not None and datetime.fromisoformat(published.replace('Z', '+00:00')) < datetime.fromisoformat(previous['published_at'].replace('Z', '+00:00')):
        raise ValueError('New index publication time cannot move backwards')
    return {'format': INDEX_FORMAT, 'repository': repository, 'channel': 'stable',
            'index_sequence': index_sequence, 'published_at': published, 'expires_at': expires,
            'releases': [] if previous is None else previous['releases'],
            'withdrawn_release_ids': [] if previous is None else previous['withdrawn_release_ids'],
            'revoked_key_ids': [] if previous is None else previous['revoked_key_ids']}


def _signed(index, signers, *, repository, keys, now):
    raw = _feed().canonical_bytes(index)
    signatures = []
    for spec, key, _ in signers:
        if spec.key_id in index['revoked_key_ids']:
            raise ValueError('A revoked key cannot sign a new release index')
        signatures.append({'key_id': spec.key_id, 'signature': base64.b64encode(key.sign(raw)).decode('ascii')})
    envelope = _feed().canonical_bytes({'signatures': signatures})
    _verify(raw, envelope, repository=repository, keys=keys, now=now)
    return raw, envelope


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _copy_zip(source, target):
    """Snapshot bounded input once; validate and distribute these same bytes."""
    source = Path(source)
    if source.is_symlink():
        raise ValueError('Installation/source ZIP must not be a symlink')
    descriptor = os.open(source, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(descriptor, 'rb') as incoming:
        info = os.fstat(incoming.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= build_update.MAX_PACKAGE_BYTES:
            raise ValueError('Installation/source ZIP must be a nonempty regular file within size limit')
        size = 0
        with target.open('xb') as outgoing:
            while chunk := incoming.read(1024 * 1024):
                size += len(chunk)
                if size > build_update.MAX_PACKAGE_BYTES:
                    raise ValueError('Installation/source ZIP exceeds size limit')
                outgoing.write(chunk)
        if size != info.st_size:
            raise ValueError('Installation/source ZIP changed size while being read')


def _scan_package(path, private_material):
    with zipfile.ZipFile(path) as bundle:
        for info in bundle.infolist():
            tail = b''
            with bundle.open(info) as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    build_update._check_secret(tail + chunk, private_material)
                    tail = chunk[-16384:]


@contextmanager
def _staging(output):
    output = Path(output).expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError('Release output directory must be new')
    if not output.parent.is_dir():
        raise ValueError('Release output parent directory must already exist')
    with tempfile.TemporaryDirectory(prefix='.career-release-candidate-', dir=output.parent) as temporary:
        stage = Path(temporary)
        yield stage, output
        # mkdir is exclusive, including a race after the initial existence check.
        output.mkdir(mode=0o700)
        created = []
        try:
            for source in sorted(stage.iterdir()):
                destination = output / source.name
                with source.open('rb') as incoming, destination.open('xb') as outgoing:
                    created.append(destination)
                    shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
        except BaseException:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            try:
                output.rmdir()
            except OSError:
                pass  # Preserve anything not created by this invocation.
            raise


def _runtime_diagnosis(raw, metadata, keys):
    """Inspect literal release constants, without executing candidate code."""
    try:
        tree = ast.parse(raw.decode('utf-8'))
        values = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if name in {'VERSION', 'RELEASE_ID', 'RELEASE_SEQUENCE', 'TRUSTED_UPDATE_KEYS', 'OFFICIAL_RELEASE_REPO'}:
                    if name in values:
                        raise ValueError('Duplicate runtime release constant')
                    values[name] = ast.literal_eval(node.value)
    except (UnicodeError, SyntaxError, ValueError, TypeError):
        raise ValueError('Runtime release constants must be unambiguous literals') from None
    for constant, field_name in (('VERSION', 'version'), ('RELEASE_ID', 'release_id'), ('RELEASE_SEQUENCE', 'sequence')):
        if values.get(constant) != metadata[field_name]:
            raise ValueError('Embedded runtime version/sequence does not match payload metadata')
    if values.get('OFFICIAL_RELEASE_REPO') != release_info.OFFICIAL_RELEASE_REPO:
        raise ValueError('Embedded runtime official repository does not match publisher pins')
    if not isinstance(values.get('TRUSTED_UPDATE_KEYS'), dict):
        raise ValueError('Embedded runtime trusted public keys are missing')
    diagnosis = publisher.diagnose_keys(metadata=keys, trusted_keys=values['TRUSTED_UPDATE_KEYS'])
    if not diagnosis['source_trust_store_matches']:
        raise ValueError('Embedded runtime is missing or mismatches a signing public key')
    return {'literal_runtime_keys_verified': True}


def _source(source_zip, stage, identity, metadata, private_material):
    path = stage / 'CareerRoom-source.zip'
    _copy_zip(source_zip, path)
    with tempfile.TemporaryDirectory(prefix='career-public-source-audit-') as temporary:
        try:
            with zipfile.ZipFile(path) as archive:
                root, files, spooled = build_update._collect(archive, Path(temporary), private_material)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise ValueError('Invalid public source ZIP') from None
        if root != 'career-room' or any(item['type'] != 'file' for item in files.values()):
            raise ValueError('Source ZIP must contain regular files in the career-room root')
        manifest_path = spooled.get('PUBLIC_SOURCE_MANIFEST.json')
        if manifest_path is None:
            raise ValueError('Source ZIP is missing its public source manifest')
        if manifest_path.stat().st_size > MAX_INDEX_BYTES:
            raise ValueError('Source ZIP manifest is too large')
        manifest = _json(manifest_path.read_bytes())
        if (manifest.get('format') != 'career-room-public-source/1' or manifest.get('history_included') is not False
                or manifest.get('runtime_data_included') is not False
                or manifest.get('license_status') != 'apache_2_0_prepared_not_published'):
            raise ValueError('Source ZIP privacy/license metadata is not approved')
        hashes = manifest.get('files')
        if not isinstance(hashes, dict) or set(hashes) != set(files) - {'PUBLIC_SOURCE_MANIFEST.json'}:
            raise ValueError('Source manifest file list mismatch')
        if any(hashes[name] != files[name]['sha256'] for name in hashes):
            raise ValueError('Source manifest file hash mismatch')
        if 'release_info.py' not in spooled:
            raise ValueError('Source ZIP release_info.py is missing')
        if files['release_info.py']['size'] > 65536:
            raise ValueError('Source ZIP release_info.py is too large')
        _runtime_diagnosis(spooled['release_info.py'].read_bytes(), identity, metadata)
    return {'name': path.name, 'sha256': _sha(path), 'size': path.stat().st_size,
            'source_manifest_verified': True}


def _baseline_installers(inputs, identity, artifacts, private_material):
    """Bind original, unmodified installation ZIP bytes; never rewrite identity."""
    if inputs is None:
        return []
    if not isinstance(inputs, (list, tuple)) or len(inputs) > 128:
        raise ValueError('Baseline installers must be an explicit bounded list')
    result, seen = [], set()
    targets = {(item['kind'], item['platform']): item['arch'] for item in artifacts}
    for spec in inputs:
        if (not isinstance(spec, BaselineInstaller) or spec.platform not in ('darwin', 'win32')
                or spec.arch not in ('arm64', 'x86_64')):
            raise ValueError('Invalid baseline platform or architecture')
        with tempfile.TemporaryDirectory(prefix='career-release-baseline-') as temporary:
            audit = Path(temporary)
            snapshot, spool = audit / 'baseline.zip', audit / 'spool'
            _copy_zip(spec.path, snapshot)
            spool.mkdir()
            try:
                with zipfile.ZipFile(snapshot) as bundle:
                    root, files, spooled = build_update._collect(bundle, spool, private_material)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
                raise ValueError('Invalid baseline installation ZIP') from None
            kind, system = build_update.ROOTS[root]
            if system not in ('any', spec.platform):
                raise ValueError('Baseline root platform does not match registration')
            if system != 'darwin' and any(item['type'] != 'file' for item in files.values()):
                raise ValueError('Baseline links are allowed only in Mac installations')
            if kind == 'app':
                match = re.search(r'-(arm64|x86_64)\.zip$', Path(spec.path).name)
                if match is None or match.group(1) != spec.arch or targets.get((kind, system)) != spec.arch:
                    raise ValueError('Baseline architecture does not match target')
            marker = spooled.get(release_info.RELEASE_FILE)
            if marker is None or files[release_info.RELEASE_FILE]['type'] != 'file':
                raise ValueError('Baseline installation release metadata is missing')
            old = build_update._release(_read_file(marker, 65536), kind, None, None, None, False)
            entry = ('SKILL.md' if kind == 'skill' else
                     'Contents/MacOS/CareerRoom' if system == 'darwin' else 'CareerRoom.exe')
            if files.get(entry, {}).get('type') != 'file':
                raise ValueError('Baseline installation entry point is missing')
            if (_version(old['version']) >= _version(identity['version']) or old['sequence'] >= identity['sequence']
                    or old['release_id'] == identity['release_id']):
                raise ValueError('Baseline identity must be older than the new release')
            digest = _sha(snapshot)
            key = (kind, spec.platform, digest)
            if key in seen:
                raise ValueError('Duplicate baseline installation registration')
            seen.add(key)
            result.append({'platform': spec.platform, 'arch': spec.arch, 'sha256': digest, 'identity': old})
    return result


def _finish(stage, index, raw, envelope, *, metadata, diagnosis, checks, operation, baseline_installers=None):
    (stage / INDEX_NAME).write_bytes(raw)
    (stage / SIGNATURE_NAME).write_bytes(envelope)
    validation = {'format': 'career-room-release-validation/1', 'status': 'prepared_not_published',
                  'no_publish': True, 'operation': operation, 'repository': index['repository'],
                  'index_sequence': index['index_sequence'], 'published_at': index['published_at'],
                  'expires_at': index['expires_at'], 'public_signing_keys': metadata,
                  'key_diagnosis': diagnosis, 'checks': checks,
                  'index_sha256': hashlib.sha256(raw).hexdigest(),
                  'signature_sha256': hashlib.sha256(envelope).hexdigest()}
    if baseline_installers:
        validation['baseline_installers'] = baseline_installers
    (stage / 'validation.json').write_bytes(_feed().canonical_bytes(validation) + b'\n')
    checklist = '''# 공개 전 확인 — 미게시 배포후보

이 도구는 네트워크에 접근하거나 공개하지 않았습니다. 공개 승인과 실제 게시 여부는 확인하지 않았습니다.

- [x] 운영 저장소·공개키 핀, canonical index 및 서명 검증
- [x] index_sequence를 앱 sequence와 별도로 기록
- [x] 기존 입력과 출력 보존, 새 후보 디렉터리만 생성
- [ ] 실제 Mac/Windows 설치 및 업데이트·실패 복구 시험 결과 검토
- [ ] 컴파일된 네이티브 설치본에 신규 공개키와 공식 feed가 내장됐는지 확인
- [ ] 구버전 설치본에서 구키·신키 전환 서명 및 철회·키 폐기 동작 확인
- [ ] SHA256SUMS.txt 및 설치본·source·스크린샷의 공개 적합성 검토
- [ ] 별도의 사용자 공개 승인 확인

validation.json의 checks는 실제 실행한 검증만 기록합니다. 네이티브 실행 파일은 이 도구에서 실행하지 않습니다.
'''
    (stage / 'CHECKLIST.md').write_text(checklist, encoding='utf-8')
    sums = ''.join(_sha(path) + '  ' + path.name + '\n' for path in sorted(stage.iterdir()))
    (stage / 'SHA256SUMS.txt').write_text(sums, encoding='ascii')
    return validation


def prepare(mac_zip, windows_zip, skill_zip, output, *, version, repository, index_sequence,
            signing_keys, summary, source_zip=None, previous_index=None, previous_signatures=None,
            expires_days=90, now=None, no_publish=True, test_only=False, baseline_installers=None):
    """Build signed updates/index; optionally register BaselineInstaller inputs."""
    keys = _configured(repository, no_publish=no_publish, test_only=test_only)
    _version(version)
    _sequence(index_sequence)
    if not isinstance(summary, str) or not summary.strip() or len(summary.encode('utf-8')) > 8192 or '\x00' in summary:
        raise ValueError('A nonempty release summary within 8192 UTF-8 bytes is required')
    now, published, expires = _dates(now, expires_days)
    signers, metadata, diagnosis = _signers(signing_keys, keys)
    previous = _previous(previous_index, previous_signatures, repository=repository, keys=keys,
                         now=now, index_sequence=index_sequence)
    index = _new_index(previous, repository, index_sequence, published, expires)
    primary = signers[0][0]
    if primary.key_id in index['revoked_key_ids']:
        raise ValueError('Revoked key cannot sign update packages')
    from updates import verify_package
    with _staging(output) as (stage, destination):
        artifacts, identity, checks = [], None, []
        all_private_material = tuple(item for _, _, material in signers for item in material)
        for candidate, kind, system in ((mac_zip, 'app', 'darwin'), (windows_zip, 'app', 'win32'),
                                         (skill_zip, 'skill', 'any')):
            # The builder derives architecture from the native install ZIP filename.
            arch_match = re.search(r'-(arm64|x86_64)\.zip$', Path(candidate).name)
            if kind == 'app' and arch_match is None:
                raise ValueError('Native installation ZIP filename must declare its architecture')
            snapshot = stage / ('input-' + system + ('-' + arch_match.group(1) if arch_match else '') + '.zip')
            _copy_zip(candidate, snapshot)
            temporary_update = stage / 'building-update.zip'
            result = build_update.build(snapshot, temporary_update, primary.key_path, primary.key_id,
                                        kind=kind, platform=system, summary=summary,
                                        password=primary.password, trusted_keys=keys)
            if result.get('test_only') is not False or result.get('status') != 'prepared_not_published':
                raise ValueError('A synthetic/test-only package cannot become a release candidate')
            _scan_package(snapshot, all_private_material)
            manifest = verify_package(temporary_update, keys=keys, installed={'version': '0.0.0',
                                      'sequence': 0, 'data_schema': 1}, kind=kind, system=system, arch=result['arch'])
            _scan_package(temporary_update, all_private_material)
            if manifest['version'] != version or _version(manifest['version']) != _version(version):
                raise ValueError('Installation ZIP version does not match requested release version')
            current = {name: manifest[name] for name in ('version', 'release_id', 'sequence')}
            if identity is not None and identity != current:
                raise ValueError('Installation ZIP release ID/version/sequence mismatch')
            identity = current
            for name in ('version', 'release_id', 'sequence', 'kind', 'platform', 'arch'):
                if result.get(name) != manifest[name]:
                    raise ValueError('Builder result and signed artifact manifest mismatch')
            if result.get('zip_sha256') != _sha(temporary_update) or result.get('zip_bytes') != temporary_update.stat().st_size:
                raise ValueError('Builder SHA256/byte count does not match the signed update ZIP')
            name = ('CareerRoom-skill-update.zip' if kind == 'skill' else
                    'CareerRoom-' + ('macos' if system == 'darwin' else 'windows') + '-' + manifest['arch'] + '-update.zip')
            temporary_update.rename(stage / name)
            install_name = ('CareerRoom-skill.zip' if kind == 'skill' else
                            'CareerRoom-' + ('macos' if system == 'darwin' else 'windows') + '-' + manifest['arch'] + '.zip')
            snapshot.rename(stage / install_name)
            embedded = {'literal_runtime_keys_verified': False}
            with zipfile.ZipFile(stage / name) as bundle:
                runtime = 'payload/scripts/runtime/release_info.py'
                if kind == 'skill':
                    if runtime not in bundle.namelist():
                        raise ValueError('Standalone skill ZIP is missing its runtime release_info.py')
                    if bundle.getinfo(runtime).file_size > 65536:
                        raise ValueError('Embedded runtime release_info.py is too large')
                    embedded = _runtime_diagnosis(bundle.read(runtime), identity, metadata)
                signature = _json(bundle.read(build_update.SIGNATURE_NAME))
                if signature.get('key_id') != primary.key_id:
                    raise ValueError('Update package signing key does not match publisher selection')
            artifact = {field_name: manifest[field_name] for field_name in
                        ('kind', 'platform', 'arch', 'min_updater', 'data_schema', 'read_schema_min', 'read_schema_max', 'contract_version')}
            artifact.update(name=name, url='https://github.com/' + repository + '/releases/download/v' + version + '/' + name,
                            size=result['zip_bytes'], sha256=result['zip_sha256'], signing_key_id=primary.key_id)
            artifacts.append(artifact)
            checks.append({'name': name, 'manifest_and_payload_verified': True,
                           'installer_name': install_name, 'installer_sha256': _sha(stage / install_name), **embedded})
        if any(entry['release_id'] == identity['release_id'] or entry['version'] == version for entry in index['releases']):
            raise ValueError('Release already exists; use resign/withdraw/revoke for control changes')
        if index['releases'] and (_version(version) <= max(_version(entry['version']) for entry in index['releases'])
                                  or identity['sequence'] <= max(entry['sequence'] for entry in index['releases'])):
            raise ValueError('New application version and release sequence must increase')
        index['releases'] = index['releases'] + [dict(identity, summary=summary, artifacts=artifacts)]
        if source_zip is not None:
            checks.append(_source(source_zip, stage, identity, metadata,
                                  tuple(item for _, _, material in signers for item in material)))
        baselines = _baseline_installers(baseline_installers, identity, artifacts, all_private_material)
        raw, envelope = _signed(index, signers, repository=repository, keys=keys, now=now)
        validation = _finish(stage, index, raw, envelope, metadata=metadata, diagnosis=diagnosis,
                             checks=checks, operation='prepare', baseline_installers=baselines)
    return {'output': str(destination), 'status': validation['status'], 'no_publish': True,
            **identity, 'index_sequence': index_sequence, 'signing_key_ids': [item['key_id'] for item in metadata]}


def refresh_index(index_path, signature_path, output, *, repository, index_sequence, signing_keys,
                  withdrawn_release_ids=(), revoked_key_ids=(), expires_days=90, now=None,
                  no_publish=True, test_only=False):
    """Re-sign or add withdrawals/revocations, preserving all original releases."""
    keys = _configured(repository, no_publish=no_publish, test_only=test_only)
    _sequence(index_sequence)
    now, published, expires = _dates(now, expires_days)
    signers, metadata, diagnosis = _signers(signing_keys, keys)
    previous = _previous(index_path, signature_path, repository=repository, keys=keys,
                         now=now, index_sequence=index_sequence, allow_expired=True)
    if previous is None:
        raise ValueError('An authenticated previous index is required')
    index = _new_index(previous, repository, index_sequence, published, expires)
    known_releases = {item['release_id'] for item in index['releases']}
    if not isinstance(withdrawn_release_ids, (list, tuple)) or not isinstance(revoked_key_ids, (list, tuple)):
        raise ValueError('Withdrawal/revocation IDs must be explicit lists')
    if any(item not in known_releases for item in withdrawn_release_ids):
        raise ValueError('Cannot withdraw an unknown release ID')
    known_keys = set(keys) | {artifact['signing_key_id'] for item in index['releases'] for artifact in item['artifacts']}
    if any(item not in known_keys for item in revoked_key_ids):
        raise ValueError('Cannot revoke an unknown key ID')
    index['withdrawn_release_ids'] = sorted(set(index['withdrawn_release_ids']) | set(withdrawn_release_ids))
    index['revoked_key_ids'] = sorted(set(index['revoked_key_ids']) | set(revoked_key_ids))
    raw, envelope = _signed(index, signers, repository=repository, keys=keys, now=now)
    with _staging(output) as (stage, destination):
        validation = _finish(stage, index, raw, envelope, metadata=metadata, diagnosis=diagnosis,
                             checks=[{'previous_index_verified': True, 'release_list_preserved': True}], operation='refresh')
    return {'output': str(destination), 'status': validation['status'], 'no_publish': True,
            'index_sequence': index_sequence, 'signing_key_ids': [item['key_id'] for item in metadata]}


def _assignments(values, description):
    result = {}
    for value in values or []:
        key_id, separator, content = value.partition('=')
        publisher.check_key_id(key_id)
        if not separator or not content or key_id in result:
            raise ValueError('Use unique KEY_ID=VALUE entries for ' + description)
        result[key_id] = content
    return result


def _cli_signers(args):
    paths = _assignments(args.signer, 'signers')
    files = _assignments(args.password_file, 'passphrase files')
    services = _assignments(args.keychain_service, 'Keychain services')
    accounts = _assignments(args.keychain_account, 'Keychain accounts')
    selected = set(files) | set(services) | set(accounts) | ({args.password_stdin_key} if args.password_stdin_key else set())
    if selected - set(paths) or set(services) != set(accounts):
        raise ValueError('Passphrase source must match an explicit signer and complete Keychain name')
    result = []
    for key_id, path in paths.items():
        stdin = args.password_stdin_key == key_id
        if sum((stdin, key_id in files, key_id in services)) > 1:
            raise ValueError('Choose one passphrase source for each signer')
        password = publisher.read_password(stdin=stdin, password_file=files.get(key_id)) if stdin or key_id in files else None
        result.append(SigningKey(key_id, Path(path), password, services.get(key_id), accounts.get(key_id)))
    return result


def _cli_baselines(values):
    result = []
    for value in values or []:
        target, separator, path = value.partition('=')
        parts = target.split(':')
        if (not separator or not path or len(parts) != 2 or parts[0] not in ('darwin', 'win32')
                or parts[1] not in ('arm64', 'x86_64')):
            raise ValueError('Use PLATFORM:ARCH=ZIP for each baseline installer')
        result.append(BaselineInstaller(parts[0], parts[1], Path(path)))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'resign', 'withdraw', 'revoke'):
        command = commands.add_parser(name)
        command.add_argument('--output', required=True, type=Path)
        command.add_argument('--repository', required=True)
        command.add_argument('--index-sequence', required=True, type=int)
        command.add_argument('--expires-days', type=int, default=90)
        command.add_argument('--signer', action='append', required=True, metavar='KEY_ID=EXTERNAL_PEM')
        command.add_argument('--password-file', action='append', metavar='KEY_ID=EXTERNAL_FILE')
        command.add_argument('--password-stdin-key', metavar='KEY_ID')
        command.add_argument('--keychain-service', action='append', metavar='KEY_ID=SERVICE')
        command.add_argument('--keychain-account', action='append', metavar='KEY_ID=ACCOUNT')
        if name == 'prepare':
            command.add_argument('--mac-zip', required=True, type=Path)
            command.add_argument('--windows-zip', required=True, type=Path)
            command.add_argument('--skill-zip', required=True, type=Path)
            command.add_argument('--source-zip', type=Path)
            command.add_argument('--baseline-installer', action='append', metavar='PLATFORM:ARCH=ZIP')
            command.add_argument('--version', required=True)
            command.add_argument('--summary', required=True)
            command.add_argument('--previous-index', type=Path)
            command.add_argument('--previous-signatures', type=Path)
        else:
            command.add_argument('--index', required=True, type=Path, dest='index_path')
            command.add_argument('--signatures', required=True, type=Path, dest='signature_path')
            if name == 'withdraw':
                command.add_argument('--release-id', action='append', required=True, dest='withdrawn_release_ids')
            if name == 'revoke':
                command.add_argument('--revoke-key-id', action='append', required=True, dest='revoked_key_ids')
    args = parser.parse_args(argv)
    try:
        signers = _cli_signers(args)
        options = vars(args).copy()
        command = options.pop('command')
        if command == 'prepare':
            options['baseline_installers'] = _cli_baselines(options.pop('baseline_installer'))
        for name in ('signer', 'password_file', 'password_stdin_key', 'keychain_service', 'keychain_account'):
            options.pop(name, None)
        result = (prepare if command == 'prepare' else refresh_index)(**options, signing_keys=signers)
    except (ValueError, OSError, ImportError):
        parser.exit(2, 'Release candidate rejected; check operational pins, input metadata, index sequence and signer configuration.\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
