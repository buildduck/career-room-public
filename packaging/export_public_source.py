"""Export an explicit, reviewed source allowlist without Git history or runtime data."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from build_release import SOURCE_FILES, STATIC_FILES, SKILL_FILES, LEGAL_FILES, RUNTIME_LICENSE_FILES

PUBLIC_FILES = SOURCE_FILES + STATIC_FILES + SKILL_FILES + (
    'build_release.py', 'build_skill.py', 'start.command', 'start.bat', 'demo.py', 'README.md', '.gitattributes',
    '.github/workflows/source-checks.yml', 'docs/DEMO.md', 'docs/DEVELOPMENT.md',
    'docs/PUBLICATION.md', 'docs/images/career-home.png', 'docs/images/career-answers.png',
    'docs/images/profile-import.png', 'docs/images/experience-map.png', 'docs/images/updates.png', 'docs/images/capture-manifest.json',
    'packaging/export_public_source.py', 'packaging/build_update.py', 'packaging/publisher.py', 'packaging/prepare_release.py', 'packaging/verify_windows_update.py', 'packaging/verify_production_update.py', 'packaging/build_quick_guide.py', 'packaging/README.md', 'packaging/처음사용_튜토리얼.md',
    'packaging/release_preflight.py', 'packaging/verify_skill_update.py',
    'SECURITY.md', 'docs/LICENSING.md',
    'licenses/SOURCES.json', 'licenses/TAILWIND-CSS.txt',
    'ui/package.json', 'ui/package-lock.json', 'ui/experience-map.css',
) + LEGAL_FILES + RUNTIME_LICENSE_FILES
PUBLIC_TEST_FILES = (
    'tests/test_assistant.py', 'tests/test_backend.py', 'tests/test_bridge.py',
    'tests/test_codex_career.py', 'tests/test_codex_frontend.py', 'tests/test_codex_import.py',
    'tests/test_codex_offline.py', 'tests/test_codex_workspace.py', 'tests/test_housekeeping.py',
    'tests/test_importers.py', 'tests/test_interview_generation.py', 'tests/test_interview_storage.py',
    'tests/test_launcher.py', 'tests/test_memory_pipeline.py', 'tests/test_pipeline_forms.py',
    'tests/test_quality_gate.py', 'tests/test_reader_review.py', 'tests/test_reader_review_audit.py',
    'tests/test_writing.py', 'tests/test_writing_flow.py', 'tests/test_writing_audit.py',
    'tests/test_form_regressions.py', 'tests/test_writing_baseline1.py',
    'tests/test_form_six_fixes.py', 'tests/test_writing_six_fixes.py', 'tests/test_career_six_fixes.py',
    'tests/test_form_seven_fixes.py', 'tests/test_writing_seven_fixes.py', 'tests/test_career_seven_fixes.py',
    'tests/test_application_preserving_drafts.py', 'tests/test_form_preserving_drafts.py',
    'tests/test_review_preserving_drafts.py', 'tests/test_progressive_drafts.py',
    'tests/test_application_legacy_shapes.py', 'tests/test_form_guide_boundaries.py',
    'tests/test_writing_question_reuse.py',
    'tests/test_form_flexible_drafts.py', 'tests/test_reader_flexible_drafts.py',
    'tests/test_runtime_boundary_hardening.py', 'tests/test_pipeline_boundary_hardening.py',
    'tests/test_shared_guidance_review.py', 'tests/test_import_path_boundaries.py',
    'tests/test_server_asset_burst.py',
    'tests/test_form_constraints.py', 'tests/test_writing_constraints.py', 'tests/test_writing_edgecases.py', 'tests/test_release.py',
    'tests/test_sources_ai.py', 'tests/test_start_import.py', 'tests/test_windows_codex.py',
    'tests/test_workspace.py', 'tests/test_public_demo.py', 'tests/test_public_export.py', 'tests/test_demo.py',
    'tests/test_skill_release.py', 'tests/test_skill_only.py',
    'tests/test_audit_concurrency.py', 'tests/test_data_recovery.py', 'tests/test_skill_backup.py', 'tests/test_experience_catalog_backup.py',
    'tests/test_experience_catalog.py', 'tests/test_experience_catalog_flow.py',
    'tests/test_experience_catalog_performance.py', 'tests/test_experience_catalog_map.py',
    'tests/test_experience_catalog_frontend.cjs', 'tests/test_experience_catalog_master_detail.cjs',
    'tests/test_experience_reliability_catalog.py', 'tests/test_experience_reliability_storage.py',
    'tests/test_experience_reliability_usage.py', 'tests/test_experience_grounding.py',
    'tests/test_experience_reliability_journey.py',
    'tests/test_codex_history.py', 'tests/test_codex_history_integration.py',
    'tests/test_material_text.py', 'tests/test_workspace_ux.py', 'tests/test_ux_navigation.py', 'tests/test_ux_read_apis.py', 'tests/test_profile_summary_frontend.cjs', 'tests/test_materials_map.py', 'tests/test_experience_map_frontend.py', 'tests/test_experience_map_races.cjs',
    'tests/test_applications_frontend.cjs', 'tests/test_tutorial_import_flow.py',
    'tests/test_career_experiences.py', 'tests/test_career_experiences_frontend.cjs',
    'tests/test_experience_guidance_frontend.cjs',
    'tests/test_career_keywords.py', 'tests/test_career_keywords_frontend.cjs', 'tests/test_career_pipeline.py',
    'tests/test_career_discovery.py', 'tests/test_career_discovery_frontend.cjs',
    'tests/test_career_journey_browser.py', 'tests/career_journey_browser.cjs',
    'tests/test_job_pages.py', 'tests/test_career_fit.py',
    'tests/test_update_packaging.py',
    'tests/test_updates.py', 'tests/test_updates_frontend.cjs',
    'tests/test_windows_update_probe.py', 'tests/test_release_feed.py', 'tests/test_publisher.py',
    'tests/test_prepare_release.py', 'tests/test_transition.py', 'tests/test_production_update_probe.py',
    'tests/test_release_preflight.py', 'tests/test_skill_update_probe.py',
)
OPTIONAL_FILES = ('LICENSE.md',)
PUBLIC_GITIGNORE = '''# Publish reviewed code; keep personal and runtime files out.
/*
!/*.py
!/release_info.py
!/updates.py
!/update_guard.py
!/update_runner.py
!/release_feed.py
!/transition.py
!/README.md
!/start.command
!/start.bat
!/.gitignore
!/.gitattributes
!/.github/
!/static/
!/skills/
!/tests/
!/docs/
!/packaging/
!/PUBLIC_SOURCE_MANIFEST.json
!/LICENSE
!/LICENSE.md
!/NOTICE
!/THIRD_PARTY_NOTICES.md
!/SECURITY.md
!/licenses/
!/ui/
**/node_modules/
**/__pycache__/
*.pyc
**/.data/
**/data/
**/.codex/
**/.agents/
**/.env
**/.env.*
**/auth.json
**/credentials.json
**/*.db
**/*.db-*
**/*.sqlite*
**/*.jsonl
**/*.log
**/*backup*.zip
output/
build/
dist/
dist-release/
/packaging/*
!/packaging/export_public_source.py
!/packaging/build_quick_guide.py
!/packaging/build_update.py
!/packaging/publisher.py
!/packaging/prepare_release.py
!/packaging/verify_windows_update.py
!/packaging/verify_production_update.py
!/packaging/verify_skill_update.py
!/packaging/release_preflight.py
!/packaging/README.md
!/packaging/처음사용_튜토리얼.md
'''
TEXT_SUFFIXES = {'.py', '.md', '.js', '.cjs', '.json', '.css', '.html', '.yml', '.yaml', '.bat', '.command'}


def privacy_findings(name, raw):
    """Report categories and counts only. Never print matched values."""
    if Path(name).suffix not in TEXT_SUFFIXES and name not in OPTIONAL_FILES + LEGAL_FILES:
        return []
    text = raw.decode('utf-8')
    checks = {
        'private_key': r'-----BEGIN (?:(?:RSA |EC |OPENSSH )?PRIVATE KEY-----|ENCRYPTED PRIVATE KEY-----(?:\r?\n|\\n)[A-Za-z0-9+/=]{40,})',
        'credential_literal': r'(?:sk-(?:proj-|live-)?[A-Za-z0-9_-]{32,}|AIza[A-Za-z0-9_-]{35})',
        'github_credential': r'(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})',
        'cloud_access_key': r'(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])',
        'slack_credential': r'xox[baprs]-[A-Za-z0-9-]{20,}',
        'home_path': r'(?:/Users/|/home/|[A-Z]:\\+Users\\+)(?!이름|사용자|YourName|User(?:Name)?|Example|example|fixture|test|<|\[)[\w.-]{2,}[/\\]',
        'real_phone': r'(?<!\d)(?:010)[- ]\d{4}[- ]\d{4}(?!\d)',
    }
    result = []
    for category, pattern in checks.items():
        count = len(re.findall(pattern, text))
        if count:
            result.append({'file': name, 'category': category, 'count': count})
    emails = re.findall(r'[A-Za-z0-9_.+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}', text)
    private = [e for e in emails if e != 'user@jobs.lever.co' and not re.search(r'@(?:[^@]+\.)?(?:example\.(?:com|org|net)|[^@]+\.test|localhost)$', e, re.I)]
    if private:
        result.append({'file': name, 'category': 'email_literal', 'count': len(private)})
    return result


def collect(project):
    project = Path(project).resolve()
    files, findings = {}, []
    optional = tuple(name for name in OPTIONAL_FILES if (project / name).exists() or (project / name).is_symlink())
    for name in PUBLIC_FILES + PUBLIC_TEST_FILES + optional:
        source = project / name
        for part in (source, *source.parents):
            if part == project:
                break
            if part.is_symlink():
                raise ValueError('Symlink is not allowed: ' + name)
        if not source.is_file():
            raise ValueError('Missing public file: ' + name)
        raw = source.read_bytes()
        files[name] = raw
        findings.extend(privacy_findings(name, raw))
    if findings:
        raise ValueError(json.dumps({'privacy_findings': findings}, ensure_ascii=False))
    files['.gitignore'] = PUBLIC_GITIGNORE.encode()
    apache = b'Apache License' in files.get('LICENSE', b'') and b'Version 2.0' in files.get('LICENSE', b'')
    manifest = {
        'format': 'career-room-public-source/1',
        'history_included': False, 'runtime_data_included': False,
        'license_status': 'apache_2_0_prepared_not_published' if apache else 'requires_license_review',
        'spdx_license': 'Apache-2.0' if apache else None,
        'files': {name: hashlib.sha256(raw).hexdigest() for name, raw in sorted(files.items())},
        'limits': 'Pattern checks are not proof that all personal data is absent. Screenshots and synthetic examples require human review.',
    }
    files['PUBLIC_SOURCE_MANIFEST.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    return files, manifest


def export(project, destination):
    destination = Path(destination)
    archive = destination.with_suffix('.zip')
    if destination.exists() or destination.is_symlink() or archive.exists() or archive.is_symlink():
        raise ValueError('Export destination and ZIP must be new; existing files are preserved.')
    files, manifest = collect(project)  # Audit all bytes before writing anything.
    destination.mkdir(parents=True)
    try:
        for name, raw in files.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        (destination / 'start.command').chmod(0o755)
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
            for name in sorted(files):
                bundle.write(destination / name, 'career-room/' + name)
    except Exception:
        # These paths were created exclusively by this invocation.
        shutil.rmtree(destination)
        archive.unlink(missing_ok=True)
        raise
    return {'files': len(files), 'git_history_included': False, 'runtime_data_included': False,
            'license_status': manifest['license_status'],
            'zip_sha256': hashlib.sha256(archive.read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='New source directory; a sibling ZIP is also created')
    args = parser.parse_args()
    result = export(PROJECT, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
