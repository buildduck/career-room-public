"""Packaging-only contracts: synthetic candidates and ephemeral, external test keys."""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key

import build_release as native
import build_skill as skill
import release_info

PROJECT = Path(__file__).resolve().parents[1]


def load_script(name, relative):
    spec = importlib.util.spec_from_file_location(name, PROJECT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


update = load_script('career_update_packaging', 'packaging/build_update.py')
public = load_script('career_update_public', 'packaging/export_public_source.py')


class SignedUpdatePackagingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-update-packaging-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = Ed25519PrivateKey.generate()  # Ephemeral fixture only, never an operational key.
        self.pem = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption())
        self.key_path = self.root / 'fixture-signing.pem'
        self.key_path.write_bytes(self.pem)
        self.key_path.chmod(0o600)
        self.keys = {'fixture': base64.b64encode(self.key.public_key().public_bytes_raw()).decode('ascii')}
        self.candidate = self.root / 'candidate.zip'
        self.output = self.root / 'update.zip'

    def candidate_zip(self, kind='skill', system='any', extra=(), identity=None, include_release=True):
        root = 'career-room' if kind == 'skill' else 'CareerRoom.app' if system == 'darwin' else 'CareerRoom'
        identity = release_info.metadata(kind) if identity is None else identity
        entries = [(root + '/', b'', stat.S_IFDIR | 0o755)]
        entry = 'SKILL.md' if kind == 'skill' else 'Contents/MacOS/CareerRoom' if system == 'darwin' else 'CareerRoom.exe'
        entries.append((root + '/' + entry, b'public fixture\n', stat.S_IFREG | 0o755))
        if include_release:
            entries.append((root + '/' + release_info.RELEASE_FILE,
                            json.dumps(identity).encode('utf-8'), stat.S_IFREG | 0o644))
        entries.extend(extra)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(self.candidate, 'w', zipfile.ZIP_DEFLATED) as archive:
                for name, raw, mode in entries:
                    info = zipfile.ZipInfo(name)
                    # ZipInfo normalizes backslashes on Windows during construction.
                    # Preserve the malicious bytes so this fixture actually tests rejection.
                    info.filename = name
                    info.orig_filename = name
                    info.create_system = 3
                    info.external_attr = mode << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, raw)
        return self.candidate

    def build(self, **kwargs):
        return update.build(self.candidate, self.output, self.key_path, 'fixture',
                            trusted_keys=self.keys, **kwargs)

    def reject(self, pattern, **kwargs):
        with self.assertRaisesRegex(ValueError, pattern):
            self.build(**kwargs)
        self.assertFalse(self.output.exists())

    def test_skill_signature_authenticates_exact_canonical_bytes_and_all_payload(self):
        self.candidate_zip(extra=[('career-room/scripts/runtime/public.py', b'print("fixture")\n', stat.S_IFREG | 0o644)])
        result = self.build(summary='오프라인 시험 · 자료 보존')
        self.assertEqual(result['status'], 'prepared_not_published')
        self.assertEqual(result['zip_sha256'], hashlib.sha256(self.output.read_bytes()).hexdigest())
        with zipfile.ZipFile(self.output) as archive:
            raw = archive.read(update.MANIFEST_NAME)
            manifest = json.loads(raw)
            self.assertEqual(raw, json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                            separators=(',', ':'), allow_nan=False).encode('utf-8'))
            self.assertIn('오프라인'.encode('utf-8'), raw)
            self.assertFalse(raw.endswith(b'\n'))
            envelope = json.loads(archive.read(update.SIGNATURE_NAME))
            self.assertEqual(set(envelope), {'key_id', 'signature'})
            self.assertEqual(envelope['key_id'], 'fixture')
            signature = base64.b64decode(envelope['signature'], validate=True)
            self.key.public_key().verify(signature, raw)
            with self.assertRaises(InvalidSignature):
                self.key.public_key().verify(signature, raw + b'\n')
            expected = {update.MANIFEST_NAME, update.SIGNATURE_NAME} | {'payload/' + name for name in manifest['files']}
            self.assertEqual(set(archive.namelist()), expected)
            self.assertFalse(any(info.is_dir() for info in archive.infolist()))
            for name, item in manifest['files'].items():
                data = archive.read('payload/' + name)
                self.assertEqual(set(item), {'type', 'size', 'sha256', 'mode'})
                self.assertEqual(item['size'], len(data))
                self.assertEqual(item['sha256'], hashlib.sha256(data).hexdigest())
                self.assertNotIn(self.pem, data)
                self.assertNotIn(self.key.private_bytes_raw(), data)
            self.assertEqual(manifest['files']['SKILL.md']['mode'], 0o755)
            self.assertEqual((manifest['kind'], manifest['platform'], manifest['arch']), ('skill', 'any', 'any'))
            identity = json.loads(archive.read('payload/' + release_info.RELEASE_FILE))
            for name in ('version', 'release_id', 'sequence', 'kind', 'data_schema', 'read_schema_min', 'read_schema_max', 'contract_version'):
                self.assertEqual(identity[name], manifest[name])
            self.assertEqual(manifest['min_updater'], identity['updater_version'])
            self.assertEqual(manifest['format'], 'career-room-update/1')
            self.assertEqual(manifest['channel'], 'stable')

    def test_native_windows_root_is_stripped_and_arch_required(self):
        self.candidate_zip(kind='app', system='win32')
        self.reject('architecture')
        result = self.build(arch='x86_64')
        self.assertEqual((result['kind'], result['platform'], result['arch']), ('app', 'win32', 'x86_64'))
        with zipfile.ZipFile(self.output) as archive:
            self.assertIn('payload/CareerRoom.exe', archive.namelist())
            self.assertNotIn('payload/CareerRoom/CareerRoom.exe', archive.namelist())

    def test_native_mac_internal_framework_links_and_permissions_are_preserved(self):
        prefix = 'CareerRoom.app/Contents/Frameworks/Python.framework/'
        self.candidate_zip(kind='app', system='darwin', extra=[
            (prefix + 'Versions/3.12/Python', b'framework fixture', stat.S_IFREG | 0o755),
            (prefix + 'Versions/Current', b'3.12', stat.S_IFLNK | 0o777),
            (prefix + 'Python', b'Versions/Current/Python', stat.S_IFLNK | 0o777),
            ('START.md', b'Native documentation', stat.S_IFREG | 0o644),
        ])
        self.build(arch='arm64')
        with zipfile.ZipFile(self.output) as archive:
            manifest = json.loads(archive.read(update.MANIFEST_NAME))
            name = 'Contents/Frameworks/Python.framework/Python'
            item = manifest['files'][name]
            self.assertEqual(item, {'type': 'symlink', 'target': 'Versions/Current/Python', 'size': 23,
                                    'sha256': hashlib.sha256(b'Versions/Current/Python').hexdigest(), 'mode': 0o777})
            self.assertTrue(stat.S_ISLNK(archive.getinfo('payload/' + name).external_attr >> 16))
            self.assertEqual(archive.read('payload/' + name), b'Versions/Current/Python')
            self.assertNotIn('payload/START.md', archive.namelist())

    def test_untrusted_key_requires_explicit_synthetic_status(self):
        self.candidate_zip()
        with patch.dict(release_info.TRUSTED_UPDATE_KEYS, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'not trusted'):
                update.build(self.candidate, self.output, self.key_path, 'fixture')
            self.assertFalse(self.output.exists())
            result = update.build(self.candidate, self.output, self.key_path, 'fixture', test_only=True)
        self.assertEqual(result['status'], 'test_only_not_for_distribution')
        self.assertTrue(result['test_only'])

    def test_mismatched_trusted_key_is_never_bypassed(self):
        self.candidate_zip()
        wrong = base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw()).decode('ascii')
        with patch.dict(self.keys, {'fixture': wrong}):
            self.reject('does not match', test_only=True)

    def test_private_key_must_be_external_pem_ed25519(self):
        self.candidate_zip()
        with self.assertRaisesRegex(ValueError, 'external'):
            update.build(self.candidate, self.output, PROJECT / 'release_info.py', 'fixture', test_only=True)
        for raw in (b'not a key', generate_private_key(SECP256R1()).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())):
            self.key_path.write_bytes(raw)
            self.reject('PEM Ed25519')

    def test_synthetic_next_identity_rewrites_only_payload_metadata(self):
        self.candidate_zip()
        original = self.candidate.read_bytes()
        self.build(test_only=True, version='0.12.2', release_id='careerroom-0.12.2', sequence=12002)
        self.assertEqual(self.candidate.read_bytes(), original)
        with zipfile.ZipFile(self.output) as archive:
            manifest = json.loads(archive.read(update.MANIFEST_NAME))
            identity = json.loads(archive.read('payload/' + release_info.RELEASE_FILE))
            self.assertEqual(identity['version'], '0.12.2')
            self.assertEqual(identity['release_id'], manifest['release_id'])
            self.assertEqual(identity['sequence'], manifest['sequence'])

    def test_synthetic_overrides_need_all_fields_and_test_flag(self):
        self.candidate_zip()
        self.reject('overrides', version='0.12.2')
        self.reject('overrides', version='0.12.2', test_only=True)

    def test_missing_mismatched_or_instruction_bearing_release_metadata_is_rejected(self):
        self.candidate_zip(include_release=False)
        self.reject('CAREERROOM_RELEASE')
        for identity in (release_info.metadata('app'),
                         dict(release_info.metadata('skill'), install_command='arbitrary command'),
                         dict(release_info.metadata('skill'), install_path='arbitrary destination'),
                         dict(release_info.metadata('skill'), sequence=True),
                         dict(release_info.metadata('skill'), data_schema=2)):
            self.candidate_zip(identity=identity)
            self.reject('metadata|kind|sequence')

    def test_wrong_platform_or_root_architecture_is_rejected(self):
        self.candidate_zip()
        self.reject('kind/platform', kind='app')
        self.reject('kind/platform', platform='darwin')
        self.reject('architecture', arch='x86_64')

    def test_private_material_and_credentials_are_rejected_without_leaking_values(self):
        values = (self.pem, self.key.private_bytes_raw(), b'sk-' + b'proj-' + b'x' * 48,
                  b'gh' + b'p_' + b'x' * 36)
        for raw in values:
            self.candidate_zip(extra=[('career-room/leak.txt', raw, stat.S_IFREG | 0o644)])
            with self.subTest(length=len(raw)), self.assertRaisesRegex(ValueError, 'credential material') as error:
                self.build()
            self.assertNotIn(raw.decode('utf-8', errors='replace'), str(error.exception))
            self.assertFalse(self.output.exists())

    def test_secret_detection_spans_stream_chunk_boundaries(self):
        raw = b'.' * (1024 * 1024 - 5) + b'sk-' + b'proj-' + b'x' * 48
        self.candidate_zip(extra=[('career-room/large.txt', raw, stat.S_IFREG | 0o644)])
        self.reject('credential material')

    def test_crypto_library_pem_delimiter_constants_are_not_private_keys(self):
        raw = b'PEM_BEGIN = b"-----BEGIN ' + b'OPENSSH PRIVATE KEY-----"\n'
        self.candidate_zip(extra=[('career-room/public.py', raw, stat.S_IFREG | 0o644)])
        self.build()
        with zipfile.ZipFile(self.output) as archive:
            self.assertEqual(archive.read('payload/public.py'), raw)

    def test_link_to_an_omitted_empty_directory_is_rejected(self):
        self.candidate_zip(kind='app', system='darwin', extra=[
            ('CareerRoom.app/empty/', b'', stat.S_IFDIR | 0o755),
            ('CareerRoom.app/link', b'empty', stat.S_IFLNK | 0o777)])
        self.reject('Dangling', arch='arm64')

    def test_private_paths_are_rejected_even_without_recognizable_key_content(self):
        for name in ('career-room/key.pem', 'career-room/backup.key', 'career-room/.git/config',
                     'career-room/auth.json', 'career-room/data.sqlite', 'career-room/.env'):
            self.candidate_zip(extra=[(name, b'private fixture', stat.S_IFREG | 0o644)])
            with self.subTest(path=name):
                self.reject('Private/key path')

    def test_traversal_absolute_backslash_reserved_and_alias_paths_are_rejected(self):
        for name in ('career-room/../outside', '/career-room/file', 'career-room/a\\b',
                     'career-room/C:escape', 'career-room//file', 'career-room/./file',
                     'career-room/CON.txt', 'career-room/filename.', 'career-room/file '):
            self.candidate_zip(extra=[(name, b'fixture', stat.S_IFREG | 0o644)])
            with self.subTest(path=name):
                self.reject('path|Path')

    def test_duplicate_case_and_component_case_collisions_are_rejected(self):
        for names in (('career-room/SKILL.md',), ('career-room/skill.md',),
                      ('career-room/Folder/a', 'career-room/folder/b'),
                      ('career-room/caf\u00e9', 'career-room/cafe\u0301')):
            self.candidate_zip(extra=[(name, b'fixture', stat.S_IFREG | 0o644) for name in names])
            self.reject('Duplicate|collision')

    def test_file_directory_collisions_special_files_and_privileged_modes_are_rejected(self):
        for extra in ([('career-room/file', b'x', stat.S_IFREG | 0o644),
                       ('career-room/file/child', b'x', stat.S_IFREG | 0o644)],
                      [('career-room/fifo', b'', stat.S_IFIFO | 0o644)],
                      [('career-room/setuid', b'x', stat.S_IFREG | 0o4755)]):
            self.candidate_zip(extra=extra)
            self.reject('collision|type/mode')

    def test_external_dangling_cycle_and_nested_symlinks_are_rejected(self):
        prefix = 'CareerRoom.app/'
        cases = [[('escape', b'../outside')], [('escape', b'/outside')], [('missing', b'absent')],
                 [('first', b'second'), ('second', b'first')]]
        for links in cases:
            self.candidate_zip(kind='app', system='darwin', extra=[
                (prefix + name, target, stat.S_IFLNK | 0o777) for name, target in links])
            self.reject('root|target|Dangling|cycle', arch='arm64')
        self.candidate_zip(kind='app', system='darwin', extra=[
            (prefix + 'alias', b'Contents', stat.S_IFLNK | 0o777),
            (prefix + 'alias/file', b'fixture', stat.S_IFREG | 0o644)])
        self.reject('collision|nested under', arch='arm64')

    def test_skill_and_windows_candidates_cannot_smuggle_links(self):
        for kind, system, root in (('skill', 'any', 'career-room'), ('app', 'win32', 'CareerRoom')):
            self.candidate_zip(kind=kind, system=system, extra=[
                (root + '/link', release_info.RELEASE_FILE.encode(), stat.S_IFLNK | 0o777)])
            self.reject('only inside a Mac')

    def test_multiple_target_roots_and_unexpected_siblings_are_rejected(self):
        for name in ('CareerRoom/CareerRoom.exe', 'private-notes.txt'):
            self.candidate_zip(extra=[(name, b'fixture', stat.S_IFREG | 0o644)])
            self.reject('single target|outside target')

    def test_count_raw_and_input_package_limits_fail_before_output(self):
        self.candidate_zip()
        for constant, limit, error in (('MAX_FILES', 1, 'file count'),
                                       ('MAX_RAW_BYTES', 1, 'uncompressed size'),
                                       ('MAX_PACKAGE_BYTES', 1, 'package size')):
            with patch.object(update, constant, limit):
                self.reject(error)

    def test_output_package_limit_does_not_leave_a_partial_archive(self):
        self.candidate_zip()
        with patch.object(update, 'MAX_PACKAGE_BYTES', self.candidate.stat().st_size + 100):
            self.reject('maximum package size')

    def test_existing_output_and_candidate_are_preserved(self):
        self.candidate_zip()
        original = self.candidate.read_bytes()
        self.output.write_bytes(b'existing candidate')
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(self.output.read_bytes(), b'existing candidate')
        self.assertEqual(self.candidate.read_bytes(), original)

    def test_cli_explicit_test_flag_reports_test_status(self):
        self.candidate_zip()
        result = subprocess.run([sys.executable, str(PROJECT / 'packaging/build_update.py'),
                                 '--input', str(self.candidate), '--output', str(self.output),
                                 '--signing-key', str(self.key_path), '--key-id', 'fixture',
                                 '--allow-untrusted-test-key'], capture_output=True, text=True, check=True, encoding='utf-8')
        self.assertEqual(json.loads(result.stdout)['status'], 'test_only_not_for_distribution')
        self.assertNotIn(self.pem.decode(), result.stdout + result.stderr)


class ReleaseIdentityPackagingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-release-identity-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def fixture(self):
        project = self.root / 'source'
        project.mkdir()
        for relative in native.SOURCE_FILES + native.STATIC_FILES + native.SKILL_FILES + native.LEGAL_FILES:
            target = project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('"""public fixture"""\n' if target.suffix == '.py' else 'Public fixture\n', encoding='utf-8')
        (project / 'LICENSE').write_text('Apache License Version 2.0\n', encoding='utf-8')
        return project

    def test_native_and_skill_use_shared_identity_and_explicit_core_allowlists(self):
        from server import APP_VERSION
        self.assertEqual(APP_VERSION, release_info.VERSION)
        self.assertEqual(native.VERSION, release_info.VERSION)
        self.assertEqual(skill.VERSION, release_info.VERSION)
        self.assertTrue(set(native.UPDATE_RUNTIME_FILES) <= set(native.SOURCE_FILES))
        self.assertTrue(set(native.UPDATE_RUNTIME_FILES) <= set(native.SKILL_RUNTIME_FILES))
        self.assertIn('static/updates.js', native.STATIC_FILES)
        self.assertIn('cryptography', native.native_dependency_arguments())
        self.assertIn('--collect-all', native.native_dependency_arguments())
        ignore = (PROJECT / '.gitignore').read_text(encoding='utf-8')
        for name in native.UPDATE_RUNTIME_FILES:
            self.assertIn('!/' + name, ignore)

    def test_standalone_metadata_hashes_and_update_only_dependency_are_emitted(self):
        files, manifest = skill.collect(self.fixture())
        self.assertEqual(json.loads(files[release_info.RELEASE_FILE]), release_info.metadata('skill'))
        self.assertEqual(manifest['files'][release_info.RELEASE_FILE], hashlib.sha256(files[release_info.RELEASE_FILE]).hexdigest())
        self.assertEqual(manifest['base_helper_dependencies'], 'stdlib')
        self.assertEqual(manifest['update_dependency'], 'cryptography==' + native.CRYPTOGRAPHY_VERSION)
        self.assertIn(manifest['update_dependency_install'].encode(), files['START.md'])
        self.assertFalse(any('cryptography/' in name for name in files))

    def test_native_skill_copy_has_release_metadata_as_explicit_data(self):
        project = self.fixture()
        stage = self.root / 'stage'
        native.stage_sources(project, stage)
        name = 'skills/career-room/' + release_info.RELEASE_FILE
        self.assertEqual(json.loads((stage / name).read_bytes()), release_info.metadata('skill'))
        self.assertTrue(any(name in arg.replace('\\', '/') for arg in native.native_data_arguments(stage)))

    def test_windows_release_identity_is_at_the_installed_product_root(self):
        product = self.root / 'CareerRoom'
        product.mkdir()
        (product / 'CareerRoom.exe').write_bytes(b'public fixture')
        archive = self.root / 'windows.zip'
        native.make_archive(product, archive, 'Windows', 'Runtime notices')
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(json.loads(bundle.read('CareerRoom/' + release_info.RELEASE_FILE)), release_info.metadata('app'))

    @unittest.skipUnless(sys.platform == 'darwin', 'Mac candidate uses native ditto')
    def test_mac_release_identity_is_at_app_root_not_resource_root(self):
        product = self.root / 'CareerRoom.app'
        (product / 'Contents/MacOS').mkdir(parents=True)
        (product / 'Contents/MacOS/CareerRoom').write_bytes(b'public fixture')
        archive = self.root / 'macos.zip'
        native.make_archive(product, archive, 'Darwin', 'Runtime notices')
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(json.loads(bundle.read('CareerRoom.app/' + release_info.RELEASE_FILE)), release_info.metadata('app'))
            self.assertNotIn('CareerRoom.app/Contents/Resources/' + release_info.RELEASE_FILE, bundle.namelist())

    def test_public_allowlist_includes_updater_without_keys_or_generated_runtime(self):
        self.assertTrue(set(native.UPDATE_RUNTIME_FILES) <= set(public.PUBLIC_FILES))
        self.assertIn('static/updates.js', public.PUBLIC_FILES)
        self.assertIn('packaging/build_update.py', public.PUBLIC_FILES)
        self.assertIn('tests/test_update_packaging.py', public.PUBLIC_TEST_FILES)
        self.assertIn('!/packaging/build_update.py', public.PUBLIC_GITIGNORE)
        self.assertFalse(any(name.endswith(('.pem', '.key')) for name in public.PUBLIC_FILES))
        self.assertEqual(len(public.PUBLIC_FILES), len(set(public.PUBLIC_FILES)))

    def test_cryptography_license_provenance_matches_installed_official_bytes(self):
        notices = native.collect_cryptography_notices()
        self.assertEqual(len(notices), 3)
        sources = json.loads((PROJECT / 'licenses/SOURCES.json').read_bytes())['CRYPTOGRAPHY.txt']
        snapshot = (PROJECT / 'licenses/CRYPTOGRAPHY.txt').read_bytes()
        self.assertEqual(hashlib.sha256(snapshot).hexdigest(), sources['sha256'])
        for name, notice in notices.items():
            self.assertEqual(hashlib.sha256(notice['raw']).hexdigest(), notice['sha256'])
            self.assertIn(notice['raw'], snapshot)
            self.assertIn(native.CRYPTOGRAPHY_VERSION, name)


if __name__ == '__main__':
    unittest.main()
