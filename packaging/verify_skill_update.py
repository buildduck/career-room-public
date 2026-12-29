#!/usr/bin/env python3
"""Offline update/recovery probe of an unmodified standalone CareerRoom skill.

Use a real older skill ZIP and a newer operationally signed update ZIP. This
program never signs, changes installed identities, supplies test trust to a
helper, fetches a feed, or opens user data. Only newly created temporary installs,
HOME/config directories, projects and synthetic DBs execute. Source checkpoints
are explicitly separate from the real old-helper prepare/detached-apply path.
Reports contain public identities, hashes, fixed error codes and boolean checks;
child output and environment values are never copied into reports or errors.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import zipfile

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
_spec = importlib.util.spec_from_file_location('career_skill_probe_shared',
                                             PROJECT / 'packaging/verify_production_update.py')
native = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(native)
helpers = native.helpers
ProbeFailure, require, digest = helpers.ProbeFailure, helpers.require, helpers.digest
IDENTITY_FIELDS = native.IDENTITY_FIELDS
SCENARIOS = ('source_post_switch_rollback', 'source_missing_target_recovery',
             'actual_detached_helper_update_and_preservation')
CHILD_TIMEOUT = 90
CHECKPOINT_TIMEOUT = 120
APPLY_TIMEOUT = 240
TERMINAL = {'complete', 'partial', 'rolled_back', 'error', 'recovery_required'}
LIMITATIONS = [
    'Only the actual darwin or win32 host executes; cross-platform contract tests are not Windows execution evidence.',
    'Synthetic data only; no model, network/feed check, real user DB, login or global configuration is exercised.',
    'Source-only checkpoints force new_moved/old_moved failures; they are not power-loss or original-helper failure-injection proof.',
    'The old installed helper must accept the production signature without injected trust; source verification alone cannot satisfy that check.',
    'An expected partial result preserves edited files and offers proposals; it must still run the new helper/runtime identity.',
    'Catalog read proof comes from the newly installed helper, separately from source fixture/database preservation checks.',
    'Offline signatures do not establish current publication, availability, or withdrawal status.',
    'No GUI, MCP connection/trust approval, AI quality, or website availability is claimed.',
]


def error_code(error):
    code = error.code if isinstance(error, ProbeFailure) else 'probe_exception'
    return code if isinstance(code, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,99}', code) else 'probe_exception'


def code_hashes(root):
    """Bytecode is disposable; every distributed/user-authored file is checked."""
    return {name: value for name, value in helpers.tree_hashes(root).items()
            if '__pycache__' not in Path(name).parts and not name.endswith(('.pyc', '.pyo'))}


def extract_install(package, destination, spool):
    builder = helpers.load_builder()
    spool.mkdir()
    with zipfile.ZipFile(package) as archive:
        root, files, spooled = builder._collect(archive, spool, ())
    require(root == 'career-room' and all(item['type'] == 'file' for item in files.values()),
            'standalone_skill_regular_files_required')
    marker = files.get(helpers.RELEASE_FILE, {})
    require(marker.get('size', 65537) <= 65536 and marker.get('type') == 'file', 'installed_identity_missing')
    identity = builder._release(spooled[helpers.RELEASE_FILE].read_bytes(), 'skill', None, None, None, False)
    require({'scripts/career_room.py', 'scripts/runtime/workspace.py', 'scripts/runtime/release_info.py',
             'scripts/runtime/updates.py', 'scripts/runtime/update_runner.py', 'SKILL_RELEASE_MANIFEST.json'} <= set(files),
            'standalone_skill_runtime_missing')
    target = destination / root
    target.mkdir(parents=True)
    for name, item in files.items():
        output = target / name
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(spooled[name], output)
        output.chmod(item['mode'] & 0o755)
    require(code_hashes(target) == {name: item['sha256'] for name, item in files.items()}, 'installed_extraction_hash_mismatch')
    return target, identity


def helper(target, *arguments, cwd, timeout=CHILD_TIMEOUT):
    """Execute the actual distributed helper; no wrapper or altered trust module."""
    child = helpers.run_child([sys.executable, '-I', '-B', Path(target) / 'scripts/career_room.py',
                               *arguments], cwd=cwd, timeout=timeout)
    from updates import load_json
    try:
        result = load_json(child.stdout.encode('utf-8'))
    except (ValueError, UnicodeError):
        raise ProbeFailure('helper_json_invalid') from None
    require(isinstance(result, dict) and 'error' not in result, 'helper_result_failed')
    return result


def runtime_status(result, identity, target):
    runtime, installed = result.get('runtime', {}), result.get('installed', {})
    require(all(runtime.get(key) == identity[key] and installed.get(key) == identity[key]
                for key in IDENTITY_FIELDS), 'helper_runtime_identity_mismatch')
    path = runtime.get('runtime_path')
    require(isinstance(path, str) and Path(path).resolve().is_relative_to((target / 'scripts/runtime').resolve()),
            'helper_runtime_not_in_installed_skill')
    require(runtime.get('platform') == sys.platform and result.get('runtime_matches_installed') is True,
            'helper_runtime_observation_invalid')
    require(result.get('signature_configured') is True and result.get('feed_configured') is True,
            'helper_production_pins_unconfigured')
    require(result.get('mcp_version_verified') is False, 'unexpected_mcp_verification_claim')


def helper_catalog_read(target, project, data, root):
    """Use real installed-tool replies, never a repository-source substitute."""
    from updates import db_fingerprint
    before = db_fingerprint(data)
    requests = [dict(action='list', include_personal=False, offset=0, limit=20),
                *[dict(action='detail', id=identifier, include_personal=False) for identifier in native.CATALOG_IDS],
                dict(action='context', include_personal=False, limit=20)]
    replies = []
    for index, arguments in enumerate(requests):
        payload = root / ('updated-helper-catalog-' + str(index) + '.json')
        with payload.open('x', encoding='utf-8') as stream:
            json.dump(arguments, stream)
        replies.append(helper(target, 'call', '--project', project, '--tool', 'career_experience_catalog',
                              '--input', payload, cwd=root))
    # The shared validator requires both real detail replies. A list row cannot
    # stand in for the second detail to reduce this to three child invocations.
    evidence = native.validate_catalog(replies[0], replies[1:3], replies[3])
    require(db_fingerprint(data) == before, 'helper_catalog_read_changed_database')
    native.fixture_preserved(data)
    return dict(evidence, reader='installed_skill_helper', actual_helper_executed=True,
                source_only=False, helper_call_count=len(requests), user_records_unchanged=True,
                repository_source_reader_used=False, mcp_connection_verified=False)


def seed(root, baseline, old):
    from store import Store
    from workspace import Workspace
    data, project = root / 'synthetic-data', root / 'selected-project'
    with closing(Store(data, recover=False)) as store:
        store.save_profile(dict(name='합성 스킬 업데이트 검증자', role='합성 검수', resume='Synthetic fixture only'))
        for kind, row in native.fixture_records():
            store.put(kind, row)
        store.put('settings', dict(id='probe_unrelated', value={'retain': True, 'order': [3, 1, 2]}))
        store.put('settings', dict(id='career_keywords', revision=2, items=[
            dict(term='검수', priority='high'), dict(term='총괄 운영', priority='excluded')], dismissed_terms=[]))
    original = data / 'original-source.md'
    original.write_bytes('합성 원문입니다. 사용자가 보관한 원래 파일\r\n'.encode('utf-8'))
    legacy = Workspace(data, product='space')
    legacy.ensure()
    (legacy.path / 'AGENTS.md').write_bytes('사용자가 수정한 합성 나의 비서 규칙\r\n'.encode('utf-8'))
    preserved = {path: digest(path) for path in legacy.path.rglob('*') if path.is_file()}
    preserved[original] = digest(original)
    transition = helper(baseline, 'transition', '--project', project, '--data-dir', data,
                        '--backup-output', root / 'transition-backup', cwd=root)
    require(transition.get('backup', {}).get('verified') is True
            and transition.get('local_access_verified') is True
            and transition.get('mcp_connection_verified') is False, 'old_helper_transition_not_verified')
    target = project / '.agents/skills/career-room'
    require(code_hashes(target) == code_hashes(baseline), 'old_helper_did_not_install_original_baseline')
    healthy = helper(target, 'self-test', cwd=root)
    require(healthy.get('ok') is True and all(healthy.get(key) == old[key] for key in IDENTITY_FIELDS),
            'old_helper_self_test_identity_mismatch')
    custom = {
        project / 'AGENTS.md': b'\nSynthetic custom user instructions\n',
        project / '지원서_작업규칙.md': '사용자가 수정한 합성 지원서 규칙\r\n'.encode('utf-8'),
        project / '.codex/config.toml': b'\n[mcp_servers.unrelated_probe]\ncommand = "synthetic-never-run"\n',
        target / 'SKILL.md': '사용자가 수정한 합성 스킬 규칙\r\n'.encode('utf-8'),
    }
    for path, raw in custom.items():
        require(path.is_file(), 'old_helper_project_file_missing')
        with path.open('ab') as stream:
            stream.write(raw)
        preserved[path] = digest(path)
    note = target / 'references/user-note.md'
    note.parent.mkdir(exist_ok=True)
    note.write_bytes(b'Synthetic unowned skill reference\r\n')
    preserved[note] = digest(note)
    hook = project / '.codex/hooks.json'
    value = json.loads(hook.read_bytes())
    value['probe_unrelated'] = {'keep': True}
    hook.write_bytes(json.dumps(value).encode('utf-8'))
    preserved[hook] = digest(hook)
    for name in ('launcher.json', 'career-project.json'):
        path = data.parent / name
        path.write_bytes(b'{"probe_unrelated":"keep"}\r\n')
        preserved[path] = digest(path)
    native.fixture_preserved(data)
    native.preserved_files(preserved)
    return data, project, target, preserved


def check_runner(journal, target, baseline):
    command = journal.get('runner_command')
    work = Path(journal.get('work', ''))
    require(isinstance(command, list) and len(command) == 6
            and command[2:3] == ['--data-dir'] and command[4:5] == ['--transaction']
            and command[5] == journal['id'], 'external_skill_runner_command_invalid')
    runner = Path(command[1]).resolve()
    require(runner.name == 'update_runner.py' and runner.is_relative_to((work / 'recovery-runner').resolve())
            and not runner.is_relative_to(target.resolve()), 'runner_not_detached_from_skill')
    require(digest(runner) == digest(baseline / 'scripts/runtime/update_runner.py')
            and digest(runner.parent / 'release_info.py') == digest(baseline / 'scripts/runtime/release_info.py'),
            'original_helper_runner_or_trust_changed')
    return command


def prepare(target, project, package, old, new, manager, baseline, root):
    prepared = helper(target, 'update', '--project', project, '--action', 'prepare', '--package', package, cwd=root)
    runtime_status(prepared, old, target)
    journal = manager.current()
    require(prepared.get('status') == 'verified' and isinstance(journal, dict)
            and prepared.get('transaction', {}).get('id') == journal['id']
            and journal.get('source') == 'offline' and bool(journal.get('offline_notice')),
            'old_helper_signature_prepare_not_verified')
    require(all(journal['manifest'].get(key) == new[key]
                for key in ('version', 'release_id', 'sequence', 'kind', 'data_schema', 'contract_version'))
            and journal.get('package_sha256') == digest(package), 'old_helper_prepared_different_package')
    check_runner(journal, target, baseline)
    return journal


def source_checkpoint(context, phase):
    """Private, bounded child: repository updater only; production public pins."""
    from updates import UpdateManager, db_fingerprint, load_json
    manager = UpdateManager(context['data'], context['project'])
    reached = []
    class RenameGap(BaseException):
        pass
    def checkpoint(current):
        reached.append(current)
        if current != phase:
            return
        if current == 'new_moved':
            require(load_json((manager.target / helpers.RELEASE_FILE).read_bytes()) == context['new'],
                    'source_checkpoint_new_identity_not_observed')
            raise ValueError('Synthetic post-switch checkpoint')
        require(not manager.target.exists(), 'source_missing_target_not_observed')
        raise RenameGap()
    try:
        result = manager.apply_pending(context['transaction'], timeout=0, checkpoint=checkpoint)
    except RenameGap:
        result = {'status': 'interrupted'}
    expected = ['backed_up', 'old_moved'] + (['new_moved'] if phase == 'new_moved' else [])
    require(reached == expected, 'source_failure_checkpoint_not_reached')
    require(result.get('status') == ('rolled_back' if phase == 'new_moved' else 'interrupted'),
            'source_checkpoint_result_invalid')
    require(db_fingerprint(manager.data) == context['fingerprint'], 'source_checkpoint_changed_database')
    return dict(source_only=True, checkpoint_reached=True, status=result['status'])


def run_checkpoint(root, data, project, journal, new, fingerprint, phase):
    request = root / ('checkpoint-' + journal['id'] + '.json')
    with request.open('x', encoding='utf-8') as stream:
        json.dump(dict(data=str(data), project=str(project), transaction=journal['id'], new=new,
                       fingerprint=fingerprint), stream)
    child = helpers.run_child([sys.executable, '-I', '-B', Path(__file__).resolve(),
        '--_source-checkpoint', phase, '--_context', request], cwd=root, timeout=CHECKPOINT_TIMEOUT)
    from updates import load_json
    result = load_json(child.stdout.encode('utf-8'))
    require(result.get('source_only') is True and result.get('checkpoint_reached') is True,
            'source_child_checkpoint_not_verified')


def wait_for_update(manager, timeout=APPLY_TIMEOUT):
    return native.wait_for_update(manager, timeout, timeout_code='detached_helper_update_timeout')


def scenario(report, name, operation):
    entry = next(row for row in report['scenarios'] if row['name'] == name)
    try:
        entry.update(operation(), status='passed')
    except Exception as exc:
        entry.update(status='failed', error_code=error_code(exc))
        raise


def cleanup_workspace(root, timeout=5):
    # A Windows runner can take a moment to release its final cwd/file handles.
    deadline = time.monotonic() + timeout
    while True:
        try:
            shutil.rmtree(root)
            return not root.exists()
        except FileNotFoundError:
            return not root.exists()
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(.1)


def exercise(args, root, report):
    import release_info
    from store import Store
    from updates import UpdateManager, db_fingerprint, load_json, verify_package
    require(bool(release_info.TRUSTED_UPDATE_KEYS), 'production_public_pins_missing')
    baseline, old = extract_install(args.installed_zip, root / 'baseline', root / 'spool')
    report['installed_identity'] = old
    manifest = verify_package(args.update_package, keys=release_info.TRUSTED_UPDATE_KEYS,
                              installed=old, kind='skill', system=sys.platform)
    require(manifest.get('platform') == 'any' and manifest.get('arch') == 'any', 'skill_update_not_portable')
    with zipfile.ZipFile(args.update_package) as archive:
        new = helpers.load_builder()._release(archive.read('payload/' + helpers.RELEASE_FILE),
                                              'skill', None, None, None, False)
    report['update_identity'] = new
    data, project, target, preserved = seed(root, baseline, old)
    before, code = db_fingerprint(data), code_hashes(target)
    manager = UpdateManager(data, project)  # No keys/feed/installed-version override.

    def unchanged():
        require(db_fingerprint(data) == before, 'synthetic_database_changed')
        native.fixture_preserved(data)
        native.preserved_files(preserved)

    def rollback():
        journal = prepare(target, project, args.update_package, old, new, manager, baseline, root)
        run_checkpoint(root, data, project, journal, new, before, 'new_moved')
        require(manager.current()['status'] == 'rolled_back' and code_hashes(target) == code, 'source_post_switch_rollback_failed')
        unchanged()
        return dict(old_helper_signature_accepted=True, old_code_restored=True, user_records_and_files_unchanged=True)
    scenario(report, SCENARIOS[0], rollback)

    def recover():
        journal = prepare(target, project, args.update_package, old, new, manager, baseline, root)
        command = check_runner(journal, target, baseline)
        run_checkpoint(root, data, project, journal, new, before, 'old_moved')
        require(not target.exists(), 'missing_target_not_observed')
        # Run the original helper's copied runner, not the missing skill path.
        recovered = helpers.run_child([*command, '--recover'], cwd=root, timeout=CHILD_TIMEOUT)
        value = load_json(recovered.stdout.encode('utf-8'))
        require(value.get('status') == 'rolled_back' and manager.current()['status'] == 'rolled_back'
                and code_hashes(target) == code, 'external_fresh_process_recovery_failed')
        unchanged()
        return dict(old_helper_signature_accepted=True, target_missing_observed=True,
                    original_copied_runner=True, external_fresh_process_recovery=True,
                    old_code_restored=True, user_records_and_files_unchanged=True)
    scenario(report, SCENARIOS[1], recover)

    def actual():
        journal = prepare(target, project, args.update_package, old, new, manager, baseline, root)
        with closing(Store(data, recover=False, create=False)):
            scheduled = helper(target, 'update', '--project', project, '--action', 'apply',
                               '--transaction', journal['id'], cwd=root)
            require(scheduled.get('status') == 'waiting_for_idle' and code_hashes(target) == code,
                    'old_helper_did_not_schedule_detached_update')
        applied = wait_for_update(manager)
        report['observed_apply_status'] = applied['status']
        # Even a rolled-back update records its actually observed runtime version.
        observed = helper(target, 'update', '--project', project, '--action', 'status', cwd=root)
        version = observed.get('runtime', {}).get('version')
        report['updated_runtime_version'] = version if isinstance(version, str) and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version) else None
        require(applied['status'] == 'partial' and bool(applied.get('preserved_files')), 'detached_update_expected_partial_missing')
        runtime_status(observed, new, target)
        healthy = helper(target, 'self-test', cwd=root)
        require(healthy.get('ok') is True and all(healthy.get(key) == new[key] for key in IDENTITY_FIELDS),
                'updated_helper_self_test_identity_mismatch')
        require(load_json((target / helpers.RELEASE_FILE).read_bytes()) == new, 'updated_installation_identity_mismatch')
        require(code_hashes(Path(applied['work']) / 'previous') == code, 'previous_skill_not_preserved')
        require(bool(applied.get('proposal_paths') or applied.get('proposals_path')), 'custom_file_proposals_missing')
        catalog = helper_catalog_read(target, project, data, root)
        unchanged()
        require(digest(args.installed_zip) == report['installed_zip_sha256']
                and digest(args.update_package) == report['update_package_sha256'], 'input_packages_changed')
        return dict(old_helper_signature_accepted=True, actual_detached_helper_applied=True,
                    actual_new_runtime_verified=True, outcome='partial', user_records_and_files_unchanged=True,
                    catalog_preservation=catalog,
                    correction_and_importance_preserved=True, edited_skill_rules_config_and_legacy_preserved=True,
                    input_package_hashes_unchanged=True, mcp_connection_verified=False)
    scenario(report, SCENARIOS[2], actual)


def run_probe(args):
    report = dict(format='career-room-skill-update-probe/1', ok=False, status='failed', platform=sys.platform,
        installed_zip_sha256=None, update_package_sha256=None, installed_identity=None, update_identity=None,
        scenarios=[dict(name=name, status='not_run', source_only=name.startswith('source_')) for name in SCENARIOS],
        updated_runtime_version=None, synthetic_data_only=True, trust_injected=False,
        temporary_workspace_cleaned=True, limitations=list(LIMITATIONS))
    root = None
    try:
        require(sys.platform in ('darwin', 'win32'), 'actual_mac_or_windows_host_required')
        native._regular(args.installed_zip)
        native._regular(args.update_package)
        report.update(installed_zip_sha256=digest(args.installed_zip), update_package_sha256=digest(args.update_package))
        base = Path(tempfile.gettempdir()).resolve()
        require(not base.is_relative_to(PROJECT), 'temporary_directory_inside_checkout')
        root = Path(tempfile.mkdtemp(prefix='cr-skill-update-probe-', dir=base)).resolve()
        from update_guard import isolated_self_test
        with helpers.isolated_environment(root / 'environment'), isolated_self_test(root):
            exercise(args, root, report)
        require(all(row['status'] == 'passed' for row in report['scenarios']), 'incomplete_skill_probe')
        report.update(ok=True, status='passed')
    except Exception as exc:
        report.update(ok=False, status='failed', error_code=error_code(exc))
    finally:
        if root is not None:
            report['temporary_workspace_cleaned'] = cleanup_workspace(root)
            if not report['temporary_workspace_cleaned']:
                report.update(ok=False, status='failed', temporary_workspace_cleaned=False,
                              error_code=report.get('error_code', 'temporary_workspace_cleanup_failed'),
                              cleanup_error_code='temporary_workspace_cleanup_failed')
    return report, 0 if report['ok'] else 1


class CodeOnlyParser(argparse.ArgumentParser):
    def error(self, message):
        raise ProbeFailure('invalid_arguments')


def main(argv=None):
    try:
        parser = CodeOnlyParser(description=__doc__)
        parser.add_argument('--installed-zip', type=Path)
        parser.add_argument('--update-package', type=Path)
        parser.add_argument('--report', type=Path)
        parser.add_argument('--_source-checkpoint', choices=('new_moved', 'old_moved'), help=argparse.SUPPRESS)
        parser.add_argument('--_context', type=Path, help=argparse.SUPPRESS)
        args = parser.parse_args(argv)
        if args._source_checkpoint:
            require(args._context is not None and not any((args.installed_zip, args.update_package, args.report)), 'invalid_checkpoint_arguments')
            from updates import load_json
            result = source_checkpoint(load_json(args._context.read_bytes()), args._source_checkpoint)
            print(json.dumps(result))
            return 0
        require(all((args.installed_zip, args.update_package, args.report)) and args._context is None, 'required_arguments_missing')
        args.installed_zip, args.update_package = args.installed_zip.absolute(), args.update_package.absolute()
        require(not args.report.exists() and not args.report.is_symlink(), 'report_already_exists')
        report, code = run_probe(args)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        try:
            with args.report.open('x', encoding='utf-8') as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
        except FileExistsError:
            raise ProbeFailure('report_already_exists') from None
        print(json.dumps(dict(ok=report['ok'], status=report['status'], **({'error_code': report['error_code']} if 'error_code' in report else {}))))
        return code
    except Exception as exc:
        print(json.dumps(dict(ok=False, status='failed', error_code=error_code(exc))))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
