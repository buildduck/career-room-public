"""Public source export is audited before writing and excludes unlisted private files."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
import importlib.util
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'career_public_export', Path(__file__).resolve().parents[1] / 'packaging/export_public_source.py')
public = importlib.util.module_from_spec(spec)
spec.loader.exec_module(public)
REVIEWED_PUBLIC_FILES = public.PUBLIC_FILES
REVIEWED_PUBLIC_TEST_FILES = public.PUBLIC_TEST_FILES


class PublicExportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.files = ('README.md', 'demo.py', 'start.command', 'LICENSE', 'NOTICE')
        for name in self.files:
            (self.source / name).write_text('public sample\n')
        self.manifest_patch = patch.object(public, 'PUBLIC_FILES', self.files)
        self.manifest_patch.start()
        self.addCleanup(self.manifest_patch.stop)
        self.tests_patch = patch.object(public, 'PUBLIC_TEST_FILES', ())
        self.tests_patch.start()
        self.addCleanup(self.tests_patch.stop)

    def test_unlisted_database_history_and_notes_are_never_copied(self):
        for name in ('.git/history', '.data/personal.db', 'output/backup.zip', 'private.md',
                     'skills/career-room/scripts/runtime/personal.db', 'skills/career-room/private.md'):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'not for release')
        target = self.root / 'public'
        result = public.export(self.source, target)
        self.assertFalse(result['git_history_included'])
        self.assertFalse(result['runtime_data_included'])
        with zipfile.ZipFile(target.with_suffix('.zip')) as bundle:
            self.assertEqual(set(bundle.namelist()), {
                'career-room/' + name for name in self.files + ('.gitignore', 'PUBLIC_SOURCE_MANIFEST.json')})
        data = json.loads((target / 'PUBLIC_SOURCE_MANIFEST.json').read_text())
        self.assertEqual(set(data['files']), set(self.files) | {'.gitignore'})

    def test_standalone_builder_helper_and_common_import_engine_are_allowlisted(self):
        self.assertTrue({'build_skill.py', 'materials.py', 'packaging/README.md', 'packaging/처음사용_튜토리얼.md',
                         'skills/career-room/scripts/career_room.py', 'experience_catalog.py'} <= set(REVIEWED_PUBLIC_FILES))
        self.assertIn('tests/test_skill_release.py', REVIEWED_PUBLIC_TEST_FILES)
        self.assertIn('tests/test_skill_only.py', REVIEWED_PUBLIC_TEST_FILES)
        self.assertIn('tests/test_experience_catalog_backup.py', REVIEWED_PUBLIC_TEST_FILES)
        self.assertIn('packaging/verify_windows_update.py', REVIEWED_PUBLIC_FILES)
        self.assertIn('tests/test_windows_update_probe.py', REVIEWED_PUBLIC_TEST_FILES)
        self.assertIn('tests/test_demo.py', REVIEWED_PUBLIC_TEST_FILES)
        self.assertFalse(any(name.startswith('skills/career-room/scripts/runtime/') for name in REVIEWED_PUBLIC_FILES))
        self.assertEqual(len(REVIEWED_PUBLIC_FILES), len(set(REVIEWED_PUBLIC_FILES)))
        self.assertIn('!/packaging/README.md', public.PUBLIC_GITIGNORE)

    def test_exported_files_survive_the_generated_gitignore(self):
        if shutil.which('git') is None:
            self.skipTest('Git is required to verify the exported checkout')
        checkout = self.root / 'checkout'
        checkout.mkdir()
        names = set(REVIEWED_PUBLIC_FILES + REVIEWED_PUBLIC_TEST_FILES) | {'.gitignore', 'PUBLIC_SOURCE_MANIFEST.json'}
        for name in names:
            path = checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')
        (checkout / '.gitignore').write_text(public.PUBLIC_GITIGNORE, encoding='utf-8')
        subprocess.run(['git', 'init', '--quiet'], cwd=checkout, check=True, capture_output=True)
        result = subprocess.run(['git', '-c', 'core.excludesFile=' + os.devnull,
                                 'check-ignore', '--no-index', '-z', '--stdin'], cwd=checkout,
                                input=b'\0'.join(name.encode('utf-8') for name in sorted(names)) + b'\0',
                                capture_output=True)
        self.assertIn(result.returncode, (0, 1))
        self.assertEqual(result.stdout, b'', 'Generated ignore rules omit reviewed public files')

    def test_project_manifests_and_browser_tests_are_scanned(self):
        for name in ('ui/package-lock.json', 'tests/sample.cjs'):
            with self.subTest(name=name):
                value = ('{"sample":"gh' + 'p_' + 'z' * 36 + '"}').encode()
                self.assertEqual(public.privacy_findings(name, value),
                                 [{'file': name, 'category': 'github_credential', 'count': 1}])

    def test_helper_uses_same_privacy_checks_as_other_public_sources(self):
        name = 'skills/career-room/scripts/career_room.py'
        helper = self.source / name
        helper.parent.mkdir(parents=True)
        helper.write_text('path = "/Users/' + 'private-person/Documents/file"')
        target = self.root / 'helper-blocked'
        with patch.object(public, 'PUBLIC_FILES', self.files + (name,)):
            with self.assertRaisesRegex(ValueError, 'home_path'):
                public.export(self.source, target)
        self.assertFalse(target.exists())
        self.assertFalse(target.with_suffix('.zip').exists())

    def test_secret_or_home_path_is_rejected_before_any_output(self):
        cases = ('key = "sk-' + 'proj-' + 'x' * 48 + '"',
                 '-----BEGIN ' + 'ENCRYPTED PRIVATE KEY-----\n' + 'A' * 64 + '\n-----END ENCRYPTED PRIVATE KEY-----',
                 'path = "/Users/' + 'private-person/Documents/file"',
                 'key = "gh' + 'p_' + 'X' * 36 + '"',
                 'key = "github_' + 'pat_' + 'X' * 70 + '"',
                 'key = "AK' + 'IA' + 'X' * 16 + '"',
                 'key = "xox' + 'b-' + '1' * 25 + '"')
        for index, content in enumerate(cases):
            with self.subTest(case=index):
                (self.source / 'demo.py').write_text(content)
                target = self.root / 'blocked'
                with self.assertRaisesRegex(ValueError, 'privacy_findings') as caught:
                    public.export(self.source, target)
                self.assertNotIn(content, str(caught.exception))
                self.assertFalse(target.exists())
                self.assertFalse(target.with_suffix('.zip').exists())

    def test_linked_source_and_existing_output_are_preserved(self):
        source = self.source / 'demo.py'
        source.unlink()
        try:
            source.symlink_to(self.source / 'README.md')
        except OSError:
            self.skipTest('OS does not grant symlink creation')
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            public.export(self.source, self.root / 'linked')
        source.unlink()
        source.write_text('public')
        target = self.root / 'existing'
        target.mkdir()
        original = target / 'keep.txt'
        original.write_bytes(b'original')
        with self.assertRaisesRegex(ValueError, 'existing files'):
            public.export(self.source, target)
        self.assertEqual(original.read_bytes(), b'original')

    def test_project_license_is_required_and_included(self):
        (self.source / 'LICENSE').write_text('Apache License Version 2.0')
        files, manifest = public.collect(self.source)
        self.assertIn('LICENSE', files)
        self.assertEqual(manifest['license_status'], 'apache_2_0_prepared_not_published')
        (self.source / 'LICENSE').unlink()
        with self.assertRaisesRegex(ValueError, 'Missing public file: LICENSE'):
            public.collect(self.source)


if __name__ == '__main__':
    unittest.main()
