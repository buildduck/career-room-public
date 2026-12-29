"""Offline release candidates: real synthetic ZIPs, disposable keys, no build/network."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'packaging'))
sys.path.insert(0, str(PROJECT / 'tests'))
import build_update
import prepare_release as prepare
import publisher
import release_feed
import release_info
import test_update_packaging as fixtures

REPOSITORY = 'fixture/career-room-public'


class PrepareReleaseTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SignedUpdatePackagingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root.resolve()
        self.old = prepare.SigningKey('fixture-old', self.fixture.key_path)
        self.password = b'fixture next key, never an operational passphrase'
        self.next_path = self.root / 'next-fixture.pem'
        new = publisher.create_key(self.next_path, 'fixture-next', password=self.password)
        self.new = prepare.SigningKey('fixture-next', self.next_path, self.password)
        self.keys = {'fixture-old': self.fixture.keys['fixture'], 'fixture-next': new['public_key']}
        self.now = datetime(2026, 10, 17, 0, 0, tzinfo=timezone.utc)
        self.version, self.release_id, self.sequence = '0.12.2', 'careerroom-0.12.2', 12002
        self.output = self.root / 'prepared'
        self.mac = self.root / 'CareerRoom-macos-arm64.zip'
        self.windows = self.root / 'CareerRoom-windows-x86_64.zip'
        self.skill = self.root / 'CareerRoom-skill.zip'
        for name, value in (('OFFICIAL_RELEASE_REPO', REPOSITORY), ('TRUSTED_UPDATE_KEYS', self.keys)):
            guard = patch.object(release_info, name, value)
            guard.start()
            self.addCleanup(guard.stop)
        for guard in (patch('urllib.request.urlopen', side_effect=AssertionError('Network is forbidden')),
                      patch.object(publisher, '_keychain_api', side_effect=AssertionError('Real Keychain is forbidden'))):
            guard.start()
            self.addCleanup(guard.stop)
        self.candidates()

    def runtime(self, **overrides):
        constants = {'VERSION': self.version, 'RELEASE_ID': self.release_id, 'RELEASE_SEQUENCE': self.sequence,
                     'TRUSTED_UPDATE_KEYS': self.keys, 'OFFICIAL_RELEASE_REPO': REPOSITORY}
        constants.update(overrides)
        return ''.join(name + ' = ' + repr(value) + '\n' for name, value in constants.items()).encode()

    def candidates(self, *, mismatch=None, runtime=None, skill_extra=()):
        for kind, system, destination in (('app', 'darwin', self.mac), ('app', 'win32', self.windows),
                                           ('skill', 'any', self.skill)):
            identity = dict(release_info.metadata(kind), version=self.version, release_id=self.release_id,
                            sequence=self.sequence)
            if mismatch and system == mismatch[0]:
                identity.update(mismatch[1])
            extra = list(skill_extra) if kind == 'skill' else []
            if kind == 'skill' and runtime is not False:
                extra.append(('career-room/scripts/runtime/release_info.py',
                              self.runtime() if runtime is None else runtime, 0o100644))
            self.fixture.candidate_zip(kind=kind, system=system, identity=identity, extra=extra)
            shutil.copyfile(self.fixture.candidate, destination)

    def build(self, **overrides):
        options = dict(mac_zip=self.mac, windows_zip=self.windows, skill_zip=self.skill, output=self.output,
                       version=self.version, repository=REPOSITORY, index_sequence=7,
                       signing_keys=[self.old, self.new], summary='합성 전환 릴리스', now=self.now)
        options.update(overrides)
        return prepare.prepare(**options)

    def read_index(self, output=None, keys=None, now=None):
        directory = output or self.output
        raw = (directory / prepare.INDEX_NAME).read_bytes()
        envelope = (directory / prepare.SIGNATURE_NAME).read_bytes()
        return release_feed.verify_index(raw, envelope, keys=self.keys if keys is None else keys,
                                         repository=REPOSITORY, now=now or self.now)

    def refresh(self, output=None, **overrides):
        options = dict(index_path=self.output / prepare.INDEX_NAME, signature_path=self.output / prepare.SIGNATURE_NAME,
                       output=output or self.root / 'refreshed', repository=REPOSITORY, index_sequence=8,
                       signing_keys=[self.old, self.new], now=self.now + timedelta(days=1))
        options.update(overrides)
        return prepare.refresh_index(**options)

    def reject(self, pattern=None, **overrides):
        with self.assertRaisesRegex((ValueError, OSError), pattern or '.'):
            self.build(**overrides)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob('.career-release-candidate-*')))

    def source(self, *, bad_hash=False, runtime=None, extra=None):
        files = {'release_info.py': self.runtime() if runtime is None else runtime,
                 'README.md': b'Public synthetic source\n', 'LICENSE': b'Apache License Version 2.0\n'}
        files.update(extra or {})
        manifest = {'format': 'career-room-public-source/1', 'history_included': False,
                    'runtime_data_included': False, 'license_status': 'apache_2_0_prepared_not_published',
                    'files': {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}}
        if bad_hash:
            manifest['files']['README.md'] = '0' * 64
        files['PUBLIC_SOURCE_MANIFEST.json'] = json.dumps(manifest).encode()
        source = self.root / 'source.zip'
        with zipfile.ZipFile(source, 'w') as bundle:
            for name, raw in files.items():
                bundle.writestr(build_update._zip_info('career-room/' + name), raw)
        return source

    def test_installation_names_match_tutorial_even_for_mixed_case_input_names(self):
        mixed = self.mac.with_name('CareerRoom-macOS-arm64.zip')
        self.mac.rename(mixed)
        original = mixed.read_bytes()
        self.build(mac_zip=mixed)
        self.assertEqual((self.output / 'CareerRoom-macos-arm64.zip').read_bytes(), original)
        self.assertTrue((self.output / 'CareerRoom-windows-x86_64.zip').is_file())
        self.assertTrue((self.output / 'CareerRoom-skill.zip').is_file())
        # Path.exists() is case insensitive on default macOS/Windows volumes.
        # Inspect the stored entry spelling to verify the published filename.
        self.assertNotIn(mixed.name, [entry.name for entry in self.output.iterdir()])
        self.assertEqual(mixed.read_bytes(), original)

    def test_baseline_installer_cli_automatically_binds_originals_and_checksums(self):
        paths, expected = {}, []
        for kind, platform, name in (('app', 'darwin', 'baseline-macos-arm64.zip'),
                                      ('app', 'win32', 'baseline-windows-x86_64.zip'),
                                      ('skill', 'any', 'baseline-skill.zip')):
            old = dict(release_info.metadata(kind), version='0.12.1', release_id='careerroom-0.12.1', sequence=12001)
            candidate = self.fixture.candidate_zip(kind=kind, system=platform, identity=old)
            path = self.root / name
            shutil.copyfile(candidate, path)
            paths[(kind, platform)] = path
            for host in (('darwin', 'win32') if kind == 'skill' else (platform,)):
                expected.append({'platform': host, 'arch': 'arm64' if host == 'darwin' else 'x86_64',
                                 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'identity': old})
        before = {path: path.read_bytes() for path in paths.values()}
        args = ['prepare', '--mac-zip', str(self.mac), '--windows-zip', str(self.windows),
                '--skill-zip', str(self.skill), '--source-zip', str(self.source()), '--output', str(self.output),
                '--repository', REPOSITORY, '--index-sequence', '7', '--version', self.version,
                '--summary', 'Synthetic automatic baseline registration', '--signer', 'fixture-old=' + str(self.old.key_path)]
        for row in expected:
            path = paths[(row['identity']['kind'], 'any' if row['identity']['kind'] == 'skill' else row['platform'])]
            args += ['--baseline-installer', row['platform'] + ':' + row['arch'] + '=' + str(path)]
        with redirect_stdout(io.StringIO()):
            prepare.main(args)
        ledger = json.loads((self.output / 'validation.json').read_bytes())
        self.assertEqual(ledger['baseline_installers'], expected)
        self.assertEqual(before, {path: path.read_bytes() for path in paths.values()})
        self.assertEqual(len(list(self.output.glob('*.zip'))), 7)
        sums = (self.output / 'SHA256SUMS.txt').read_text()
        self.assertIn(hashlib.sha256((self.output / 'validation.json').read_bytes()).hexdigest() + '  validation.json\n', sums)
        self.assertNotIn(str(self.root), json.dumps(ledger['baseline_installers']))

    def test_baseline_validation_rejects_wrong_target_changed_identity_duplicate_and_future(self):
        old = dict(release_info.metadata('app'), version='0.12.1', release_id='careerroom-0.12.1', sequence=12001)
        paths = {}
        for name, changes in (('old', {}), ('wrong-kind', {'kind': 'skill'}),
                              ('future', {'version': '0.13.0', 'sequence': 13000}),
                              ('future-sequence', {'sequence': 13000})):
            source = self.fixture.candidate_zip(kind='app', system='darwin', identity=dict(old, **changes))
            paths[name] = self.root / ('baseline-' + name + '-arm64.zip')
            shutil.copyfile(source, paths[name])
        bad_zip = self.root / 'invalid-arm64.zip'
        bad_zip.write_bytes(b'Not a ZIP')
        unsafe = self.root / 'unsafe-arm64.zip'
        with zipfile.ZipFile(unsafe, 'w') as archive:
            archive.writestr('CareerRoom.app/../escape', b'Fixture only')
        spec = prepare.BaselineInstaller('darwin', 'arm64', paths['old'])
        cases = [([prepare.BaselineInstaller('win32', 'x86_64', paths['old'])], 'platform'),
                 ([prepare.BaselineInstaller('darwin', 'x86_64', paths['old'])], 'architecture'),
                 ([prepare.BaselineInstaller('darwin', 'arm64', paths['wrong-kind'])], 'kind'),
                 ([spec, spec], 'Duplicate'),
                 ([prepare.BaselineInstaller('darwin', 'arm64', paths['future'])], 'older'),
                 ([prepare.BaselineInstaller('darwin', 'arm64', paths['future-sequence'])], 'older'),
                 ([prepare.BaselineInstaller('darwin', 'arm64', bad_zip)], 'Invalid baseline'),
                 ([prepare.BaselineInstaller('darwin', 'arm64', unsafe)], 'path')]
        identity = dict(version=self.version, release_id=self.release_id, sequence=self.sequence)
        artifacts = [{'kind': 'app', 'platform': 'darwin', 'arch': 'arm64'}]
        for entries, message in cases:
            with self.subTest(case=message), self.assertRaisesRegex(ValueError, message):
                prepare._baseline_installers(entries, identity, artifacts, ())
        self.assertEqual(prepare._baseline_installers(None, identity, artifacts, ()), [])
        with self.assertRaises(ValueError):
            prepare._cli_baselines(['linux:arm64=fixture.zip'])

    def test_three_installers_updates_index_dual_signatures_and_exact_checksums(self):
        before = {path: path.read_bytes() for path in (self.mac, self.windows, self.skill)}
        result = self.build()
        self.assertTrue(result['no_publish'])
        self.assertEqual(result['status'], 'prepared_not_published')
        index = self.read_index()
        self.assertEqual(index['index_sequence'], 7)
        self.assertEqual(index['expires_at'], '2027-01-15T00:00:00Z')
        release = index['releases'][0]
        self.assertEqual((release['version'], release['sequence']), ('0.12.2', 12002))
        self.assertEqual(len(release['artifacts']), 3)
        self.assertEqual(self.read_index(keys={'fixture-old': self.keys['fixture-old']}), index)
        self.assertEqual(self.read_index(keys={'fixture-next': self.keys['fixture-next']}), index)
        for artifact in release['artifacts']:
            path = self.output / artifact['name']
            self.assertEqual(artifact['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(artifact['size'], path.stat().st_size)
            self.assertEqual(artifact['signing_key_id'], 'fixture-old')
            self.assertEqual(artifact['url'], 'https://github.com/' + REPOSITORY + '/releases/download/v0.12.2/' + path.name)
        for path, raw in before.items():
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual((self.output / path.name).read_bytes(), raw)
        listed = set()
        for line in (self.output / 'SHA256SUMS.txt').read_text().splitlines():
            digest, name = line.split('  ')
            self.assertEqual(digest, hashlib.sha256((self.output / name).read_bytes()).hexdigest())
            listed.add(name)
        self.assertEqual(listed, {path.name for path in self.output.iterdir()} - {'SHA256SUMS.txt'})
        validation = json.loads((self.output / 'validation.json').read_bytes())
        self.assertFalse(validation['key_diagnosis']['compiled_installer_keys_verified'])
        self.assertTrue(validation['checks'][2]['literal_runtime_keys_verified'])
        text = json.dumps(validation).encode()
        self.assertNotIn(self.password, text)
        self.assertNotIn(b'PRIVATE KEY', text)

    def test_official_feed_or_key_pins_missing_and_repository_mismatch_fail_closed(self):
        with patch.object(release_info, 'OFFICIAL_RELEASE_REPO', ''):
            self.reject('not pinned')
        with patch.object(release_info, 'TRUSTED_UPDATE_KEYS', {}):
            self.reject('not pinned')
        self.reject('not pinned', repository='other/repository')

    def test_untrusted_or_mismatched_signer_is_not_accepted_as_production(self):
        with patch.dict(self.keys, {'fixture-old': self.keys['fixture-next']}):
            self.reject('does not match')
        with patch.dict(self.keys, clear=True):
            self.reject('not pinned')
        self.reject('Duplicate', signing_keys=[self.old, self.old])
        self.reject('signer', signing_keys=[])

    def test_test_flags_and_disabling_no_publish_are_always_rejected(self):
        self.reject('Test-key', test_only=True)
        self.reject('no_publish', no_publish=False)
        real = build_update.build
        def mislabeled(*args, **kwargs):
            result = real(*args, **kwargs)
            return dict(result, test_only=True, status='test_only_not_for_distribution')
        with patch.object(build_update, 'build', side_effect=mislabeled):
            self.reject('test-only')

    def test_noncanonical_versions_bad_sequences_and_invalid_expiry_fail_closed(self):
        for version in ('v0.12.2', '0.012.2', '0.12.2-beta', '0.12', '', True):
            self.reject('Version', version=version)
        for sequence in (0, -1, True, '7', 2 ** 53):
            self.reject('index_sequence', index_sequence=sequence)
        for expiry in (0, -1, True, 367):
            self.reject('Expiry', expires_days=expiry)
        self.reject('UTC', now=datetime(2026, 10, 17))

    def test_missing_malformed_symlink_and_wrong_arch_input_do_not_leave_candidate(self):
        self.reject(mac_zip=self.root / 'missing.zip')
        original = self.mac.read_bytes()
        self.mac.write_bytes(b'not a ZIP')
        self.reject()
        self.mac.write_bytes(original)
        link = self.root / 'linked-arm64.zip'
        link.symlink_to(self.mac)
        self.reject('symlink', mac_zip=link)
        wrong_name = self.root / 'unknown-architecture.zip'
        shutil.copyfile(self.mac, wrong_name)
        self.reject('architecture', mac_zip=wrong_name)

    def test_mismatched_version_release_id_and_sequence_are_rejected(self):
        for field, value in (('version', '0.12.3'), ('release_id', 'other-id'), ('sequence', 12003)):
            self.candidates(mismatch=('win32', {field: value}))
            self.reject('version|mismatch')

    def test_missing_or_wrong_embedded_new_key_and_runtime_identity_are_rejected(self):
        self.candidates(runtime=False)
        self.reject('runtime release_info')
        for runtime in (self.runtime(TRUSTED_UPDATE_KEYS={'fixture-old': self.keys['fixture-old']}),
                        self.runtime(VERSION='0.12.1'), self.runtime(OFFICIAL_RELEASE_REPO='other/repo'),
                        self.runtime() + b'TRUSTED_UPDATE_KEYS = {}\n'):
            self.candidates(runtime=runtime)
            self.reject('runtime|Embedded|constants')

    def test_private_material_of_the_secondary_signer_is_rejected(self):
        key = publisher.load_key(self.next_path, password=self.password)
        self.candidates(skill_extra=[('career-room/public.bin', key.private_bytes_raw(), 0o100644)])
        self.reject('credential material')

    def test_builder_hash_byte_count_and_identity_mismatch_are_rejected(self):
        real = build_update.build
        for field, value in (('zip_sha256', '0' * 64), ('zip_bytes', 1), ('sequence', 17)):
            def corrupt(*args, **kwargs):
                result = real(*args, **kwargs)
                return dict(result, **{field: value})
            with patch.object(build_update, 'build', side_effect=corrupt):
                self.reject('match|mismatch')

    def test_corrupted_built_update_signature_is_rejected_by_runtime_verifier(self):
        real = build_update.build
        def tamper(*args, **kwargs):
            result = real(*args, **kwargs)
            path = Path(args[1])
            with zipfile.ZipFile(path) as bundle:
                files = {info.filename: (info, bundle.read(info)) for info in bundle.infolist()}
            info, raw = files[build_update.SIGNATURE_NAME]
            envelope = json.loads(raw)
            envelope['signature'] = base64.b64encode(b'\x00' * 64).decode()
            files[build_update.SIGNATURE_NAME] = (info, json.dumps(envelope).encode())
            with zipfile.ZipFile(path, 'w') as bundle:
                for info, raw in files.values():
                    bundle.writestr(info, raw)
            return result
        with patch.object(build_update, 'build', side_effect=tamper):
            self.reject()

    def test_existing_output_is_preserved_and_cannot_be_overwritten(self):
        self.output.mkdir()
        original = self.output / 'user-original.txt'
        original.write_bytes(b'user work')
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(original.read_bytes(), b'user work')
        self.assertEqual(list(self.output.iterdir()), [original])

    def test_input_replacement_after_snapshot_does_not_change_distributed_install(self):
        before = self.mac.read_bytes()
        real = build_update.build
        def replace_original(*args, **kwargs):
            if kwargs['platform'] == 'darwin':
                self.mac.write_bytes(b'replaced after safe snapshot')
            return real(*args, **kwargs)
        with patch.object(build_update, 'build', side_effect=replace_original):
            self.build()
        self.assertEqual((self.output / self.mac.name).read_bytes(), before)

    def test_optional_source_manifest_hashes_and_embedded_keys_are_checked(self):
        source = self.source()
        original = source.read_bytes()
        self.build(source_zip=source)
        self.assertEqual((self.output / 'CareerRoom-source.zip').read_bytes(), original)
        validation = json.loads((self.output / 'validation.json').read_bytes())
        self.assertTrue(validation['checks'][-1]['source_manifest_verified'])

    def test_source_manifest_mismatch_wrong_key_and_private_paths_fail_closed(self):
        self.reject('hash mismatch', source_zip=self.source(bad_hash=True))
        self.reject('public key', source_zip=self.source(runtime=self.runtime(TRUSTED_UPDATE_KEYS={})))
        self.reject('Private/key', source_zip=self.source(extra={'accidental.pem': b'private fixture'}))

    def test_resign_preserves_every_release_and_increases_only_index_sequence(self):
        self.build()
        original = self.read_index()
        self.refresh()
        index = self.read_index(self.root / 'refreshed', now=self.now + timedelta(days=1))
        self.assertEqual(index['index_sequence'], 8)
        self.assertEqual(index['releases'], original['releases'])
        self.assertEqual(index['releases'][0]['sequence'], 12002)
        for sequence in (7, 6):
            with self.assertRaisesRegex(ValueError, 'increase'):
                self.refresh(output=self.root / ('rejected-' + str(sequence)), index_sequence=sequence)
        self.assertFalse((self.root / 'rejected-7').exists())

    def test_withdrawal_and_key_revocation_preserve_release_list_and_sign_with_new_key(self):
        self.build()
        before = self.read_index()['releases']
        self.refresh(signing_keys=[self.new], withdrawn_release_ids=[self.release_id], revoked_key_ids=['fixture-old'])
        index = self.read_index(self.root / 'refreshed', now=self.now + timedelta(days=1))
        self.assertEqual(index['releases'], before)
        self.assertEqual(index['withdrawn_release_ids'], [self.release_id])
        self.assertEqual(index['revoked_key_ids'], ['fixture-old'])
        selected = release_feed.select_release(index, installed={'version': '0.12.1', 'sequence': 12001,
                                               'data_schema': 1}, kind='skill', system='darwin', arch='arm64', trusted_keys=self.keys)
        self.assertIsNone(selected['available'])

    def test_revoked_signer_unknown_withdrawal_or_unknown_revocation_fail_closed(self):
        self.build()
        for changes in ({'revoked_key_ids': ['fixture-old']}, {'withdrawn_release_ids': ['does-not-exist']},
                        {'revoked_key_ids': ['unknown-key']}):
            with self.assertRaises(ValueError):
                self.refresh(**changes)
            self.assertFalse((self.root / 'refreshed').exists())

    def test_tampered_previous_index_or_signatures_are_never_used(self):
        self.build()
        path = self.output / prepare.INDEX_NAME
        original = path.read_bytes()
        changed = json.loads(original)
        changed['releases'][0]['summary'] = 'tampered'
        path.write_bytes(release_feed.canonical_bytes(changed))
        with self.assertRaises(release_feed.FeedError):
            self.refresh()
        self.assertFalse((self.root / 'refreshed').exists())
        path.write_bytes(original)
        (self.output / prepare.SIGNATURE_NAME).write_text('{"signatures":[]}', encoding='utf-8')
        with self.assertRaises(release_feed.FeedError):
            self.refresh()

    def test_resign_can_renew_an_expired_but_authentic_index(self):
        self.build()
        later = self.now + timedelta(days=91)
        with self.assertRaises(release_feed.FeedError) as error:
            self.read_index(now=later)
        self.assertEqual(error.exception.code, 'expired')
        self.refresh(now=later)
        self.assertEqual(self.read_index(self.root / 'refreshed', now=later)['index_sequence'], 8)

    def test_adding_next_release_retains_authenticated_previous_entries(self):
        self.build()
        previous = self.read_index()['releases']
        self.version, self.release_id, self.sequence = '0.12.3', 'careerroom-0.12.3', 12003
        self.candidates()
        self.build(output=self.root / 'next-release', index_sequence=8, now=self.now + timedelta(days=1),
                   previous_index=self.output / prepare.INDEX_NAME,
                   previous_signatures=self.output / prepare.SIGNATURE_NAME)
        index = self.read_index(self.root / 'next-release', now=self.now + timedelta(days=1))
        self.assertEqual(index['releases'][:-1], previous)
        self.assertEqual(index['releases'][-1]['sequence'], 12003)

    def test_same_release_cannot_be_republished_under_a_new_index_sequence(self):
        self.build()
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.build(output=self.root / 'duplicate', index_sequence=8,
                       previous_index=self.output / prepare.INDEX_NAME,
                       previous_signatures=self.output / prepare.SIGNATURE_NAME)
        self.assertFalse((self.root / 'duplicate').exists())

    def test_cli_stdin_multisigning_has_no_secret_in_public_output(self):
        argv = ['prepare', '--mac-zip', str(self.mac), '--windows-zip', str(self.windows),
                '--skill-zip', str(self.skill), '--output', str(self.output), '--version', self.version,
                '--repository', REPOSITORY, '--index-sequence', '7', '--summary', 'Fixture only',
                '--signer', 'fixture-next=' + str(self.next_path), '--signer', 'fixture-old=' + str(self.old.key_path),
                '--password-stdin-key', 'fixture-next']
        stdout, stderr = io.StringIO(), io.StringIO()
        stdin = type('Stdin', (), {'buffer': io.BytesIO(self.password + b'\n')})()
        with patch.object(publisher.sys, 'stdin', stdin), redirect_stdout(stdout), redirect_stderr(stderr):
            prepare.main(argv)
        result = json.loads(stdout.getvalue())
        self.assertEqual(result['signing_key_ids'], ['fixture-next', 'fixture-old'])
        self.assertTrue(result['no_publish'])
        self.assertNotIn(self.password.decode(), stdout.getvalue() + stderr.getvalue())
        self.assertNotIn(self.password.decode(), repr(self.new))


if __name__ == '__main__':
    unittest.main()
