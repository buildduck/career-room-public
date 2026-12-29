#!/usr/bin/env python3
"""Read-only, offline current-release gate; write one NEW redacted JSON report.

No executables, signing keys, network, publication or candidate changes. Reuse
prepare_release's ZIP/metadata contracts and the current public-source allowlist.
prepare_release --baseline-installer binds old installations in validation.json as
baseline_installers: [{platform, arch, sha256, identity}]. Every declared baseline
needs a passing report; reports cannot authorize their own baseline hashes.
Native and standalone-skill validators are separate versioned contracts.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_update
import export_public_source
import prepare_release
import publisher
import release_feed
import release_info
from updates import verify_package

TARGET_VERSION = release_info.VERSION  # Snapshot; _pins rejects an in-process change.
FORMAT = 'career-room-release-preflight/1'
MAX_JSON = 8 * 1024 * 1024
SHA256 = re.compile(r'[a-f0-9]{64}\Z')
NATIVE_SCENARIOS = (
    'input_validation', 'compiled_self_test', 'compiled_unsigned_and_tampered_rejected',
    'source_post_switch_rollback', 'source_rename_gap_recovery',
    'compiled_prepare_and_schedule', 'compiled_external_native_apply',
    'compiled_fresh_mcp_and_preservation',
)
SKILL_SCENARIOS = ('source_post_switch_rollback', 'source_missing_target_recovery',
                   'actual_detached_helper_update_and_preservation')
CATALOG_PROOFS = ('representatives_readable', 'latest_correction_used',
                  'user_title_summary_importance_preserved', 'application_exclusion_honored',
                  'excluded_label_hidden', 'user_edit_history_readable')
CHECKS = ('candidate_files_and_checksums', 'operational_public_pins', 'release_index',
          'validation_ledger', 'installers_and_signed_updates', 'current_public_source',
          'baseline_bindings', 'mac_native_reports', 'windows_native_reports',
          'mac_skill_reports', 'windows_skill_reports', 'inputs_unchanged')
LIMITATIONS = [
    'Offline evidence verification only; this command executes no native app, helper, build or test.',
    'Probe JSON is supplied evidence, not cryptographic attestation of execution.',
    'Baseline hashes are prepare_release installation ZIP bindings, not independently signed baseline attestations.',
    'Source failure checkpoints do not establish compiled rollback or power-loss recovery.',
    'No real-user data, GUI, model accuracy, OS code signing/notarization or anonymous online installation is verified.',
    'Public-source pattern checks do not prove the absence of every secret or image/PDF disclosure.',
    'Passing permits human review only; publication authorization and publication remain separate.',
]


class PreflightFailure(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(condition, code):
    if not condition:
        raise PreflightFailure(code)


def _json(raw):
    require(len(raw) <= MAX_JSON, 'json_too_large')
    def invalid_constant(_):
        raise ValueError('Non-finite JSON is forbidden')
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=build_update._unique_object,
                       parse_constant=invalid_constant)
    require(isinstance(value, dict), 'json_object_required')
    return value


def _read(path, limit=MAX_JSON):
    return prepare_release._read_file(path, limit)


def _sha(path):
    require(not path.is_symlink() and path.is_file(), 'nonregular_input')
    require(0 < path.stat().st_size <= build_update.MAX_PACKAGE_BYTES, 'input_size_invalid')
    return prepare_release._sha(path)


def _checksum_inventory(candidate):
    require(candidate.is_dir() and not candidate.is_symlink(), 'candidate_directory_missing')
    children = list(candidate.iterdir())
    require(len(children) <= 256, 'candidate_file_count_exceeded')
    require(all(path.is_file() and not path.is_symlink() for path in children), 'candidate_nonregular_file')
    inventory = {}
    for line in _read(candidate / 'SHA256SUMS.txt', 128 * 1024).decode('utf-8').splitlines():
        match = re.fullmatch(r'([a-f0-9]{64}) [ *]([^/\\\x00-\x1f\x7f]+)', line)
        require(match is not None, 'checksum_entry_invalid')
        digest, name = match.groups()
        require(name not in ('.', '..', 'SHA256SUMS.txt') and ':' not in name,
                'checksum_entry_invalid')
        require(name.casefold() not in {item.casefold() for item in inventory}, 'checksum_entry_duplicate')
        inventory[name] = digest
    require(set(inventory) == {path.name for path in children} - {'SHA256SUMS.txt'}, 'checksum_coverage_mismatch')
    for name, digest in inventory.items():
        require(_sha(candidate / name) == digest, 'checksum_mismatch')
    inventory['SHA256SUMS.txt'] = _sha(candidate / 'SHA256SUMS.txt')
    return inventory


def _pins():
    require(release_info.VERSION == TARGET_VERSION, 'source_version_mismatch')
    require(bool(release_info.TRUSTED_UPDATE_KEYS) and bool(release_info.OFFICIAL_RELEASE_REPO),
            'operational_public_pins_missing')
    return prepare_release._configured(release_info.OFFICIAL_RELEASE_REPO, no_publish=True, test_only=False)


def _index(candidate, keys):
    raw = _read(candidate / prepare_release.INDEX_NAME)
    envelope = _read(candidate / prepare_release.SIGNATURE_NAME, 65536)
    try:
        index = release_feed.verify_index(raw, envelope, keys=keys, repository=release_info.OFFICIAL_RELEASE_REPO)
    except release_feed.FeedError as exc:
        codes = {'expired', 'signature_invalid', 'repository_mismatch', 'revoked', 'invalid_index', 'dependency_missing'}
        raise PreflightFailure('index_' + (exc.code if exc.code in codes else 'invalid')) from None
    releases = [item for item in index['releases'] if item['version'] == TARGET_VERSION]
    require(len(releases) == 1, 'target_release_missing_or_duplicate')
    target = releases[0]
    expected = release_info.metadata('app')
    require(all(target[name] == expected[name] for name in ('version', 'release_id', 'sequence')),
            'index_target_identity_mismatch')
    require(target['release_id'] not in index['withdrawn_release_ids'], 'target_release_withdrawn')
    require(not any(prepare_release._version(item['version']) > prepare_release._version(TARGET_VERSION)
                    or item['sequence'] > target['sequence'] for item in index['releases']), 'target_is_not_latest')
    require(len(target['artifacts']) == 3 and
            {(item['kind'], item['platform']) for item in target['artifacts']} ==
            {('app', 'darwin'), ('app', 'win32'), ('skill', 'any')}, 'three_update_targets_required')
    require(all(item['signing_key_id'] in keys and item['signing_key_id'] not in index['revoked_key_ids']
                for item in target['artifacts']), 'artifact_key_not_operational')
    return index, target


def _ledger(candidate, index, inventory, keys):
    value = _json(_read(candidate / 'validation.json'))
    require(value.get('format') == 'career-room-release-validation/1' and
            value.get('status') == 'prepared_not_published' and value.get('no_publish') is True
            and value.get('operation') == 'prepare', 'validation_contract_invalid')
    for name in ('repository', 'index_sequence', 'published_at', 'expires_at'):
        require(value.get(name) == index[name], 'validation_index_mismatch')
    require(value.get('index_sha256') == inventory[prepare_release.INDEX_NAME] and
            value.get('signature_sha256') == inventory[prepare_release.SIGNATURE_NAME], 'validation_metadata_hash_mismatch')
    metadata = value.get('public_signing_keys')
    require(isinstance(metadata, list) and bool(metadata), 'validation_public_keys_missing')
    require(len({item.get('key_id') for item in metadata}) == len(metadata), 'validation_public_key_duplicate')
    diagnosis = publisher.diagnose_keys(metadata, trusted_keys=keys)
    require(diagnosis['source_trust_store_matches'], 'validation_public_keys_mismatch')
    require(value.get('key_diagnosis', {}).get('source_trust_store_matches') is True,
            'validation_public_key_diagnosis_invalid')
    for item in metadata:
        require(item.get('format') == 'career-room-signing-key/1' and item.get('algorithm') == 'Ed25519',
                'validation_public_key_contract_invalid')
        require(hashlib.sha256(base64.b64decode(item['public_key'], validate=True)).hexdigest() ==
                item.get('fingerprint_sha256'), 'validation_public_key_fingerprint_mismatch')
    return value


def _collected(path):
    # Reuse the path, link, size, duplicate, privacy and payload validation rules.
    with tempfile.TemporaryDirectory(prefix='career-preflight-audit-') as temporary:
        with zipfile.ZipFile(path) as bundle:
            root, files, spooled = build_update._collect(bundle, Path(temporary), ())
        marker = spooled.get(release_info.RELEASE_FILE)
        identity = None if marker is None else build_update._release(
            _read(marker, 65536), build_update.ROOTS[root][0], None, None, None, False)
        return root, files, identity


def _packages(candidate, target, ledger, inventory, keys):
    checks = ledger.get('checks')
    require(isinstance(checks, list) and len(checks) == 4 and all(isinstance(item, dict) for item in checks),
            'validation_package_checks_invalid')
    require(len({item.get('name') for item in checks}) == len(checks), 'validation_package_checks_duplicate')
    by_name = {item.get('name'): item for item in checks}
    expected_zips, artifacts = {'CareerRoom-source.zip'}, {}
    for item in target['artifacts']:
        kind, platform, arch, name = (item[field] for field in ('kind', 'platform', 'arch', 'name'))
        require(item['signing_key_id'] in {key['key_id'] for key in ledger['public_signing_keys']},
                'artifact_public_key_metadata_missing')
        installer = name.removesuffix('-update.zip') + '.zip'
        path = candidate / name
        require(inventory.get(name) == item['sha256'] and path.stat().st_size == item['size'], 'index_artifact_hash_mismatch')
        try:
            manifest = verify_package(path, keys=keys, installed={'version': '0.0.0', 'sequence': 0, 'data_schema': 1},
                                      kind=kind, system=platform, arch=arch)
        except (ValueError, OSError, zipfile.BadZipFile):
            raise PreflightFailure('signed_update_invalid') from None
        require(manifest.get('test_only') is not True, 'test_only_package_forbidden')
        for field in ('kind', 'platform', 'arch', 'data_schema', 'read_schema_min', 'read_schema_max', 'contract_version', 'min_updater'):
            require(manifest[field] == item[field], 'index_manifest_mismatch')
        require(all(manifest[field] == target[field] for field in ('version', 'release_id', 'sequence')),
                'package_target_identity_mismatch')
        root, files, identity = _collected(candidate / installer)
        require(build_update.ROOTS[root] == (kind, platform), 'installer_platform_mismatch')
        require(identity == release_info.metadata(kind), 'installer_identity_mismatch')
        require(files == manifest['files'], 'installer_update_payload_mismatch')
        check = by_name.get(name, {})
        require(check.get('manifest_and_payload_verified') is True and check.get('installer_name') == installer
                and check.get('installer_sha256') == inventory.get(installer), 'validation_installer_binding_mismatch')
        with zipfile.ZipFile(path) as bundle:
            signature = _json(bundle.read(build_update.SIGNATURE_NAME))
            require(signature.get('key_id') == item['signing_key_id'], 'artifact_signing_key_mismatch')
            if kind == 'skill':
                runtime = bundle.getinfo('payload/scripts/runtime/release_info.py')
                require(runtime.file_size <= 65536, 'skill_runtime_metadata_too_large')
                prepare_release._runtime_diagnosis(bundle.read(runtime), identity, ledger['public_signing_keys'])
                require(check.get('literal_runtime_keys_verified') is True, 'skill_runtime_public_pins_unverified')
        artifacts[(kind, platform)] = dict(item, identity=identity, installer_sha256=inventory[installer])
        expected_zips.update((name, installer))
    require({name for name in inventory if name.lower().endswith('.zip')} == expected_zips and len(expected_zips) == 7,
            'exactly_seven_candidate_zips_required')
    require(set(by_name) == {item['name'] for item in target['artifacts']} | {'CareerRoom-source.zip'},
            'validation_package_coverage_mismatch')
    source = by_name['CareerRoom-source.zip']
    require(source.get('source_manifest_verified') is True and source.get('sha256') == inventory['CareerRoom-source.zip']
            and source.get('size') == (candidate / 'CareerRoom-source.zip').stat().st_size, 'validation_source_binding_mismatch')
    return artifacts


def _source(candidate, project, ledger):
    expected, _ = export_public_source.collect(project)
    with tempfile.TemporaryDirectory(prefix='career-preflight-source-') as temporary:
        with zipfile.ZipFile(candidate / 'CareerRoom-source.zip') as bundle:
            root, files, spooled = build_update._collect(bundle, Path(temporary), ())
        require(root == 'career-room' and all(item['type'] == 'file' for item in files.values()), 'source_archive_invalid')
        require(set(files) == set(expected), 'source_allowlist_mismatch')
        manifest = _json(_read(spooled['PUBLIC_SOURCE_MANIFEST.json']))
        require(manifest.get('format') == 'career-room-public-source/1' and manifest.get('history_included') is False
                and manifest.get('runtime_data_included') is False
                and manifest.get('license_status') == 'apache_2_0_prepared_not_published', 'source_manifest_contract_invalid')
        actual = {name: item['sha256'] for name, item in files.items() if name != 'PUBLIC_SOURCE_MANIFEST.json'}
        require(manifest.get('files') == actual, 'source_manifest_hash_mismatch')
        require(actual == {name: hashlib.sha256(raw).hexdigest() for name, raw in expected.items()
                           if name != 'PUBLIC_SOURCE_MANIFEST.json'}, 'source_current_bytes_mismatch')
        prepare_release._runtime_diagnosis(_read(spooled['release_info.py'], 65536),
                                          release_info.metadata('app'), ledger['public_signing_keys'])
    return {name: hashlib.sha256(raw).hexdigest() for name, raw in expected.items()}


def _baselines(ledger):
    entries = ledger.get('baseline_installers')
    require(isinstance(entries, list) and 0 < len(entries) <= 128, 'baseline_installers_missing')
    bindings = {}
    for item in entries:
        require(isinstance(item, dict), 'baseline_binding_invalid')
        platform, arch, digest, identity = (item.get(field) for field in ('platform', 'arch', 'sha256', 'identity'))
        require(platform in ('darwin', 'win32') and arch in ('arm64', 'x86_64') and
                isinstance(digest, str) and SHA256.fullmatch(digest), 'baseline_binding_invalid')
        require(isinstance(identity, dict) and identity.get('kind') in ('app', 'skill'), 'baseline_identity_invalid')
        parsed = build_update._release(json.dumps(identity).encode(), identity['kind'], None, None, None, False)
        require(prepare_release._version(parsed['version']) < prepare_release._version(TARGET_VERSION)
                and parsed['sequence'] < release_info.RELEASE_SEQUENCE, 'baseline_is_not_older')
        key = (parsed['kind'], platform, digest)
        require(key not in bindings, 'baseline_binding_duplicate')
        bindings[key] = dict(item, identity=parsed)
    require({(kind, platform) for kind, platform, _ in bindings} ==
            {('app', 'darwin'), ('app', 'win32'), ('skill', 'darwin'), ('skill', 'win32')}, 'baseline_platforms_incomplete')
    return bindings


def _scenarios(report, required):
    rows = report.get('scenarios')
    require(isinstance(rows, list) and all(isinstance(item, dict) and isinstance(item.get('name'), str)
                                         for item in rows), 'report_scenarios_invalid')
    by_name = {item['name']: item for item in rows}
    require(len(by_name) == len(rows), 'report_scenario_duplicate')
    require(set(required) <= set(by_name) and all(item.get('status') == 'passed' for item in rows),
            'report_required_scenarios_incomplete')
    return by_name


def _report_binding(report, *, platform, artifact, baselines):
    require(report.get('ok') is True and report.get('status') == 'passed', 'report_not_passed')
    require(report.get('platform') == platform and report.get('synthetic_data_only') is True
            and report.get('temporary_workspace_cleaned') is True, 'report_environment_invalid')
    require(report.get('update_package_sha256') == artifact['sha256'], 'report_update_hash_mismatch')
    require(report.get('update_identity') == artifact['identity'], 'report_target_identity_mismatch')
    digest = report.get('installed_zip_sha256')
    require(isinstance(digest, str) and SHA256.fullmatch(digest), 'report_installer_hash_invalid')
    binding = baselines.get((artifact['kind'], platform, digest))
    require(binding is not None, 'report_baseline_hash_unbound')
    require(report.get('installed_identity') == binding['identity'], 'report_baseline_identity_mismatch')
    require(artifact['arch'] == 'any' or artifact['arch'] == binding['arch'], 'report_baseline_arch_mismatch')
    return digest


def validate_native_report(report, *, platform, artifact, baselines):
    """Validate career-room-production-update-probe/1 without executing it."""
    require(report.get('format') == 'career-room-production-update-probe/1', 'native_report_format_invalid')
    require(report.get('compiled_trust_injected') is False and report.get('private_keys_accessed') is False,
            'native_report_trust_injected')
    require(report.get('repository') == release_info.OFFICIAL_RELEASE_REPO, 'native_report_repository_mismatch')
    digest = _report_binding(report, platform=platform, artifact=artifact, baselines=baselines)
    rows = _scenarios(report, NATIVE_SCENARIOS)
    proofs = {
        'input_validation': ('newer_operational_signature_verified_in_source', 'matching_host_architecture', 'installation_identity_not_rewritten'),
        'compiled_self_test': ('frozen', 'identity_matches_package', 'actual_host_only'),
        'compiled_unsigned_and_tampered_rejected': ('unsigned_rejected', 'tampered_rejected', 'actual_frozen_mcp', 'code_and_user_records_unchanged'),
        'source_post_switch_rollback': ('source_only', 'production_public_pins', 'database_unchanged', 'old_code_hashes_restored'),
        'source_rename_gap_recovery': ('source_only', 'fresh_native_recovery', 'target_missing_observed', 'database_unchanged', 'old_code_hashes_restored'),
        'compiled_prepare_and_schedule': ('actual_frozen_mcp', 'embedded_production_key_accepted', 'feed_and_signature_configured',
                                          'compiled_repository_binding_verified', 'copied_external_native_runner_scheduled'),
        'compiled_external_native_apply': ('external_native_updater', 'payload_hashes_equal', 'database_fingerprint_equal', 'custom_files_preserved'),
        'compiled_fresh_mcp_and_preservation': ('actual_new_frozen_mcp', 'mcp_version_verified_during_live_tool_call',
                                               'custom_rules_config_and_legacy_preserved', 'user_records_unchanged', 'input_package_hashes_unchanged'),
    }
    require(all(rows[name].get(field) is True for name, fields in proofs.items() for field in fields),
            'native_report_execution_proof_incomplete')
    require(all(rows[name].get('compiled_trust_proven') is False for name in
                ('source_post_switch_rollback', 'source_rename_gap_recovery')), 'source_proof_claims_compiled_trust')
    require(all(rows[name].get('source_only') is not True for name in NATIVE_SCENARIOS if name.startswith('compiled_')),
            'native_compiled_scenario_is_source_only')
    catalog = rows['compiled_fresh_mcp_and_preservation'].get('catalog_preservation')
    require(isinstance(catalog, dict) and all(catalog.get(field) is True for field in CATALOG_PROOFS)
            and catalog.get('reader') == 'new_installed_mcp' and catalog.get('live_runtime_verified') is True,
            'native_catalog_runtime_proof_incomplete')
    for before, after in (('database_fingerprint_before_apply', 'database_fingerprint_after_apply'),
                          ('user_records_fingerprint_before', 'user_records_fingerprint_after')):
        fingerprint = report.get(before)
        require(isinstance(fingerprint, str) and SHA256.fullmatch(fingerprint)
                and report.get(after) == fingerprint, 'native_preservation_fingerprint_invalid')
    return digest


def validate_skill_report(report, *, platform, artifact, baselines):
    """Isolated integration contract for packaging/verify_skill_update.py."""
    require(report.get('format') == 'career-room-skill-update-probe/1', 'skill_report_format_invalid')
    require(report.get('trust_injected') is False, 'skill_report_trust_injected')
    digest = _report_binding(report, platform=platform, artifact=artifact, baselines=baselines)
    require(report.get('updated_runtime_version') == TARGET_VERSION, 'skill_runtime_version_mismatch')
    rows = _scenarios(report, SKILL_SCENARIOS)
    require(rows['actual_detached_helper_update_and_preservation'].get('source_only') is False,
            'skill_actual_helper_execution_missing')
    require(all(rows[name].get('source_only') is True for name in SKILL_SCENARIOS[:2]),
            'skill_source_proof_scope_invalid')
    require(all(rows[name].get(field) is True for name in SKILL_SCENARIOS[:2]
                for field in ('old_helper_signature_accepted', 'old_code_restored', 'user_records_and_files_unchanged')),
            'skill_source_preservation_proof_incomplete')
    require(all(rows['source_missing_target_recovery'].get(field) is True
                for field in ('target_missing_observed', 'original_copied_runner', 'external_fresh_process_recovery')),
            'skill_fresh_recovery_proof_incomplete')
    actual = rows['actual_detached_helper_update_and_preservation']
    require(all(actual.get(field) is True for field in ('old_helper_signature_accepted', 'actual_detached_helper_applied',
                'actual_new_runtime_verified', 'user_records_and_files_unchanged', 'correction_and_importance_preserved',
                'edited_skill_rules_config_and_legacy_preserved', 'input_package_hashes_unchanged')),
            'skill_helper_preservation_proof_incomplete')
    catalog = actual.get('catalog_preservation')
    require(isinstance(catalog, dict) and all(catalog.get(field) is True for field in CATALOG_PROOFS)
            and catalog.get('reader') == 'installed_skill_helper' and catalog.get('actual_helper_executed') is True
            and catalog.get('source_only') is False and catalog.get('repository_source_reader_used') is False,
            'skill_catalog_helper_proof_incomplete')
    return digest


def _result():
    return dict(format=FORMAT, status='prepared_not_published', no_publish=True, published=False,
                anonymous_online_tested=False, ok=False, ready_for_human_review=False,
                version=TARGET_VERSION, checked_at=datetime.now(timezone.utc).isoformat(),
                completed_checks=[], incomplete_checks=[], evidence=[], report_failures=[], limitations=list(LIMITATIONS))


def run_preflight(candidate, mac_reports=(), windows_reports=(), skill_reports=(), *, project=PROJECT):
    """Return only curated public fields/codes, including on incomplete input."""
    result = _result()
    outcomes, reports_read, report_cache = {}, {}, {}

    def check(name, action, dependencies=True):
        if not dependencies:
            outcomes[name] = {'name': name, 'status': 'blocked', 'error_code': 'prerequisite_incomplete'}
            return None
        try:
            value = action()
        except Exception as exc:
            code = exc.code if isinstance(exc, PreflightFailure) else 'invalid_or_unreadable_input'
            outcomes[name] = {'name': name, 'status': 'failed', 'error_code': code}
            return None
        outcomes[name] = {'name': name, 'status': 'passed'}
        return value

    candidate = Path(candidate) if candidate is not None else None
    inventory = check(CHECKS[0], lambda: _checksum_inventory(candidate) if candidate is not None
                      else require(False, 'candidate_argument_missing'))
    keys = check(CHECKS[1], _pins)
    indexed = check(CHECKS[2], lambda: _index(candidate, keys), inventory is not None and keys is not None)
    ledger = check(CHECKS[3], lambda: _ledger(candidate, indexed[0], inventory, keys), indexed is not None)
    artifacts = check(CHECKS[4], lambda: _packages(candidate, indexed[1], ledger, inventory, keys), ledger is not None)
    source = check(CHECKS[5], lambda: _source(candidate, project, ledger), ledger is not None)
    baselines = check(CHECKS[6], lambda: _baselines(ledger), ledger is not None)

    def validate_reports(paths, platform, kind):
        require(bool(paths), 'required_reports_missing')
        seen, seen_paths, errors = set(), set(), []
        for ordinal, path in enumerate(paths, 1):
            try:
                path = Path(path)
                require(not path.is_symlink(), 'report_symlink_forbidden')
                path = path.resolve()
                require(path not in seen_paths, 'duplicate_report_input')
                seen_paths.add(path)
                if path not in report_cache:
                    raw = _read(path)
                    reports_read[path] = hashlib.sha256(raw).hexdigest()
                    report_cache[path] = _json(raw)
                report = report_cache[path]
                # Skill reports for both platforms share one CLI list.
                if kind == 'skill' and report.get('platform') != platform:
                    require(report.get('platform') in ('darwin', 'win32'), 'skill_report_platform_invalid')
                    continue
                artifact = artifacts[(kind, 'any' if kind == 'skill' else platform)]
                validator = validate_skill_report if kind == 'skill' else validate_native_report
                digest = validator(report, platform=platform, artifact=artifact, baselines=baselines)
                require(digest not in seen, 'duplicate_baseline_report')
                seen.add(digest)
                result['evidence'].append(dict(kind=kind, platform=platform, report_sha256=reports_read[path],
                                               installed_zip_sha256=digest, update_package_sha256=artifact['sha256'],
                                               baseline_version=report['installed_identity']['version'],
                                               target_version=TARGET_VERSION, required_scenarios=3 if kind == 'skill' else 8))
            except Exception as exc:
                code = exc.code if isinstance(exc, PreflightFailure) else 'invalid_or_unreadable_report'
                errors.append(code)
                result['report_failures'].append(dict(kind=kind, platform=platform, ordinal=ordinal, error_code=code))
        require(not errors, errors[0] if errors else 'invalid_report')
        expected = {digest for actual_kind, actual_platform, digest in baselines
                    if (actual_kind, actual_platform) == (kind, platform)}
        require(bool(expected) and seen == expected, 'baseline_reports_incomplete')

    ready = artifacts is not None and baselines is not None
    check(CHECKS[7], lambda: validate_reports(mac_reports, 'darwin', 'app'), ready)
    check(CHECKS[8], lambda: validate_reports(windows_reports, 'win32', 'app'), ready)
    check(CHECKS[9], lambda: validate_reports(skill_reports, 'darwin', 'skill'), ready)
    check(CHECKS[10], lambda: validate_reports(skill_reports, 'win32', 'skill'), ready)

    def unchanged():
        require(_checksum_inventory(candidate) == inventory, 'candidate_changed_during_check')
        require(all(_sha(path) == digest for path, digest in reports_read.items()), 'report_changed_during_check')
        current, _ = export_public_source.collect(project)
        require({name: hashlib.sha256(raw).hexdigest() for name, raw in current.items()} == source,
                'source_changed_during_check')
    check(CHECKS[11], unchanged, inventory is not None and source is not None)
    result['completed_checks'] = [outcomes[name] for name in CHECKS if outcomes[name]['status'] == 'passed']
    result['incomplete_checks'] = [outcomes[name] for name in CHECKS if outcomes[name]['status'] != 'passed']
    result['ok'] = result['ready_for_human_review'] = not result['incomplete_checks']
    if inventory is not None:
        # Do not echo arbitrary candidate filenames or report paths/contents.
        result['candidate_inventory_sha256'] = hashlib.sha256(release_feed.canonical_bytes(inventory)).hexdigest()
        result['candidate_sha256'] = {name: digest for name, digest in inventory.items()
                                      if name in {'release-index.json', 'release-index-signature.json',
                                                  'validation.json', 'SHA256SUMS.txt'} or re.fullmatch(
                                          r'CareerRoom-(?:source|skill(?:-update)?|(?:macos|windows)-(?:arm64|x86_64)(?:-update)?)\.zip', name)}
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise PreflightFailure('invalid_arguments')


def main(argv=None):
    parser = _Parser(description=__doc__)
    parser.add_argument('--candidate', type=Path)
    for name in ('mac', 'windows', 'skill'):
        parser.add_argument('--' + name + '-report', type=Path, action='append', default=[])
    parser.add_argument('--output', type=Path)
    argv = list(sys.argv[1:] if argv is None else argv)
    malformed = False
    try:
        args, unknown = parser.parse_known_args(argv)
        output, candidate = args.output, args.candidate
    except PreflightFailure:
        # Even a malformed invocation gets a NEW failure report if its output
        # was unambiguously supplied. Never echo argparse's user-controlled text.
        malformed, unknown = True, []
        outputs = [value.partition('=')[2] for value in argv if value.startswith('--output=')]
        outputs += [argv[index + 1] for index, value in enumerate(argv[:-1])
                    if value == '--output' and not argv[index + 1].startswith('--')]
        output = Path(outputs[0]) if len(outputs) == 1 and outputs[0] else None
        candidates = [value.partition('=')[2] for value in argv if value.startswith('--candidate=')]
        candidates += [argv[index + 1] for index, value in enumerate(argv[:-1])
                       if value == '--candidate' and not argv[index + 1].startswith('--')]
        candidate = Path(candidates[0]) if len(candidates) == 1 and candidates[0] else None
    try:
        require(output is not None, 'output_argument_missing')
        require(not output.exists() and not output.is_symlink(), 'output_already_exists')
        require(output.parent.is_dir(), 'output_parent_missing')
        require(candidate is None or not output.resolve().is_relative_to(candidate.resolve()),
                'output_inside_candidate_forbidden')
    except (ValueError, OSError):
        print(json.dumps({'ok': False, 'error_code': 'new_output_required'}))
        return 2
    result = _result() if malformed else run_preflight(args.candidate, args.mac_report, args.windows_report, args.skill_report)
    if malformed or unknown:
        result['ok'] = result['ready_for_human_review'] = False
        result['incomplete_checks'].append({'name': 'arguments', 'status': 'failed', 'error_code': 'invalid_arguments'})
    try:
        with output.open('x', encoding='utf-8') as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
    except OSError:
        print(json.dumps({'ok': False, 'error_code': 'new_output_write_failed'}))
        return 2
    print(json.dumps({name: result[name] for name in
                      ('ok', 'ready_for_human_review', 'status', 'no_publish', 'published', 'anonymous_online_tested')}))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
