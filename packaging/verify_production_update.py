#!/usr/bin/env python3
"""Offline native production-trust probe for Mac and Windows (actual host only).

Supply an installed native ZIP and a strictly newer, operationally signed update
ZIP. No signing keys, injected compiled trust, model, user DB or global settings
are used. Every executable runs from a disposable installation with isolated
HOME/config directories. Reports contain curated booleans, public identities and
hashes, never child stdout/stderr, environment values or raw health responses.

The compiled MCP flow and source-driven failure checkpoints are reported
separately. A passed source test cannot satisfy a compiled scenario. Missing
future packages are errors, never successful skips. Existing reports survive.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
_spec = importlib.util.spec_from_file_location('career_production_probe_helpers',
                                             PROJECT / 'packaging/verify_windows_update.py')
helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(helpers)
ProbeFailure, require, digest = helpers.ProbeFailure, helpers.require, helpers.digest
SCENARIOS = ('input_validation', 'compiled_self_test', 'compiled_unsigned_and_tampered_rejected',
             'source_post_switch_rollback', 'source_rename_gap_recovery',
             'compiled_prepare_and_schedule', 'compiled_external_native_apply',
             'compiled_fresh_mcp_and_preservation')
IDENTITY_FIELDS = ('version', 'release_id', 'sequence', 'kind', 'data_schema',
                   'updater_version', 'read_schema_min', 'read_schema_max', 'contract_version')
LIMITATIONS = [
    'Only the current OS/architecture executes; no GUI or real user data is used.',
    'Source failure checkpoints use production public pins, not compiled trust proof.',
    'Rename-gap interruption is a BaseException checkpoint, not power loss.',
    'Embedded repository binding uses a negative cache marker in the synthetic store, never a trusted index or package; online retrieval/publication is not tested.',
    'Fresh MCP updates only its connection observation; user-record hashes exclude exactly settings/codex_connection.',
    'Custom project files intentionally remain with proposals; partial is expected, not unconditional complete.',
    'Only the supplied native baseline executes; the legacy records schema does not prove all Windows baseline versions.',
    'Repository-source catalog reads and new installed MCP catalog replies are separate evidence; neither tests model quality or GUI usability.',
    'Edited skill files are checked for preservation; a standalone skill-package replacement is not exercised by this native probe.',
]
CATALOG_IDS = ('a' * 32, 'b' * 32)
CLAIM_IDS = ('c' * 32, 'd' * 32, 'e' * 32)


def fixture_records():
    """Only legacy (kind,id,JSON) rows: old apps need no catalog tool/schema.

    Seed user decisions, not model-generated results. Fixed values also let the
    probe reject a fixture that loses a setting before its first fingerprint.
    """
    stamp = '2026-01-02T03:04:05+00:00'
    source_id = 'f' * 32
    quote = '합성 검수 활동에서 검토표를 작성했습니다. 총괄 운영은 다른 담당자가 맡았습니다.'
    sha = hashlib.sha256(quote.encode('utf-8')).hexdigest()
    common = dict(kind='experience', scope='shared', origin='user', created_at=stamp, updated_at=stamp)
    provenance = dict(source_document_id=source_id, source_sha256=sha, source_text_sha256=sha,
                      source_quote=quote, evidence=[dict(document_id=source_id, sha256=sha, text_sha256=sha, quote=quote)])
    group = dict(id=CATALOG_IDS[0], title='사용자가 고친 합성 검수 경험',
                 summary='사용자 정정: 검토표 작성이 제 역할이며 총괄 운영 성과는 제 것이 아닙니다.',
                 scope='shared', status='active', importance=5, importance_source='user',
                 user_fields=['title', 'summary', 'importance', 'use_for_applications'],
                 use_for_applications=True, parent_id=None, aliases=['합성 검토표 활동'],
                 facets=dict(project='합성 검수', organization='', period_start='', period_end='', role='검토표 작성'),
                 uncertainty='', needs_organization=False, revision=7, derived_claim_ids=[CLAIM_IDS[1]],
                 created_at=stamp, updated_at=stamp)
    unused = dict(group, id=CATALOG_IDS[1], title='작성에서 제외한 합성 활동', summary='사용자가 보관만 선택한 경험입니다.',
                  importance=2, use_for_applications=False, aliases=['보관 전용 합성 경험'],
                  derived_claim_ids=[CLAIM_IDS[2]], revision=3)
    rows = [
        ('settings', dict(id='experience_catalog', initialized=True, revision=9, format='experience-catalog/1')),
        ('settings', dict(id='experience_map', importance={'memory:' + CLAIM_IDS[1]: 5},
                          positions={'memory:' + CLAIM_IDS[1]: {'x': 23, 'y': 45}}, groups=[])),
        ('applications', dict(id='probe-draft', company='Synthetic', status='draft',
                              answers=[dict(question='합성 지원 동기', answer='사용자가 수정한 합성 자소서 초안입니다.')], revision=2)),
        ('application_versions', dict(id='probe-submitted', application_id='probe-draft', confirmed=True,
                                      text='사용자가 보존한 합성 제출 기준본입니다.', revision=1)),
        ('career_documents', dict(id=source_id, title='합성 이력서 원문', text=quote, sha256=sha, scope='shared',
                                  status='active', source_type='user_document', doc_type='experience', created_at=stamp)),
        ('memories', dict(common, **provenance, id=CLAIM_IDS[0], content='합성 검수 전체 운영을 총괄했습니다.',
                          status='superseded', superseded_by=CLAIM_IDS[1], verification='user_claim')),
        ('memories', dict(common, **provenance, id=CLAIM_IDS[1], content=quote, status='active',
                          supersedes=CLAIM_IDS[0], verification='user_corrected')),
        ('memories', dict(common, id=CLAIM_IDS[2], content='합성 보관 전용 활동의 참고 자료를 정리했습니다.',
                          status='active', verification='user_claim')),
        ('representative_experiences', group), ('representative_experiences', unused),
        ('experience_events', dict(id='1' * 32, action='update', scope='shared', created_at=stamp,
                                   changes=[dict(kind='representative_experiences', id=group['id'],
                                                 before=dict(group, title='정정 전 합성 제목', importance=3), after=group)])),
        ('experience_labels', dict(id='2' * 32, experience_id=group['id'], term='검토표 작성', category='skill',
                                   scope='shared', status='active', claim_ids=[CLAIM_IDS[1]], reason='합성 원문 근거')),
        ('experience_labels', dict(id='3' * 32, experience_id=group['id'], term='총괄 운영', category='role',
                                   scope='shared', status='excluded', claim_ids=[CLAIM_IDS[1]], reason='사용자가 제외한 해석')),
    ]
    for index, claim in enumerate(CLAIM_IDS):
        rows.append(('experience_links', dict(id=str(index + 4) * 32,
            experience_id=CATALOG_IDS[int(index == 2)], claim_id=claim, scope='shared',
            status='superseded' if index == 0 else 'active', aspect='action', created_at=stamp)))
    return rows


def fixture_preserved(data):
    with closing(sqlite3.connect((Path(data) / 'career.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for kind, expected in fixture_records():
            row = db.execute('SELECT data FROM records WHERE kind=? AND id=?', (kind, expected['id'])).fetchone()
            require(row is not None and json.loads(row[0]) == expected, 'synthetic_user_decision_or_content_changed')


def validate_catalog(listing, details, context):
    """Check observable reads, independently of the DB preservation hash."""
    expected = {row['id']: row for kind, row in fixture_records() if kind == 'representative_experiences'}
    items = listing.get('items', [])
    require(listing.get('total') == 2 and len(items) == 2 and {r.get('id') for r in items} == set(expected),
            'catalog_representatives_not_readable')
    fields = ('title', 'summary', 'importance', 'importance_source', 'use_for_applications', 'aliases', 'facets', 'revision')
    for item in [*items, *[d.get('item', {}) for d in details]]:
        source = expected.get(item.get('id'))
        require(source is not None and all(item.get(k) == source[k] for k in fields), 'catalog_user_settings_not_preserved')
    require(len(details) == 2 and {d.get('item', {}).get('id') for d in details} == set(expected), 'catalog_detail_missing')
    primary = next(d for d in details if d['item']['id'] == CATALOG_IDS[0])
    claims = primary.get('claims', [])
    corrected = next(row for kind, row in fixture_records() if kind == 'memories' and row['id'] == CLAIM_IDS[1])
    require(primary['item'].get('claim_ids') == [CLAIM_IDS[1]] and len(claims) == 1
            and all(claims[0].get(k) == corrected[k] for k in ('id', 'content', 'verification', 'source_quote', 'evidence')),
            'catalog_latest_correction_not_used')
    require(any(h.get('id') == '1' * 32 and h.get('action') == 'update' for h in primary.get('history', [])),
            'catalog_user_edit_history_missing')
    require([r.get('id') for r in primary['item'].get('labels', [])] == ['2' * 32], 'catalog_excluded_label_reappeared')
    candidates = context.get('items', [])
    require(context.get('total') == 1 and len(candidates) == 1 and candidates[0].get('id') == CATALOG_IDS[0],
            'catalog_application_exclusion_not_honored')
    require(all(candidates[0].get(k) == expected[CATALOG_IDS[0]][k] for k in fields)
            and candidates[0].get('claim_ids') == [CLAIM_IDS[1]], 'catalog_context_lost_user_correction')
    return dict(representatives_readable=True, latest_correction_used=True, user_title_summary_importance_preserved=True,
                application_exclusion_honored=True, excluded_label_hidden=True, user_edit_history_readable=True)


def source_catalog_read(data):
    from experience_catalog import ExperienceCatalog
    from store import Store
    before = user_fingerprint(data)
    fixture_preserved(data)
    with closing(Store(data, recover=False, create=False)) as store:
        catalog = ExperienceCatalog(store)
        catalog.migrate()
        evidence = validate_catalog(catalog.list(), [catalog.detail(id) for id in CATALOG_IDS], catalog.context())
    require(user_fingerprint(data) == before, 'source_catalog_read_changed_user_records')
    return dict(evidence, reader='repository_source', compiled_mcp_proven=False, user_records_unchanged=True)


def tree_hashes(root):
    if sys.platform == 'win32':
        return helpers.tree_hashes(root)
    root = Path(root)
    require(root.is_dir(), 'installation_missing')
    return {path.relative_to(root).as_posix():
            hashlib.sha256(os.readlink(path).encode('utf-8')).hexdigest() if path.is_symlink() else digest(path)
            for path in root.rglob('*') if path.is_symlink() or path.is_file()}


def executable(target):
    return Path(target) / ('Contents/MacOS/CareerRoom' if sys.platform == 'darwin' else 'CareerRoom.exe')


def _regular(path):
    path = Path(path)
    require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 512 * 1024 ** 2,
            'missing_or_invalid_required_package')


def extract_install(package, destination, spool):
    """Reuse the reviewed installation collector; never sign or rewrite identity."""
    builder = helpers.load_builder()
    spool.mkdir()
    with zipfile.ZipFile(package) as archive:
        root, files, spooled = builder._collect(archive, spool, ())
    require(builder.ROOTS[root] == ('app', sys.platform), 'installation_platform_mismatch')
    marker = files.get(helpers.RELEASE_FILE, {})
    require(marker.get('type') == 'file' and marker['size'] <= 65536, 'installed_release_marker_missing')
    identity = builder._release(spooled[helpers.RELEASE_FILE].read_bytes(), 'app', None, None, None, False)
    target = destination / root
    target.mkdir(parents=True)
    for name, item in sorted(files.items(), key=lambda pair: pair[1]['type'] == 'symlink'):
        output = target / name
        output.parent.mkdir(parents=True, exist_ok=True)
        if item['type'] == 'symlink':
            require(sys.platform == 'darwin', 'windows_symlink_forbidden')
            output.symlink_to(item['target'])
        else:
            shutil.copyfile(spooled[name], output)
            output.chmod(item['mode'] & 0o755)
    require(executable(target).is_file(), 'native_entry_point_missing')
    require(tree_hashes(target) == {name: item['sha256'] for name, item in files.items()}, 'installed_extraction_hash_mismatch')
    return target, identity


def native_self_test(target, output, expected):
    output.unlink(missing_ok=True)
    helpers.run_child([executable(target), '--self-test', '--self-test-output', output], cwd=target, timeout=120)
    from updates import load_json
    result = load_json(output.read_bytes())
    require(result.get('ok') is True and result.get('frozen') is True and result.get('platform') == sys.platform,
            'native_self_test_not_frozen_or_wrong_platform')
    require(all(result.get(name) == expected[name] for name in IDENTITY_FIELDS), 'compiled_self_test_identity_mismatch')
    return {'frozen': True, 'identity_matches_package': True, 'actual_host_only': True}


def mcp(target, data, expected, arguments, *, reject=False, catalog=False):
    """Three real tools: prime observation, status while lease is live, action."""
    requests = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2024-11-05', 'capabilities': {},
            'clientInfo': {'name': 'production-native-update-probe', 'version': expected['version']}}},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
    ]
    for identifier, name, args in ((3, 'career_list', {'kind': 'applications'}),
                                    (4, 'career_update', {'action': 'status'}),
                                    (5, 'career_update', arguments)):
        requests.append({'jsonrpc': '2.0', 'id': identifier, 'method': 'tools/call',
                         'params': {'name': name, 'arguments': args}})
    # Old baselines only need the existing update/list tools. Require the new
    # catalog tool only from the newly installed runtime, in this same session.
    if catalog:
        for identifier, args in ((6, {'action': 'list'}),
                                 (7, {'action': 'detail', 'id': CATALOG_IDS[0]}),
                                 (8, {'action': 'detail', 'id': CATALOG_IDS[1]}),
                                 (9, {'action': 'context'})):
            requests.append({'jsonrpc': '2.0', 'id': identifier, 'method': 'tools/call',
                             'params': {'name': 'career_experience_catalog', 'arguments': args}})
    child = helpers.run_child([executable(target), '--memory-connector', '--mcp', '--require-data',
                               '--data-dir', data], cwd=target,
                              input=''.join(json.dumps(value) + '\n' for value in requests), timeout=120)
    from updates import load_json
    replies = [load_json(line.encode('utf-8')) for line in child.stdout.splitlines() if line.strip()]
    require(len(replies) == len(requests) and all(isinstance(item, dict) and 'error' not in item for item in replies), 'mcp_rpc_error')
    by_id = {item.get('id'): item.get('result') for item in replies}
    require(set(by_id) == set(range(1, len(requests) + 1)) and all(isinstance(item, dict) for item in by_id.values()), 'mcp_response_ids_invalid')
    require(by_id[1].get('serverInfo', {}).get('version') == expected['version'], 'mcp_server_version_mismatch')
    require({'career_list', 'career_update'} <= {item['name'] for item in by_id[2].get('tools', [])}, 'compiled_update_tool_missing')
    require(not by_id[3].get('isError'), 'compiled_fixture_read_failed')

    def value(identifier):
        result = by_id[identifier]
        require(not result.get('isError') and len(result.get('content', [])) == 1
                and result['content'][0].get('type') == 'text', 'compiled_update_tool_failed')
        return load_json(result['content'][0]['text'].encode('utf-8'))

    status = value(4)
    items = value(3).get('items')
    require(isinstance(items, list) and len(items) == 1 and items[0].get('id') == 'probe-draft',
            'compiled_runtime_did_not_read_synthetic_store')
    runtime = status.get('runtime', {})
    require(all(runtime.get(name) == expected[name] for name in IDENTITY_FIELDS)
            and runtime.get('platform') == sys.platform
            and Path(runtime.get('runtime_path', '')).resolve() == executable(target).resolve(), 'mcp_actual_runtime_mismatch')
    require(status.get('runtime_matches_installed') is True and status.get('mcp_version_verified') is True,
            'fresh_mcp_runtime_not_verified')
    require(status.get('feed_configured') is True and status.get('signature_configured') is True,
            'compiled_production_feed_or_keys_unconfigured')
    if reject:
        require(by_id[5].get('isError') is True, 'unsafe_package_accepted_by_compiled_runtime')
        return {'rejected': True, 'actual_frozen_mcp': True}
    result = value(5)
    if catalog:
        require('career_experience_catalog' in {item['name'] for item in by_id[2].get('tools', [])}, 'compiled_catalog_tool_missing')
        result['catalog_preservation'] = dict(validate_catalog(value(6), [value(7), value(8)], value(9)),
                                               reader='new_installed_mcp', live_runtime_verified=True)
    return result


def user_fingerprint(data):
    """Exclude only the intentional runtime handshake, not any user setting."""
    result = hashlib.sha256()
    database = Path(data) / 'career.sqlite3'
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for row in db.execute("SELECT kind,id,data FROM records WHERE NOT(kind='settings' AND id='codex_connection') ORDER BY kind,id"):
            result.update(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    return result.hexdigest()


def repository_binding(target, data, expected):
    """Prove compiled repository selection without accessing a private remote.

    A negative cached result cannot authorize an update or change trusted keys.
    The real compiled check must find this exact repository/OS/arch cache key.
    """
    import release_info
    from updates import architecture, write_json, sha
    address = 'app:' + release_info.OFFICIAL_RELEASE_REPO + ':' + sys.platform + ':' + architecture()
    cache = Path(data) / '.updates' / ('feed-' + sha(address.encode())[:20] + '.json')
    marker = 'production_probe_negative_cache'
    write_json(cache, {'checked_at': time.time(), 'retry_after': time.time() + 3600,
                      'available': None, 'error': 'Synthetic offline cache marker',
                      'error_code': marker, 'source_state': 'offline'})
    status = mcp(target, data, expected, {'action': 'check'})
    require(status.get('feed_error_code') == marker and status.get('available') is None
            and status.get('online_available') is False, 'compiled_repository_binding_mismatch')
    return {'compiled_repository_cache_binding_verified': True, 'trusted_index_injected': False,
            'online_feed_retrieval_tested': False}


def seed(root, target=None):
    from store import Store
    data = root / 'data'
    with closing(Store(data, recover=False)) as store:
        store.save_profile({'name': '합성 운영 업데이트 검증자', 'role': 'Synthetic QA', 'resume': 'Synthetic fixture only'})
        store.put('settings', {'id': 'probe_unrelated', 'value': {'retain': True, 'order': [3, 1, 2]}})
        for kind, row in fixture_records():
            store.put(kind, row)
    original = data / 'original.txt'
    original.write_bytes(b'Synthetic original only\n')
    legacy = data / '나의 비서'
    (legacy / '.codex').mkdir(parents=True)
    (legacy / '.personal-assistant-workspace').write_bytes(b'1\n')
    (legacy / '지원서_작업규칙.md').write_bytes(b'Synthetic old legacy rules\n')
    (legacy / '.codex/config.toml').write_bytes(b'[legacy]\nkeep = true\n')
    preserved = [original, *[path for path in legacy.rglob('*') if path.is_file()]]
    if target is not None:
        project = root / 'selected-project'
        output = root / 'project-initialization.json'
        helpers.run_child([executable(target), '--refresh-project', project, '--data-dir', data,
                           '--self-test-output', output], cwd=target, timeout=90)
        require(output.is_file(), 'compiled_project_initialization_missing')
        for name, raw in {
            'AGENTS.md': b'\nSynthetic custom instructions\n',
            '지원서_작업규칙.md': b'\nSynthetic custom application rules\n',
            '.codex/config.toml': b'\n[mcp_servers.unrelated_probe]\ncommand = "synthetic-never-run"\n',
            '.agents/skills/career-room/SKILL.md': b'\nSynthetic custom skill rules\n',
        }.items():
            path = project / name
            require(path.is_file(), 'compiled_project_file_missing')
            with path.open('ab') as stream:
                stream.write(raw)
            preserved.append(path)
        hook = project / '.codex/hooks.json'
        hooks = json.loads(hook.read_bytes())
        hooks['probe_unrelated'] = {'keep': True}
        hook.write_bytes(json.dumps(hooks).encode('utf-8'))
        preserved.append(hook)
        for name in ('launcher.json', 'career-project.json'):
            path = root / name
            path.write_bytes(b'{"probe_unrelated":"keep"}\n')
            preserved.append(path)
    return data, {path: digest(path) for path in preserved}


def preserved_files(hashes):
    require(all(path.is_file() and digest(path) == expected for path, expected in hashes.items()), 'custom_rules_config_or_original_changed')


def negatives(package, root):
    """Keep every original payload byte; alter only authentication metadata."""
    paths = []
    for mode in ('unsigned', 'tampered'):
        path = root / (mode + '.zip')
        with zipfile.ZipFile(package) as source, zipfile.ZipFile(path, 'x') as output:
            for info in source.infolist():
                if mode == 'unsigned' and info.filename == 'update-signature.json':
                    continue
                if mode == 'tampered' and info.filename == 'update-manifest.json':
                    value = json.loads(source.read(info))
                    value['summary'] += '\nTampered synthetic negative probe'
                    output.writestr(info, json.dumps(value).encode('utf-8'))
                else:
                    with source.open(info) as incoming, output.open(info, 'w') as outgoing:
                        shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
        paths.append(path)
    return paths


def wait_for_update(manager, timeout=240, *, timeout_code='external_native_updater_timeout'):
    from update_guard import UpdateBusy
    terminal = {'complete', 'partial', 'error', 'rolled_back', 'recovery_required'}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        journal = manager.current()
        if journal and journal.get('status') in terminal:
            # The runner writes its terminal journal before finally removing
            # maintenance markers and releasing both update locks. Wait for
            # that cleanup too, rather than opening a Store during maintenance.
            try:
                with manager.locked():
                    journal = manager.current()
                    if journal and journal.get('status') in terminal:
                        return journal
            except UpdateBusy:
                pass
        time.sleep(.1)
    raise ProbeFailure(timeout_code)


def source_checkpoints(root, baseline, package, expected_new, report):
    from updates import UpdateManager, db_fingerprint
    target = root / 'source-install' / baseline.name
    shutil.copytree(baseline, target, symlinks=True)
    data, preserved = seed(root / 'source-fixture')
    report['source_catalog_before_recovery_checks'] = source_catalog_read(data)
    before, code = db_fingerprint(data), tree_hashes(target)
    manager = UpdateManager(data, install_root=target, kind='app')  # Production source pins; no test keys.

    def unchanged():
        require(tree_hashes(target) == code and db_fingerprint(data) == before, 'source_checkpoint_did_not_restore_code_or_database')
        preserved_files(preserved)
        return source_catalog_read(data)

    def rollback():
        transaction = manager.prepare(package)['transaction']['id']
        phases = []
        def fail(phase):
            phases.append(phase)
            if phase == 'new_moved':
                require(tree_hashes(target) == expected_new, 'source_checkpoint_new_hash_mismatch')
                raise ValueError('Synthetic post-switch failure')
        result = manager.apply_pending(transaction, timeout=0, checkpoint=fail)
        require(phases == ['backed_up', 'old_moved', 'new_moved'] and result['status'] == 'rolled_back', 'source_rollback_failed')
        catalog = unchanged()
        return {'source_only': True, 'production_public_pins': True, 'compiled_trust_proven': False,
                'database_unchanged': True, 'old_code_hashes_restored': True, 'catalog_preservation': catalog}
    helpers.check(report, 'source_post_switch_rollback', rollback)

    def gap():
        transaction = manager.prepare(package)['transaction']['id']
        runner = root / 'independent-recovery' / baseline.name
        shutil.copytree(baseline, runner, symlinks=True)
        phases = []
        def interrupt(phase):
            phases.append(phase)
            if phase == 'old_moved':
                require(not target.exists(), 'rename_gap_not_observed')
                raise helpers.InterruptedBetweenRenames()
        try:
            manager.apply_pending(transaction, timeout=0, checkpoint=interrupt)
        except helpers.InterruptedBetweenRenames:
            pass
        require(phases == ['backed_up', 'old_moved'] and not target.exists(), 'source_gap_checkpoint_not_reached')
        helpers.run_child([executable(runner), '--update-runner', '--data-dir', data,
                           '--transaction', transaction, '--recover'], cwd=root, timeout=120)
        require(manager.current()['status'] == 'rolled_back', 'fresh_native_gap_recovery_failed')
        catalog = unchanged()
        return {'source_only': True, 'compiled_trust_proven': False, 'fresh_native_recovery': True,
                'target_missing_observed': True, 'database_unchanged': True, 'old_code_hashes_restored': True,
                'catalog_preservation': catalog}
    helpers.check(report, 'source_rename_gap_recovery', gap)


def exercise(args, root, report):
    import release_info
    from store import Store
    from updates import UpdateManager, architecture, db_fingerprint, verify_package, load_json
    report['phase'] = 'input_validation'
    require(bool(release_info.TRUSTED_UPDATE_KEYS) and bool(release_info.OFFICIAL_RELEASE_REPO), 'production_pins_missing')
    target, old = extract_install(args.installed_zip, root / 'installed', root / 'spool')
    manifest = verify_package(args.update_package, keys=release_info.TRUSTED_UPDATE_KEYS, installed=old,
                              kind='app', system=sys.platform, arch=architecture())
    new = dict(old, **{name: manifest[name] for name in IDENTITY_FIELDS if name in manifest}, updater_version=manifest['min_updater'])
    before_code = tree_hashes(target)
    expected_new = {name: item['sha256'] for name, item in manifest['files'].items()}
    report.update(installed_zip_sha256=digest(args.installed_zip), update_package_sha256=digest(args.update_package),
                  installed_identity={name: old[name] for name in IDENTITY_FIELDS},
                  update_identity={name: new[name] for name in IDENTITY_FIELDS},
                  repository=release_info.OFFICIAL_RELEASE_REPO,
                  compiled_trust_injected=False, private_keys_accessed=False)
    helpers.check(report, 'input_validation', lambda: {'newer_operational_signature_verified_in_source': True,
                  'matching_host_architecture': True, 'installation_identity_not_rewritten': True})
    helpers.check(report, 'compiled_self_test', lambda: native_self_test(target, root / 'before-self-test.json', old))
    data, preserved = seed(root / 'actual-fixture', target)
    report['source_catalog_before_update'] = source_catalog_read(data)
    user_before = user_fingerprint(data)
    repository_binding(target, data, old)
    manager = UpdateManager(data, root / 'actual-fixture/selected-project', install_root=target, kind='app')

    def rejected():
        for package in negatives(args.update_package, root):
            mcp(target, data, old, {'action': 'prepare', 'package_path': str(package)}, reject=True)
            require(tree_hashes(target) == before_code and user_fingerprint(data) == user_before,
                    'negative_probe_changed_installation_or_user_records')
            require(manager.current() is None, 'negative_package_created_transaction')
            preserved_files(preserved)
        return {'unsigned_rejected': True, 'tampered_rejected': True, 'actual_frozen_mcp': True,
                'code_and_user_records_unchanged': True}
    helpers.check(report, 'compiled_unsigned_and_tampered_rejected', rejected)
    source_checkpoints(root, target, args.update_package, expected_new, report)

    def schedule():
        prepared = mcp(target, data, old, {'action': 'prepare', 'package_path': str(args.update_package)})
        require(prepared.get('status') == 'verified', 'compiled_prepare_not_verified')
        transaction = prepared['transaction']['id']
        # A real temporary Store lease prevents a race while sampling the FULL DB
        # fingerprint after the scheduling MCP process closes, before any apply.
        with closing(Store(data, recover=False)):
            scheduled = mcp(target, data, old, {'action': 'apply', 'transaction_id': transaction})
            require(scheduled.get('status') == 'waiting_for_idle', 'compiled_apply_not_waiting')
            journal = manager.current()
            command = journal.get('runner_command', [])
            require(command and Path(command[0]).is_relative_to(Path(journal['work']) / 'recovery-runner')
                    and Path(command[0]).name == executable(target).name and '--update-runner' in command,
                    'external_runner_is_not_copied_native_executable')
            require(tree_hashes(target) == before_code, 'app_changed_while_synthetic_lease_open')
            report['database_fingerprint_before_apply'] = db_fingerprint(data)
        return {'actual_frozen_mcp': True, 'embedded_production_key_accepted': True,
                'feed_and_signature_configured': True, 'compiled_repository_binding_verified': True,
                'waiting_for_idle_observed': True,
                'mcp_process_closed': True, 'copied_external_native_runner_scheduled': True}
    helpers.check(report, 'compiled_prepare_and_schedule', schedule)

    def applied():
        journal = wait_for_update(manager)
        # Preserve bounded diagnostics even when the behavioral assertion fails.
        # Never include raw child output or synthetic absolute paths in reports.
        report['observed_apply_status'] = journal.get('status')
        report['observed_preserved_file_count'] = len(journal.get('preserved_files', []))
        report['observed_project_refresh_required'] = bool(journal.get('project_refresh_required'))
        error = journal.get('error', '')
        report['apply_error_flags'] = {name: needle in error for name, needle in (
            ('native_health', '자체 검사'), ('version_identity', '실행 버전'),
            ('project_refresh', '프로젝트'), ('permission', 'Permission'),
            ('file_in_use', 'WinError 32'), ('invalid_handle', 'WinError 6'),
            ('access_denied', 'WinError 5'),
            ('missing_file', 'WinError 2'), ('decode', 'codec'),
        )}
        require(journal['status'] == 'partial' and journal.get('preserved_files'), 'custom_project_expected_partial_missing')
        require(tree_hashes(target) == expected_new, 'compiled_applied_payload_hash_mismatch')
        require(tree_hashes(Path(journal['work']) / 'previous') == before_code, 'compiled_previous_code_not_preserved')
        require(load_json((target / helpers.RELEASE_FILE).read_bytes()) == new, 'compiled_new_release_marker_mismatch')
        after = db_fingerprint(data)
        require(after == report['database_fingerprint_before_apply'], 'database_changed_during_apply')
        report['database_fingerprint_after_apply'] = after
        preserved_files(preserved)
        require(user_fingerprint(data) == user_before, 'user_records_changed_during_apply')
        catalog = source_catalog_read(data)
        return {'external_native_updater': True, 'outcome': journal['status'], 'payload_hashes_equal': True,
                'database_fingerprint_equal': True, 'custom_files_preserved': True,
                'catalog_preservation': catalog,
                'mcp_version_verified_claimed': False}
    helpers.check(report, 'compiled_external_native_apply', applied)

    def fresh():
        native_self_test(target, root / 'after-self-test.json', new)
        repository_binding(target, data, new)
        status = mcp(target, data, new, {'action': 'status'}, catalog=True)
        require(status.get('mcp_version_verified') is True and status.get('installed', {}).get('release_id') == new['release_id'],
                'fresh_new_runtime_not_verified')
        preserved_files(preserved)
        require(user_fingerprint(data) == user_before and tree_hashes(target) == expected_new, 'fresh_runtime_changed_user_data_or_code')
        require(digest(args.installed_zip) == report['installed_zip_sha256']
                and digest(args.update_package) == report['update_package_sha256'], 'input_packages_changed')
        report['user_records_fingerprint_before'] = user_before
        report['user_records_fingerprint_after'] = user_fingerprint(data)
        return {'actual_new_frozen_mcp': True, 'mcp_version_verified_during_live_tool_call': True,
                'custom_rules_config_and_legacy_preserved': True, 'user_records_unchanged': True,
                'catalog_preservation': status['catalog_preservation'],
                'input_package_hashes_unchanged': True}
    helpers.check(report, 'compiled_fresh_mcp_and_preservation', fresh)


def run_probe(args):
    report = {'format': 'career-room-production-update-probe/1', 'ok': False, 'status': 'not_run',
              'platform': sys.platform, 'synthetic_data_only': True, 'compiled_trust_injected': False,
              'scenarios': [{'name': name, 'status': 'not_run'} for name in SCENARIOS],
              'limitations': list(LIMITATIONS), 'temporary_workspace_cleaned': None}
    root = None
    try:
        _regular(args.installed_zip)
        _regular(args.update_package)
        if sys.platform not in ('darwin', 'win32'):
            report.update(status='unsupported', reason='actual_mac_or_windows_host_required')
            return report, 2
        base = Path(tempfile.gettempdir()).resolve()
        require(not base.is_relative_to(PROJECT), 'temporary_directory_inside_checkout')
        root = Path(tempfile.mkdtemp(prefix='cr-production-probe-', dir=base)).resolve()
        with helpers.isolated_environment(root / 'environment'):
            exercise(args, root, report)
        require(all(item['status'] == 'passed' for item in report['scenarios']), 'incomplete_native_probe')
        report.update(ok=True, status='passed', phase='complete')
    except Exception as exc:
        report.update(ok=False, status='failed', error={
            'code': exc.code if isinstance(exc, ProbeFailure) else 'probe_exception',
            'exception_type': type(exc).__name__})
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
    parser.add_argument('--installed-zip', type=Path, required=True)
    parser.add_argument('--update-package', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args(argv)
    args.installed_zip, args.update_package = args.installed_zip.absolute(), args.update_package.absolute()
    require(not args.report.exists() and not args.report.is_symlink(), 'report_already_exists')
    report, code = run_probe(args)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(json.dumps({'ok': report['ok'], 'status': report['status'], 'report': str(args.report.absolute())}, ensure_ascii=False))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
