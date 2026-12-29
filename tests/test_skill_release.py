"""Standalone ZIP and native skill data: test real helpers outside the source checkout."""
import hashlib
import importlib.util
import json
from pathlib import Path
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('career_skill_release', PROJECT / 'build_skill.py')
skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(skill)
import build_release as release


class SkillReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-skill-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        for output, name in skill.SKILL_SOURCE_MAP.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('"""public module"""\n' if output.endswith('.py') else 'public document\n', encoding='utf-8')
        (self.source / 'LICENSE').write_text('Apache License Version 2.0\n')

    def test_exact_layout_manifest_hashes_and_no_recursive_private_data(self):
        self.assertEqual(skill.SKILL_SOURCE_MAP['scripts/runtime/experience_catalog.py'], 'experience_catalog.py')
        for name in ('.git/history', '.data/personal.db', 'evidence/private.txt', 'auth.json',
                     'logs/events.jsonl', 'output/old-candidate.zip', 'skills/career-room/private.md',
                     'skills/career-room/scripts/runtime/store.py', 'skills/career-room/scripts/runtime/personal.db'):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'PRIVATE SENTINEL')
        archive = self.root / skill.ARCHIVE_NAME
        result = skill.build(archive, project=self.source)
        self.assertEqual(result['version'], release.VERSION)
        self.assertEqual(result['status'], 'prepared_not_published')
        self.assertEqual(result['minimum_python'], '3.11')
        for key in ('history_included', 'runtime_data_included', 'gui_required', 'web_server_required'):
            self.assertFalse(result[key])
        self.assertEqual(result['zip_sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
        with zipfile.ZipFile(archive) as bundle:
            expected = set(skill.SKILL_SOURCE_MAP) | {'START.md', skill.MANIFEST_NAME, release.RELEASE_FILE}
            self.assertEqual(set(bundle.namelist()), {'career-room/' + name for name in expected})
            manifest = json.loads(bundle.read('career-room/' + skill.MANIFEST_NAME))
            self.assertEqual(set(manifest['files']), expected - {skill.MANIFEST_NAME})
            self.assertEqual(manifest['spdx_license'], 'Apache-2.0')
            self.assertEqual(json.loads(bundle.read('career-room/' + release.RELEASE_FILE)), release.metadata('skill'))
            for name, digest in manifest['files'].items():
                raw = bundle.read('career-room/' + name)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
                self.assertNotIn(b'PRIVATE SENTINEL', raw)
            for name in release.SKILL_RUNTIME_FILES:
                self.assertEqual(bundle.read('career-room/scripts/runtime/' + name), (self.source / name).read_bytes())
            self.assertNotIn('career-room/scripts/runtime/server.py', bundle.namelist())
            self.assertNotIn('career-room/scripts/runtime/launcher.py', bundle.namelist())
        self.assertIn('새 백업 형식은 /3', skill.START)
        self.assertIn('/1·/2·/3을 읽습니다', skill.START)

    def test_missing_helper_runtime_or_legal_notice_fails_before_output(self):
        for index, name in enumerate(skill.SKILL_SOURCE_MAP.values()):
            source = self.source / name
            raw = source.read_bytes()
            source.unlink()
            archive = self.root / f'missing-{index}.zip'
            with self.subTest(file=name), self.assertRaisesRegex(ValueError, 'Missing or empty skill source'):
                skill.build(archive, project=self.source)
            self.assertFalse(archive.exists())
            source.write_bytes(raw)

    def test_credentials_and_private_paths_in_runtime_or_skill_are_blocked(self):
        cases = [('store.py', 'key="sk-' + 'proj-' + 'x' * 48 + '"'),
                 ('materials.py', 'invalid = {"key": "sk-' + 'proj-' + 'x' * 48 + '"'),
                 ('workspace.py', 'path="/Users/' + 'private-person/Documents/file"'),
                 ('skills/career-room/scripts/career_room.py', 'key="gh' + 'p_' + 'X' * 36 + '"'),
                 ('skills/career-room/SKILL.md', '-----BEGIN ' + 'PRIVATE KEY-----')]
        for index, (name, text) in enumerate(cases):
            source = self.source / name
            original = source.read_bytes()
            source.write_text(text)
            archive = self.root / f'blocked-{index}.zip'
            with self.subTest(file=name), self.assertRaisesRegex(ValueError, 'privacy_findings') as caught:
                skill.build(archive, project=self.source)
            self.assertNotIn(text, str(caught.exception))
            self.assertFalse(archive.exists())
            source.write_bytes(original)

    def test_symlink_source_or_skill_directory_is_rejected(self):
        linked = self.source / 'store.py'
        linked.unlink()
        try:
            linked.symlink_to(self.source / 'workspace.py')
        except OSError:
            self.skipTest('Symlinks unavailable on this host')
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            skill.build(self.root / 'linked.zip', project=self.source)
        linked.unlink()
        linked.write_text('"""public module"""')
        directory = self.source / 'skills'
        directory.rename(self.source / 'real-skills')
        directory.symlink_to(self.source / 'real-skills', target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            skill.build(self.root / 'linked-directory.zip', project=self.source)
        self.assertFalse((self.root / 'linked.zip').exists())
        self.assertFalse((self.root / 'linked-directory.zip').exists())

    def test_gui_server_dependencies_are_rejected_before_output(self):
        for name in ('server', 'launcher', 'tkinter', 'webbrowser'):
            (self.source / 'materials.py').write_text(f'import {name}\n')
            archive = self.root / (name + '.zip')
            with self.subTest(module=name), self.assertRaisesRegex(ValueError, 'GUI/server dependency'):
                skill.build(archive, project=self.source)
            self.assertFalse(archive.exists())

    def test_existing_candidate_is_preserved_and_same_sources_are_reproducible(self):
        first = self.root / 'candidate-one.zip'
        skill.build(first, project=self.source)
        original = first.read_bytes()
        with self.assertRaises(FileExistsError):
            skill.build(first, project=self.source)
        self.assertEqual(first.read_bytes(), original)
        second = self.root / 'other' / skill.ARCHIVE_NAME
        result = skill.build(second.parent, project=self.source)
        self.assertEqual(Path(result['output']), second.resolve())
        self.assertEqual(first.read_bytes(), second.read_bytes())


class ExtractedSkillTests(unittest.TestCase):
    def setUp(self):
        missing = [name for name in skill.SKILL_SOURCE_MAP.values() if not (PROJECT / name).is_file()]
        if missing:
            self.skipTest('Parent backend/helper not integrated: ' + ', '.join(missing))
        self.temp = tempfile.TemporaryDirectory(prefix='career-extracted-skill-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cwd = self.root / 'unrelated-working-directory'
        self.cwd.mkdir()
        self.env = release.smoke_environment()
        self.env['PYTHONDONTWRITEBYTECODE'] = '1'

    def extracted_skill(self):
        source = self.root / 'reviewed-source'
        for name in skill.SKILL_SOURCE_MAP.values():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PROJECT / name, target)
        archive = self.root / skill.ARCHIVE_NAME
        skill.build(archive, project=source)
        installed = self.root / 'isolated-install'
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(installed)
        shutil.rmtree(source)  # No source checkout remains for a fallback import.
        return installed / 'career-room'

    def helper(self, root, *args, success=True):
        # An isolated Python process cannot see the checkout, use GUI modules or open sockets.
        harness = '''import importlib.abc, runpy, socket, ssl, sys
class NoGUI(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'server','launcher','tkinter','webbrowser'} or fullname == 'http.server':
            raise RuntimeError('GUI/server import forbidden: ' + fullname)
def no_socket(*args, **kwargs):
    raise RuntimeError('Network forbidden in skill helper test')
sys.meta_path.insert(0, NoGUI())
socket.socket = no_socket
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
'''
        result = subprocess.run([sys.executable, '-I', '-c', harness, str(root / 'scripts/career_room.py'), *map(str, args)],
                                cwd=self.cwd, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        return json.loads(result.stderr)

    def call(self, root, project, tool, payload, success=True):
        path = self.root / 'tool-input.json'
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        return self.helper(root, 'call', '--project', project, '--tool', tool, '--input', path, success=success)

    def test_extracted_setup_import_query_and_scope_without_gui_or_checkout(self):
        installed = self.extracted_skill()
        project = self.root / '커리어룸'
        setup = self.helper(installed, 'setup', '--project', project)
        self.assertTrue(setup['local_access_verified'])
        self.assertFalse(setup['mcp_connection_verified'])
        self.assertFalse(setup['trust_verified'])
        self.assertFalse(setup['workspace']['confirmed'])
        self.assertTrue((project / '.codex/config.toml').is_file())
        self.assertTrue((project / '.codex/hooks.json').is_file())
        local_skill = project / '.agents/skills/career-room'
        self.assertTrue((local_skill / 'scripts/career_room.py').is_file())
        shipped = set(json.loads((installed / skill.MANIFEST_NAME).read_text(encoding='utf-8'))['files'])
        for relative in shipped | {skill.MANIFEST_NAME}:
            self.assertEqual((local_skill / relative).read_bytes(), (installed / relative).read_bytes(), relative)
        for name in release.SKILL_RUNTIME_FILES:
            self.assertEqual((local_skill / 'scripts/runtime' / name).read_bytes(),
                             (installed / 'scripts/runtime' / name).read_bytes())
        tools = self.helper(local_skill, 'tools')['tools']
        self.assertTrue({'career_materials', 'career_context', 'memory_search', 'career_application_save',
                         'career_reader_review'} <= {tool['name'] for tool in tools})
        folder = self.root / 'selected-materials'
        folder.mkdir()
        shared_text, personal_text = 'SYNTHETIC_SHARED_EXPERIENCE 자료 정리', 'SYNTHETIC_PERSONAL_REFERENCE 개인 자료'
        (folder / 'shared.md').write_text(shared_text, encoding='utf-8')
        (folder / 'personal.md').write_text(personal_text, encoding='utf-8')
        scan = self.call(local_skill, project, 'career_materials', {'action': 'scan', 'folder': str(folder)})
        self.assertTrue({'shared.md', 'personal.md'} <= {row['path'] for row in scan['files']})
        shared = self.call(local_skill, project, 'career_materials',
                           {'action': 'import', 'scan_id': scan['scan_id'], 'paths': ['shared.md'], 'scope': 'shared'})
        personal = self.call(local_skill, project, 'career_materials',
                             {'action': 'import', 'scan_id': scan['scan_id'], 'paths': ['personal.md'], 'scope': 'personal'})
        self.assertEqual(shared['saved'], 1)
        self.assertEqual(personal['saved'], 1)
        self.assertIn('개인 보관용', personal['note'])
        self.assertIn('기본 근거에서 제외', personal['note'])
        status = self.call(local_skill, project, 'career_materials', {'action': 'status'})
        self.assertEqual(status['counts']['active'], 2)
        self.assertEqual(status['counts']['shared'], 1)
        self.assertEqual(status['counts']['personal'], 1)
        read = self.call(local_skill, project, 'career_materials',
                         {'action': 'read', 'document_id': shared['documents'][0]['id']})
        self.assertEqual(read['text'], shared_text)
        self.call(local_skill, project, 'career_materials',
                  {'action': 'read', 'document_id': personal['documents'][0]['id']}, success=False)
        private = self.call(local_skill, project, 'career_materials',
                            {'action': 'read', 'document_id': personal['documents'][0]['id'], 'include_personal': True})
        self.assertEqual(private['text'], personal_text)
        job = self.call(local_skill, project, 'career_job_save',
                        {'request_id': 'synthetic-job', 'fields': {'company': 'Example Company',
                         'title': 'Example Role', 'description': 'Synthetic job requiring 자료 정리'}})
        context = self.call(local_skill, project, 'career_context', {'job_id': job['job_id'], 'query': '자료 정리'})
        evidence = json.dumps(context['evidence_catalog'], ensure_ascii=False)
        self.assertIn(shared_text, evidence)
        self.assertNotIn(personal_text, evidence)
        memories = self.call(local_skill, project, 'memory_search', {'query': '자료 정리'})
        self.assertEqual(memories['memories'], [])  # Document import never confirms personal facts.
        second = self.helper(local_skill, 'setup', '--project', project)
        self.assertFalse(second['workspace']['confirmed'])  # Local helper calls never imply MCP observation.
        self.assertEqual(second['materials']['counts']['active'], 2)

    def test_frozen_like_native_stage_installs_helper_with_all_runtime_sources(self):
        stage = self.root / 'native-stage'
        release.stage_sources(PROJECT, stage)
        # Like a frozen app, modules are executable but their original .py paths are absent.
        for name in release.SKILL_RUNTIME_FILES:
            py_compile.compile(str(stage / name), cfile=str((stage / name).with_suffix('.pyc')), doraise=True)
            (stage / name).unlink()
        data = self.root / 'native-data'
        code = '''import json, sys
sys.path.insert(0, sys.argv[1])
from workspace import Workspace
from store import Store
store=Store(sys.argv[2]);store.close()
print(json.dumps(Workspace(sys.argv[2], product='career').ensure(), ensure_ascii=False))
'''
        result = subprocess.run([sys.executable, '-I', '-X', 'utf8', '-c', code, str(stage), str(data)],
                                cwd=self.cwd, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        project = Path(json.loads(result.stdout)['path'])
        installed = project / '.agents/skills/career-room'
        for name in release.SKILL_RUNTIME_FILES:
            self.assertEqual((installed / 'scripts/runtime' / name).read_bytes(), (PROJECT / name).read_bytes())
        shutil.rmtree(stage)
        setup = self.helper(installed, 'setup', '--project', project, '--data-dir', data)
        self.assertTrue(setup['local_access_verified'])
        self.assertFalse(setup['mcp_connection_verified'])
        status = self.call(installed, project, 'career_materials', {'action': 'status'})
        self.assertEqual(status['counts']['active'], 0)


if __name__ == '__main__':
    unittest.main()
