#!/usr/bin/env python3
"""Windows-only, offline probe of an actual frozen CareerRoom ZIP.

Run from a matching source checkout, with cryptography==48.0.0 installed:
  python packaging/verify_windows_update.py --package dist-release/CareerRoom-windows-x86_64.zip --report windows-update.json
An optional --baseline-package uses the actual previous executable. If that ZIP
predates CAREERROOM_RELEASE.json, also pass --baseline-version 0.12.0
--baseline-release-id careerroom-0.12.0 --baseline-sequence 12000, after independently
checking its provenance. Only a temporary copy receives this transition metadata.
Without a baseline, only installed metadata is made older; binary age is reported.

All data, home/config directories and keys are temporary. No model, user store,
publication, or installed trust store is used. The signing key is a disposable test
fixture; only the source UpdateManager constructor receives its public key. The
fresh recovery subprocess runs a separate copy of the NEW real frozen EXE with
--update-runner --recover, which requires no injected trust. Report files contain
curated results, never subprocess output, environment values or signing material.
Existing reports are not overwritten. Exit codes: 0 passed, 1 failed, 2 not Windows.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import closing, contextmanager
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
CRYPTOGRAPHY_VERSION = '48.0.0'
RELEASE_FILE = 'CAREERROOM_RELEASE.json'
KEY_ID = 'windows-probe-ephemeral'
SCENARIOS = ('frozen_self_test', 'frozen_mcp', 'baseline_self_test',
             'post_switch_failure', 'missing_target_fresh_process_recovery',
             'successful_directory_switch')
LIMITATIONS = [
    'Synthetic data only; no real user database, model, Codex login or global settings.',
    'Interruption is a BaseException at old_moved, not power loss or a killed process.',
    'Apply uses the source UpdateManager with constructor-injected test trust; production trust is unchanged.',
    'Fresh recovery uses an external copy of the new frozen EXE; GUI scheduling and the generated CMD wrapper are not executed.',
    'No interactive GUI, installer, project refresh/customization, concurrent user session or production-key verification is covered.',
]


class ProbeFailure(Exception):
    """Only fixed codes and explicitly safe fields may reach the report."""
    def __init__(self, code, **details):
        super().__init__(code)
        self.code, self.details = code, details


class InterruptedBetweenRenames(BaseException):
    pass


def require(condition, code):
    if not condition:
        raise ProbeFailure(code)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tree_hashes(directory):
    directory = Path(directory)
    require(directory.is_dir(), 'installation_missing')
    files = {}
    for path in directory.rglob('*'):
        require(not path.is_symlink(), 'unexpected_windows_symlink')
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = digest(path)
    return files


def previous_identity(identity):
    """Synthetic predecessor metadata; never a claim about an older executable."""
    require(bool(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', identity.get('version', ''))),
            'invalid_release_version')
    parts = list(map(int, identity['version'].split('.')))
    for index in (2, 1, 0):
        if parts[index]:
            parts[index] -= 1
            parts[index + 1:] = [0] * (2 - index)
            break
    else:
        raise ProbeFailure('no_previous_version')
    require(type(identity.get('sequence')) is int and identity['sequence'] > 1,
            'no_previous_sequence')
    return dict(identity, version='.'.join(map(str, parts)),
                release_id='careerroom-probe-before-' + str(identity['sequence']),
                sequence=identity['sequence'] - 1)


def read_identity(package):
    """Read bounded metadata only; the builder validates the entire ZIP before extraction."""
    package = Path(package)
    require(not package.is_symlink() and package.is_file(), 'package_not_regular')
    require(package.stat().st_size <= 512 * 1024 ** 2, 'package_too_large')
    with zipfile.ZipFile(package) as archive:
        entries = [item for item in archive.infolist()
                   if item.filename.casefold() == ('CareerRoom/' + RELEASE_FILE).casefold()]
        if not entries:
            return None
        require(len(entries) == 1 and entries[0].filename == 'CareerRoom/' + RELEASE_FILE,
                'duplicate_or_noncanonical_release_marker')
        require(entries[0].file_size <= 65536, 'release_marker_too_large')
        # Use the same duplicate-field check as the updater, not last-value-wins JSON.
        from updates import load_json
        value = load_json(archive.read(entries[0]))
        require(isinstance(value, dict), 'invalid_release_marker')
        return value


def baseline_identity(current, existing, version=None, release_id=None, sequence=None):
    overrides = (version, release_id, sequence)
    require(not any(value is not None for value in overrides) or
            all(value is not None for value in overrides), 'incomplete_baseline_identity')
    if existing is None:
        require(all(value is not None for value in overrides), 'baseline_metadata_required')
        existing = dict(current, version=version, release_id=release_id, sequence=sequence)
    elif version is not None:
        require((existing.get('version'), existing.get('release_id'), existing.get('sequence')) == overrides,
                'baseline_identity_conflict')
    require(existing.get('kind') == 'app', 'baseline_kind_mismatch')
    require(bool(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', existing.get('version', ''))),
            'invalid_baseline_version')
    require(bool(re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', existing.get('release_id', ''))),
            'invalid_baseline_release_id')
    require(type(existing.get('sequence')) is int and 1 < existing['sequence'] < current['sequence'],
            'baseline_sequence_not_older')
    require(tuple(map(int, existing['version'].split('.'))) < tuple(map(int, current['version'].split('.'))),
            'baseline_version_not_older')
    return existing


def transition_candidate(package, identity, destination):
    """Add the missing marker to a disposable ZIP, preserving original entry bytes."""
    require(read_identity(package) is None, 'baseline_already_has_release_marker')
    require(not destination.exists(), 'temporary_baseline_already_exists')
    shutil.copyfile(package, destination)
    with zipfile.ZipFile(destination, 'a') as archive:
        archive.writestr('CareerRoom/' + RELEASE_FILE,
                         json.dumps(identity, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8'))
    return destination


@contextmanager
def isolated_environment(root):
    """Also isolate children launched internally by UpdateManager.health()."""
    root = Path(root)
    original, cached_temp = dict(os.environ), tempfile.tempdir
    env = {name: value for name, value in original.items()
           if not re.search(r'TOKEN|SECRET|PASSWORD|API_KEY|ACCESS_KEY|CREDENTIAL', name.upper())
           and name.upper() not in {'PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONUSERBASE',
                                    'CAREER_CODEX_BINARY', 'CAREER_SELF_TEST_OUTPUT'}}
    paths = {'HOME': 'home', 'USERPROFILE': 'home', 'APPDATA': 'appdata',
             'LOCALAPPDATA': 'local-appdata', 'CODEX_HOME': 'codex',
             'XDG_CONFIG_HOME': 'config', 'XDG_CACHE_HOME': 'cache', 'XDG_DATA_HOME': 'data-home',
             'TEMP': 'temp', 'TMP': 'temp', 'TMPDIR': 'temp'}
    for name, relative in paths.items():
        path = root / relative
        path.mkdir(parents=True, exist_ok=True)
        env[name] = str(path)
    home = root / 'home'
    env.update(HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):],
               PYTHONNOUSERSITE='1', PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    try:
        os.environ.clear()
        os.environ.update(env)
        tempfile.tempdir = str(root / 'temp')
        yield
    finally:
        os.environ.clear()
        os.environ.update(original)
        tempfile.tempdir = cached_temp


def run_child(command, *, cwd, timeout=120, input=None):
    try:
        result = subprocess.run([str(arg) for arg in command], input=input, cwd=cwd,
                                capture_output=True, text=True, encoding='utf-8',
                                timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ProbeFailure('subprocess_timeout') from None
    except OSError:
        raise ProbeFailure('subprocess_launch_failed') from None
    if result.returncode:
        raise ProbeFailure('subprocess_nonzero_exit', returncode=result.returncode)
    return result


def native_self_test(executable, output, expected, *, legacy=False):
    output.unlink(missing_ok=True)
    run_child([executable, '--self-test', '--self-test-output', output], cwd=executable.parent)
    result = json.loads(output.read_text(encoding='utf-8'))
    require(result.get('ok') is True and result.get('frozen') is True and
            result.get('platform') == 'win32', 'not_a_healthy_windows_frozen_executable')
    if legacy:
        # Older self-tests need not emit identity. Never compare them to the NEW release.
        require(all(result[key] == value for key, value in expected.items() if key in result),
                'baseline_self_test_identity_mismatch')
    else:
        require(all(result.get(key) == value for key, value in expected.items()),
                'frozen_identity_mismatch')
    return {'frozen': True, 'release_identity_reported': all(key in result for key in expected)}


def native_mcp(executable, directory, expected):
    directory.mkdir()
    data = directory / 'data'
    requests = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2024-11-05', 'capabilities': {},
            'clientInfo': {'name': 'windows-update-probe', 'version': expected['version']}}},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
        {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {
            'name': 'career_list', 'arguments': {'kind': 'applications'}}},
        {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {
            'name': 'career_materials', 'arguments': {'action': 'status'}}},
    ]
    process = run_child([executable, '--memory-connector', '--mcp', '--data-dir', data],
                        cwd=directory, input=''.join(json.dumps(item) + '\n' for item in requests))
    replies = [json.loads(line) for line in process.stdout.splitlines() if line.strip()]
    require(len(replies) == 4 and all(isinstance(item, dict) for item in replies), 'invalid_mcp_responses')
    by_id = {reply.get('id'): reply for reply in replies}
    require(set(by_id) == {1, 2, 3, 4} and not any('error' in reply for reply in replies), 'mcp_rpc_error')
    require(by_id[1]['result']['serverInfo']['version'] == expected['version'], 'mcp_version_mismatch')
    names = {tool['name'] for tool in by_id[2]['result']['tools']}
    require({'memory_search', 'career_list', 'career_materials'} <= names, 'mcp_tools_missing')
    values = []
    for identifier in (3, 4):
        result = by_id[identifier]['result']
        content = result['content']
        require(not result.get('isError') and len(content) == 1 and content[0]['type'] == 'text', 'mcp_tool_failed')
        values.append(json.loads(content[0]['text']))
    require(values[0] == {'items': []} and values[1].get('documents') == [] and
            values[1].get('counts') == {'active': 0, 'shared': 0, 'personal': 0, 'superseded': 0},
            'mcp_synthetic_data_mismatch')
    with closing(sqlite3.connect((data / 'career.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)) as db:
        row = db.execute("SELECT data FROM records WHERE kind='settings' AND id='codex_connection'").fetchone()
    require(row is not None, 'mcp_runtime_observation_missing')
    observation = json.loads(row[0])
    runtime = observation.get('runtime', {})
    require(all(runtime.get(key) == value for key, value in expected.items()) and
            runtime.get('platform') == 'win32' and
            Path(runtime.get('runtime_path', '')).resolve() == executable.resolve() and
            observation.get('data_dir') == str(data.resolve()), 'mcp_loaded_runtime_mismatch')
    return {'tools': len(names), 'actual_executable_runtime_verified': True, 'synthetic_data_only': True}


def check(report, name, operation):
    entry = next(item for item in report['scenarios'] if item['name'] == name)
    entry['status'] = 'running'
    report['phase'] = name
    try:
        details = operation()
    except Exception:
        entry['status'] = 'failed'
        raise
    entry.update(status='passed', **details)


def load_builder():
    spec = importlib.util.spec_from_file_location('career_windows_probe_builder', PROJECT / 'packaging/build_update.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder


def exercise(args, root, report):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from store import Store
    from updates import UpdateManager, db_fingerprint, extract_verified, verify_package, write_json

    report['phase'] = 'signed_candidate_preparation'
    require(importlib.metadata.version('cryptography') == CRYPTOGRAPHY_VERSION, 'cryptography_version_mismatch')
    require(platform.machine().lower() in ('amd64', 'x86_64'), 'unsupported_windows_architecture')
    builder = load_builder()
    private = Ed25519PrivateKey.generate()  # Ephemeral synthetic fixture, never an operational key.
    key_file = root / 'private-fixture' / 'signing.pem'
    key_file.parent.mkdir()
    try:
        key_file.write_bytes(private.private_bytes(serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        key_file.chmod(0o600)
        keys = {KEY_ID: base64.b64encode(private.public_key().public_bytes_raw()).decode('ascii')}
        current = read_identity(args.package)
        require(current is not None, 'candidate_release_marker_required')
        old = previous_identity(current)
        signed = root / 'new-update.zip'
        builder.build(args.package, signed, key_file, KEY_ID, kind='app', platform='win32', arch='x86_64',
                      summary='Synthetic Windows frozen update probe', test_only=True)
        manifest = verify_package(signed, keys=keys, installed=old, kind='app', system='win32', arch='x86_64')
        candidate = root / 'candidate' / 'CareerRoom'
        extract_verified(signed, manifest, candidate)
        expected_new = {name: item['sha256'] for name, item in manifest['files'].items()}
        report.update(package_sha256=digest(args.package), candidate_identity=current,
                      signing_status='test_only_not_for_distribution')
        check(report, 'frozen_self_test', lambda: native_self_test(candidate / 'CareerRoom.exe', root / 'new-self-test.json', current))
        check(report, 'frozen_mcp', lambda: native_mcp(candidate / 'CareerRoom.exe', root / 'mcp-before', current))

        report['phase'] = 'baseline_preparation'
        target = root / 'installed' / 'CareerRoom'
        if args.baseline_package:
            existing = read_identity(args.baseline_package)
            old = baseline_identity(current, existing, args.baseline_version,
                                    args.baseline_release_id, args.baseline_sequence)
            baseline_source = args.baseline_package
            if existing is None:
                baseline_source = transition_candidate(args.baseline_package, old,
                                                       root / 'legacy-baseline-x86_64.zip')
            baseline_signed = root / 'baseline-update.zip'
            builder.build(baseline_source, baseline_signed, key_file, KEY_ID, kind='app',
                          platform='win32', arch='x86_64', test_only=True)
            old_manifest = verify_package(baseline_signed, keys=keys, installed=previous_identity(old),
                                         kind='app', system='win32', arch='x86_64')
            extract_verified(baseline_signed, old_manifest, target)
            report['baseline'] = {'mode': 'actual_previous_executable', 'identity': old,
                                  'platform': 'win32', 'arch': 'x86_64',
                                  'package_sha256': digest(args.baseline_package),
                                  'transition_metadata_injected': existing is None,
                                  'identity_provenance': 'caller_supplied' if existing is None else 'package_marker'}
            baseline_runtime = old
        else:
            require(all(value is None for value in (args.baseline_version, args.baseline_release_id, args.baseline_sequence)),
                    'baseline_identity_without_package')
            shutil.copytree(candidate, target)
            write_json(target / RELEASE_FILE, old)
            report['baseline'] = {'mode': 'current_executable_with_synthetic_older_metadata', 'identity': old,
                                  'platform': 'win32', 'arch': 'x86_64',
                                  'transition_metadata_injected': True, 'actual_previous_binary_tested': False}
            baseline_runtime = current
            report['limitations'].append('No baseline supplied: the old code is the current artifact with synthetic predecessor metadata.')
        check(report, 'baseline_self_test', lambda: native_self_test(target / 'CareerRoom.exe', root / 'old-self-test.json', baseline_runtime, legacy=bool(args.baseline_package)))
        if args.baseline_package:
            require(tree_hashes(target) == {name: item['sha256'] for name, item in old_manifest['files'].items()},
                    'baseline_self_test_modified_installation')

        report['phase'] = 'synthetic_fixture_preparation'
        data = root / 'synthetic-store'
        store = Store(data, recover=False)
        try:
            store.save_profile({'name': '가상 Windows 검증자', 'role': '합성 검증', 'resume': 'Synthetic fixture only'})
            store.put('settings', {'id': 'windows_probe', 'value': 'synthetic-only'})
            store.put('applications', {'id': 'synthetic-probe', 'company': 'Synthetic', 'status': 'draft'})
        finally:
            store.close()
        original = data / 'synthetic-original.txt'
        original.write_text('Synthetic original; never user data.\n', encoding='utf-8')
        before_db, before_original, before_code = db_fingerprint(data), digest(original), tree_hashes(target)
        manager = UpdateManager(data, install_root=target, kind='app', keys=keys, feed='')
        require(manager.supported(), 'temporary_installation_not_supported')

        def unchanged():
            require(tree_hashes(target) == before_code, 'old_code_not_restored')
            require(db_fingerprint(data) == before_db and digest(original) == before_original, 'synthetic_data_changed')
            return {'old_code_hashes_equal': True, 'database_unchanged': True, 'original_file_unchanged': True}

        def prepared():
            result = manager.prepare(signed)
            require(result['status'] == 'verified', 'prepare_did_not_verify')
            return result['transaction']['id']

        def rollback():
            transaction = prepared()
            phases = []
            def fail(phase):
                phases.append(phase)
                if phase == 'new_moved':
                    require(tree_hashes(target) == expected_new, 'new_directory_not_installed')
                    raise ValueError('Synthetic post-switch validation failure')
            result = manager.apply_pending(transaction, timeout=0, checkpoint=fail)
            require(phases == ['backed_up', 'old_moved', 'new_moved'], 'switch_checkpoint_not_reached')
            require(result['status'] == 'rolled_back', 'post_switch_rollback_failed')
            return dict(unchanged(), outcome='rolled_back', both_directory_renames_observed=True)
        check(report, 'post_switch_failure', rollback)

        def interrupted_recovery():
            transaction = prepared()
            journal = manager.current()
            work = Path(journal['work'])
            # The legacy baseline may have no updater. Use the NEW actual frozen
            # runner outside target, without changing its empty production trust.
            recovery = work / 'probe-frozen-recovery' / 'CareerRoom'
            shutil.copytree(candidate, recovery)
            require(tree_hashes(recovery) == expected_new, 'copied_frozen_runner_payload_mismatch')
            phases = []
            def interrupt(phase):
                phases.append(phase)
                if phase == 'old_moved':
                    require(not target.exists() and tree_hashes(work / 'previous') == before_code,
                            'target_did_not_disappear_between_renames')
                    raise InterruptedBetweenRenames()
            try:
                manager.apply_pending(transaction, timeout=0, checkpoint=interrupt)
            except InterruptedBetweenRenames:
                pass
            require(phases == ['backed_up', 'old_moved'] and not target.exists(), 'interruption_checkpoint_not_reached')
            require(Path(journal['recovery_path']).is_file(), 'generated_recovery_entry_missing')
            result = run_child([recovery / 'CareerRoom.exe', '--update-runner', '--data-dir', data,
                                '--transaction', transaction, '--recover'], cwd=root)
            require(json.loads(result.stdout).get('status') == 'rolled_back' and
                    manager.status()['status'] == 'rolled_back', 'fresh_process_recovery_failed')
            details = unchanged()
            native_self_test(target / 'CareerRoom.exe', root / 'recovered-self-test.json', baseline_runtime,
                             legacy=bool(args.baseline_package))
            return dict(details, target_missing_observed=True, fresh_frozen_process=True,
                        copied_runner_outside_target=True, generated_recovery_entry_present=True,
                        restored_executable_self_test=True, outcome='rolled_back')
        check(report, 'missing_target_fresh_process_recovery', interrupted_recovery)

        def success():
            transaction = prepared()
            phases = []
            result = manager.apply_pending(transaction, timeout=0, checkpoint=phases.append)
            require(result['status'] == 'complete', 'successful_update_not_complete')
            require(phases == ['backed_up', 'old_moved', 'new_moved'], 'successful_switch_not_observed')
            require(tree_hashes(target) == expected_new and
                    json.loads((target / RELEASE_FILE).read_text(encoding='utf-8')) == current,
                    'installed_payload_or_root_identity_mismatch')
            require(tree_hashes(Path(result['transaction']['work']) / 'previous') == before_code,
                    'previous_code_not_preserved')
            require(db_fingerprint(data) == before_db and digest(original) == before_original, 'synthetic_data_changed')
            native_self_test(target / 'CareerRoom.exe', root / 'installed-self-test.json', current)
            native_mcp(target / 'CareerRoom.exe', root / 'mcp-after', current)
            require(tree_hashes(target) == expected_new, 'native_checks_modified_installation')
            return {'outcome': 'complete', 'both_directory_renames_observed': True,
                    'installed_payload_hashes_equal': True, 'release_marker_at_executable_parent': True,
                    'previous_code_preserved': True, 'database_unchanged': True, 'original_file_unchanged': True,
                    'installed_frozen_self_test': True, 'installed_frozen_mcp': True}
        check(report, 'successful_directory_switch', success)
    finally:
        key_file.unlink(missing_ok=True)
        report['private_test_key_deleted'] = not key_file.exists()


def run_probe(args):
    report = {'format': 'career-room-windows-update-probe/1', 'ok': False,
              'status': 'not_run', 'platform': sys.platform, 'test_only': True,
              'scenarios': [{'name': name, 'status': 'not_run'} for name in SCENARIOS],
              'limitations': list(LIMITATIONS), 'private_test_key_deleted': None,
              'temporary_workspace_cleaned': None}
    if sys.platform != 'win32':
        report.update(status='unsupported', reason='windows_only_no_native_checks_performed')
        return report, 2
    root = None
    try:
        # Short path outside checkout also keeps Windows frozen copy paths manageable.
        base = Path(os.environ.get('RUNNER_TEMP') or tempfile.gettempdir()).resolve()
        require(not base.is_relative_to(PROJECT), 'temporary_directory_inside_checkout')
        root = Path(tempfile.mkdtemp(prefix='cr-win-probe-', dir=base)).resolve()
        with isolated_environment(root / 'environment'):
            exercise(args, root, report)
        report.update(ok=True, status='passed', phase='complete')
    except Exception as exc:
        report.update(ok=False, status='failed', error={
            'code': exc.code if isinstance(exc, ProbeFailure) else 'probe_exception',
            'exception_type': type(exc).__name__,
            **(exc.details if isinstance(exc, ProbeFailure) else {})})
    finally:
        if root is not None:
            try:
                shutil.rmtree(root)
                report['temporary_workspace_cleaned'] = not root.exists()
            except OSError:
                report.update(ok=False, status='failed', temporary_workspace_cleaned=False,
                              cleanup_error='temporary_workspace_cleanup_failed')
    return report, 0 if report['ok'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--baseline-package', type=Path)
    parser.add_argument('--baseline-version')
    parser.add_argument('--baseline-release-id')
    parser.add_argument('--baseline-sequence', type=int)
    args = parser.parse_args(argv)
    # Windows children use another cwd, so resolve inputs before starting any work.
    args.package = args.package.absolute()
    if args.baseline_package:
        args.baseline_package = args.baseline_package.absolute()
    require(not args.report.exists() and not args.report.is_symlink(), 'report_already_exists')
    report, code = run_probe(args)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(json.dumps({'ok': report['ok'], 'status': report['status'],
                      'report': str(args.report.absolute())}, ensure_ascii=False))
    return code


if __name__ == '__main__':
    sys.path.insert(0, str(PROJECT))
    raise SystemExit(main())
