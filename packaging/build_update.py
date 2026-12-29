#!/usr/bin/env python3
"""Sign an offline update from a reviewed native/skill candidate ZIP.

The caller supplies an external PEM Ed25519 private key. No keys are generated,
no network requests are made, and an existing output is never overwritten.
Production signing requires the matching public key in release_info. The explicit
--allow-untrusted-test-key option is for synthetic tests only; its returned status
is test_only_not_for_distribution. An injected trusted_keys mapping is useful for
isolated tests and does not change the trust store in an installed updater.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_info
import publisher
from build_release import CRYPTOGRAPHY_VERSION, forbidden_path

MAX_FILES = 20000
MAX_RAW_BYTES = 1024 ** 3
MAX_PACKAGE_BYTES = 512 * 1024 ** 2
MANIFEST_NAME = 'update-manifest.json'
SIGNATURE_NAME = 'update-signature.json'
ROOTS = {'career-room': ('skill', 'any'), 'CareerRoom.app': ('app', 'darwin'),
         'CareerRoom': ('app', 'win32')}
MAC_EXTRAS = {'START.md', 'THIRD_PARTY_LICENSES.txt', 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md'}
RELEASE_FIELDS = {'version', 'release_id', 'sequence', 'updater_version', 'kind',
                  'data_schema', 'read_schema_min', 'read_schema_max', 'contract_version'}
SECRET_PATTERN = re.compile(
    # Libraries legitimately contain PEM delimiter constants; a key has a body.
    rb'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----[\r\n]+[A-Za-z0-9+/=\r\n]{40,}|'
    rb'sk-(?:proj-|live-)?[A-Za-z0-9_-]{32,}|'
    rb'gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,}|'
    rb'AIza[A-Za-z0-9_-]{35}|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,}'
)


def canonical_bytes(value):
    """The signature authenticates these exact UTF-8 bytes, without a trailing LF."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate release metadata field')
        result[key] = value
    return result


def _parts(name, *, link=False):
    if not isinstance(name, str) or not name or len(name) > 1000 or name.startswith('/') or '\\' in name or ':' in name:
        raise ValueError('Unsafe ZIP path or symlink target')
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise ValueError('Control character in ZIP path or symlink target')
    parts = name.split('/')
    for part in parts:
        if link and part in ('.', '..'):
            continue
        if not part or part in ('.', '..') or part.endswith((' ', '.')):
            raise ValueError('Noncanonical ZIP path or symlink target')
        if re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])', part.split('.')[0]):
            raise ValueError('Reserved ZIP path component')
    return parts


def _private_path(name):
    parts = PurePosixPath(name).parts
    return forbidden_path(name) or any(
        part.casefold() in {'.git', '.hg', '.svn', '.aws', 'credentials.json', 'id_rsa', 'id_ed25519'}
        or part.casefold().endswith(('.pem', '.key', '.p12', '.pfx', '.keystore'))
        for part in parts)


def _check_secret(raw, private_material):
    # Scan binary files too. Error messages never contain the matched value.
    if SECRET_PATTERN.search(raw) or any(value in raw for value in private_material):
        raise ValueError('Private key or credential material in candidate')


