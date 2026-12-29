"""Source contracts for the Windows probe. These do not claim frozen Windows runs."""
import argparse
from contextlib import closing, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import release_info

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('career_windows_update_probe', PROJECT / 'packaging/verify_windows_update.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class WindowsUpdateProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-win-probe-contract-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.current = release_info.metadata('app')
        self.old = dict(self.current, version='0.12.0', release_id='careerroom-0.12.0', sequence=12000)

    def package(self, name='candidate.zip', identity=True):
        path = self.root / name
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('CareerRoom/CareerRoom.exe', b'MZ synthetic executable; never launched')
            archive.writestr('CareerRoom/_internal/fixture.bin', b'Synthetic dependency')
            if identity:
                archive.writestr('CareerRoom/' + probe.RELEASE_FILE, json.dumps(self.current))
        return path

    def args(self, package=None):
        return argparse.Namespace(package=package or self.package(), report=self.root / 'report.json',
                                  baseline_package=None, baseline_version=None,
                                  baseline_release_id=None, baseline_sequence=None)

    def test_predecessor_changes_metadata_without_mutating_current_identity(self):
        before = dict(self.current)
        previous = probe.previous_identity(self.current)
        self.assertEqual(self.current, before)
        self.assertEqual(previous['sequence'], self.current['sequence'] - 1)
        self.assertLess(tuple(map(int, previous['version'].split('.'))), tuple(map(int, self.current['version'].split('.'))))
        self.assertEqual(previous['kind'], 'app')
        self.assertEqual(previous['contract_version'], self.current['contract_version'])
        for version, expected in [('1.2.0', '1.1.0'), ('1.0.0', '0.0.0')]:
            self.assertEqual(probe.previous_identity(dict(self.current, version=version))['version'], expected)
        for identity in [dict(self.current, version='0.0.0'), dict(self.current, sequence=1)]:
            with self.assertRaises(probe.ProbeFailure):
                probe.previous_identity(identity)

    def test_actual_legacy_baseline_requires_complete_explicit_identity(self):
        self.assertEqual(probe.baseline_identity(self.current, None, '0.12.0', 'careerroom-0.12.0', 12000), self.old)
        for values in [(None, None, None), ('0.12.0', None, 12000), ('0.12.0', 'old', True),
                       (self.current['version'], 'old', 12000), ('0.12.0', 'old', self.current['sequence'])]:
            with self.subTest(values=values), self.assertRaises(probe.ProbeFailure):
                probe.baseline_identity(self.current, None, *values)

    def test_existing_baseline_marker_is_authoritative_and_conflicts_rejected(self):
        self.assertEqual(probe.baseline_identity(self.current, self.old), self.old)
        self.assertEqual(probe.baseline_identity(self.current, self.old, '0.12.0', 'careerroom-0.12.0', 12000), self.old)
        with self.assertRaisesRegex(probe.ProbeFailure, 'baseline_identity_conflict'):
            probe.baseline_identity(self.current, self.old, '0.11.0', 'other', 11000)

    def test_transition_marker_preserves_original_zip_and_every_executable_byte(self):
        original = self.package('legacy.zip', identity=False)
        original_digest = probe.digest(original)
        patched = probe.transition_candidate(original, self.old, self.root / 'temporary-copy.zip')
        self.assertEqual(probe.digest(original), original_digest)
        self.assertIsNone(probe.read_identity(original))
        self.assertEqual(probe.read_identity(patched), self.old)
        with zipfile.ZipFile(original) as source, zipfile.ZipFile(patched) as target:
            self.assertEqual(set(target.namelist()) - set(source.namelist()), {'CareerRoom/' + probe.RELEASE_FILE})
            for name in source.namelist():
                self.assertEqual(source.read(name), target.read(name))
        with self.assertRaisesRegex(probe.ProbeFailure, 'baseline_already_has_release_marker'):
            probe.transition_candidate(patched, self.old, self.root / 'other.zip')

    def test_release_marker_rejects_ambiguous_or_oversized_metadata(self):
        for mode in ('duplicate', 'case', 'size', 'fields'):
            with self.subTest(mode=mode):
                package = self.root / (mode + '.zip')
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore', UserWarning)
                    with zipfile.ZipFile(package, 'w') as archive:
                        name = 'CareerRoom/' + probe.RELEASE_FILE
                        if mode in ('duplicate', 'case'):
                            archive.writestr(name, json.dumps(self.current))
                            archive.writestr(name if mode == 'duplicate' else name.lower(), '{}')
                        else:
                            archive.writestr(name, b'x' * 65537 if mode == 'size' else b'{"version":"0.12.0","version":"0.12.1"}')
                with self.assertRaises((ValueError, probe.ProbeFailure)):
                    probe.read_identity(package)

    def test_environment_isolates_internal_children_and_restores_after_failure(self):
        before, cached = dict(os.environ), tempfile.tempdir
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'synthetic-placeholder', 'CODEX_AUTH_TOKEN': 'synthetic-placeholder',
                                     'CAREER_CODEX_BINARY': '/not/a/real/codex', 'PYTHONPATH': '/not/a/real/module'}):
            expected = dict(os.environ)
            with self.assertRaisesRegex(RuntimeError, 'synthetic'):
                with probe.isolated_environment(self.root / 'environment'):
                    for name in ('HOME', 'USERPROFILE', 'CODEX_HOME', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP'):
                        self.assertTrue(Path(os.environ[name]).is_relative_to(self.root))
                        self.assertTrue(Path(os.environ[name]).is_dir())
                    for name in ('OPENAI_API_KEY', 'CODEX_AUTH_TOKEN', 'CAREER_CODEX_BINARY', 'PYTHONPATH'):
                        self.assertNotIn(name, os.environ)
                    self.assertEqual(tempfile.tempdir, os.environ['TEMP'])
                    raise RuntimeError('synthetic')
            self.assertEqual(dict(os.environ), expected)
        self.assertEqual(dict(os.environ), before)
        self.assertEqual(tempfile.tempdir, cached)

    def test_old_self_test_accepts_missing_identity_but_never_accepts_wrong_old_version(self):
        output = self.root / 'old-self-test.json'
        old_result = {'ok': True, 'frozen': True, 'platform': 'win32'}
        def result(*args, **kwargs):
            output.write_text(json.dumps(old_result), encoding='utf-8')
        with patch.object(probe, 'run_child', side_effect=result):
            self.assertFalse(probe.native_self_test(self.root / 'CareerRoom.exe', output, self.old, legacy=True)['release_identity_reported'])
            old_result['version'] = self.current['version']
            with self.assertRaisesRegex(probe.ProbeFailure, 'baseline_self_test_identity_mismatch'):
                probe.native_self_test(self.root / 'CareerRoom.exe', output, self.old, legacy=True)
            old_result.pop('version')
            with self.assertRaisesRegex(probe.ProbeFailure, 'frozen_identity_mismatch'):
                probe.native_self_test(self.root / 'CareerRoom.exe', output, self.current)

    def test_new_self_test_requires_frozen_windows_and_all_packaged_identity_fields(self):
        output = self.root / 'self-test.json'
        for changes in ({'frozen': False}, {'platform': 'darwin'}, {'release_id': 'wrong'}):
            value = dict(self.current, ok=True, frozen=True, platform='win32')
            value.update(changes)
            with self.subTest(changes=changes), patch.object(probe, 'run_child', side_effect=lambda *a, **k: output.write_text(json.dumps(value))):
                with self.assertRaises(probe.ProbeFailure):
                    probe.native_self_test(self.root / 'CareerRoom.exe', output, self.current)

    def test_child_errors_exclude_raw_stdout_stderr_and_exception_text(self):
        private = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        completed = subprocess.CompletedProcess(['synthetic.exe'], 17, stdout=private, stderr=private)
        with patch.object(probe.subprocess, 'run', return_value=completed) as run:
            with self.assertRaises(probe.ProbeFailure) as caught:
                probe.run_child(['synthetic.exe'], cwd=self.root)
        self.assertEqual(caught.exception.details, {'returncode': 17})
        self.assertNotIn(private, str(caught.exception))
        self.assertNotIn('shell', run.call_args.kwargs)
        with patch.object(probe.subprocess, 'run', side_effect=subprocess.TimeoutExpired('synthetic', 1, output=private)):
            with self.assertRaisesRegex(probe.ProbeFailure, '^subprocess_timeout$'):
                probe.run_child(['synthetic.exe'], cwd=self.root)

    def mcp_child(self, expected, *, wrong_version=False, wrong_path=False, tool_error=False, nonempty=False):
        def run(command, *, cwd, input):
            requests = [json.loads(line) for line in input.splitlines()]
            self.assertEqual([item['method'] for item in requests], ['initialize', 'tools/list', 'tools/call', 'tools/call'])
            self.assertEqual(command[1:3], ['--memory-connector', '--mcp'])
            self.assertEqual(command[3], '--data-dir')
            data = Path(command[4])
            self.assertTrue(data.is_relative_to(self.root))
            data.mkdir()
            observation = {'data_dir': str(data.resolve()), 'runtime': dict(expected, platform='win32',
                           runtime_path=str(self.root / 'wrong.exe' if wrong_path else Path(command[0]).resolve()))}
            with closing(probe.sqlite3.connect(data / 'career.sqlite3')) as db, db:
                db.execute('CREATE TABLE records(kind TEXT, id TEXT, data TEXT)')
                db.execute('INSERT INTO records VALUES(?,?,?)', ('settings', 'codex_connection', json.dumps(observation)))
            values = [
                {'serverInfo': {'version': '0.0.0' if wrong_version else expected['version']}},
                {'tools': [{'name': name} for name in ('memory_search', 'career_list', 'career_materials')]},
                {'content': [{'type': 'text', 'text': json.dumps({'items': ['unexpected'] if nonempty else []})}]},
                {'isError': tool_error, 'content': [{'type': 'text', 'text': json.dumps({
                    'documents': [], 'counts': {'active': 0, 'shared': 0, 'personal': 0, 'superseded': 0}})}]},
            ]
            return subprocess.CompletedProcess(command, 0, stdout=''.join(json.dumps({
                'jsonrpc': '2.0', 'id': index, 'result': value}) + '\n' for index, value in enumerate(values, 1)), stderr='')
        return run

    def test_mcp_checks_actual_runtime_observation_from_separate_synthetic_database(self):
        executable = self.root / 'CareerRoom.exe'
        with patch.object(probe, 'run_child', side_effect=self.mcp_child(self.current)):
            result = probe.native_mcp(executable, self.root / 'mcp', self.current)
        self.assertTrue(result['actual_executable_runtime_verified'])
        self.assertTrue(result['synthetic_data_only'])

    def test_mcp_rejects_wrong_runtime_version_tool_failure_and_nonempty_fixture(self):
        for index, changes in enumerate(({'wrong_version': True}, {'wrong_path': True},
                                          {'tool_error': True}, {'nonempty': True})):
            with self.subTest(changes=changes), patch.object(probe, 'run_child', side_effect=self.mcp_child(self.current, **changes)):
                with self.assertRaises(probe.ProbeFailure):
                    probe.native_mcp(self.root / 'CareerRoom.exe', self.root / ('mcp-' + str(index)), self.current)

    def test_real_fixture_signing_key_is_removed_when_native_check_fails(self):
        args = self.args()
        fixture = self.root / 'exercise'
        fixture.mkdir()
        report = {'scenarios': [{'name': name, 'status': 'not_run'} for name in probe.SCENARIOS]}
        trust_before = dict(release_info.TRUSTED_UPDATE_KEYS)
        private = Ed25519PrivateKey.generate()
        pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
        with patch.object(probe.platform, 'machine', return_value='AMD64'), \
             patch.object(Ed25519PrivateKey, 'generate', return_value=private), \
             patch.object(probe, 'native_self_test', side_effect=probe.ProbeFailure('source_test_no_native_launch')):
            with self.assertRaisesRegex(probe.ProbeFailure, 'source_test_no_native_launch'):
                probe.exercise(args, fixture, report)
        self.assertTrue(report['private_test_key_deleted'])
        self.assertFalse((fixture / 'private-fixture/signing.pem').exists())
        self.assertEqual(release_info.TRUSTED_UPDATE_KEYS, trust_before)
        self.assertEqual(report['scenarios'][0]['status'], 'failed')
        self.assertTrue(all(item['status'] == 'not_run' for item in report['scenarios'][1:]))
        self.assertNotIn('PRIVATE KEY', json.dumps(report))
        with zipfile.ZipFile(fixture / 'new-update.zip') as archive:
            for name in archive.namelist():
                self.assertNotIn(pem, archive.read(name))
                self.assertNotIn(private.private_bytes_raw(), archive.read(name))

    def test_non_windows_cli_writes_explicit_not_run_report_and_protects_existing_report(self):
        report_path = self.root / 'report.json'
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe, 'exercise') as exercise, redirect_stdout(io.StringIO()):
            code = probe.main(['--package', str(self.root / 'not-executed.zip'), '--report', str(report_path)])
        self.assertEqual(code, 2)
        exercise.assert_not_called()
        report = json.loads(report_path.read_text(encoding='utf-8'))
        self.assertEqual(report['status'], 'unsupported')
        self.assertFalse(report['ok'])
        self.assertTrue(all(item['status'] == 'not_run' for item in report['scenarios']))
        original = report_path.read_bytes()
        with self.assertRaisesRegex(probe.ProbeFailure, 'report_already_exists'):
            probe.main(['--package', 'unused.zip', '--report', str(report_path)])
        self.assertEqual(report_path.read_bytes(), original)

    def test_failure_report_is_redacted_and_temporary_workspace_is_deleted(self):
        args = self.args()
        private = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        used = []
        def fail(_args, root, report):
            used.append(root)
            (root / 'synthetic.txt').write_text('fixture')
            raise ValueError(private)
        with patch.object(probe.sys, 'platform', 'win32'), patch.object(probe, 'exercise', side_effect=fail):
            report, code = probe.run_probe(args)
        self.assertEqual(code, 1)
        self.assertEqual(report['error'], {'code': 'probe_exception', 'exception_type': 'ValueError'})
        self.assertTrue(report['temporary_workspace_cleaned'])
        self.assertFalse(used[0].exists())
        self.assertNotIn(private, json.dumps(report))
        self.assertTrue(all(item['status'] == 'not_run' for item in report['scenarios']))


if __name__ == '__main__':
    unittest.main()
