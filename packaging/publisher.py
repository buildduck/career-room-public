#!/usr/bin/env python3
"""Offline publisher key helpers. Commands print public metadata only.

Private keys are encrypted PKCS8 files outside this source tree. Passphrases enter
through bytes in memory, stdin, an external private file, or an explicitly named
macOS Keychain item. Nothing here publishes, uses environment secrets, or creates
Keychain items implicitly.

Operational keys are created, stored and used only on POSIX hosts with private
owner permissions; production signing currently runs on macOS. Windows use of
these portable file helpers is limited to disposable synthetic signing fixtures.
Windows stat/chmod mode bits are not ACLs: these helpers do not set or validate
Windows ACLs and must not be used to manage operational secrets there. Windows
product runtimes need public-key verification only. Adding operational signing
on Windows requires a separate ACL implementation and review.
"""
import argparse
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

PROJECT = Path(__file__).resolve().parents[1]
MAX_PASSWORD_BYTES = 1024
KEY_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')


def check_key_id(key_id):
    if not isinstance(key_id, str) or not KEY_ID.fullmatch(key_id):
        raise ValueError('Invalid signing key ID')
    return key_id


def check_password(password):
    if not isinstance(password, bytes) or not 0 < len(password) <= MAX_PASSWORD_BYTES:
        raise ValueError('Passphrase must be nonempty bytes, at most 1024 bytes')
    return password


def external_path(path):
    path = Path(path).expanduser().absolute()
    if path.is_symlink() or path.resolve().is_relative_to(PROJECT):
        raise ValueError('Secret file must be external to the source tree and not a symlink')
    return path


def _read_secret(path, limit):
    path = external_path(path)
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError('Missing, nonregular or oversized secret file')
        # POSIX owner/mode checks do not describe a Windows DACL. Non-POSIX
        # callers are synthetic fixtures only, per this module's contract.
        if os.name == 'posix' and (info.st_mode & 0o077 or info.st_uid != os.getuid()):
            raise ValueError('Secret file must be owned by the current user with private permissions (0600)')
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Oversized secret file')
    return raw


def read_password(*, stdin=False, password_file=None, keychain_service=None,
                  keychain_account=None, stream=None):
    """Read one explicit source; strip one line ending, preserving other bytes."""
    keychain = keychain_service is not None or keychain_account is not None
    if sum((bool(stdin), password_file is not None, keychain)) != 1:
        raise ValueError('Choose exactly one passphrase source')
    if keychain:
        return check_password(keychain_read(keychain_service, keychain_account))
    if stdin:
        raw = (stream if stream is not None else sys.stdin.buffer).read(MAX_PASSWORD_BYTES + 3)
    else:
        raw = _read_secret(password_file, MAX_PASSWORD_BYTES + 2)
    if raw.endswith(b'\r\n'):
        raw = raw[:-2]
    elif raw.endswith(b'\n'):
        raw = raw[:-1]
    return check_password(raw)


