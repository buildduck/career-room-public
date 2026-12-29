"""Synthetic probe contracts, not production acceptance or Windows execution.

Both host branches use the same offline contracts. Test signing uses an ephemeral
in-memory key only in the source verifier; no key is injected into a helper or
compiled binary. Actual old/new signed-ZIP acceptance remains a separate CLI run.
"""
import argparse
import base64
import copy
from contextlib import closing, redirect_stdout, nullcontext
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import release_info
from store import Store
from update_guard import isolated_self_test
from updates import db_fingerprint, write_json

spec = importlib.util.spec_from_file_location('career_skill_update_probe', PROJECT / 'packaging/verify_skill_update.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class SkillUpdateProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-skill-probe-contract-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.enterContext(probe.helpers.isolated_environment(self.root / 'environment'))
        self.enterContext(isolated_self_test(self.root))
        self.dns = self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError('no test network')))
        self.network = self.enterContext(patch('socket.create_connection', side_effect=AssertionError('no test network')))
        self.addCleanup(self.dns.assert_not_called)
        self.addCleanup(self.network.assert_not_called)
        self.old = dict(release_info.metadata('skill'), version='0.12.2', release_id='careerroom-0.12.2', sequence=12002)
        self.new = dict(self.old, version='0.13.0', release_id='careerroom-0.13.0', sequence=13000)
        self.counter = 0

    def installed(self, extra=(), missing=()):
        self.counter += 1
        target = self.root / ('installed-' + str(self.counter) + '.zip')
        files = {name: b'Synthetic bytes, never executed' for name in (
            'SKILL.md', 'scripts/career_room.py', 'scripts/runtime/workspace.py',
            'scripts/runtime/release_info.py', 'scripts/runtime/updates.py', 'scripts/runtime/update_runner.py')}
        files['CAREERROOM_RELEASE.json'] = json.dumps(self.old).encode()
        files['SKILL_RELEASE_MANIFEST.json'] = json.dumps({'files': {name: hashlib.sha256(raw).hexdigest()
                                                                  for name, raw in files.items()}}).encode()
        with zipfile.ZipFile(target, 'x') as archive:
            for name, raw in files.items():
                if name not in missing:
                    info = zipfile.ZipInfo('career-room/' + name)
                    info.create_system = 3
                    info.external_attr = 0o100644 << 16
                    archive.writestr(info, raw)
            for name, raw, mode in extra:
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = mode << 16
                archive.writestr(info, raw)
        return target

    def args(self):
        package = self.root / 'update.zip'
        package.write_bytes(b'Only a placeholder; no helper is launched by report contract tests.')
        return argparse.Namespace(installed_zip=self.installed(), update_package=package,
                                  report=self.root / 'report.json')

    def status(self, identity, target, **changes):
        result = dict(installed=identity, runtime=dict(identity, platform=probe.sys.platform,
            runtime_path=str(target / 'scripts/runtime/release_info.py')),
            runtime_matches_installed=True, signature_configured=True, feed_configured=True,
            mcp_version_verified=False)
        result.update(changes)
        return result

    def successful_contract(self, args, root, report):
        # Deliberately simulated; these replies do not certify an actual ZIP.
        report.update(installed_identity=self.old, update_identity=self.new,
                      updated_runtime_version=self.new['version'])
        for name in probe.SCENARIOS:
            probe.scenario(report, name, lambda: {'contract_fixture': True})

    def catalog_fixture(self):
        """Synthetic tool replies only; not a claim of helper execution."""
        rows = probe.native.fixture_records()
        memories = {row['id']: row for kind, row in rows if kind == 'memories'}
        details = []
        for index, identifier in enumerate(probe.native.CATALOG_IDS):
            item = copy.deepcopy(next(row for kind, row in rows
                                      if kind == 'representative_experiences' and row['id'] == identifier))
            claim_id = probe.native.CLAIM_IDS[1 if index == 0 else 2]
            item['claim_ids'] = [claim_id]
            item['labels'] = [copy.deepcopy(row) for kind, row in rows if kind == 'experience_labels'
                              and row['experience_id'] == identifier and row['status'] == 'active']
            history = [copy.deepcopy(row) for kind, row in rows if kind == 'experience_events'] if index == 0 else []
            details.append(dict(item=item, claims=[copy.deepcopy(memories[claim_id])], history=history))
        return [dict(total=2, items=[copy.deepcopy(detail['item']) for detail in details]),
                *details, dict(total=1, items=[copy.deepcopy(details[0]['item'])])]

    def test_updated_catalog_calls_are_real_helper_contracts_in_same_scope_on_both_hosts(self):
        data = self.root / 'catalog-data'
        with closing(Store(data, recover=False)) as store:
            for kind, row in probe.native.fixture_records():
                store.put(kind, row)
        before = db_fingerprint(data)
        for host in ('darwin', 'win32'):
            root = self.root / ('catalog-' + host)
            root.mkdir()
            replies = self.catalog_fixture()
            actions = []
            def call(target, *arguments, cwd):
                self.assertEqual(target, self.root / 'newly-installed-skill')
                self.assertEqual(arguments[:5], ('call', '--project', self.root / 'project', '--tool', 'career_experience_catalog'))
                self.assertEqual(arguments[5], '--input')
                self.assertEqual(cwd, root)
                payload = json.loads(arguments[6].read_text(encoding='utf-8'))
                self.assertFalse(payload['include_personal'])
                actions.append(payload)
                return replies[len(actions) - 1]
            with self.subTest(host=host), patch.object(probe.sys, 'platform', host), \
                    patch.object(probe, 'helper', side_effect=call), \
                    patch.object(probe.native, 'source_catalog_read', side_effect=AssertionError('source cannot substitute for helper')) as source:
                evidence = probe.helper_catalog_read(self.root / 'newly-installed-skill', self.root / 'project', data, root)
            source.assert_not_called()
            self.assertEqual([a['action'] for a in actions], ['list', 'detail', 'detail', 'context'])
            self.assertEqual([a['id'] for a in actions if a['action'] == 'detail'], list(probe.native.CATALOG_IDS))
            self.assertEqual(evidence['reader'], 'installed_skill_helper')
            self.assertTrue(evidence['actual_helper_executed'])
            self.assertFalse(evidence['source_only'])
            self.assertFalse(evidence['repository_source_reader_used'])
            self.assertEqual(evidence['helper_call_count'], 4)
            self.assertTrue(evidence['latest_correction_used'])
            self.assertTrue(evidence['user_title_summary_importance_preserved'])
            self.assertTrue(evidence['application_exclusion_honored'])
            self.assertEqual(db_fingerprint(data), before)

    def test_updated_catalog_rejects_wrong_settings_old_claims_and_reenabled_exclusion(self):
        data = self.root / 'catalog-negative-data'
        with closing(Store(data, recover=False)) as store:
            for kind, row in probe.native.fixture_records():
                store.put(kind, row)
        cases = []
        for field, value in (('title', '틀린 제목'), ('summary', '틀린 요약'), ('importance', 1)):
            replies = self.catalog_fixture()
            replies[1]['item'][field] = value
            cases.append((field, replies, 'catalog_user_settings_not_preserved'))
        replies = self.catalog_fixture()
        old = next(row for kind, row in probe.native.fixture_records()
                   if kind == 'memories' and row['id'] == probe.native.CLAIM_IDS[0])
        replies[1]['claims'] = [old]
        cases.append(('superseded-claim', replies, 'catalog_latest_correction_not_used'))
        replies = self.catalog_fixture()
        replies[3] = dict(total=2, items=[replies[1]['item'], replies[2]['item']])
        cases.append(('excluded-experience', replies, 'catalog_application_exclusion_not_honored'))
        replies = self.catalog_fixture()
        replies[1]['item']['labels'].append(dict(id='3' * 32, term='총괄 운영', status='excluded'))
        cases.append(('excluded-label', replies, 'catalog_excluded_label_reappeared'))
        for index, (name, replies, expected) in enumerate(cases):
            root = self.root / ('negative-catalog-' + str(index))
            root.mkdir()
            with self.subTest(name=name), patch.object(probe, 'helper', side_effect=replies), \
                    patch.object(probe.native, 'source_catalog_read') as source:
                with self.assertRaisesRegex(probe.ProbeFailure, '^' + expected + '$'):
                    probe.helper_catalog_read(self.root / 'target', self.root / 'project', data, root)
            source.assert_not_called()

    def test_updated_catalog_helper_failure_and_database_mutation_cannot_pass(self):
        data = self.root / 'catalog-write-data'
        with closing(Store(data, recover=False)) as store:
            for kind, row in probe.native.fixture_records():
                store.put(kind, row)
        root = self.root / 'helper-catalog-failed'
        root.mkdir()
        with patch.object(probe, 'helper', side_effect=probe.ProbeFailure('subprocess_nonzero_exit')), \
                patch.object(probe.native, 'source_catalog_read') as source:
            with self.assertRaisesRegex(probe.ProbeFailure, '^subprocess_nonzero_exit$'):
                probe.helper_catalog_read(self.root / 'target', self.root / 'project', data, root)
        source.assert_not_called()
        root = self.root / 'helper-catalog-mutated'
        root.mkdir()
        replies = iter(self.catalog_fixture())
        def mutating_helper(*args, **kwargs):
            with closing(Store(data, recover=False, create=False)) as store:
                store.put('settings', dict(id='unwanted-catalog-read-write', changed=True))
            return next(replies)
        with patch.object(probe, 'helper', side_effect=mutating_helper):
            with self.assertRaisesRegex(probe.ProbeFailure, '^helper_catalog_read_changed_database$'):
                probe.helper_catalog_read(self.root / 'target', self.root / 'project', data, root)

    def test_install_extraction_is_identical_without_identity_rewriting_on_both_hosts(self):
        for host in ('darwin', 'win32'):
            with self.subTest(host=host):
                package = self.installed()
                before = probe.digest(package)
                with patch.object(probe.sys, 'platform', host):
                    target, identity = probe.extract_install(package, self.root / host, self.root / ('spool-' + host))
                self.assertEqual(identity, self.old)
                with zipfile.ZipFile(package) as archive:
                    self.assertEqual((target / 'CAREERROOM_RELEASE.json').read_bytes(), archive.read('career-room/CAREERROOM_RELEASE.json'))
                    self.assertEqual((target / 'scripts/runtime/release_info.py').read_bytes(), archive.read('career-room/scripts/runtime/release_info.py'))
                self.assertEqual(probe.digest(package), before)

    def test_unsafe_zip_paths_links_and_incomplete_runtime_fail_before_execution(self):
        cases = [([('career-room/../escape', b'no', 0o100644)], ()),
                 ([('career-room/link', b'SKILL.md', 0o120777)], ()),
                 ([], ('CAREERROOM_RELEASE.json',)), ([], ('scripts/runtime/update_runner.py',))]
        for index, (extra, missing) in enumerate(cases):
            with self.subTest(index=index), patch.object(probe, 'helper') as helper:
                with self.assertRaises((probe.ProbeFailure, ValueError)):
                    probe.extract_install(self.installed(extra, missing), self.root / ('bad-' + str(index)), self.root / ('bad-spool-' + str(index)))
                helper.assert_not_called()
        self.assertFalse((self.root / 'escape').exists())

    def test_helper_invocation_uses_original_entry_isolated_python_and_bounded_child(self):
        target = self.root / 'skill with Korean 자료'
        output = subprocess.CompletedProcess([], 0, '{"ok":true}', 'never report raw stderr')
        with patch.object(probe.helpers, 'run_child', return_value=output) as child:
            self.assertEqual(probe.helper(target, 'update', '--action', 'prepare', cwd=self.root), {'ok': True})
        command = child.call_args.args[0]
        self.assertEqual(command[:3], [sys.executable, '-I', '-B'])
        self.assertEqual(command[3], target / 'scripts/career_room.py')
        self.assertEqual(command[4:], ['update', '--action', 'prepare'])
        self.assertEqual(child.call_args.kwargs['timeout'], probe.CHILD_TIMEOUT)
        self.assertEqual(child.call_args.kwargs['cwd'], self.root)

    def test_child_failure_and_invalid_json_do_not_expose_child_text(self):
        sentinel = 'PRIVATE_RAW_STDERR_ENV_TOKEN'
        with patch.object(probe.helpers.subprocess, 'run', return_value=subprocess.CompletedProcess([], 37, sentinel, sentinel)):
            with self.assertRaises(probe.ProbeFailure) as error:
                probe.helper(self.root, 'self-test', cwd=self.root)
        self.assertEqual(str(error.exception), 'subprocess_nonzero_exit')
        with patch.object(probe.helpers, 'run_child', return_value=subprocess.CompletedProcess([], 0, sentinel, sentinel)):
            with self.assertRaisesRegex(probe.ProbeFailure, '^helper_json_invalid$'):
                probe.helper(self.root, 'self-test', cwd=self.root)

    def test_runtime_requires_new_actual_version_and_actual_installed_path_on_both_hosts(self):
        target = self.root / 'installed'
        for host in ('darwin', 'win32'):
            with self.subTest(host=host), patch.object(probe.sys, 'platform', host):
                probe.runtime_status(self.status(self.new, target), self.new, target)
                for result in (self.status(self.old, target),
                    self.status(self.new, target, runtime_matches_installed=False),
                    self.status(self.new, target, signature_configured=False),
                    self.status(self.new, target, mcp_version_verified=True),
                    self.status(self.new, target, runtime=dict(self.new, platform=host, runtime_path=str(self.root / 'elsewhere.py')))):
                    with self.assertRaises(probe.ProbeFailure):
                        probe.runtime_status(result, self.new, target)

    def test_original_detached_runner_and_public_pins_must_match(self):
        baseline = self.root / 'baseline'
        (baseline / 'scripts/runtime').mkdir(parents=True)
        work = self.root / 'transaction'
        runner = work / 'recovery-runner'
        runner.mkdir(parents=True)
        for name in ('update_runner.py', 'release_info.py'):
            (baseline / 'scripts/runtime' / name).write_bytes(b'original synthetic fixture')
            (runner / name).write_bytes(b'original synthetic fixture')
        journal = dict(id='a' * 32, work=str(work), runner_command=[sys.executable, str(runner / 'update_runner.py'),
                         '--data-dir', str(self.root / 'data'), '--transaction', 'a' * 32])
        self.assertEqual(probe.check_runner(journal, self.root / 'installed', baseline), journal['runner_command'])
        (runner / 'release_info.py').write_bytes(b'modified pins must fail')
        with self.assertRaisesRegex(probe.ProbeFailure, 'original_helper_runner_or_trust_changed'):
            probe.check_runner(journal, self.root / 'installed', baseline)
        with self.assertRaises(probe.ProbeFailure):
            probe.check_runner(dict(journal, runner_command=[sys.executable, 'inside-target.py']), self.root / 'installed', baseline)

    def test_prepare_cannot_substitute_source_verification_for_old_helper_signature_acceptance(self):
        target, project, package = self.root / 'installed', self.root / 'project', self.root / 'package.zip'
        package.write_bytes(b'signed-package-placeholder')
        manager = unittest.mock.Mock()
        journal = dict(id='a' * 32, source='offline', offline_notice='notice', manifest=self.new,
                       package_sha256=probe.digest(package))
        manager.current.return_value = journal
        response = dict(self.status(self.old, target), status='verified', transaction={'id': journal['id']})
        with patch.object(probe, 'helper', return_value=response) as helper, patch.object(probe, 'check_runner'):
            self.assertEqual(probe.prepare(target, project, package, self.old, self.new, manager, target, self.root), journal)
        self.assertEqual(helper.call_args.args[1:], ('update', '--project', project, '--action', 'prepare', '--package', package))
        with patch.object(probe, 'helper', side_effect=probe.ProbeFailure('subprocess_nonzero_exit')):
            with self.assertRaisesRegex(probe.ProbeFailure, 'subprocess_nonzero_exit'):
                probe.prepare(target, project, package, self.old, self.new, manager, target, self.root)

    def test_source_checkpoints_use_real_transaction_state_with_no_constructor_trust_override(self):
        import updates
        data = self.root / 'data'
        with closing(Store(data, recover=False)) as store:
            store.put('memories', dict(id='synthetic', content='합성 원문', scope='shared', status='active'))
        target = self.root / 'target'
        target.mkdir()
        write_json(target / 'CAREERROOM_RELEASE.json', self.old)
        constructions = []
        class SourceFixtureManager:
            def __init__(instance, actual_data, project):
                constructions.append((actual_data, project))
                instance.data, instance.target = Path(actual_data), target
            def apply_pending(instance, transaction, timeout, checkpoint):
                self.assertEqual(timeout, 0)
                checkpoint('backed_up')
                previous = self.root / 'previous'
                target.rename(previous)
                checkpoint('old_moved')
                target.mkdir()
                write_json(target / 'CAREERROOM_RELEASE.json', self.new)
                try:
                    checkpoint('new_moved')
                except ValueError:
                    probe.shutil.rmtree(target)
                    previous.rename(target)
                    return {'status': 'rolled_back'}
                self.fail('a post-switch failure must be injected')
        context = dict(data=str(data), project=str(self.root / 'project'), new=self.new,
                       transaction='a' * 32, fingerprint=db_fingerprint(data))
        with patch.object(updates, 'UpdateManager', SourceFixtureManager):
            rolled = probe.source_checkpoint(context, 'new_moved')
            self.assertEqual(rolled['status'], 'rolled_back')
            self.assertTrue(rolled['source_only'])
            interrupted = probe.source_checkpoint(context, 'old_moved')
        self.assertEqual(interrupted['status'], 'interrupted')
        self.assertFalse(target.exists())
        self.assertEqual(constructions, [(str(data), context['project'])] * 2)
        self.assertEqual(db_fingerprint(data), context['fingerprint'])

    def test_checkpoint_child_and_fresh_recovery_are_not_the_missing_helper(self):
        root = self.root
        reply = subprocess.CompletedProcess([], 0, '{"source_only":true,"checkpoint_reached":true}', '')
        with patch.object(probe.helpers, 'run_child', return_value=reply) as child:
            probe.run_checkpoint(root, root / 'data', root / 'project', {'id': 'a' * 32}, self.new, 'hash', 'old_moved')
        self.assertEqual(child.call_args.kwargs['timeout'], probe.CHECKPOINT_TIMEOUT)
        self.assertEqual(child.call_args.args[0][3], Path(probe.__file__).resolve())
        self.assertNotIn('scripts/career_room.py', ' '.join(map(str, child.call_args.args[0])))

    def test_bounded_wait_does_not_treat_rollback_or_timeout_as_updated(self):
        manager = unittest.mock.Mock()
        manager.locked.side_effect = nullcontext
        manager.current.return_value = {'status': 'rolled_back'}
        self.assertEqual(probe.wait_for_update(manager)['status'], 'rolled_back')
        manager.current.return_value = {'status': 'validating'}
        with patch.object(probe.time, 'monotonic', side_effect=[0, 0, 2]), patch.object(probe.time, 'sleep'):
            with self.assertRaisesRegex(probe.ProbeFailure, '^detached_helper_update_timeout$'):
                probe.wait_for_update(manager, timeout=1)

    def test_skill_wait_uses_shared_idle_cleanup_gate_and_its_own_timeout_code(self):
        manager = object()
        with patch.object(probe.native, 'wait_for_update', return_value={'status': 'partial'}) as wait:
            self.assertEqual(probe.wait_for_update(manager, timeout=7), {'status': 'partial'})
        wait.assert_called_once_with(manager, 7, timeout_code='detached_helper_update_timeout')

    def test_ephemeral_source_signature_checks_do_not_touch_helper_or_production_trust(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from updates import verify_package
        key = Ed25519PrivateKey.generate()
        keys = {'skill-probe-test-only': base64.b64encode(key.public_key().public_bytes_raw()).decode()}
        original_pins = dict(release_info.TRUSTED_UPDATE_KEYS)
        raw = json.dumps(self.new).encode()
        manifest = dict(self.new, format=release_info.UPDATE_FORMAT, channel='stable', min_updater=1,
            platform='any', arch='any', files={'CAREERROOM_RELEASE.json': dict(type='file', size=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(), mode=0o644)})
        signed = json.dumps(manifest, sort_keys=True).encode()
        package = self.root / 'synthetic-signed.zip'
        with zipfile.ZipFile(package, 'x') as archive:
            archive.writestr('update-manifest.json', signed)
            archive.writestr('update-signature.json', json.dumps(dict(key_id='skill-probe-test-only',
                signature=base64.b64encode(key.sign(signed)).decode())))
            archive.writestr('payload/CAREERROOM_RELEASE.json', raw)
        for host in ('darwin', 'win32'):
            self.assertEqual(verify_package(package, keys=keys, installed=self.old, kind='skill', system=host), manifest)
        with self.assertRaises(ValueError):
            verify_package(package, keys=release_info.TRUSTED_UPDATE_KEYS, installed=self.old, kind='skill')
        self.assertEqual(release_info.TRUSTED_UPDATE_KEYS, original_pins)

    def test_pass_report_contract_and_cleanup_on_both_hosts_are_explicitly_synthetic(self):
        args = self.args()
        environment = dict(os.environ)
        roots = []
        def execute(arguments, root, report):
            roots.append(root)
            self.assertTrue(Path(os.environ['HOME']).is_relative_to(root))
            self.assertTrue(Path(os.environ['CODEX_HOME']).is_relative_to(root))
            self.successful_contract(arguments, root, report)
        for host in ('darwin', 'win32'):
            with self.subTest(host=host), patch.object(probe.sys, 'platform', host), patch.object(probe, 'exercise', side_effect=execute):
                report, code = probe.run_probe(args)
            self.assertEqual(code, 0)
            self.assertEqual((report['format'], report['status'], report['platform']), ('career-room-skill-update-probe/1', 'passed', host))
            self.assertTrue(report['synthetic_data_only'])
            self.assertFalse(report['trust_injected'])
            self.assertTrue(report['temporary_workspace_cleaned'])
            self.assertEqual([(s['name'], s['status'], s['source_only']) for s in report['scenarios']],
                [(name, 'passed', name.startswith('source_')) for name in probe.SCENARIOS])
            self.assertEqual(report['installed_zip_sha256'], probe.digest(args.installed_zip))
            self.assertEqual(report['update_package_sha256'], probe.digest(args.update_package))
        self.assertTrue(all(not root.exists() for root in roots))
        self.assertEqual(dict(os.environ), environment)

    def test_failure_report_retains_only_fixed_codes_and_failed_scenario(self):
        args = self.args()
        sentinel = 'PRIVATE_STDOUT_STDERR_ENV_SECRET'
        def execute(arguments, root, report):
            probe.scenario(report, probe.SCENARIOS[0], lambda: (_ for _ in ()).throw(ValueError(sentinel)))
        with patch.object(probe, 'exercise', side_effect=execute):
            report, code = probe.run_probe(args)
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(report['scenarios'][0]['status'], 'failed')
        self.assertEqual(report['error_code'], 'probe_exception')
        self.assertNotIn(sentinel, json.dumps(report))
        self.assertTrue(report['temporary_workspace_cleaned'])

    def test_input_failures_do_not_launch_a_helper_and_have_all_required_report_fields(self):
        args = self.args()
        args.installed_zip = self.root / 'absent.zip'
        with patch.object(probe, 'helper') as helper:
            report, code = probe.run_probe(args)
        helper.assert_not_called()
        self.assertEqual(code, 1)
        self.assertIsNone(report['updated_runtime_version'])
        self.assertTrue(report['temporary_workspace_cleaned'])
        self.assertEqual(report['error_code'], 'missing_or_invalid_required_package')

    def test_cleanup_retries_short_windows_handle_race_and_failure_is_never_passed(self):
        folder = self.root / 'cleanup-race'
        folder.mkdir()
        real_rmtree = probe.shutil.rmtree
        with patch.object(probe.shutil, 'rmtree', side_effect=[PermissionError('do not report'), None]), patch.object(probe.time, 'sleep'):
            self.assertFalse(probe.cleanup_workspace(folder))
        real_rmtree(folder)
        args = self.args()
        roots = []
        def execute(arguments, root, report):
            roots.append(root)
            self.successful_contract(arguments, root, report)
        with patch.object(probe, 'exercise', side_effect=execute), patch.object(probe, 'cleanup_workspace', return_value=False):
            report, code = probe.run_probe(args)
        self.assertEqual(code, 1)
        self.assertFalse(report['ok'])
        self.assertFalse(report['temporary_workspace_cleaned'])
        self.assertEqual(report['error_code'], 'temporary_workspace_cleanup_failed')
        for root in roots:
            real_rmtree(root)

    def test_main_report_is_new_and_existing_report_survives_without_running_probe(self):
        args = self.args()
        argv = ['--installed-zip', str(args.installed_zip), '--update-package', str(args.update_package), '--report', str(args.report)]
        with patch.object(probe, 'exercise', side_effect=self.successful_contract), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(probe.main(argv), 0)
        result = json.loads(args.report.read_text(encoding='utf-8'))
        self.assertEqual(json.loads(output.getvalue()), {'ok': True, 'status': 'passed'})
        self.assertEqual(result['updated_runtime_version'], '0.13.0')
        before = args.report.read_bytes()
        with patch.object(probe, 'run_probe') as execute, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(probe.main(argv), 1)
        execute.assert_not_called()
        self.assertEqual(args.report.read_bytes(), before)
        self.assertEqual(json.loads(output.getvalue())['error_code'], 'report_already_exists')

    def test_main_invalid_arguments_never_echo_argument_values_or_tracebacks(self):
        sentinel = 'PRIVATE_ARGUMENT_TOKEN'
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(probe.main(['--unknown', sentinel]), 1)
        self.assertNotIn(sentinel, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['error_code'], 'invalid_arguments')

    def test_actual_repository_helper_self_test_is_offline_and_does_not_claim_packaged_acceptance(self):
        # Executes original source helper as a smoke test; this is not an old ZIP
        # signature/update test, and is never written to an acceptance report.
        result = probe.helper(PROJECT / 'skills/career-room', 'self-test', cwd=self.root)
        self.assertTrue(result['ok'])
        self.assertEqual(result['version'], release_info.VERSION)
        self.assertFalse(result['web_required'])
        self.assertFalse(result['mcp_connection_verified'])


if __name__ == '__main__':
    unittest.main()
