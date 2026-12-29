"""Synthetic publisher keys only; Keychain calls are always mocked."""
import base64
import ctypes
import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'packaging'))
import publisher
import build_update
sys.path.insert(0, str(PROJECT / 'tests'))
import test_update_packaging as fixtures


class PublisherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-publisher-fixture-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.path = self.root / 'fixture.pem'
        self.password = b'synthetic passphrase for a disposable fixture'

    def create(self):
        return publisher.create_key(self.path, 'fixture-old', password=self.password)

    def test_creation_is_encrypted_pkcs8_private_mode_and_public_metadata_only(self):
        result = self.create()
        pem = self.path.read_bytes()
        self.assertTrue(pem.startswith(b'-----BEGIN ' + b'ENCRYPTED PRIVATE KEY-----'))
        with self.assertRaises(TypeError):
            serialization.load_pem_private_key(pem, password=None)
        key = serialization.load_pem_private_key(pem, password=self.password)
        public = key.public_key().public_bytes_raw()
        self.assertEqual(result['public_key'], base64.b64encode(public).decode())
        self.assertEqual(result['fingerprint_sha256'], hashlib.sha256(public).hexdigest())
        if publisher.os.name == 'posix':
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertNotIn(self.password, json.dumps(result).encode())
        self.assertNotIn(key.private_bytes_raw().hex(), json.dumps(result))

    def test_creation_does_not_overwrite_file_or_follow_symlink(self):
        self.path.write_bytes(b'existing original')
        with self.assertRaises(FileExistsError):
            self.create()
        self.assertEqual(self.path.read_bytes(), b'existing original')
        self.path.unlink()
        original = self.root / 'original'
        original.write_bytes(b'preserve')
        self.path.symlink_to(original)
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(original.read_bytes(), b'preserve')

    def test_rejects_source_tree_keys_and_missing_parent(self):
        with self.assertRaisesRegex(ValueError, 'external'):
            publisher.create_key(PROJECT / 'should-not-create-fixture.pem', 'fixture', password=self.password)
        with self.assertRaises(FileNotFoundError):
            publisher.create_key(self.root / 'missing' / 'key.pem', 'fixture', password=self.password)
        self.assertFalse((self.root / 'missing').exists())

    def test_invalid_password_or_key_id_creates_no_key(self):
        for password in (None, '', 'not-bytes', b'', b'x' * 1025):
            with self.subTest(password_type=type(password)), self.assertRaises(ValueError):
                publisher.create_key(self.path, 'fixture', password=password)
            self.assertFalse(self.path.exists())
        for key_id in ('', '../bad', 'bad\n', True):
            with self.assertRaises(ValueError):
                publisher.create_key(self.path, key_id, password=self.password)
        self.assertFalse(self.path.exists())

    def test_wrong_missing_password_and_public_permissions_fail_closed(self):
        self.create()
        for password in (None, b'wrong fixture passphrase'):
            with self.assertRaises(ValueError) as error:
                publisher.load_key(self.path, password=password)
            self.assertNotIn(self.password.decode(), str(error.exception))
        if publisher.os.name == 'posix':
            self.path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, 'permissions'):
                publisher.load_key(self.path, password=self.password)

    def test_stdin_and_external_file_preserve_spaces_but_remove_one_line_ending(self):
        self.assertEqual(publisher.read_password(stdin=True, stream=io.BytesIO(b' value with spaces \r\n')),
                         b' value with spaces ')
        secret = self.root / 'passphrase'
        secret.write_bytes(self.password + b'\n')
        secret.chmod(0o600)
        self.assertEqual(publisher.read_password(password_file=secret), self.password)
        if publisher.os.name == 'posix':
            secret.chmod(0o644)
            with self.assertRaises(ValueError):
                publisher.read_password(password_file=secret)
        secret.chmod(0o600)
        link = self.root / 'passphrase-link'
        link.symlink_to(secret)
        with self.assertRaises(ValueError):
            publisher.read_password(password_file=link)

    def test_posix_private_mode_and_owner_reject_before_reading_secret_on_any_host(self):
        self.create()
        secret = self.root / 'passphrase'
        secret.write_bytes(self.password)
        posix = SimpleNamespace(**vars(publisher.os))
        posix.name = 'posix'
        posix.getuid = Mock(return_value=1001)
        posix.fstat = Mock()
        for path, read in ((self.path, lambda: publisher.load_key(self.path, password=self.password)),
                           (secret, lambda: publisher.read_password(password_file=secret))):
            for mode, owner in ((0o644, 1001), (0o660, 1001), (0o606, 1001), (0o600, 1002)):
                posix.fstat.return_value = SimpleNamespace(st_mode=stat.S_IFREG | mode,
                                                           st_size=path.stat().st_size, st_uid=owner)
                with self.subTest(secret=path.name, mode=oct(mode), owner=owner), \
                        patch.object(publisher, 'os', posix), \
                        patch.object(serialization, 'load_pem_private_key') as decrypt, \
                        self.assertRaisesRegex(ValueError, 'permissions'):
                    read()
                decrypt.assert_not_called()

    def test_windows_synthetic_keys_keep_encryption_and_legacy_builder_compatibility(self):
        # Exercise the non-POSIX branch on every CI host without changing the
        # real os module (which pathlib and tempfile also depend on).
        windows = SimpleNamespace(**vars(publisher.os))
        windows.name = 'nt'
        windows.fchmod = Mock(side_effect=AssertionError('POSIX chmod is not a Windows ACL'))
        windows.getuid = Mock(side_effect=AssertionError('POSIX ownership is unavailable'))
        real_fstat = publisher.os.fstat
        windows.fstat = lambda fd: SimpleNamespace(st_mode=stat.S_IFREG | 0o666,
                                                   st_size=real_fstat(fd).st_size)
        with patch.object(publisher, 'os', windows):
            metadata = self.create()
            original = self.path.read_bytes()
            key = publisher.load_key(self.path, password=self.password)
            self.assertEqual(publisher.public_metadata(key, 'fixture-old'), metadata)
            for password in (None, b'wrong disposable passphrase'):
                with self.assertRaisesRegex(ValueError, 'Unable to load PEM'):
                    publisher.load_key(self.path, password=password)
                self.assertEqual(self.path.read_bytes(), original)
            self.path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                    serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
            self.assertEqual(publisher.public_metadata(publisher.load_key(self.path), 'fixture-old'), metadata)
        windows.fchmod.assert_not_called()
        windows.getuid.assert_not_called()

    def test_windows_secret_files_still_reject_invalid_type_and_size(self):
        self.create()
        windows = SimpleNamespace(**vars(publisher.os))
        windows.name = 'nt'
        windows.fstat = Mock()
        for mode, size in ((stat.S_IFDIR | 0o666, 100), (stat.S_IFREG | 0o666, 0),
                           (stat.S_IFREG | 0o666, 16385)):
            windows.fstat.return_value = SimpleNamespace(st_mode=mode, st_size=size)
            with self.subTest(mode=mode, size=size), patch.object(publisher, 'os', windows), \
                    patch.object(serialization, 'load_pem_private_key') as decrypt, \
                    self.assertRaisesRegex(ValueError, 'nonregular or oversized'):
                publisher.load_key(self.path, password=self.password)
            decrypt.assert_not_called()

    def test_windows_keychain_fails_closed_without_loading_a_native_library(self):
        with patch.object(publisher.sys, 'platform', 'win32'), \
                patch.object(publisher.ctypes, 'CDLL') as library:
            for operation in (lambda: publisher.keychain_read('fixture-service', 'fixture-account'),
                              lambda: publisher.keychain_write('fixture-service', 'fixture-account', self.password)):
                with self.assertRaisesRegex(ValueError, 'Keychain support requires macOS'):
                    operation()
            library.assert_not_called()

    def test_passphrase_sources_are_explicit_bounded_and_mutually_exclusive(self):
        for kwargs in ({}, {'stdin': True, 'password_file': self.path},
                       {'stdin': True, 'stream': io.BytesIO(b'')},
                       {'stdin': True, 'stream': io.BytesIO(b'x' * 1025)},
                       {'keychain_service': 'fixture-service'}):
            with self.subTest(options=list(kwargs)), self.assertRaises(ValueError):
                publisher.read_password(**kwargs)

    def test_public_pin_diagnosis_distinguishes_missing_mismatch_and_match(self):
        metadata = self.create()
        self.assertEqual(publisher.diagnose_keys([metadata], trusted_keys={})['missing_key_ids'], ['fixture-old'])
        wrong = base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw()).decode()
        self.assertEqual(publisher.diagnose_keys([metadata], trusted_keys={'fixture-old': wrong})['mismatched_key_ids'], ['fixture-old'])
        result = publisher.diagnose_keys([metadata], trusted_keys={'fixture-old': metadata['public_key']})
        self.assertTrue(result['source_trust_store_matches'])
        self.assertFalse(result['compiled_installer_keys_verified'])

    def test_cli_accepts_stdin_and_emits_only_public_metadata(self):
        completed = subprocess.run([sys.executable, str(PROJECT / 'packaging/publisher.py'), 'create-key',
                                    '--key-path', str(self.path), '--key-id', 'fixture-cli', '--password-stdin'],
                                   input=self.password + b'\n', capture_output=True, check=True)
        metadata = json.loads(completed.stdout)
        self.assertEqual(metadata['key_id'], 'fixture-cli')
        self.assertNotIn(self.password, completed.stdout + completed.stderr)
        self.assertNotIn(b'PRIVATE KEY', completed.stdout + completed.stderr)
        rejected = subprocess.run([sys.executable, str(PROJECT / 'packaging/publisher.py'), 'create-key',
                                   '--key-path', str(self.path), '--key-id', 'fixture-cli', '--password-stdin'],
                                  input=self.password + b'\n', capture_output=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertNotIn(self.password, rejected.stdout + rejected.stderr)

    def test_keychain_read_and_exclusive_write_with_mock_security_framework(self):
        password = self.password
        buffer = ctypes.create_string_buffer(password)

        class Security:
            freed = False
            def SecKeychainFindGenericPassword(self, _, service_length, service, account_length, account, length, pointer, item):
                self.args = (service, account)
                ctypes.cast(length, ctypes.POINTER(ctypes.c_uint32))[0] = len(password)
                ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(buffer)
                return 0
            def SecKeychainItemFreeContent(self, attributes, data):
                self.freed = True
                return 0
            def SecKeychainAddGenericPassword(self, _, slen, service, alen, account, size, data, item):
                self.written = ctypes.string_at(data, size)
                return -25299  # errSecDuplicateItem: do not replace an existing secret.

        api = Security()
        with patch.object(publisher, '_keychain_api', return_value=api):
            self.assertEqual(publisher.keychain_read('fixture-service', 'fixture-account'), password)
            self.assertTrue(api.freed)
            self.assertEqual(api.args, (b'fixture-service', b'fixture-account'))
            with self.assertRaisesRegex(ValueError, 'exclusively'):
                publisher.keychain_write('fixture-service', 'fixture-account', password)
            self.assertEqual(api.written, password)

    def test_named_keychain_lookup_never_creates_an_item(self):
        with patch.object(publisher, 'keychain_read', return_value=self.password) as read, \
                patch.object(publisher, 'keychain_write') as write:
            self.assertEqual(publisher.read_password(keychain_service='fixture-service', keychain_account='fixture-account'), self.password)
            read.assert_called_once_with('fixture-service', 'fixture-account')
            write.assert_not_called()
        with patch.object(publisher.sys, 'platform', 'linux'), self.assertRaises(ValueError):
            publisher._keychain_api()


class EncryptedUpdateTests(unittest.TestCase):
    def setUp(self):
        # Reuse the existing real synthetic install ZIP fixture; no executable build.
        self.fixture = fixtures.SignedUpdatePackagingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.candidate_zip()
        self.password = b'disposable encrypted update fixture'
        self.fixture.key_path.write_bytes(self.fixture.key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(self.password)))

    def test_encrypted_pem_bytes_keyword_and_manifest_signature(self):
        fixture = self.fixture
        result = build_update.build(fixture.candidate, fixture.output, fixture.key_path, 'fixture',
                                    trusted_keys=fixture.keys, password=self.password)
        self.assertEqual(result['zip_bytes'], fixture.output.stat().st_size)
        self.assertEqual(result['zip_sha256'], hashlib.sha256(fixture.output.read_bytes()).hexdigest())

    def test_encrypted_pem_stdin_api_does_not_expose_passphrase(self):
        fixture = self.fixture
        with patch.object(publisher.sys, 'stdin', type('Stdin', (), {'buffer': io.BytesIO(self.password + b'\n')})()):
            result = build_update.build(fixture.candidate, fixture.output, fixture.key_path, 'fixture',
                                        trusted_keys=fixture.keys, signing_password_stdin=True)
        self.assertFalse(result['test_only'])
        self.assertNotIn(self.password.decode(), repr(result))

    def test_missing_and_wrong_password_create_no_update_and_preserve_original(self):
        fixture = self.fixture
        original = fixture.candidate.read_bytes()
        for password in (None, b'wrong'):
            with self.assertRaises(ValueError):
                build_update.build(fixture.candidate, fixture.output, fixture.key_path, 'fixture',
                                    trusted_keys=fixture.keys, password=password)
            self.assertFalse(fixture.output.exists())
            self.assertEqual(fixture.candidate.read_bytes(), original)

    def test_build_cli_stdin_secret_is_absent_from_output(self):
        fixture = self.fixture
        completed = subprocess.run([sys.executable, str(PROJECT / 'packaging/build_update.py'),
                                    '--input', str(fixture.candidate), '--output', str(fixture.output),
                                    '--signing-key', str(fixture.key_path), '--key-id', 'fixture',
                                    '--allow-untrusted-test-key', '--signing-password-stdin'],
                                   input=self.password + b'\n', capture_output=True, check=True)
        self.assertTrue(json.loads(completed.stdout)['test_only'])
        self.assertNotIn(self.password, completed.stdout + completed.stderr)


if __name__ == '__main__':
    unittest.main()