def _exclusive_secret(path, raw):
    path = external_path(path)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            if os.name == 'posix':
                os.fchmod(stream.fileno(), 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def public_metadata(key, key_id):
    check_key_id(key_id)
    public = key.public_key().public_bytes_raw()
    return {'format': 'career-room-signing-key/1', 'key_id': key_id, 'algorithm': 'Ed25519',
            'public_key': base64.b64encode(public).decode('ascii'),
            'fingerprint_sha256': hashlib.sha256(public).hexdigest()}


def create_key(key_path, key_id, *, password):
    """Create one external encrypted key exclusively, with POSIX mode 0600.

    Non-POSIX use is for disposable fixtures only; no Windows ACL is assured.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    check_key_id(key_id)
    check_password(password)
    path = external_path(key_path)
    if path.exists() or path.is_symlink():
        raise FileExistsError('Refusing to overwrite an existing signing key')
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.BestAvailableEncryption(password))
    _exclusive_secret(path, raw)
    return public_metadata(key, key_id)


def load_key(key_path, *, password=None):
    """Load an external key, preserving encrypted and legacy fixture PEM support.

    POSIX reads require the current owner and private mode. Non-POSIX reads
    support synthetic signing fixtures only, without an ACL protection claim.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.exceptions import UnsupportedAlgorithm
    if password is not None:
        check_password(password)
    raw = _read_secret(key_path, 16384)
    try:
        key = serialization.load_pem_private_key(raw, password=password)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise ValueError('Unable to load PEM Ed25519 private key; check passphrase and encryption') from None
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError('Signing key must be PEM Ed25519')
    return key


def diagnose_keys(metadata, *, trusted_keys=None):
    """Compare public keys with the embedded SOURCE trust store, without editing it.

    This does not inspect a compiled executable; that separate check remains in
    the generated pre-publication checklist.
    """
    if trusted_keys is None:
        sys.path.insert(0, str(PROJECT))
        import release_info
        trusted_keys = release_info.TRUSTED_UPDATE_KEYS
    missing, mismatched = [], []
    for item in metadata:
        key_id = check_key_id(item['key_id'])
        value = trusted_keys.get(key_id)
        if value is None:
            missing.append(key_id)
            continue
        try:
            expected = base64.b64decode(value, validate=True) if isinstance(value, str) else bytes(value)
            actual = base64.b64decode(item['public_key'], validate=True)
        except (ValueError, TypeError):
            raise ValueError('Invalid public key encoding') from None
        if len(expected) != 32 or expected != actual:
            mismatched.append(key_id)
    return {'source_trust_store_matches': not missing and not mismatched,
            'missing_key_ids': missing, 'mismatched_key_ids': mismatched,
            'compiled_installer_keys_verified': False}


def _keychain_names(service, account):
    values = []
    for value in (service, account):
        if not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('Keychain service and account must be explicitly named')
        raw = value.encode('utf-8')
        if len(raw) > 1024:
            raise ValueError('Keychain name is too long')
        values.append(raw)
    return values


def _keychain_api():
    if sys.platform != 'darwin':
        raise ValueError('Keychain support requires macOS')
    security = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
    security.SecKeychainFindGenericPassword.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
                                                       ctypes.c_uint32, ctypes.c_char_p,
                                                       ctypes.POINTER(ctypes.c_uint32),
                                                       ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    security.SecKeychainFindGenericPassword.restype = ctypes.c_int32
    security.SecKeychainItemFreeContent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    security.SecKeychainItemFreeContent.restype = ctypes.c_int32
    security.SecKeychainAddGenericPassword.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
                                                      ctypes.c_uint32, ctypes.c_char_p,
                                                      ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    security.SecKeychainAddGenericPassword.restype = ctypes.c_int32
    return security


def keychain_read(service, account):
    """Read only the named generic secret. Never create an item on a miss."""
    service, account = _keychain_names(service, account)
    security = _keychain_api()
    length, pointer = ctypes.c_uint32(), ctypes.c_void_p()
    status = security.SecKeychainFindGenericPassword(None, len(service), service, len(account), account,
                                                    ctypes.byref(length), ctypes.byref(pointer), None)
    if status != 0:
        raise ValueError('Unable to read named Keychain secret (status %d)' % status)
    try:
        if not 0 < length.value <= MAX_PASSWORD_BYTES:
            raise ValueError('Invalid Keychain passphrase length')
        return ctypes.string_at(pointer, length.value)
    finally:
        security.SecKeychainItemFreeContent(None, pointer)


def keychain_write(service, account, secret):
    """Explicitly add one named generic secret; an existing item is never replaced."""
    service, account = _keychain_names(service, account)
    check_password(secret)
    security = _keychain_api()
    buffer = ctypes.create_string_buffer(secret)
    status = security.SecKeychainAddGenericPassword(None, len(service), service, len(account), account,
                                                   len(secret), buffer, None)
    if status != 0:
        raise ValueError('Unable to exclusively create named Keychain secret (status %d)' % status)


def password_arguments(parser, *, required=False, keychain=True):
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument('--password-stdin', '--signing-password-stdin', dest='password_stdin', action='store_true')
    group.add_argument('--password-file', type=Path, help='External owner-only passphrase file')
    if keychain:
        group.add_argument('--keychain-service', help='Read an existing named Keychain generic secret')
        parser.add_argument('--keychain-account')


def password_from_args(args):
    service, account = getattr(args, 'keychain_service', None), getattr(args, 'keychain_account', None)
    if args.password_stdin or args.password_file is not None or service is not None or account is not None:
        return read_password(stdin=args.password_stdin, password_file=args.password_file,
                             keychain_service=service, keychain_account=account)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('create-key', 'diagnose-key'):
        command = commands.add_parser(name)
        command.add_argument('--key-path', required=True, type=Path)
        command.add_argument('--key-id', required=True)
        password_arguments(command, required=name == 'create-key')
    store = commands.add_parser('store-passphrase', help='Explicit parent/admin action; no implicit creation')
    store.add_argument('--service', required=True)
    store.add_argument('--account', required=True)
    password_arguments(store, required=True, keychain=False)
    args = parser.parse_args(argv)
    try:
        password = password_from_args(args)
        if args.command == 'create-key':
            result = create_key(args.key_path, args.key_id, password=password)
        elif args.command == 'diagnose-key':
            result = public_metadata(load_key(args.key_path, password=password), args.key_id)
            result['diagnosis'] = diagnose_keys([result])
        else:
            keychain_write(args.service, args.account, password)
            result = {'status': 'named_keychain_item_created'}
    except (ValueError, OSError):
        # OS exception text can contain user paths; key bytes/passphrases never appear.
        parser.exit(2, 'Publisher operation failed; check external paths, permissions, key ID and passphrase source.\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