def _signer(signing_key, key_id, trusted_keys, test_only, *, password=None):
    if not isinstance(key_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', key_id):
        raise ValueError('Invalid signing key ID')
    path = Path(signing_key).expanduser()
    if path.is_symlink() or path.resolve().is_relative_to(PROJECT):
        raise ValueError('Signing key must be an external regular PEM file, outside the source tree')
    if not path.is_file() or not 0 < path.stat().st_size <= 16384:
        raise ValueError('Missing or oversized external signing key')
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        raise ValueError('Install updater signing dependency: python -m pip install cryptography==' + CRYPTOGRAPHY_VERSION) from None
    key = publisher.load_key(path, password=password)
    trusted = (release_info.TRUSTED_UPDATE_KEYS if trusted_keys is None else trusted_keys).get(key_id)
    if trusted is not None:
        try:
            trusted = base64.b64decode(trusted, validate=True) if isinstance(trusted, str) else bytes(trusted)
        except (ValueError, TypeError):
            raise ValueError('Invalid trusted public key encoding') from None
        if len(trusted) != 32 or trusted != key.public_key().public_bytes_raw():
            raise ValueError('Signing key does not match trusted public key')
    elif not test_only:
        raise ValueError('Signing key is not trusted; synthetic tests require --allow-untrusted-test-key')
    private_material = (key.private_bytes_raw(), key.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return key, private_material


def _release(raw, kind, version, release_id, sequence, test_only):
    try:
        identity = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError):
        raise ValueError('Invalid payload release metadata') from None
    if not isinstance(identity, dict) or set(identity) != RELEASE_FIELDS:
        raise ValueError('Unexpected or missing payload release metadata fields')
    overrides = (version, release_id, sequence)
    if any(value is not None for value in overrides):
        if not test_only or any(value is None for value in overrides):
            raise ValueError('Synthetic version overrides require test_only and version, release_id, sequence together')
        identity.update(version=version, release_id=release_id, sequence=sequence)
    if identity['kind'] != kind:
        raise ValueError('Payload release kind does not match target root')
    if not isinstance(identity['version'], str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', identity['version']):
        raise ValueError('Invalid release version')
    if not isinstance(identity['release_id'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', identity['release_id']):
        raise ValueError('Invalid release ID')
    if type(identity['sequence']) is not int or not 0 < identity['sequence'] < 2 ** 53:
        raise ValueError('Invalid release sequence')
    for field in RELEASE_FIELDS - {'kind', 'version', 'release_id', 'sequence'}:
        if type(identity[field]) is not int or identity[field] != 1:
            raise ValueError('Unsupported release compatibility metadata: ' + field)
    return identity


def _validate_links(files, directories):
    """Resolve every link component, including chains and .. after a directory link."""
    for name, entry in files.items():
        parent = PurePosixPath(name).parent
        if any(files.get(str(part), {}).get('type') == 'symlink' for part in (parent, *parent.parents)):
            raise ValueError('Payload entry nested under a symlink')
        if entry['type'] != 'symlink':
            continue
        queue = list(PurePosixPath(name).parent.parts) + _parts(entry['target'], link=True)
        resolved, hops = [], 0
        while queue:
            part, *queue = queue
            if part == '.':
                continue
            if part == '..':
                if not resolved:
                    raise ValueError('Symlink escapes target root')
                resolved.pop()
                continue
            resolved.append(part)
            target = files.get('/'.join(resolved), {})
            if target.get('type') == 'symlink':
                hops += 1
                if hops > 64:
                    raise ValueError('Symlink cycle or excessive link chain')
                resolved.pop()
                queue = _parts(target['target'], link=True) + queue
            elif queue and '/'.join(resolved) not in directories:
                raise ValueError('Symlink traverses a missing directory')
        if '/'.join(resolved) not in files and '/'.join(resolved) not in directories and resolved:
            raise ValueError('Dangling payload symlink')


def _collect(bundle, spool, private_material):
    entries = bundle.infolist()
    if len(entries) > 2 * MAX_FILES + 32 or sum(not info.is_dir() for info in entries) > MAX_FILES:
        raise ValueError('Candidate exceeds maximum file count')
    if sum(info.file_size for info in entries) > MAX_RAW_BYTES:
        raise ValueError('Candidate exceeds maximum uncompressed size')
    seen, spellings, files, directories, spooled = set(), {}, {}, {''}, {}
    root = None
    for index, info in enumerate(entries):
        if info.orig_filename != info.filename or info.flag_bits & 1:
            raise ValueError('NUL path or encrypted ZIP entry is forbidden')
        name = info.filename[:-1] if info.is_dir() else info.filename
        parts = _parts(name)
        if name in seen:
            raise ValueError('Duplicate ZIP path')
        seen.add(name)
        for length in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:length])
            folded = unicodedata.normalize('NFC', prefix).casefold()
            if folded in spellings and spellings[folded] != prefix:
                raise ValueError('Case or Unicode collision in ZIP paths')
            spellings[folded] = prefix
        mode = info.external_attr >> 16
        kind = stat.S_IFMT(mode)
        if mode & 0o7000 or kind not in (0, stat.S_IFREG, stat.S_IFLNK, stat.S_IFDIR):
            raise ValueError('Unsupported or privileged ZIP file type/mode')
        if info.is_dir() != (kind == stat.S_IFDIR) and kind not in (0, stat.S_IFREG):
            raise ValueError('Inconsistent ZIP directory entry')
        if info.is_dir() and info.file_size:
            raise ValueError('ZIP directory has file content')
        if _private_path(name):
            raise ValueError('Private/key path in candidate')
        if parts[0] in ROOTS:
            if root is not None and root != parts[0]:
                raise ValueError('Candidate must contain a single target root')
            root = parts[0]
            relative = '/'.join(parts[1:])
            if not relative and not info.is_dir():
                raise ValueError('Target root must be a directory')
            if info.is_dir():
                directories.add(relative)
                continue
        else:
            # ditto native candidates have reviewed sibling docs and AppleDouble forks.
            mac_resource = (parts[0] == '__MACOSX' and
                            (info.is_dir() or (len(parts) > 2 and parts[1] == 'CareerRoom.app' and parts[-1].startswith('._'))))
            if not (len(parts) == 1 and name in MAC_EXTRAS or mac_resource):
                raise ValueError('Unexpected file outside target root')
            if kind == stat.S_IFLNK:
                raise ValueError('Symlink outside target root')
            relative = None
            if info.is_dir():
                continue
        target = spool / str(index)
        digest, size, tail = hashlib.sha256(), 0, b''
        with bundle.open(info) as source, target.open('xb') as output:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > info.file_size:
                    raise ValueError('ZIP entry exceeds declared size')
                _check_secret(tail + chunk, private_material)
                tail = chunk[-16384:]
                digest.update(chunk)
                output.write(chunk)
        if size != info.file_size:
            raise ValueError('ZIP entry size mismatch')
        if relative is None:
            continue
        entry = {'type': 'symlink' if kind == stat.S_IFLNK else 'file',
                 'size': size, 'sha256': digest.hexdigest(), 'mode': stat.S_IMODE(mode) or 0o644}
        if kind == stat.S_IFLNK:
            if size > 4096:
                raise ValueError('Oversized symlink target')
            try:
                entry['target'] = target.read_bytes().decode('utf-8')
            except UnicodeError:
                raise ValueError('Symlink target must be UTF-8') from None
            _parts(entry['target'], link=True)
        files[relative], spooled[relative] = entry, target
        directories.update(str(parent) for parent in PurePosixPath(relative).parents if str(parent) != '.')
    if root is None:
        raise ValueError('Missing candidate target root')
    if ROOTS[root][1] != 'darwin' and any(name.split('/')[0] not in (root,) for name in seen):
        raise ValueError('Only Mac candidates may contain sibling documentation')
    if set(files) & directories:
        raise ValueError('File/directory path collision')
    materialized_directories = {''} | {str(parent) for name in files
                                      for parent in PurePosixPath(name).parents if str(parent) != '.'}
    _validate_links(files, materialized_directories)
    return root, files, spooled


def _zip_info(name, mode=0o644, symlink=False):
    info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = ((stat.S_IFLNK if symlink else stat.S_IFREG) | mode) << 16
    return info


def build(candidate, output, signing_key, key_id, *, kind=None, platform=None, arch=None,
          summary='Offline update candidate', version=None, release_id=None, sequence=None,
          test_only=False, trusted_keys=None, password=None, signing_password_stdin=False):
    """Validate, sign and exclusively create an update; never extract onto an installation."""
    candidate, output = Path(candidate), Path(output).expanduser()
    if output.exists() or output.is_symlink():
        raise FileExistsError('Refusing to overwrite existing update output')
    if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size > MAX_PACKAGE_BYTES:
        raise ValueError('Candidate must be a regular ZIP within the package size limit')
    if not isinstance(summary, str) or len(summary.encode('utf-8')) > 8192 or '\x00' in summary:
        raise ValueError('Invalid update summary')
    if signing_password_stdin:
        if password is not None:
            raise ValueError('Choose one signing passphrase source')
        password = publisher.read_password(stdin=True)
    key, private_material = _signer(signing_key, key_id, trusted_keys, test_only, password=password)
    with tempfile.TemporaryDirectory(prefix='career-update-build-') as temporary:
        directory = Path(temporary)
        try:
            with zipfile.ZipFile(candidate) as source:
                root, files, spooled = _collect(source, directory, private_material)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
            raise ValueError('Invalid or unsupported candidate ZIP') from exc
        expected_kind, expected_platform = ROOTS[root]
        if kind not in (None, expected_kind) or platform not in (None, expected_platform):
            raise ValueError('Requested kind/platform does not match candidate target root')
        kind, platform = expected_kind, expected_platform
        if platform != 'darwin' and any(entry['type'] == 'symlink' for entry in files.values()):
            raise ValueError('Symlinks are supported only inside a Mac app')
        if kind == 'skill':
            if arch not in (None, 'any'):
                raise ValueError('Standalone skill architecture must be any')
            arch = 'any'
            required = 'SKILL.md'
        else:
            match = re.search(r'-(arm64|x86_64)\.zip$', candidate.name)
            arch = arch or (match.group(1) if match else None)
            if arch not in ('arm64', 'x86_64') or (match and arch != match.group(1)):
                raise ValueError('Native candidate requires a matching arm64 or x86_64 architecture')
            required = 'Contents/MacOS/CareerRoom' if platform == 'darwin' else 'CareerRoom.exe'
        if files.get(required, {}).get('type') != 'file':
            raise ValueError('Candidate is missing its regular entry point')
        release_name = release_info.RELEASE_FILE
        if files.get(release_name, {}).get('type') != 'file' or files[release_name]['size'] > 65536:
            raise ValueError('Missing or invalid payload CAREERROOM_RELEASE.json')
        identity = _release(spooled[release_name].read_bytes(), kind, version, release_id, sequence, test_only)
        if version is not None:
            raw = canonical_bytes(identity)
            spooled[release_name].write_bytes(raw)
            files[release_name].update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        if sum(entry['size'] for entry in files.values()) > MAX_RAW_BYTES:
            raise ValueError('Payload exceeds maximum uncompressed size')
        manifest = {'format': release_info.UPDATE_FORMAT, 'version': identity['version'],
                    'release_id': identity['release_id'], 'sequence': identity['sequence'],
                    'kind': kind, 'platform': platform, 'arch': arch,
                    'min_updater': identity['updater_version'], 'data_schema': identity['data_schema'],
                    'read_schema_min': identity['read_schema_min'], 'read_schema_max': identity['read_schema_max'],
                    'contract_version': identity['contract_version'], 'channel': 'stable',
                    'summary': summary, 'files': files}
        manifest_raw = canonical_bytes(manifest)
        if len(manifest_raw) > 8 * 1024 * 1024:
            raise ValueError('Update manifest exceeds maximum size')
        _check_secret(manifest_raw, private_material)
        signature = key.sign(manifest_raw)
        key.public_key().verify(signature, manifest_raw)
        signature_raw = canonical_bytes({'key_id': key_id, 'signature': base64.b64encode(signature).decode('ascii')})
        archive = directory / 'update.zip'
        with zipfile.ZipFile(archive, 'x') as bundle:
            bundle.writestr(_zip_info(MANIFEST_NAME), manifest_raw)
            bundle.writestr(_zip_info(SIGNATURE_NAME), signature_raw)
            for name, entry in sorted(files.items()):
                info = _zip_info('payload/' + name, entry['mode'], entry['type'] == 'symlink')
                with spooled[name].open('rb') as source, bundle.open(info, 'w') as target:
                    shutil.copyfileobj(source, target, 1024 * 1024)
                if bundle.fp.tell() > MAX_PACKAGE_BYTES:
                    raise ValueError('Update exceeds maximum package size')
        if archive.stat().st_size > MAX_PACKAGE_BYTES:
            raise ValueError('Update exceeds maximum package size')
        digest = hashlib.sha256()
        output.parent.mkdir(parents=True, exist_ok=True)
        with archive.open('rb') as source, output.open('xb') as target:
            try:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    target.write(chunk)
            except BaseException:
                target.close()
                output.unlink()
                raise
    return {'output': str(output.resolve()), 'status': 'test_only_not_for_distribution' if test_only else 'prepared_not_published',
            'test_only': bool(test_only), 'key_id': key_id, 'version': identity['version'],
            'release_id': identity['release_id'], 'sequence': identity['sequence'],
            'kind': kind, 'platform': platform, 'arch': arch, 'files': len(files),
            'zip_sha256': digest.hexdigest(), 'zip_bytes': output.stat().st_size}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path, dest='candidate', help='Existing native or standalone skill candidate ZIP')
    parser.add_argument('--output', required=True, type=Path, help='New signed update ZIP')
    parser.add_argument('--signing-key', required=True, type=Path, help='External PEM Ed25519 private key; encrypted PEM supported')
    publisher.password_arguments(parser)
    parser.add_argument('--key-id', required=True)
    parser.add_argument('--kind', choices=('app', 'skill'))
    parser.add_argument('--platform', choices=('darwin', 'win32', 'any'))
    parser.add_argument('--arch', choices=('arm64', 'x86_64', 'any'))
    parser.add_argument('--summary', default='Offline update candidate')
    parser.add_argument('--version', help='Synthetic next-version override; requires the test flag, release ID and sequence')
    parser.add_argument('--release-id')
    parser.add_argument('--sequence', type=int)
    parser.add_argument('--allow-untrusted-test-key', dest='test_only', action='store_true',
                        help='Synthetic tests only; result is test_only_not_for_distribution')
    args = parser.parse_args(argv)
    try:
        password = publisher.password_from_args(args)
        options = vars(args).copy()
        for field in ('password_stdin', 'password_file', 'keychain_service', 'keychain_account'):
            options.pop(field, None)
        result = build(**options, password=password)
    except (ValueError, OSError) as exc:
        parser.exit(2, str(exc) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
