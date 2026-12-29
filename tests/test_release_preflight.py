"""Offline release gate: signed synthetic ZIPs/keys in OS temporary storage only."""
import copy
from contextlib import redirect_stdout
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'packaging'))
sys.path.insert(0, str(PROJECT / 'tests'))
import release_preflight as gate
import test_prepare_release as fixtures


class ReleasePreflightTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PrepareReleaseTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        fixture = self.fixture
        fixture.version, fixture.release_id, fixture.sequence = '0.13.0', 'careerroom-0.13.0', 13000
        fixture.now = datetime.now(timezone.utc).replace(microsecond=0)
        fixture.candidates()
        self.root, self.candidate = fixture.root, fixture.output
        self.project = self.root / 'current-source'
        self.project.mkdir()
        for name, raw in {'release_info.py': fixture.runtime(), 'README.md': b'Public synthetic source\n',
                          'LICENSE': b'Apache License Version 2.0\n'}.items():
            (self.project / name).write_bytes(raw)
        for guard in (
            patch.object(gate.export_public_source, 'PUBLIC_FILES', ('release_info.py', 'README.md', 'LICENSE')),
            patch.object(gate.export_public_source, 'PUBLIC_TEST_FILES', ()),
            patch.object(gate.release_info, 'VERSION', fixture.version),
            patch.object(gate.release_info, 'RELEASE_ID', fixture.release_id),
            patch.object(gate.release_info, 'RELEASE_SEQUENCE', fixture.sequence),
            patch('subprocess.run', side_effect=AssertionError('No child process')),
            patch('subprocess.Popen', side_effect=AssertionError('No child process')),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.source = self.root / 'exported.zip'
        files, _ = gate.export_public_source.collect(self.project)
        with zipfile.ZipFile(self.source, 'w') as archive:
            for name, raw in files.items():
                archive.writestr(gate.build_update._zip_info('career-room/' + name), raw)
        fixture.build(source_zip=self.source)
        self.index = self.read(self.candidate / 'release-index.json')
        self.artifacts = {(row['kind'], row['platform']): row for row in self.index['releases'][-1]['artifacts']}
        self.baselines = []
        self.mac, self.windows, self.skills = [], [], []
        for kind, platform in (('app', 'darwin'), ('app', 'win32'), ('skill', 'darwin'), ('skill', 'win32')):
            self.add_baseline(kind, platform)
        self.save_baselines()

    @staticmethod
    def read(path):
        return json.loads(path.read_bytes())

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value), encoding='utf-8')

    def checksums(self):
        sums = self.candidate / 'SHA256SUMS.txt'
        sums.write_text(''.join(hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + path.name + '\n'
                                for path in sorted(self.candidate.iterdir()) if path != sums), encoding='utf-8')

    def save_baselines(self):
        path = self.candidate / 'validation.json'
        value = self.read(path)
        value['baseline_installers'] = self.baselines
        self.write(path, value)
        self.checksums()

    def add_baseline(self, kind, platform, version='0.12.2', sequence=12002):
        identity = dict(gate.release_info.metadata(kind), version=version,
                        release_id='careerroom-' + version, sequence=sequence)
        path = self.root / (kind + '-' + platform + '-' + version + '-baseline.zip')
        # Real miniature installation bytes bind the original SHA and identity.
        candidate = self.fixture.fixture.candidate_zip(kind=kind, system=platform, identity=identity)
        path.write_bytes(candidate.read_bytes())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.baselines.append(dict(platform=platform, arch='arm64' if platform == 'darwin' else 'x86_64',
                                   sha256=digest, identity=identity))
        artifact = self.artifacts[(kind, 'any' if kind == 'skill' else platform)]
        report = dict(format='career-room-production-update-probe/1' if kind == 'app' else 'career-room-skill-update-probe/1',
                      ok=True, status='passed', platform=platform, synthetic_data_only=True,
                      installed_zip_sha256=digest, update_package_sha256=artifact['sha256'],
                      installed_identity=identity, update_identity=gate.release_info.metadata(kind),
                      temporary_workspace_cleaned=True)
        if kind == 'app':
            report.update(compiled_trust_injected=False, private_keys_accessed=False,
                          repository=gate.release_info.OFFICIAL_RELEASE_REPO)
            proofs = (
                ('newer_operational_signature_verified_in_source', 'matching_host_architecture', 'installation_identity_not_rewritten'),
                ('frozen', 'identity_matches_package', 'actual_host_only'),
                ('unsigned_rejected', 'tampered_rejected', 'actual_frozen_mcp', 'code_and_user_records_unchanged'),
                ('source_only', 'production_public_pins', 'database_unchanged', 'old_code_hashes_restored'),
                ('source_only', 'fresh_native_recovery', 'target_missing_observed', 'database_unchanged', 'old_code_hashes_restored'),
                ('actual_frozen_mcp', 'embedded_production_key_accepted', 'feed_and_signature_configured',
                 'compiled_repository_binding_verified', 'copied_external_native_runner_scheduled'),
                ('external_native_updater', 'payload_hashes_equal', 'database_fingerprint_equal', 'custom_files_preserved'),
                ('actual_new_frozen_mcp', 'mcp_version_verified_during_live_tool_call', 'custom_rules_config_and_legacy_preserved',
                 'user_records_unchanged', 'input_package_hashes_unchanged'),
            )
            report['scenarios'] = [dict(name=name, status='passed', **{key: True for key in fields})
                                   for name, fields in zip(gate.NATIVE_SCENARIOS, proofs)]
            for row in report['scenarios']:
                if row['name'].startswith('source_'):
                    row['compiled_trust_proven'] = False
            report['scenarios'][-1]['catalog_preservation'] = dict(
                **{field: True for field in gate.CATALOG_PROOFS}, reader='new_installed_mcp', live_runtime_verified=True)
            report.update(database_fingerprint_before_apply='a' * 64, database_fingerprint_after_apply='a' * 64,
                          user_records_fingerprint_before='b' * 64, user_records_fingerprint_after='b' * 64)
            (self.mac if platform == 'darwin' else self.windows).append(path.with_suffix('.json'))
        else:
            report.update(trust_injected=False, updated_runtime_version='0.13.0',
                          scenarios=[dict(name=name, status='passed', source_only=index < 2)
                                     for index, name in enumerate(gate.SKILL_SCENARIOS)])
            for row in report['scenarios']:
                row.update(old_helper_signature_accepted=True, user_records_and_files_unchanged=True)
            for row in report['scenarios'][:2]:
                row['old_code_restored'] = True
            report['scenarios'][1].update(target_missing_observed=True, original_copied_runner=True,
                                         external_fresh_process_recovery=True)
            report['scenarios'][2].update(actual_detached_helper_applied=True, actual_new_runtime_verified=True,
                correction_and_importance_preserved=True, edited_skill_rules_config_and_legacy_preserved=True,
                input_package_hashes_unchanged=True, catalog_preservation=dict(
                    **{field: True for field in gate.CATALOG_PROOFS}, reader='installed_skill_helper',
                    actual_helper_executed=True, source_only=False, repository_source_reader_used=False))
            self.skills.append(path.with_suffix('.json'))
        self.write(path.with_suffix('.json'), report)
        return path.with_suffix('.json')

    def run_gate(self, **options):
        args = dict(candidate=self.candidate, mac_reports=self.mac, windows_reports=self.windows,
                    skill_reports=self.skills, project=self.project)
        args.update(options)
        return gate.run_preflight(**args)

    def assert_blocked(self, code, **options):
        result = self.run_gate(**options)
        self.assertFalse(result['ok'])
        self.assertFalse(result['ready_for_human_review'])
        self.assertIn(code, {row['error_code'] for row in result['incomplete_checks']})
        return result

    def rewrite_zip(self, path, change):
        temporary = path.with_suffix('.replacement')
        with zipfile.ZipFile(path) as original, zipfile.ZipFile(temporary, 'w') as changed:
            for info in original.infolist():
                changed.writestr(info, change(info.filename, original.read(info)))
        temporary.replace(path)

    def cli(self, arguments):
        output = io.StringIO()
        with patch.object(gate, 'PROJECT', self.project), redirect_stdout(output):
            # Main's normal project default is bound at definition time.
            original = gate.run_preflight
            with patch.object(gate, 'run_preflight', side_effect=lambda *args, **kwargs: original(*args, project=self.project, **kwargs)):
                code = gate.main(arguments)
        return code, output.getvalue()

    def arguments(self, output):
        result = ['--candidate', str(self.candidate), '--output', str(output)]
        for name, paths in (('mac', self.mac), ('windows', self.windows), ('skill', self.skills)):
            for path in paths:
                result += ['--' + name + '-report', str(path)]
        return result

    def test_signed_seven_zips_and_actual_report_contracts_pass_without_publication(self):
        before = {path.name: path.read_bytes() for path in self.candidate.iterdir()}
        result = self.run_gate()
        self.assertTrue(result['ok'], result['incomplete_checks'])
        self.assertEqual(len(result['completed_checks']), 12)
        self.assertEqual(len(result['evidence']), 4)
        self.assertEqual(result['status'], 'prepared_not_published')
        self.assertTrue(result['no_publish'])
        self.assertFalse(result['published'])
        self.assertFalse(result['anonymous_online_tested'])
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.candidate.iterdir()})
        serialized = json.dumps(result)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn(self.fixture.keys['fixture-old'], serialized)

    def test_missing_native_or_each_skill_platform_never_ready(self):
        for options in ({'mac_reports': []}, {'windows_reports': []}, {'skill_reports': []},
                        {'skill_reports': self.skills[:1]}, {'skill_reports': self.skills[1:]}):
            with self.subTest(options=tuple(options)):
                result = self.run_gate(**options)
                self.assertFalse(result['ok'])
                self.assertTrue(result['incomplete_checks'])

    def test_multiple_declared_baselines_all_required_and_all_supplied_checked(self):
        second = self.add_baseline('app', 'darwin', version='0.12.3', sequence=12003)
        self.save_baselines()
        self.assertTrue(self.run_gate()['ok'])
        self.assert_blocked('baseline_reports_incomplete', mac_reports=self.mac[:1])
        report = self.read(second)
        report['scenarios'][2]['status'] = 'failed'
        self.write(second, report)
        result = self.assert_blocked('report_required_scenarios_incomplete')
        self.assertEqual(result['report_failures'][0]['ordinal'], 2)

    def test_native_stale_hash_identity_trust_and_scenario_proof_rejected(self):
        original = self.read(self.mac[0])
        mutations = (
            ({'update_package_sha256': '0' * 64}, 'report_update_hash_mismatch'),
            ({'installed_zip_sha256': '0' * 64}, 'report_baseline_hash_unbound'),
            ({'update_identity': dict(original['update_identity'], version='0.12.3')}, 'report_target_identity_mismatch'),
            ({'installed_identity': dict(original['installed_identity'], sequence=12001)}, 'report_baseline_identity_mismatch'),
            ({'compiled_trust_injected': True}, 'native_report_trust_injected'),
            ({'private_keys_accessed': True}, 'native_report_trust_injected'),
            ({'platform': 'win32'}, 'report_environment_invalid'),
            ({'scenarios': original['scenarios'][:-1]}, 'report_required_scenarios_incomplete'),
            ({'scenarios': original['scenarios'] + original['scenarios'][:1]}, 'report_scenario_duplicate'),
        )
        for values, code in mutations:
            with self.subTest(code=code):
                self.write(self.mac[0], dict(original, **values))
                self.assert_blocked(code)
        report = copy.deepcopy(original)
        report['scenarios'][1]['frozen'] = False
        self.write(self.mac[0], report)
        self.assert_blocked('native_report_execution_proof_incomplete')

    def test_skill_contract_needs_actual_detached_execution_and_current_runtime(self):
        original = self.read(self.skills[0])
        for values, code in (
            ({'updated_runtime_version': '0.12.3'}, 'skill_runtime_version_mismatch'),
            ({'trust_injected': True}, 'skill_report_trust_injected'),
            ({'update_package_sha256': '0' * 64}, 'report_update_hash_mismatch'),
            ({'platform': 'linux'}, 'skill_report_platform_invalid'),
            ({'scenarios': original['scenarios'][:-1]}, 'report_required_scenarios_incomplete'),
        ):
            with self.subTest(code=code):
                self.write(self.skills[0], dict(original, **values))
                self.assert_blocked(code)
        changed = copy.deepcopy(original)
        changed['scenarios'][2]['source_only'] = True
        self.write(self.skills[0], changed)
        self.assert_blocked('skill_actual_helper_execution_missing')

    def test_checksum_tampering_and_incomplete_inventory_rejected(self):
        installer = self.candidate / 'CareerRoom-macos-arm64.zip'
        before = installer.read_bytes()
        installer.write_bytes(before + b'changed')
        self.assert_blocked('checksum_mismatch')
        installer.write_bytes(before)
        sums = self.candidate / 'SHA256SUMS.txt'
        sums.write_text('\n'.join(sums.read_text().splitlines()[1:]) + '\n')
        self.assert_blocked('checksum_coverage_mismatch')

    def test_rehashed_unsigned_index_change_still_rejected_by_signature(self):
        path = self.candidate / 'release-index.json'
        value = self.read(path)
        value['releases'][-1]['summary'] = 'Changed after signing'
        self.write(path, value)
        self.checksums()
        self.assert_blocked('index_signature_invalid')

    def test_installer_must_match_entire_signed_payload_not_only_identity(self):
        installer = self.candidate / 'CareerRoom-macos-arm64.zip'
        self.rewrite_zip(installer, lambda name, raw: raw + b'altered' if name.endswith('/CareerRoom') else raw)
        self.checksums()
        self.assert_blocked('installer_update_payload_mismatch')

    def test_rebound_zip_hash_cannot_hide_tampered_signed_payload(self):
        artifact = self.artifacts[('app', 'darwin')]
        package = self.candidate / artifact['name']
        self.rewrite_zip(package, lambda name, raw: raw + b'changed' if name.endswith('/CareerRoom') else raw)
        index = self.read(self.candidate / 'release-index.json')
        row = index['releases'][-1]['artifacts'][0]
        row.update(sha256=hashlib.sha256(package.read_bytes()).hexdigest(), size=package.stat().st_size)
        # A freshly authenticated index and recomputed ledger/SHA cannot excuse
        # a payload that differs from its own signed update manifest.
        raw = gate.release_feed.canonical_bytes(index)
        (self.candidate / 'release-index.json').write_bytes(raw)
        import base64
        self.write(self.candidate / 'release-index-signature.json', {'signatures': [{
            'key_id': 'fixture-old', 'signature': base64.b64encode(self.fixture.fixture.key.sign(raw)).decode()}]})
        ledger = self.read(self.candidate / 'validation.json')
        ledger['index_sha256'] = hashlib.sha256(raw).hexdigest()
        ledger['signature_sha256'] = hashlib.sha256((self.candidate / 'release-index-signature.json').read_bytes()).hexdigest()
        self.write(self.candidate / 'validation.json', ledger)
        self.checksums()
        self.assert_blocked('signed_update_invalid')

    def test_validation_hashes_and_public_pins_are_rechecked(self):
        path = self.candidate / 'validation.json'
        original = self.read(path)
        self.write(path, dict(original, index_sha256='0' * 64))
        self.checksums()
        self.assert_blocked('validation_metadata_hash_mismatch')
        self.write(path, original)
        self.checksums()
        with patch.object(gate.release_info, 'TRUSTED_UPDATE_KEYS', {}):
            self.assert_blocked('operational_public_pins_missing')
        with patch.object(gate.release_info, 'VERSION', '0.12.2'):
            self.assert_blocked('source_version_mismatch')

    def test_native_catalog_requires_live_new_mcp_and_equal_valid_fingerprints(self):
        original = self.read(self.mac[0])
        baselines = gate._baselines({'baseline_installers': self.baselines})
        artifact = dict(self.artifacts[('app', 'darwin')], identity=gate.release_info.metadata('app'))
        mutations = [(['scenarios', 7, 'catalog_preservation', field], False) for field in gate.CATALOG_PROOFS]
        mutations += [(['scenarios', 7, 'catalog_preservation', 'reader'], 'repository_source'),
                      (['scenarios', 7, 'catalog_preservation', 'live_runtime_verified'], False),
                      (['scenarios', 7, 'catalog_preservation'], None),
                      (['database_fingerprint_before_apply'], 'invalid'),
                      (['database_fingerprint_after_apply'], 'c' * 64),
                      (['user_records_fingerprint_before'], 'g' * 64),
                      (['user_records_fingerprint_after'], None)]
        for path, value in mutations:
            report = copy.deepcopy(original)
            target = report
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(gate.PreflightFailure):
                gate.validate_native_report(report, platform='darwin', artifact=artifact, baselines=baselines)

    def test_skill_source_observation_cannot_replace_actual_helper_preservation(self):
        original = self.read(self.skills[0])
        baselines = gate._baselines({'baseline_installers': self.baselines})
        artifact = dict(self.artifacts[('skill', 'any')], identity=gate.release_info.metadata('skill'))
        mutations = [(['scenarios', 2, field], False) for field in (
            'old_helper_signature_accepted', 'actual_detached_helper_applied', 'actual_new_runtime_verified',
            'user_records_and_files_unchanged', 'correction_and_importance_preserved',
            'edited_skill_rules_config_and_legacy_preserved', 'input_package_hashes_unchanged')]
        mutations += [(['scenarios', index, field], False) for index in (0, 1) for field in (
            'old_helper_signature_accepted', 'old_code_restored', 'user_records_and_files_unchanged')]
        mutations += [(['scenarios', 1, field], False) for field in (
            'target_missing_observed', 'original_copied_runner', 'external_fresh_process_recovery')]
        mutations += [(['scenarios', 2, 'catalog_preservation', field], False) for field in gate.CATALOG_PROOFS]
        mutations += [(['scenarios', 2, 'catalog_preservation', 'reader'], 'repository_source'),
                      (['scenarios', 2, 'catalog_preservation', 'actual_helper_executed'], False),
                      (['scenarios', 2, 'catalog_preservation', 'repository_source_reader_used'], True),
                      (['scenarios', 2, 'catalog_preservation', 'source_only'], True),
                      (['scenarios', 2, 'catalog_preservation'], None)]
        for path, value in mutations:
            report = copy.deepcopy(original)
            target = report
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(gate.PreflightFailure):
                gate.validate_skill_report(report, platform='darwin', artifact=artifact, baselines=baselines)

    def test_current_allowlist_and_exact_source_bytes_must_match(self):
        (self.project / 'README.md').write_bytes(b'New current reviewed source\n')
        self.assert_blocked('source_current_bytes_mismatch')
        (self.project / 'README.md').write_bytes(b'Public synthetic source\n')
        (self.project / 'NEW.md').write_bytes(b'New reviewed allowlist member\n')
        with patch.object(gate.export_public_source, 'PUBLIC_FILES', ('release_info.py', 'README.md', 'LICENSE', 'NEW.md')):
            self.assert_blocked('source_allowlist_mismatch')

    def test_baseline_binding_missing_or_omitted_report_cannot_self_authorize(self):
        path = self.candidate / 'validation.json'
        value = self.read(path)
        value.pop('baseline_installers')
        self.write(path, value)
        self.checksums()
        self.assert_blocked('baseline_installers_missing')

    def test_target_version_follows_source_at_import_and_rejects_later_change(self):
        with patch.object(gate.release_info, 'VERSION', '0.14.0'):
            spec = importlib.util.spec_from_file_location('career_future_release_preflight', gate.__file__)
            future = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(future)
            self.assertEqual(future.TARGET_VERSION, '0.14.0')
            self.assertTrue(future._pins())
            with patch.object(gate.release_info, 'VERSION', '0.14.1'):
                with self.assertRaisesRegex(future.PreflightFailure, 'source_version_mismatch'):
                    future._pins()

    def test_duplicate_and_malformed_report_cannot_be_hidden_by_valid_first(self):
        self.assert_blocked('duplicate_report_input', mac_reports=self.mac * 2)
        bad = self.root / 'bad-report.json'
        bad.write_text('{"ok":true,"ok":false}', encoding='utf-8')
        self.assert_blocked('invalid_or_unreadable_report', mac_reports=self.mac + [bad])

    def test_changed_report_during_check_prevents_ready(self):
        original = gate.validate_native_report
        def mutating(report, **kwargs):
            digest = original(report, **kwargs)
            if kwargs['platform'] == 'darwin':
                self.mac[0].write_bytes(self.mac[0].read_bytes() + b'\n')
            return digest
        with patch.object(gate, 'validate_native_report', side_effect=mutating):
            self.assert_blocked('report_changed_during_check')

    def test_cli_success_then_existing_output_is_preserved(self):
        output = self.root / 'gate.json'
        code, stdout = self.cli(self.arguments(output))
        self.assertEqual(code, 0, stdout)
        before = output.read_bytes()
        self.assertTrue(self.read(output)['ok'])
        code, stdout = self.cli(self.arguments(output))
        self.assertNotEqual(code, 0)
        self.assertEqual(output.read_bytes(), before)
        self.assertNotIn(str(self.root), stdout)

    def test_cli_incomplete_and_unknown_arguments_write_new_redacted_failure(self):
        for name, arguments in (('missing', []), ('unknown', ['--unexpected', str(self.root)]),
                                ('malformed', ['--mac-report'])):
            output = self.root / (name + '.json')
            code, stdout = self.cli(['--output', str(output)] + arguments)
            self.assertNotEqual(code, 0)
            value = self.read(output)
            self.assertFalse(value['ok'])
            self.assertTrue(value['incomplete_checks'])
            self.assertNotIn(str(self.root), output.read_text())
            self.assertNotIn(str(self.root), stdout)

    def test_arbitrary_candidate_names_and_report_contents_are_not_echoed(self):
        name = 'unreviewed-personal-name.txt'
        (self.candidate / name).write_text('Fixture auxiliary note')
        self.checksums()
        report = self.read(self.mac[0])
        report['untrusted_diagnostic'] = str(self.root) + '/never-echo-this'
        self.write(self.mac[0], report)
        value = self.run_gate()
        self.assertTrue(value['ok'], value['incomplete_checks'])
        serialized = json.dumps(value)
        self.assertNotIn(name, serialized)
        self.assertNotIn('never-echo-this', serialized)
        self.assertNotIn(str(self.root), serialized)


if __name__ == '__main__':
    unittest.main()
