"""Packaging invariants; no PyInstaller build or GUI required."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SPEC = importlib.util.spec_from_file_location('career_release', Path(__file__).resolve().parents[1] / 'build_release.py')
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def fixture(self):
        project = self.root / 'project'
        project.mkdir()
        for relative in release.SOURCE_FILES + release.STATIC_FILES + release.SKILL_FILES + release.LEGAL_FILES:
            target = project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('public source', encoding='utf-8')
        return project

    def test_stage_copies_exact_allowlist_not_private_or_unreviewed_assets(self):
        project = self.fixture()
        for relative in ('.data/profile.sqlite', 'evidence/person.md', 'auth.json', 'testpersonal.json',
                         'logs/session.log', 'synthetic-data/profile.json', 'run_demo.py', 'static/private.json', 'static/secret.txt', 'unreviewed.py'):
            path = project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('PRIVATE SENTINEL', encoding='utf-8')
        stage = self.root / 'stage'
        release.stage_sources(project, stage)
        self.assertEqual({p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file()},
                         set(release.SOURCE_FILES + release.STATIC_FILES + release.SKILL_FILES + release.SKILL_RUNTIME_DATA_FILES + release.SKILL_LEGAL_DATA_FILES + release.SKILL_GENERATED_DATA_FILES))
        self.assertFalse(any('PRIVATE SENTINEL' in p.read_text() for p in stage.rglob('*') if p.is_file()))

    def test_real_entrypoint_dependencies_are_all_in_the_native_stage(self):
        stage = self.root / 'real-stage'
        release.stage_sources(release.PROJECT, stage)
        self.assertTrue((stage / 'static/experience-catalog.js').is_file())
        self.assertTrue((stage / 'static/experience-catalog.css').is_file())

    def test_entrypoint_reference_cannot_silently_escape_the_static_allowlist(self):
        project = self.fixture()
        (project / 'static/index.html').write_text('<script src="/missing-panel.js?v=1"></script>', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Static entrypoint asset is not packaged'):
            release.stage_sources(project, self.root / 'incomplete-stage')

    def test_native_sources_required_and_missing_module_fails_closed(self):
        self.assertTrue({'interviews.py', 'career.py', 'reader_review.py', 'materials.py',
                         'experience_catalog.py'} <= set(release.SOURCE_FILES))
        arguments = release.native_dependency_arguments()
        self.assertIn(('--hidden-import', 'experience_catalog'), list(zip(arguments, arguments[1:])))
        project = self.fixture()
        (project / 'career.py').unlink()
        with self.assertRaisesRegex(ValueError, 'career.py'):
            release.stage_sources(project, self.root / 'stage')

    def test_missing_skill_asset_fails_before_build(self):
        project=self.fixture()
        (project/'skills/career-room/SKILL.md').unlink()
        with self.assertRaisesRegex(ValueError,'SKILL.md'):
            release.stage_sources(project,self.root/'stage')

    def test_native_stage_generates_only_reviewed_runtime_copies(self):
        project = self.fixture()
        private = project / 'skills/career-room/scripts/runtime'
        private.mkdir()
        (private / 'personal.db').write_bytes(b'PRIVATE SENTINEL')
        (private / 'store.py').write_text('UNREVIEWED COPY')
        stage = self.root / 'stage'
        release.stage_sources(project, stage)
        for name in release.SKILL_RUNTIME_FILES:
            self.assertEqual((stage / 'skills/career-room/scripts/runtime' / name).read_bytes(),
                             (project / name).read_bytes())
        self.assertFalse((stage / 'skills/career-room/scripts/runtime/personal.db').exists())
        self.assertEqual((private / 'store.py').read_text(), 'UNREVIEWED COPY')

    def test_native_add_data_uses_individual_files_not_recursive_directories(self):
        project = self.fixture()
        stage = self.root / 'stage'
        release.stage_sources(project, stage)
        args = release.native_data_arguments(stage)
        expected = release.STATIC_FILES + release.SKILL_FILES + release.SKILL_RUNTIME_DATA_FILES + release.SKILL_LEGAL_DATA_FILES + release.SKILL_GENERATED_DATA_FILES
        self.assertEqual(len(args), 2 * len(expected))
        for flag, value, relative in zip(args[::2], args[1::2], expected):
            self.assertEqual(flag, '--add-data')
            path, destination = value.rsplit(os.pathsep, 1)
            self.assertEqual(Path(path), stage / relative)
            self.assertTrue(Path(path).is_file())
            self.assertEqual(destination, Path(relative).parent.as_posix())
        self.assertTrue(any('scripts/runtime/materials.py' in arg.replace('\\', '/') for arg in args))
        self.assertTrue(any('scripts/runtime/experience_catalog.py' in arg.replace('\\', '/') for arg in args))

    def test_native_preserves_only_the_interpreters_explicit_ssl_asset(self):
        standard = self.root / 'stdlib'
        standard.mkdir()
        ssl_source = standard / 'ssl.py'
        ssl_source.write_text('# fixture interpreter')
        with patch.object(release.ssl, '__file__', str(ssl_source)):
            self.assertEqual(release.native_interpreter_data_arguments(), [])
            certificate = standard / 'codex-rejected-cas.pem'
            certificate.write_text('PUBLIC CERTIFICATE FIXTURE')
            (standard / 'private-user-file.txt').write_text('NEVER BUNDLE')
            self.assertEqual(release.native_interpreter_data_arguments(),
                             ['--add-data', f'{certificate}{os.pathsep}.'])

    def test_helper_and_each_runtime_module_are_required(self):
        for index, relative in enumerate(('skills/career-room/scripts/career_room.py', *release.SKILL_RUNTIME_FILES)):
            project = self.fixture() if index == 0 else project
            source = project / relative
            original = source.read_bytes()
            source.unlink()
            with self.subTest(file=relative), self.assertRaisesRegex(ValueError, relative):
                release.stage_sources(project, self.root / f'stage-{index}')
            source.write_bytes(original)

    def test_start_explains_optional_web_and_distinct_python_requirements(self):
        self.assertIn('v' + release.VERSION, release.START)
        self.assertIn('선택적 보조 화면', release.START)
        self.assertIn('네이티브 앱 배포본은 Python 설치가 필요하지 않습니다', release.START)
        self.assertIn('Python 3.11 이상', release.START)
        self.assertIn('shared', release.START)
        self.assertIn('personal', release.START)
        self.assertIn('백업', release.START)
        self.assertIn('사실 확정이나 AI 분석 완료를 뜻하지 않습니다', release.START)

    def test_native_runtime_gate_excludes_stale_mac_and_preserves_windows_route(self):
        fresh = {'python': '3.12.14', 'openssl': 'OpenSSL 3.5.8 25 Aug 2026'}
        release.validate_native_runtime(fresh, 'Darwin')
        release.validate_native_runtime({'python': '3.14.8', 'openssl': 'OpenSSL 3.5.8'}, 'Windows')
        for stale in ({'python': '3.12.3', 'openssl': fresh['openssl']},
                      {'python': fresh['python'], 'openssl': 'OpenSSL 3.0.13'}):
            with self.subTest(runtime=stale), self.assertRaisesRegex(ValueError, 'old runtime excluded'):
                release.validate_native_runtime(stale, 'Darwin')

    def runtime_notice_fixture(self):
        directory = self.root / 'runtime-notices'
        directory.mkdir()
        name = 'CPYTHON-3.12.14-NOTICES.txt'
        raw = b'Exact release included software notices\n'
        (directory / name).write_bytes(raw)
        digest = release.hashlib.sha256(raw).hexdigest()
        (directory / 'SOURCES.json').write_text(json.dumps({name: {'source':
            'https://raw.githubusercontent.com/python/cpython/v3.12.14/Doc/license.rst', 'sha256': digest}}))
        prefix = self.root / 'python'
        prefix.mkdir()
        (prefix / 'LICENSE.txt').write_text('Installed interpreter license\n')
        return directory, prefix, name, digest

    def test_actual_mac_runtime_notices_replace_old_python_and_tk_labels(self):
        directory, prefix, name, digest = self.runtime_notice_fixture()
        runtime = {'python': '3.12.14', 'openssl': 'OpenSSL 3.5.8', 'sqlite': '3.50.0', 'tcl': '9.0', 'tk': '9.0'}
        with patch.object(release.sys, 'base_prefix', str(prefix)), patch.dict(release.CPYTHON_NOTICE_HASHES, {'3.12.14': digest}):
            notices = release.collect_runtime_notices(runtime, directory)
        self.assertTrue({name, 'TCL-9.0.txt', 'TK-9.0.txt', 'PYTHON-3.12.14-INSTALLED-LICENSE.txt'} <= set(notices))
        self.assertFalse({'licenses/CPYTHON-3.14-NOTICES.txt', 'licenses/TCL-8.6.txt', 'licenses/TK-8.6.txt', 'licenses/ZSTD.txt'} & set(notices))
        self.assertIn('core-9-0-branch', notices['TK-9.0.txt']['source'])
        text = release.license_text(runtime, notices)
        self.assertIn('CPYTHON-3.12.14-NOTICES.txt', text)
        self.assertIn('TCL-9.0.txt', text)
        self.assertIn('"python": "3.12.14"', text)

    def test_runtime_notices_fail_closed_on_missing_or_wrong_provenance(self):
        runtime = {'python': '3.12.14', 'tcl': '9.0', 'tk': '9.0'}
        with self.assertRaisesRegex(ValueError, 'Missing exact CPython'):
            release.collect_runtime_notices(runtime)
        directory, prefix, name, digest = self.runtime_notice_fixture()
        (directory / name).write_bytes(b'changed notice')
        with patch.object(release.sys, 'base_prefix', str(prefix)), patch.dict(release.CPYTHON_NOTICE_HASHES, {'3.12.14': digest}):
            with self.assertRaisesRegex(ValueError, 'provenance/hash mismatch'):
                release.collect_runtime_notices(runtime, directory)

    def test_windows_runtime_notices_use_reviewed_exact_python_and_tk(self):
        runtime = {'python': '3.14.8', 'tcl': '8.6', 'tk': '8.6'}
        prefix = self.root / 'python'
        prefix.mkdir()
        (prefix / 'LICENSE.txt').write_text('Installed interpreter license\n')
        with patch.object(release.sys, 'base_prefix', str(prefix)):
            notices = release.collect_runtime_notices(runtime)
        self.assertIn('CPYTHON-3.14.8-NOTICES.txt', notices)
        self.assertIn('TCL-8.6.txt', notices)
        self.assertIn('licenses/ZSTD.txt', notices)

    def test_windows_bootloader_preserves_stdio_for_native_mcp(self):
        self.assertEqual(release.executable_mode('Windows'), '--console')
        self.assertEqual(release.executable_mode('Darwin'), '--windowed')

    def mac_spec_fixture(self):
        return ("coll = COLLECT('native payload', name='CareerRoom', strip=False, upx=True)\n"
                "app = BUNDLE(coll, name='CareerRoom.app', icon=None, bundle_identifier='CareerRoom')\n")

    def test_mac_spec_sets_current_and_next_release_versions_before_bundle_creation(self):
        original = ast.parse(self.mac_spec_fixture())
        for version, sequence in ((release.release_info.VERSION, release.release_info.RELEASE_SEQUENCE),
                                  ('0.12.3', 12003)):
            with self.subTest(version=version), patch.object(release.release_info, 'VERSION', version), \
                    patch.object(release.release_info, 'RELEASE_SEQUENCE', sequence):
                source = release.macos_bundle_spec(self.mac_spec_fixture())
            # Execute only this synthetic spec with stand-in constructors. The
            # settings must reach BUNDLE at creation, before any signing occurs.
            payload = object()
            observed = []
            def bundle(coll, **kwargs):
                self.assertIs(coll, payload)
                observed.append(kwargs)
            namespace = {'COLLECT': lambda *args, **kwargs: payload, 'BUNDLE': bundle}
            exec(compile(source, '<synthetic-release-spec>', 'exec'), namespace)
            self.assertEqual(observed, [{'name': 'CareerRoom.app', 'icon': None, 'bundle_identifier': 'CareerRoom',
                                        'info_plist': {'CFBundleShortVersionString': version,
                                                       'CFBundleVersion': str(sequence)}}])
            amended = ast.parse(source)
            call = amended.body[-1].value
            call.keywords = [keyword for keyword in call.keywords if keyword.arg != 'info_plist']
            self.assertEqual(ast.dump(amended), ast.dump(original))

    def test_mac_spec_rejects_missing_ambiguous_or_preconfigured_bundle(self):
        for source in ("coll = COLLECT('native payload')\n",
                       self.mac_spec_fixture() + "other = BUNDLE(coll, name='Other.app')\n",
                       "app = BUNDLE(coll, info_plist={'CFBundleVersion': 'stale'})\n"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, 'Expected one generated BUNDLE'):
                release.macos_bundle_spec(source)

    def test_mac_packager_builds_modified_spec_with_native_options_preserved(self):
        stage = self.root / 'source'
        stage.mkdir()
        env = {'PYINSTALLER_CONFIG_DIR': str(self.root / 'config')}
        spec = self.root / 'spec' / 'CareerRoom.spec'
        commands = []
        def run(command, **kwargs):
            commands.append(command)
            self.assertEqual(kwargs, {'cwd': stage, 'env': env, 'check': True})
            if len(commands) == 1:
                self.assertEqual(command[1:3], ['-m', 'PyInstaller.utils.cliutils.makespec'])
                self.assertIn('--windowed', command)
                self.assertEqual(command[command.index('--target-architecture') + 1], 'arm64')
                self.assertEqual(command[command.index('--osx-bundle-identifier') + 1], 'CareerRoom')
                for option in release.native_data_arguments(stage) + release.native_dependency_arguments():
                    self.assertIn(option, command)
                self.assertEqual(command[-1], str(stage / 'launcher.py'))
                self.assertNotIn('--distpath', command)
                spec.parent.mkdir()
                spec.write_text(self.mac_spec_fixture(), encoding='utf-8')
            else:
                self.assertEqual(command, [release.sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
                                           '--distpath', str(self.root / 'dist'), '--workpath', str(self.root / 'work'),
                                           str(spec)])
                tree = ast.parse(spec.read_text(encoding='utf-8'))
                info = next(keyword.value for keyword in tree.body[-1].value.keywords if keyword.arg == 'info_plist')
                self.assertEqual(ast.literal_eval(info), {'CFBundleShortVersionString': '0.12.3',
                                                          'CFBundleVersion': '12003'})
            return subprocess.CompletedProcess(command, 0)
        with patch.object(release.platform, 'machine', return_value='aarch64'), \
                patch.object(release.release_info, 'VERSION', '0.12.3'), \
                patch.object(release.release_info, 'RELEASE_SEQUENCE', 12003), \
                patch.object(release.subprocess, 'run', side_effect=run):
            release.build_native(stage, self.root, 'Darwin', env)
        self.assertEqual(len(commands), 2)

    def test_mac_packager_rejects_unexpected_spec_before_native_build(self):
        spec = self.root / 'spec' / 'CareerRoom.spec'
        def generate(command, **kwargs):
            spec.parent.mkdir()
            spec.write_text("coll = COLLECT('native payload')\n", encoding='utf-8')
            return subprocess.CompletedProcess(command, 0)
        with patch.object(release.subprocess, 'run', side_effect=generate) as run:
            with self.assertRaisesRegex(ValueError, 'Expected one generated BUNDLE'):
                release.build_native(self.root / 'source', self.root, 'Darwin', {})
        self.assertEqual(run.call_count, 1)
        self.assertEqual(spec.read_text(encoding='utf-8'), "coll = COLLECT('native payload')\n")

    def test_windows_packager_keeps_direct_console_build_without_a_mac_spec(self):
        stage = self.root / 'source'
        with patch.object(release.subprocess, 'run') as run:
            release.build_native(stage, self.root, 'Windows', {})
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command[1:3], ['-m', 'PyInstaller'])
        self.assertIn('--console', command)
        self.assertIn('--onedir', command)
        self.assertNotIn('--windowed', command)
        self.assertNotIn('--target-architecture', command)
        self.assertNotIn('--osx-bundle-identifier', command)
        self.assertEqual(command[-1], str(stage / 'launcher.py'))
        self.assertFalse((self.root / 'spec').exists())

    def test_windows_distribution_uses_installed_microsoft_runtime(self):
        product = self.root / 'CareerRoom'
        internal = product / '_internal'
        internal.mkdir(parents=True)
        for name in ('VCRUNTIME140.dll', 'VCRUNTIME140_1.dll', 'MSVCP140.dll', 'python312.dll', 'sqlite3.dll'):
            (internal / name).write_bytes(b'runtime')
        removed = release.omit_microsoft_runtime(product)
        self.assertEqual(set(removed), {'VCRUNTIME140.dll', 'VCRUNTIME140_1.dll', 'MSVCP140.dll'})
        self.assertTrue((internal / 'python312.dll').is_file())
        self.assertTrue((internal / 'sqlite3.dll').is_file())
        self.assertTrue(release.forbidden_path('CareerRoom/_internal/VCRUNTIME140.dll'))

    def test_stage_rejects_symlink_even_to_an_allowlisted_file(self):
        project = self.fixture()
        (project / 'launcher.py').unlink()
        try:
            (project / 'launcher.py').symlink_to(project / 'server.py')
        except OSError:
            self.skipTest('Symlinks unavailable on this host')
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            release.stage_sources(project, self.root / 'stage')

    def test_stage_rejects_symlink_directory(self):
        project = self.fixture()
        (project / 'static').rename(project / 'real-static')
        try:
            (project / 'static').symlink_to(project / 'real-static', target_is_directory=True)
        except OSError:
            self.skipTest('Symlinks unavailable on this host')
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            release.stage_sources(project, self.root / 'stage')

    def test_names_and_unsupported_platform(self):
        for system, arch, expected in [('Darwin', 'arm64', 'macos-arm64'), ('Darwin', 'x86_64', 'macos-x86_64'),
                                       ('Windows', 'AMD64', 'windows-x86_64'), ('Windows', 'ARM64', 'windows-arm64')]:
            self.assertEqual(release.release_name(system, arch), f'CareerRoom-{expected}.zip')
        with self.assertRaises(ValueError):
            release.release_name('Linux', 'x86_64')

    def test_private_members_rejected_but_sqlite_runtime_allowed(self):
        for member in ['CareerRoom/.data/x', 'CareerRoom/auth.json', 'CareerRoom/evidence/input.txt',
                       'CareerRoom/user.sqlite', 'CareerRoom/user.sqlite3-wal', 'CareerRoom/testpersonal.txt',
                       'CareerRoom/.codex/config.toml', 'CareerRoom/logs/session.log',
                       'CareerRoom/events.jsonl', 'CareerRoom/simulated-data/profile.json',
                       'CareerRoom/synthetic-profile.json', 'CareerRoom/run_demo.py', '../outside', '/absolute']:
            archive = self.root / 'bad.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr(member, 'private')
            with self.subTest(member=member), self.assertRaises(ValueError):
                release.audit_zip(archive)
        self.assertFalse(release.forbidden_path('CareerRoom/_internal/libsqlite3.dylib'))
        self.assertFalse(release.forbidden_path('CareerRoom/_internal/_sqlite3.pyd'))

    def test_archive_symlinks_cannot_escape_bundle(self):
        for target, safe in [('Versions/Current/Python', True), ('../../outside', False), ('/Users/Example/private', False)]:
            archive = self.root / 'links.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                info = zipfile.ZipInfo('CareerRoom.app/Python')
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                bundle.writestr(info, target)
            if safe:
                release.audit_zip(archive)
            else:
                with self.assertRaises(ValueError):
                    release.audit_zip(archive)

    def test_windows_zip_layout_and_private_state_rejection(self):
        product = self.root / 'CareerRoom'
        (product / '_internal').mkdir(parents=True)
        (product / 'CareerRoom.exe').write_bytes(b'exe')
        (product / '_internal/python.dll').write_bytes(b'runtime')
        archive = self.root / 'release.zip'
        release.make_archive(product, archive, 'Windows', 'licenses')
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(set(bundle.namelist()), {'CareerRoom/CareerRoom.exe', 'CareerRoom/_internal/python.dll',
                                                     'CareerRoom/' + release.RELEASE_FILE,
                                                     'CareerRoom/START.md', 'CareerRoom/THIRD_PARTY_LICENSES.txt',
                                                     *('CareerRoom/' + name for name in release.LEGAL_FILES)})
            self.assertEqual(json.loads(bundle.read('CareerRoom/' + release.RELEASE_FILE)), release.metadata('app'))
            self.assertEqual(bundle.read('CareerRoom/LICENSE'), (release.PROJECT / 'LICENSE').read_bytes())
        (product / 'profile.sqlite3').write_bytes(b'private')
        with self.assertRaises(ValueError):
            release.make_archive(product, self.root / 'unsafe.zip', 'Windows', '')
        self.assertFalse((self.root / 'unsafe.zip').exists())

    def test_missing_legal_notice_fails_before_creating_archive(self):
        product = self.root / 'CareerRoom'
        product.mkdir()
        (product / 'CareerRoom.exe').write_bytes(b'exe')
        for name in release.LEGAL_FILES:
            (self.root / name).write_text('legal text')
        (self.root / 'NOTICE').unlink()
        target = self.root / 'missing-notice.zip'
        with patch.object(release, 'PROJECT', self.root):
            with self.assertRaisesRegex(ValueError, 'NOTICE'):
                release.make_archive(product, target, 'Windows', 'runtime')
        self.assertFalse(target.exists())

    def test_smoke_preserves_user_paths_and_sanitizes_credentials(self):
        def run(command, **kwargs):
            self.assertEqual(command[1:3], ['--self-test', '--self-test-output'])
            self.assertEqual(command[3], str(self.root / 'smoke-work/self-test.json'))
            self.assertNotIn('OPENAI_API_KEY', kwargs['env'])
            for key in ('HOME', 'USERPROFILE', 'CODEX_HOME', 'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
                self.assertEqual(kwargs['env'].get(key), os.environ.get(key))
            self.assertNotIn('CAREER_SELF_TEST_OUTPUT', kwargs['env'])
            self.assertNotIn('CODEX_API_KEY', kwargs['env'])
            self.assertEqual(kwargs['cwd'], self.root / 'smoke-work')
            self.assertTrue(kwargs['capture_output'])
            return subprocess.CompletedProcess(command, 0, '{"ok": true}', '')
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'dummy-test-key', 'CODEX_API_KEY': 'dummy-test-key', 'CAREER_SELF_TEST_OUTPUT': 'unused-report'}), patch.object(release.subprocess, 'run', side_effect=run):
            self.assertEqual(release.smoke(Path('/fake/executable'), self.root), {'ok': True})

    def test_windowed_smoke_json_file(self):
        def run(command, **kwargs):
            Path(command[3]).write_text(json.dumps({'ok': True}))
            return subprocess.CompletedProcess(command, 0, '', '')
        with patch.object(release.subprocess, 'run', side_effect=run):
            self.assertEqual(release.smoke(Path('/fake/executable'), self.root), {'ok': True})

    def connector_replies(self):
        names = ['memory_search', 'memory_pending', 'career_list', 'career_application_save',
                 'career_submitted_version', 'career_interview_prepare', 'career_interview_save', 'career_practice', 'career_reader_review',
                 'career_writing_plan', 'career_content_review', 'career_writing_feedback',
                 'career_materials', 'career_backup']
        return [dict(id=1, result={'serverInfo': {'name': 'personal-brain'}}),
                dict(id=2, result={'tools': [{'name': name} for name in names]}),
                dict(id=3, result={'content': [{'type': 'text', 'text': '{"items": []}'}]}),
                dict(id=4, result={'content': [{'type': 'text', 'text': json.dumps({'documents': [], 'counts':
                    {'active': 0, 'shared': 0, 'personal': 0, 'superseded': 0}})}]})]

    def test_packaged_mcp_smoke_uses_empty_explicit_data_and_stdio(self):
        def run(command, **kwargs):
            self.assertEqual(command[1:4], ['--memory-connector', '--mcp', '--data-dir'])
            self.assertEqual(Path(command[4]), self.root / 'connector-work/data')
            self.assertNotIn('CODEX_API_KEY', kwargs['env'])
            requests = [json.loads(line) for line in kwargs['input'].splitlines()]
            self.assertEqual([request['method'] for request in requests],
                             ['initialize', 'tools/list', 'tools/call', 'tools/call'])
            self.assertEqual(requests[2]['params'],
                             {'name': 'career_list', 'arguments': {'kind': 'applications'}})
            self.assertEqual(requests[3]['params'],
                             {'name': 'career_materials', 'arguments': {'action': 'status'}})
            replies = self.connector_replies()
            return subprocess.CompletedProcess(command, 0, '\n'.join(json.dumps(r) for r in replies), '')
        with patch.dict(os.environ, {'CODEX_API_KEY': 'dummy-test-key'}), patch.object(release.subprocess, 'run', side_effect=run):
            self.assertEqual(release.smoke_connector(Path('/fake/executable'), self.root),
                             {'ok': True, 'tools': len(self.connector_replies()[1]['result']['tools'])})

    def test_packaged_mcp_smoke_requires_each_career_tool(self):
        for name in ('career_list', 'career_application_save', 'career_submitted_version',
                     'career_interview_prepare', 'career_interview_save', 'career_practice', 'career_reader_review', 'career_materials', 'career_backup'):
            replies = self.connector_replies()
            replies[1]['result']['tools'] = [tool for tool in replies[1]['result']['tools'] if tool['name'] != name]
            directory = self.root / name
            directory.mkdir()
            raw = '\n'.join(json.dumps(reply) for reply in replies)
            with patch.object(release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, raw, '')):
                with self.subTest(tool=name), self.assertRaisesRegex(ValueError, 'stdio MCP'):
                    release.smoke_connector(Path('/fake/executable'), directory)

    def test_packaged_mcp_smoke_rejects_missing_career_module_and_bad_list_results(self):
        failed_results = [
            {'isError': True, 'content': [{'type': 'text', 'text': "No module named 'career'"}]},
            {'content': [{'type': 'text', 'text': 'not-json'}]},
            {'content': [{'type': 'text', 'text': '{"items": [{"id": "unexpected-data"}]}'}]},
            {'content': [{'type': 'text', 'text': '[]'}]},
            {'content': []},
        ]
        for index, result in enumerate(failed_results):
            replies = self.connector_replies()
            replies[2]['result'] = result
            directory = self.root / str(index)
            directory.mkdir()
            raw = '\n'.join(json.dumps(reply) for reply in replies)
            with patch.object(release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, raw, '')):
                with self.subTest(result=result), self.assertRaisesRegex(ValueError, 'stdio MCP'):
                    release.smoke_connector(Path('/fake/executable'), directory)

    def test_packaged_mcp_smoke_rejects_missing_or_invalid_stdio(self):
        for index, value in enumerate(('', 'not-json', '{}\n{}',
                                      '{"id":1,"error":{"message":"failed"}}')):
            directory = self.root / str(index)
            directory.mkdir()
            with patch.object(release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, value, '')):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'stdio MCP'):
                    release.smoke_connector(Path('/fake/executable'), directory)

    def test_smoke_failure_is_not_a_pass(self):
        for index, value in enumerate(('', '{}', '[]', '{"ok": false}', 'not-json')):
            workspace = self.root / str(index)
            workspace.mkdir()
            with patch.object(release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, value, '')):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    release.smoke(Path('/fake/executable'), workspace)


if __name__ == '__main__':
    unittest.main()
