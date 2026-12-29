"""Probe contracts only. Mock native replies never claim real compiled execution."""
import argparse
import copy
from contextlib import closing, redirect_stdout, ExitStack, nullcontext
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import release_info
from store import Store
# Load platform-dependent stdlib imports on the real host, before tests mock
# sys.platform to inspect a different host's command contract.
import updates

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('career_production_update_probe',
                                             PROJECT / 'packaging/verify_production_update.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class ProductionUpdateProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-production-probe-contract-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.enterContext(probe.helpers.isolated_environment(self.root / 'environment'))
        from update_guard import isolated_self_test
        self.enterContext(isolated_self_test(self.root))
        self.old = dict(release_info.metadata('app'), version='0.12.2', release_id='careerroom-0.12.2', sequence=12002)
        self.new = dict(self.old, version='0.12.3', release_id='careerroom-0.12.3', sequence=12003)

    def install(self, system='darwin', extra=(), identity=None):
        root = 'CareerRoom.app' if system == 'darwin' else 'CareerRoom'
        entry = 'Contents/MacOS/CareerRoom' if system == 'darwin' else 'CareerRoom.exe'
        path = self.root / ('install-' + system + '.zip')
        with zipfile.ZipFile(path, 'w') as archive:
            for name, raw, mode in [(root + '/' + entry, b'Never launch this synthetic executable', 0o100755),
                                     (root + '/CAREERROOM_RELEASE.json', json.dumps(identity or self.old).encode(), 0o100644), *extra]:
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = mode << 16
                archive.writestr(info, raw)
        return path

    def args(self):
        installed = self.install()
        update = self.root / 'future.zip'
        update.write_bytes(b'Fixture placeholder, never run')
        return argparse.Namespace(installed_zip=installed, update_package=update, report=self.root / 'report.json')

    def test_install_extraction_preserves_identity_bytes_and_modes_on_each_host(self):
        for system in ('darwin', 'win32'):
            package = self.install(system)
            before = probe.digest(package)
            with patch.object(probe.sys, 'platform', system):
                target, identity = probe.extract_install(package, self.root / system, self.root / ('spool-' + system))
                self.assertEqual(identity, self.old)
                self.assertTrue(probe.executable(target).is_file())
                self.assertEqual(probe.tree_hashes(target)['CAREERROOM_RELEASE.json'], probe.digest(target / 'CAREERROOM_RELEASE.json'))
            self.assertEqual(probe.digest(package), before)

    def test_wrong_platform_and_traversal_install_zip_are_rejected_before_native_launch(self):
        with patch.object(probe.sys, 'platform', 'win32'), self.assertRaisesRegex(probe.ProbeFailure, 'platform_mismatch'):
            probe.extract_install(self.install('darwin'), self.root / 'target', self.root / 'spool')
        package = self.install(extra=[('CareerRoom.app/../escape', b'no', 0o100644)])
        with self.assertRaises(ValueError):
            probe.extract_install(package, self.root / 'escape-target', self.root / 'escape-spool')
        self.assertFalse((self.root / 'escape').exists())

    def test_mac_internal_links_are_preserved_but_escape_links_fail_closed(self):
        package = self.install(extra=[('CareerRoom.app/entry-link', b'Contents/MacOS/CareerRoom', 0o120777)])
        with patch.object(probe.sys, 'platform', 'darwin'):
            target, _ = probe.extract_install(package, self.root / 'mac', self.root / 'spool')
            self.assertTrue((target / 'entry-link').is_symlink())
            self.assertEqual(probe.tree_hashes(target)['entry-link'], probe.hashlib.sha256(b'Contents/MacOS/CareerRoom').hexdigest())
        package = self.install(extra=[('CareerRoom.app/escape', b'../outside', 0o120777)])
        with self.assertRaises(ValueError):
            probe.extract_install(package, self.root / 'bad-mac', self.root / 'bad-spool')

    def test_self_test_requires_actual_frozen_identity_and_platform(self):
        output = self.root / 'health.json'
        def child(*args, **kwargs):
            output.write_text(json.dumps(dict(self.old, ok=True, frozen=True, platform='darwin')), encoding='utf-8')
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child', side_effect=child) as run:
            result = probe.native_self_test(self.root, output, self.old)
        self.assertTrue(result['frozen'])
        self.assertEqual(run.call_args.args[0][1], '--self-test')
        for changes in ({'frozen': False}, {'platform': 'win32'}, {'release_id': 'wrong'}, {'version': '0.12.3'}):
            def bad(*args, **kwargs):
                output.write_text(json.dumps(dict(self.old, ok=True, frozen=True, platform='darwin') | changes), encoding='utf-8')
            with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child', side_effect=bad), self.assertRaises(probe.ProbeFailure):
                probe.native_self_test(self.root, output, self.old)

    def mcp_reply(self, *, reject=False, runtime_changes=None, status_changes=None, returned=None,
                  identity=None, catalog_replies=None, catalog_tool=True):
        def child(command, **kwargs):
            self.assertEqual(command[1:4], ['--memory-connector', '--mcp', '--require-data'])
            self.assertNotIn('--signing-key', command)
            requests = [json.loads(line) for line in kwargs['input'].splitlines()]
            self.assertEqual(requests[4]['params']['name'], 'career_update')
            if catalog_replies is not None:
                self.assertEqual(len(requests), 9)
                self.assertTrue(all(r['params']['name'] == 'career_experience_catalog' for r in requests[5:]))
                self.assertEqual([r['params']['arguments']['action'] for r in requests[5:]], ['list', 'detail', 'detail', 'context'])
            else:
                self.assertEqual(len(requests), 5)  # Legacy baseline needs no new tool.
            expected = identity or self.old
            runtime = dict(expected, platform='darwin', runtime_path=str(probe.executable(self.root)))
            runtime.update(runtime_changes or {})
            status = {'runtime': runtime, 'runtime_matches_installed': True, 'mcp_version_verified': True,
                      'feed_configured': True, 'signature_configured': True}
            status.update(status_changes or {})
            content = lambda value: {'content': [{'type': 'text', 'text': json.dumps(value)}]}
            values = [{'serverInfo': {'version': expected['version']}},
                      {'tools': [{'name': 'career_list'}, {'name': 'career_update'}]},
                      content({'items': [{'id': 'probe-draft'}]}), content(status),
                      {'isError': True, 'content': [{'type': 'text', 'text': 'Synthetic rejected detail'}]} if reject
                      else content(returned or dict(status, status='verified'))]
            if catalog_replies is not None:
                if catalog_tool:
                    values[1]['tools'].append({'name': 'career_experience_catalog'})
                values.extend(content(value) for value in catalog_replies)
            return subprocess.CompletedProcess(command, 0, ''.join(json.dumps({'id': identifier, 'result': value}) + '\n'
                                               for identifier, value in enumerate(values, 1)), 'never include raw stderr')
        return child

    def catalog_replies(self, data):
        # Real latest-source reads produce the mock native protocol payloads.
        # This is a protocol contract test, not evidence of frozen execution.
        from experience_catalog import ExperienceCatalog
        with closing(Store(data, recover=False, create=False)) as store:
            catalog = ExperienceCatalog(store)
            return [catalog.list(), *[catalog.detail(id) for id in probe.CATALOG_IDS], catalog.context()]

    def test_legacy_records_fixture_retains_original_draft_submission_and_latest_catalog_reads(self):
        data, files = probe.seed(self.root / 'legacy-compatible')
        with closing(sqlite3.connect(data / 'career.sqlite3')) as db:
            self.assertEqual([r[1] for r in db.execute('PRAGMA table_info(records)')], ['kind', 'id', 'data'])
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 0)
            self.assertEqual([r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")], ['records'])
        probe.fixture_preserved(data)
        before = probe.user_fingerprint(data)
        result = probe.source_catalog_read(data)
        self.assertEqual(result['reader'], 'repository_source')
        self.assertFalse(result['compiled_mcp_proven'])
        self.assertTrue(result['latest_correction_used'])
        self.assertTrue(result['application_exclusion_honored'])
        self.assertEqual(probe.user_fingerprint(data), before)
        probe.preserved_files(files)
        with closing(Store(data, recover=False)) as store:
            self.assertIn('사용자', store.get('applications', 'probe-draft')['answers'][0]['answer'])
            self.assertTrue(store.get('application_versions', 'probe-submitted')['confirmed'])
            self.assertEqual(store.get('memories', probe.CLAIM_IDS[0])['superseded_by'], probe.CLAIM_IDS[1])

    def test_source_catalog_usability_is_checked_even_when_every_record_byte_is_unchanged(self):
        data, _ = probe.seed(self.root / 'unchanged-but-unreadable')
        before = probe.user_fingerprint(data)
        with patch('experience_catalog.ExperienceCatalog.list', return_value={'items': [], 'total': 0}), \
                self.assertRaisesRegex(probe.ProbeFailure, 'catalog_representatives_not_readable'):
            probe.source_catalog_read(data)
        self.assertEqual(probe.user_fingerprint(data), before)

    def test_fixture_cannot_bless_missing_or_changed_user_decisions_as_its_baseline(self):
        changes = [
            ('representative_experiences', probe.CATALOG_IDS[0], {'importance': None}),
            ('representative_experiences', probe.CATALOG_IDS[1], {'use_for_applications': True}),
            ('memories', probe.CLAIM_IDS[1], {'supersedes': None}),
            ('settings', 'experience_map', {'positions': {}}),
            ('applications', 'probe-draft', {'answers': []}),
            ('application_versions', 'probe-submitted', {'text': 'altered'}),
            ('career_documents', 'f' * 32, {'text': 'altered'}),
        ]
        for index, (kind, identifier, changed) in enumerate(changes):
            with self.subTest(kind=kind, changed=changed):
                data, _ = probe.seed(self.root / ('changed-' + str(index)))
                with closing(Store(data, recover=False)) as store:
                    store.put(kind, dict(store.get(kind, identifier), **changed))
                with self.assertRaisesRegex(probe.ProbeFailure, 'synthetic_user_decision_or_content_changed'):
                    probe.source_catalog_read(data)

    def test_new_installed_mcp_must_answer_catalog_reads_in_its_verified_live_session(self):
        data, _ = probe.seed(self.root / 'new-mcp')
        values = self.catalog_replies(data)
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child',
                side_effect=self.mcp_reply(identity=self.new, catalog_replies=values)):
            result = probe.mcp(self.root, data, self.new, {'action': 'status'}, catalog=True)
        evidence = result['catalog_preservation']
        self.assertEqual(evidence['reader'], 'new_installed_mcp')
        self.assertTrue(evidence['live_runtime_verified'])
        self.assertTrue(evidence['representatives_readable'])
        self.assertNotIn('사용자', json.dumps(evidence, ensure_ascii=False))
        # A usable repository catalog cannot compensate for an old live runtime.
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child',
                side_effect=self.mcp_reply(identity=self.old, catalog_replies=values)), \
                self.assertRaisesRegex(probe.ProbeFailure, 'mcp_server_version_mismatch'):
            probe.mcp(self.root, data, self.new, {'action': 'status'}, catalog=True)

    def test_new_mcp_catalog_missing_or_regressed_reads_fail_despite_a_valid_runtime(self):
        data, _ = probe.seed(self.root / 'bad-new-mcp')
        good = self.catalog_replies(data)
        cases = []
        for field, value in [('title', 'old title'), ('summary', 'old summary'), ('importance', 3)]:
            bad = copy.deepcopy(good)
            bad[0]['items'][0][field] = value
            cases.append((field, bad, 'catalog_user_settings_not_preserved'))
        bad = copy.deepcopy(good)
        bad[1]['claims'][0]['content'] = '정정 전 총괄 운영 주장'
        cases.append(('correction', bad, 'catalog_latest_correction_not_used'))
        bad = copy.deepcopy(good)
        bad[2]['item']['use_for_applications'] = True
        cases.append(('setting', bad, 'catalog_user_settings_not_preserved'))
        bad = copy.deepcopy(good)
        bad[3]['items'].append(bad[2]['item'])
        bad[3]['total'] = 2
        cases.append(('excluded', bad, 'catalog_application_exclusion_not_honored'))
        bad = copy.deepcopy(good)
        bad[1]['item']['labels'].append({'id': '3' * 32})
        cases.append(('label', bad, 'catalog_excluded_label_reappeared'))
        for name, values, error in cases:
            with self.subTest(name=name), patch.object(probe.sys, 'platform', 'darwin'), \
                    patch.object(probe.helpers, 'run_child', side_effect=self.mcp_reply(identity=self.new, catalog_replies=values)), \
                    self.assertRaisesRegex(probe.ProbeFailure, error):
                probe.mcp(self.root, data, self.new, {'action': 'status'}, catalog=True)
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child',
                side_effect=self.mcp_reply(identity=self.new, catalog_replies=good, catalog_tool=False)), \
                self.assertRaisesRegex(probe.ProbeFailure, 'compiled_catalog_tool_missing'):
            probe.mcp(self.root, data, self.new, {'action': 'status'}, catalog=True)

    def test_actual_mcp_command_has_no_trust_injection_and_checks_live_runtime_observation(self):
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child', side_effect=self.mcp_reply()):
            status = probe.mcp(self.root, self.root / 'data', self.old, {'action': 'prepare', 'package_path': '/fixture.zip'})
        self.assertEqual(status['status'], 'verified')

    def test_old_baseline_protocol_never_requires_the_new_catalog_tool(self):
        data, _ = probe.seed(self.root / 'old-protocol')
        for version in ('0.12.2', '0.12.5', '0.12.6'):
            identity = dict(self.old, version=version)
            with self.subTest(version=version), patch.object(probe.sys, 'platform', 'darwin'), \
                    patch.object(probe.helpers, 'run_child', side_effect=self.mcp_reply(identity=identity)):
                result = probe.mcp(self.root, data, identity, {'action': 'status'})
            self.assertNotIn('catalog_preservation', result)
        # Mocked protocol compatibility is not native Windows execution proof.
        probe.source_catalog_read(data)

    def test_mcp_rejects_unverified_wrong_runtime_and_missing_production_config(self):
        for changes in ({'mcp_version_verified': False}, {'feed_configured': False},
                        {'signature_configured': False}, {'runtime_matches_installed': False}):
            with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child', side_effect=self.mcp_reply(status_changes=changes)), self.assertRaises(probe.ProbeFailure):
                probe.mcp(self.root, self.root / 'data', self.old, {'action': 'status'})
        for changes in ({'version': '0.12.3'}, {'runtime_path': '/wrong/fixture'}, {'platform': 'win32'}):
            with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child', side_effect=self.mcp_reply(runtime_changes=changes)), self.assertRaises(probe.ProbeFailure):
                probe.mcp(self.root, self.root / 'data', self.old, {'action': 'status'})

    def test_compiled_negative_probe_requires_explicit_tool_error(self):
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child', side_effect=self.mcp_reply(reject=True)):
            self.assertTrue(probe.mcp(self.root, self.root / 'data', self.old, {'action': 'prepare'}, reject=True)['rejected'])
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe.helpers, 'run_child', side_effect=self.mcp_reply()), self.assertRaisesRegex(probe.ProbeFailure, 'unsafe_package_accepted'):
            probe.mcp(self.root, self.root / 'data', self.old, {'action': 'prepare'}, reject=True)

    def test_negative_packages_keep_payload_and_change_only_authentication(self):
        package = self.root / 'signed-fixture.zip'
        manifest = {'summary': 'Original synthetic summary'}
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('update-manifest.json', json.dumps(manifest))
            archive.writestr('update-signature.json', '{"key_id":"fixture","signature":"not-a-real-signature"}')
            archive.writestr('payload/CareerRoom.exe', b'Never execute fixture')
        before = probe.digest(package)
        unsigned, tampered = probe.negatives(package, self.root)
        with zipfile.ZipFile(unsigned) as archive:
            self.assertNotIn('update-signature.json', archive.namelist())
            self.assertEqual(archive.read('payload/CareerRoom.exe'), b'Never execute fixture')
        with zipfile.ZipFile(tampered) as archive:
            self.assertNotEqual(json.loads(archive.read('update-manifest.json')), manifest)
            self.assertEqual(archive.read('payload/CareerRoom.exe'), b'Never execute fixture')
        self.assertEqual(probe.digest(package), before)

    def test_fingerprint_excludes_only_runtime_observation_but_detects_unrelated_setting_change(self):
        data, files = probe.seed(self.root / 'fixture')
        before = probe.user_fingerprint(data)
        with closing(Store(data, recover=False)) as store:
            store.put('settings', {'id': 'codex_connection', 'runtime': self.old})
        self.assertEqual(probe.user_fingerprint(data), before)
        probe.preserved_files(files)
        with closing(Store(data, recover=False)) as store:
            store.put('settings', {'id': 'probe_unrelated', 'value': 'accidental change'})
        self.assertNotEqual(probe.user_fingerprint(data), before)
        original = next(path for path in files if path.name == 'original.txt')
        original.write_bytes(b'changed')
        with self.assertRaises(probe.ProbeFailure):
            probe.preserved_files(files)

    def test_repository_binding_uses_actual_manager_cache_key_and_no_trusted_index(self):
        from updates import UpdateManager
        data, _ = probe.seed(self.root / 'repository-fixture')
        keys_before = dict(release_info.TRUSTED_UPDATE_KEYS)
        manager = UpdateManager(data, install_root=self.root / 'native', kind='app')
        def compiled_check(target, actual_data, expected, arguments):
            self.assertEqual(actual_data, data)
            self.assertEqual(arguments, {'action': 'check'})
            cached = manager.cached_feed()
            self.assertFalse(manager.trust_file.exists())
            self.assertIsNone(cached['available'])
            return {'feed_error_code': cached['error_code'], 'available': None, 'online_available': False}
        with patch.object(probe, 'mcp', side_effect=compiled_check):
            result = probe.repository_binding(self.root, data, self.old)
        self.assertTrue(result['compiled_repository_cache_binding_verified'])
        self.assertFalse(result['trusted_index_injected'])
        self.assertEqual(release_info.TRUSTED_UPDATE_KEYS, keys_before)
        with patch.object(probe, 'mcp', return_value={'feed_error_code': 'different_repo', 'available': None,
                                                    'online_available': False}), self.assertRaises(probe.ProbeFailure):
            probe.repository_binding(self.root, data, self.old)

    def test_source_checkpoints_use_production_pins_and_cannot_claim_compiled_trust(self):
        # Exercise probe checkpoint assertions against real temporary directories;
        # the updater itself is simulated in this source contract test.
        from updates import UpdateManager, write_json, db_fingerprint
        baseline = self.root / 'baseline/CareerRoom.app'
        baseline.mkdir(parents=True)
        (baseline / 'code').write_bytes(b'old synthetic code')
        write_json(baseline / 'CAREERROOM_RELEASE.json', self.old)
        expected = {'code': probe.hashlib.sha256(b'new synthetic code').hexdigest(),
                    'CAREERROOM_RELEASE.json': probe.hashlib.sha256(json.dumps(self.new, sort_keys=True).encode()).hexdigest()}
        # The production function must never pass a test keys/feed override.
        constructions = []
        def manager(data, **kwargs):
            self.assertNotIn('keys', kwargs)
            self.assertNotIn('feed', kwargs)
            instance = UpdateManager(data, **kwargs)
            constructions.append(instance)
            return instance
        def prepare_fixture(instance, package):
            import uuid
            transaction = uuid.uuid4().hex
            work = instance.root / 'transactions' / transaction
            work.mkdir(parents=True)
            manifest = dict(self.new, files={})
            journal = {'id': transaction, 'status': 'verified', 'work': str(work), 'target': str(instance.target),
                       'kind': 'app', 'project': None, 'data_schema': 1, 'manifest': manifest,
                       'installed': dict(self.old), 'package_sha256': 'fixture', 'preserved_files': []}
            (work / 'package.zip').write_bytes(b'placeholder')
            instance.save(journal)
            return instance.status()
        def apply_fixture(instance, transaction, timeout, checkpoint):
            # A bounded source-state simulation exercises the probe's checkpoint
            # assertions; it is deliberately not a native update test.
            journal = instance.current()
            before = db_fingerprint(instance.data)
            previous = Path(journal['work']) / 'previous'
            checkpoint('backed_up')
            instance.target.rename(previous)
            try:
                checkpoint('old_moved')
                instance.target.mkdir()
                (instance.target / 'code').write_bytes(b'new synthetic code')
                (instance.target / 'CAREERROOM_RELEASE.json').write_bytes(json.dumps(self.new, sort_keys=True).encode())
                checkpoint('new_moved')
            except probe.helpers.InterruptedBetweenRenames:
                instance.save(journal, status='applying', before_fingerprint=before)
                raise
            except ValueError:
                probe.shutil.rmtree(instance.target)
                previous.rename(instance.target)
                instance.save(journal, status='rolled_back')
            return instance.status()
        def recover(command, **kwargs):
            instance = constructions[0]
            journal = instance.current()
            previous = Path(journal['work']) / 'previous'
            previous.rename(instance.target)
            instance.save(journal, status='rolled_back')
            self.assertIn('--recover', command)
            self.assertIn('--update-runner', command)
        report = {'scenarios': [{'name': name, 'status': 'not_run'} for name in probe.SCENARIOS]}
        with patch('updates.UpdateManager', side_effect=manager), \
                patch.object(UpdateManager, 'prepare', prepare_fixture), \
                patch.object(UpdateManager, 'apply_pending', apply_fixture), \
                patch.object(probe.helpers, 'run_child', side_effect=recover):
            probe.source_checkpoints(self.root / 'checkpoints', baseline, self.root / 'unused.zip', expected, report)
        completed = [item for item in report['scenarios'] if item['status'] == 'passed']
        self.assertEqual(len(completed), 2)
        self.assertTrue(all(item['source_only'] and not item['compiled_trust_proven'] for item in completed))
        for item in completed:
            self.assertEqual(item['catalog_preservation']['reader'], 'repository_source')
            self.assertFalse(item['catalog_preservation']['compiled_mcp_proven'])
            self.assertTrue(item['catalog_preservation']['latest_correction_used'])
            self.assertTrue(item['catalog_preservation']['application_exclusion_honored'])

    def test_file_replacement_pass_cannot_hide_a_failed_new_mcp_catalog_read(self):
        # The real probe's sequencing and preservation assertions run against
        # temporary files/DB; native execution/signature verification are mocks.
        args = self.args()
        root = self.root / 'flow'
        root.mkdir()
        payload = {'Contents/MacOS/CareerRoom': b'new synthetic executable',
                   'CAREERROOM_RELEASE.json': json.dumps(self.new).encode()}
        manifest = dict(self.new, min_updater=self.new['updater_version'],
                        files={name: {'sha256': probe.hashlib.sha256(raw).hexdigest()} for name, raw in payload.items()})
        manifest.pop('updater_version')  # Package contract uses min_updater.
        state = {}
        class Manager:
            def __init__(instance, data, project, *, install_root, kind):
                instance.data, instance.target = data, install_root
                state['manager'] = instance
            def current(instance):
                return state.get('journal')
        def initialize(command, **kwargs):
            project = Path(command[command.index('--refresh-project') + 1])
            for name, raw in {'AGENTS.md': b'initial', '지원서_작업규칙.md': b'initial',
                              '.codex/config.toml': b'# initial', '.codex/hooks.json': b'{}',
                              '.agents/skills/career-room/SKILL.md': b'initial'}.items():
                path = project / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
            Path(command[command.index('--self-test-output') + 1]).write_bytes(b'{}')
        def protocol(target, data, expected, arguments, *, reject=False, catalog=False):
            if reject:
                self.assertFalse(catalog)
                return {'rejected': True}
            if arguments['action'] == 'prepare':
                work = root / 'transaction'
                state['journal'] = {'id': '7' * 32, 'status': 'verified', 'work': str(work),
                    'runner_command': [str(work / 'recovery-runner/Contents/MacOS/CareerRoom'), '--update-runner']}
                return {'status': 'verified', 'transaction': {'id': '7' * 32}}
            if arguments['action'] == 'apply':
                state['journal']['status'] = 'waiting_for_idle'
                return {'status': 'waiting_for_idle'}
            self.assertEqual(expected['version'], self.new['version'])
            self.assertTrue(catalog)
            raise probe.ProbeFailure('catalog_latest_correction_not_used')
        def apply(instance):
            journal = state['journal']
            previous = Path(journal['work']) / 'previous'
            previous.parent.mkdir(parents=True)
            probe.shutil.copytree(instance.target, previous)
            for name, raw in payload.items():
                (instance.target / name).write_bytes(raw)
            journal.update(status='partial', preserved_files=['synthetic custom file'])
            return journal
        def source_checks(root, baseline, package, expected_new, report):
            for item in report['scenarios']:
                if item['name'].startswith('source_'):
                    item.update(status='passed', source_only=True, compiled_trust_proven=False)
        report = {'scenarios': [{'name': name, 'status': 'not_run'} for name in probe.SCENARIOS]}
        with patch.object(probe.sys, 'platform', 'darwin'), \
                patch('updates.verify_package', return_value=manifest), patch('updates.UpdateManager', Manager), \
                patch.object(probe, 'native_self_test', return_value={'frozen': True}), \
                patch.object(probe.helpers, 'run_child', side_effect=initialize), \
                patch.object(probe, 'repository_binding', return_value={}), \
                patch.object(probe, 'negatives', return_value=[root / 'unsigned.zip', root / 'tampered.zip']), \
                patch.object(probe, 'source_checkpoints', side_effect=source_checks), \
                patch.object(probe, 'wait_for_update', side_effect=apply), \
                patch.object(probe, 'mcp', side_effect=protocol), \
                self.assertRaisesRegex(probe.ProbeFailure, 'catalog_latest_correction_not_used'):
            probe.exercise(args, root, report)
        scenarios = {item['name']: item for item in report['scenarios']}
        replaced = scenarios['compiled_external_native_apply']
        self.assertEqual(replaced['status'], 'passed')
        self.assertFalse(replaced['mcp_version_verified_claimed'])
        self.assertEqual(replaced['catalog_preservation']['reader'], 'repository_source')
        self.assertEqual(scenarios['compiled_fresh_mcp_and_preservation']['status'], 'failed')
        # This also ran the existing custom skill/rules/config/legacy byte checks.
        self.assertTrue(replaced['custom_files_preserved'])

    def test_missing_future_update_is_failed_never_a_passed_skip(self):
        args = self.args()
        args.update_package.unlink()
        with patch.object(probe, 'exercise') as exercise:
            report, code = probe.run_probe(args)
        self.assertEqual(code, 1)
        self.assertFalse(report['ok'])
        self.assertEqual(report['error']['code'], 'missing_or_invalid_required_package')
        exercise.assert_not_called()

    def test_source_signature_or_future_version_rejection_happens_before_any_compiled_work(self):
        args = self.args()
        report = {'scenarios': [{'name': name, 'status': 'not_run'} for name in probe.SCENARIOS]}
        with patch.object(probe, 'extract_install', return_value=(self.root, self.old)), \
                patch('updates.verify_package', side_effect=ValueError('Synthetic same-version package rejected')), \
                patch.object(probe, 'native_self_test') as native:
            with self.assertRaises(ValueError):
                probe.exercise(args, self.root, report)
        native.assert_not_called()
        self.assertTrue(all(item['status'] == 'not_run' for item in report['scenarios']))

    def test_non_native_host_is_unsupported_without_executing(self):
        args = self.args()
        with patch.object(probe.sys, 'platform', 'linux'), patch.object(probe, 'exercise') as exercise:
            report, code = probe.run_probe(args)
        self.assertEqual(code, 2)
        self.assertFalse(report['ok'])
        exercise.assert_not_called()

    def test_source_only_checks_or_noop_exercise_cannot_mark_probe_passed(self):
        args = self.args()
        def source_only(args, root, report):
            for item in report['scenarios']:
                if item['name'].startswith('source_'):
                    item['status'] = 'passed'
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe, 'exercise', side_effect=source_only):
            report, code = probe.run_probe(args)
        self.assertEqual(code, 1)
        self.assertEqual(report['error']['code'], 'incomplete_native_probe')
        self.assertTrue(report['temporary_workspace_cleaned'])

    def test_child_error_report_is_redacted_and_workspace_cleaned(self):
        args = self.args()
        used = []
        def fail(args, root, report):
            used.append(root)
            raise ValueError('Synthetic secret child stdout and local path must not leak')
        with patch.object(probe.sys, 'platform', 'darwin'), patch.object(probe, 'exercise', side_effect=fail):
            report, code = probe.run_probe(args)
        self.assertEqual(code, 1)
        self.assertEqual(report['error'], {'code': 'probe_exception', 'exception_type': 'ValueError'})
        self.assertNotIn('must not leak', json.dumps(report))
        self.assertTrue(report['temporary_workspace_cleaned'])
        self.assertFalse(used[0].exists())

    def test_wait_does_not_claim_success_for_rollback_and_timeout_is_explicit(self):
        class Manager:
            def current(self): return {'status': 'rolled_back'}
            def locked(self): return nullcontext()
        self.assertEqual(probe.wait_for_update(Manager())['status'], 'rolled_back')
        with self.assertRaisesRegex(probe.ProbeFailure, 'external_native_updater_timeout'):
            probe.wait_for_update(Manager(), timeout=0)

    def test_terminal_journal_waits_until_runner_cleanup_releases_real_update_lock(self):
        from update_guard import file_lock
        lock = self.root / 'runner.lock'
        runner = ExitStack()
        self.addCleanup(runner.close)
        runner.enter_context(file_lock(lock))
        state = {'status': 'partial', 'maintenance_active': True}
        manager = SimpleNamespace(current=lambda: dict(state), locked=lambda: file_lock(lock))
        def finish_cleanup(delay):
            state['maintenance_active'] = False
            runner.close()
        with patch.object(probe.time, 'sleep', side_effect=finish_cleanup) as sleep:
            journal = probe.wait_for_update(manager)
        sleep.assert_called_once_with(.1)
        self.assertFalse(journal['maintenance_active'])
        self.assertEqual(journal['status'], 'partial')

    def test_terminal_journal_with_busy_runner_has_bounded_timeout(self):
        from update_guard import UpdateBusy
        manager = unittest.mock.Mock()
        manager.current.return_value = {'status': 'partial'}
        manager.locked.side_effect = UpdateBusy('Synthetic runner still finishing')
        with patch.object(probe.time, 'monotonic', side_effect=[0, 0, 2]), patch.object(probe.time, 'sleep'):
            with self.assertRaisesRegex(probe.ProbeFailure, '^external_native_updater_timeout$'):
                probe.wait_for_update(manager, timeout=1)

    def test_journal_is_rechecked_after_acquiring_idle_lock(self):
        manager = unittest.mock.Mock()
        manager.current.side_effect = [{'status': 'partial'}, {'status': 'generating'},
                                       {'status': 'partial'}, {'status': 'partial', 'revision': 2}]
        manager.locked.side_effect = nullcontext
        with patch.object(probe.time, 'sleep') as sleep:
            self.assertEqual(probe.wait_for_update(manager), {'status': 'partial', 'revision': 2})
        sleep.assert_called_once_with(.1)
        self.assertEqual(manager.current.call_count, 4)

    def test_cli_exact_arguments_new_report_only_and_safe_failure(self):
        args = self.args()
        args.update_package.unlink()
        command = ['--installed-zip', str(args.installed_zip), '--update-package', str(args.update_package), '--report', str(args.report)]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(probe.main(command), 1)
        original = args.report.read_bytes()
        self.assertEqual(json.loads(original)['status'], 'failed')
        with self.assertRaisesRegex(probe.ProbeFailure, 'report_already_exists'):
            probe.main(command)
        self.assertEqual(args.report.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
