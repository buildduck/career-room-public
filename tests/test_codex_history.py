"""Synthetic-only history import tests. Never consult the developer's Codex home."""
import hashlib
import json
import multiprocessing
import ntpath
import os
import posixpath
import sqlite3
import tempfile
import threading
import traceback
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import codex_history as history
from codex_history import CodexHistory
from store import Store


def response(text, role='user', **extra):
    return dict(type='response_item', timestamp='2026-10-14T01:00:00Z',
                payload=dict(type='message', role=role, content=[dict(type='input_text', text=text)], **extra))


def event(text, **extra):
    return dict(type='event_msg', timestamp='2026-10-14T01:00:00Z',
                payload=dict(type='user_message', message=text, **extra))


def turn(identifier):
    return dict(type='turn_context', payload=dict(turn_id=identifier))


def encoded(rows):
    return b''.join((json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8') for row in rows)


def process_import(directory, home, scan_id, ids, scope, start, output):
    """Independent SQLite connections in independent spawned processes."""
    store = None
    phase = 'store_open'
    try:
        store = Store(directory, recover=False)
        api = CodexHistory(store, home)
        phase = 'wait_for_start'
        start.wait(10)
        phase = 'import'
        output.put(api.call('import', scan_id=scan_id, candidate_ids=ids, scope=scope, confirmed=True))
    except Exception as exc:
        # Report locations only: no exception message, source text or locals.
        output.put(dict(error=type(exc).__name__, phase=phase,
                        frames=[dict(file=Path(frame.filename).name, line=frame.lineno, function=frame.name)
                                for frame in traceback.extract_tb(exc.__traceback__)]))
    finally:
        if store is not None:
            store.close()


class CwdNormalizationTest(unittest.TestCase):
    def test_metadata_paths_are_normalized_independently_of_host_os(self):
        paths = {
            '/synthetic/project/./nested/..': '/synthetic/project',
            '/C:/Synthetic/project': '/C:/Synthetic/project',
            'C:/Synthetic/Project/./nested/..': r'C:\Synthetic\Project',
            r'C:\Synthetic\Project': r'C:\Synthetic\Project',
            '//server/share/Project/./nested/..': r'\\server\share\Project',
        }
        for host_path in (posixpath, ntpath):
            with patch.object(history, 'os', SimpleNamespace(path=host_path)):
                for raw, expected in paths.items():
                    with self.subTest(host=host_path.__name__, path=raw):
                        self.assertEqual(history._cwd(raw), expected)

    def test_relative_and_drive_relative_metadata_paths_remain_rejected(self):
        for value in ('relative/project', 'C:relative', r'\root-relative', '', None, '/bad\x00path'):
            with self.subTest(path=value), self.assertRaises(ValueError):
                history._cwd(value)


class CodexHistoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / 'synthetic-codex'
        self.home.mkdir()
        self.database = self.home / 'state_5.sqlite'
        with closing(sqlite3.connect(self.database)) as db:
            db.execute('CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, '
                       'rollout_path TEXT, archived INTEGER, source TEXT)')
            db.commit()
        self.data = self.root / 'app-data'
        self.store = Store(self.data, recover=False)
        self.addCleanup(self.store.close)
        self.api = CodexHistory(self.store, self.home)
        self.sequence = 0

    def session(self, messages=None, project='/synthetic/unopened/project', title='합성 대화 제목',
                source='cli', metadata_source=None, archived=False, updated=None):
        self.sequence += 1
        sid = f'synthetic-session-{self.sequence}'
        relative = ('archived_sessions' if archived else 'sessions') + f'/2026/10/14/{sid}.jsonl'
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = dict(type='session_meta', payload=dict(id=sid, cwd=project,
                    timestamp='2026-10-14T00:00:00Z', source=source if metadata_source is None else metadata_source))
        path.write_bytes(encoded([meta] + (messages if messages is not None else [response('합성 사용자 진술입니다.')])) )
        with closing(sqlite3.connect(self.database)) as db:
            db.execute('INSERT INTO threads VALUES (?,?,?,?,?,?,?)',
                       (sid, project, title, updated if updated is not None else self.sequence, str(path),
                        int(archived), json.dumps(source) if not isinstance(source, str) else source))
            db.commit()
        return path

    def scan(self, project=None, **fields):
        listing = self.api.call('projects')
        projects = listing['projects']
        selected = next(p for p in projects if project is None or p['project'] == project)
        return self.api.call('scan', project_id=selected['project_id'], **fields)

    def save(self, scan, scope='shared', ids=None, api=None):
        return (api or self.api).call('import', scan_id=scan['scan_id'],
                                     candidate_ids=ids if ids is not None else [c['id'] for c in scan['candidates']],
                                     scope=scope, confirmed=True)

    def contents(self, scan):
        return [self.api.call('read', scan_id=scan['scan_id'], candidate_id=c['id'])['text']
                for c in scan['candidates']]

    def input_snapshot(self):
        return {str(p.relative_to(self.home)): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.home.rglob('*') if p.is_file()}

    def test_listing_is_metadata_only_readonly_and_never_visits_project(self):
        body = 'TRANSCRIPT_SECRET_BODY_NOT_METADATA'
        self.session([response(body)], project='/definitely/nonexistent/project')
        for name in ('auth.json', 'config.toml', 'global_state.json', '.codex-global-state.json'):
            (self.home / name).write_text('NEVER_READ_THIS', encoding='utf-8')
        before = self.input_snapshot()
        calls = []
        real_connect = sqlite3.connect

        def connect(*args, **kwargs):
            calls.append((args, kwargs))
            return real_connect(*args, **kwargs)

        with patch.object(self.api, '_open', side_effect=AssertionError('No JSONL body reads during DB listing')):
            with patch.object(history.sqlite3, 'connect', side_effect=connect):
                result = self.api.call('projects')
        self.assertTrue(result['available'])
        self.assertEqual(result['projects'][0]['sessions'], 1)
        self.assertEqual(result['projects'][0]['label'], 'project')
        self.assertEqual(set(result), {'available', 'projects', 'warnings', 'limits'})
        self.assertTrue(all('mode=ro' in call[0][0] and call[1]['timeout'] <= 1 for call in calls))
        self.assertNotIn(body, json.dumps(self.store.list('settings')))
        self.assertEqual(before, self.input_snapshot())

    def test_home_default_is_constructor_only_and_does_not_read_until_requested(self):
        with patch.dict(os.environ, {'CODEX_HOME': str(self.home)}):
            api = CodexHistory(self.store)
            self.assertEqual(api._home, self.home)
        with patch.dict(os.environ, {'CODEX_HOME': ''}), patch.object(Path, 'home', return_value=self.root):
            self.assertEqual(CodexHistory(self.store)._home, self.root / '.codex')
        with self.assertRaises(ValueError):
            api.call('projects', home=str(self.home))

    def test_project_id_exact_normalized_cwd_and_recent_order(self):
        self.session([response('old')], project='/synthetic/project/./nested/..', updated=1)
        self.session([response('new')], project='/synthetic/project', updated=9)
        self.session([response('different case')], project='/synthetic/Project', updated=5)
        listing = self.api.projects()
        first = listing['projects'][0]
        self.assertEqual(first['project_id'], hashlib.sha256(b'/synthetic/project').hexdigest())
        self.assertEqual(first['sessions'], 2)
        self.assertEqual(len(listing['projects']), 2)
        scan = self.api.scan(first['project_id'], limit=1)
        self.assertEqual(self.contents(scan), ['new'])
        self.assertTrue(scan['limited'])
        self.assertIn('session_limit', ' '.join(scan['warnings']))

    def test_newest_version_optional_columns_and_corrupt_fallback(self):
        path = self.session()
        newest = self.home / 'state_99.sqlite'
        with closing(sqlite3.connect(newest)) as db:
            db.execute('CREATE TABLE threads (id TEXT,cwd TEXT,rollout_path TEXT)')
            db.execute('INSERT INTO threads VALUES (?,?,?)', ('synthetic-session-1', '/synthetic/unopened/project', str(path)))
            db.commit()
        result = self.api.projects()
        self.assertEqual(result['projects'][0]['sessions'], 1)
        self.assertIn('metadata_columns', ' '.join(result['warnings']))
        self.assertEqual(self.contents(self.api.scan(result['projects'][0]['project_id'])), ['합성 사용자 진술입니다.'])
        newest.write_bytes(b'corrupt synthetic DB')
        result = self.api.projects()
        self.assertEqual(result['projects'][0]['sessions'], 1)
        self.assertIn('metadata_error', ' '.join(result['warnings']))
        self.assertIn('fallback', ' '.join(result['warnings']))

    def test_windows_metadata_keeps_case_and_drive_prefix_boundaries(self):
        self.session([response('old selected')], project='C:/Synthetic/Project/./nested/..', updated=1)
        self.session([response('new selected')], project=r'C:\Synthetic\Project', updated=9)
        self.session([response('different case')], project='C:/Synthetic/project', updated=5)
        self.session([response('POSIX drive-looking name')], project='/C:/Synthetic/Project', updated=4)
        listing = self.api.projects()
        projects = {p['project']: p for p in listing['projects']}
        self.assertEqual(set(projects), {r'C:\Synthetic\Project', r'C:\Synthetic\project', '/C:/Synthetic/Project'})
        selected = projects[r'C:\Synthetic\Project']
        self.assertEqual(selected['sessions'], 2)
        self.assertEqual(selected['project_id'], history._sha(r'C:\Synthetic\Project'))
        self.assertEqual(self.contents(self.api.scan(selected['project_id'])), ['new selected', 'old selected'])

    def test_wal_listing_never_creates_or_changes_sidecars(self):
        self.session()
        with closing(sqlite3.connect(self.database)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute('UPDATE threads SET title=?', ('uncheckpointed',))
            db.commit()
            before = self.input_snapshot()
            result = self.api.projects()
            self.assertIn('sqlite_wal', ' '.join(result['warnings']))
            self.assertEqual(before, self.input_snapshot())

    def test_fallback_reads_index_and_first_meta_only_and_filters_archived_subagents(self):
        first = self.session()
        self.session(archived=True, source={'subagent': {'thread_spawn': {'parent_thread_id': 'parent'}}})
        self.database.unlink()
        (self.home / 'session_index.jsonl').write_bytes(encoded([dict(id='synthetic-session-1', thread_name='index title')]))
        # Invalid/non-UTF8 body must never matter during metadata listing.
        first.write_bytes(first.read_bytes().splitlines(keepends=True)[0] + b'\xffnot-json-or-text\n')
        reader = self.api._open
        visited = []

        @contextmanager
        def guarded(path):
            with reader(path) as (stream, info):
                visited.append(Path(path))
                if Path(path).name == 'session_index.jsonl':
                    yield stream, info
                else:
                    class FirstOnly:
                        def readline(inner, size):
                            self.assertEqual(stream.tell(), 0)
                            self.assertLessEqual(size, history.MAX_META_BYTES + 1)
                            return stream.readline(size)
                    yield FirstOnly(), info

        with patch.object(self.api, '_open', side_effect=guarded):
            result = self.api.projects()
        self.assertEqual(result['projects'][0]['sessions'], 1)
        self.assertIn('subagent', ' '.join(result['warnings']))
        scan = self.api.scan(result['projects'][0]['project_id'])
        self.assertIn('jsonl_error', ' '.join(scan['warnings']))
        self.assertEqual(scan['candidates'], [])
        roster = self.store.get('settings', 'codex_history_projects')
        self.assertEqual(next(iter(roster['projects'].values()))['sessions'][0]['title'], 'index title')
        self.assertTrue(all(p == first or p.name in ('session_index.jsonl', 'synthetic-session-2.jsonl') for p in visited))

    def test_user_text_only_and_query_never_matches_assistant_title_or_other_project(self):
        self.session([response('Assistant needle', role='assistant'),
                      response('Developer needle', role='developer'),
                      response('System needle', role='system'),
                      response('Tool needle', role='tool'),
                      dict(type='response_item', payload=dict(type='reasoning', summary=['analysis needle'])),
                      dict(type='compacted', payload=dict(message='compaction needle')),
                      response('Actual USER statement'), event('event-only statement')], title='needle title')
        self.session([response('Other project needle')], project='/synthetic/other')
        scan = self.scan(project='/synthetic/unopened/project', query='needle')
        self.assertEqual(scan['candidates'], [])
        scan = self.api.scan(self.store.get('settings', 'codex_history_scan')['project_id'], query='UsEr')
        self.assertEqual(self.contents(scan), ['Actual USER statement'])
        scan = self.scan(project='/synthetic/unopened/project')
        self.assertEqual(self.contents(scan), ['Actual USER statement', 'event-only statement'])
        self.assertGreater(scan['excluded_count'], 0)

    def test_passthrough_keeps_only_user_parts_and_does_not_fallback_to_filtered_event(self):
        msg = response('unused')
        msg['payload']['content'] = [dict(type='input_text', text='ambient secret'),
                                    dict(type='input_text', text='직접 쓴 사용자 부분'),
                                    dict(type='input_image', image_url='image secret')]
        msg['payload']['internal_chat_message_metadata_passthrough'] = dict(
            content_item_kinds=['context.environment', 'user.text', 'user.image'])
        reject = response('control secret', internal_chat_message_metadata_passthrough=dict(content_item_kinds=['context.control']))
        malformed = response('must not leak', internal_chat_message_metadata_passthrough=dict(content_item_kinds=[]))
        string_meta = response('string metadata user', internal_chat_message_metadata_passthrough=json.dumps(dict(content_item_kinds=['user.text'])))
        self.session([turn('one'), event('ambient secret\n직접 쓴 사용자 부분'), msg,
                      turn('two'), event('control secret'), reject,
                      turn('three'), event('must not leak'), malformed,
                      turn('four'), string_meta])
        scan = self.scan()
        self.assertEqual(self.contents(scan), ['직접 쓴 사용자 부분', 'string metadata user'])
        self.assertIn('message_format', ' '.join(scan['warnings']))
        serialized = json.dumps(self.store.get('settings', 'codex_history_scan'), ensure_ascii=False)
        self.assertNotIn('직접 쓴 사용자 부분', serialized)
        self.assertNotIn('ambient secret', serialized)
        self.assertNotIn('preview', serialized)

    def test_control_blocks_and_ambient_context_are_not_importable(self):
        pure = ['# AGENTS.md instructions for /x\n<INSTRUCTIONS>do work</INSTRUCTIONS>',
                '# AGENTS.md instructions for /x\nraw rules without a wrapper',
                '<environment_context>secret cwd</environment_context>',
                '<in-app-browser-context>secret page</in-app-browser-context>',
                '<tool_callback>success data</tool_callback>', '<subagent_notification>task done</subagent_notification>',
                'You are a subagent. Implement this task.', 'Chunk ID: synthetic\nProcess exited with code 0']
        mixed = ('# AGENTS.md instructions for /x\n<INSTRUCTIONS>rules</INSTRUCTIONS>\n'
                 '<environment_context>secret env</environment_context>\n'
                 '내가 직접 설명한 내용입니다.\n<in-app-browser-context>secret url</in-app-browser-context>')
        self.session([response(t) for t in pure] + [response(mixed), response('<environment_context/>직접 입력')])
        scan = self.scan()
        self.assertEqual(self.contents(scan), ['내가 직접 설명한 내용입니다.', '직접 입력'])
        self.assertEqual(scan['excluded_count'], len(pure))

    def test_mirrors_deduplicate_but_identical_distinct_turns_remain(self):
        self.session([turn('a'), event('repeated'), response('repeated'),
                      turn('b'), response('repeated'), event('repeated'),
                      turn('c'), event('fallback-only'), turn('d'), event('fallback-only')])
        scan = self.scan()
        self.assertEqual(self.contents(scan), ['repeated', 'repeated', 'fallback-only', 'fallback-only'])
        ids = [c['id'] for c in scan['candidates']]
        self.assertEqual(len(set(ids)), 4)
        scan2 = self.scan()
        self.assertEqual(ids, [c['id'] for c in scan2['candidates']])

    def test_no_turn_mirrors_and_two_response_turns_preserve_multiplicity(self):
        self.session([event('same'), response('same'), response('same'), event('same'),
                      response('distinct'), response('distinct')])
        self.assertEqual(self.contents(self.scan()), ['same', 'same', 'distinct', 'distinct'])

    def test_passthrough_no_turn_mirror_and_explicit_turn_mirror_across_assistant(self):
        mixed = response('unused')
        mixed['payload']['content'] = [dict(type='input_text', text='ambient'), dict(type='input_text', text='actual')]
        mixed['payload']['internal_chat_message_metadata_passthrough'] = dict(content_item_kinds=['context.text', 'user.text'])
        self.session([event('ambient\nactual'), mixed,
                      turn('logical-turn'), response('repeat', turn_id='logical-turn'),
                      response('assistant answer', role='assistant'),
                      dict(type='event_msg', payload=dict(type='task_complete')),
                      event('repeat', turn_id='logical-turn'),
                      turn('new-logical-turn'), response('repeat')])
        self.assertEqual(self.contents(self.scan()), ['actual', 'repeat', 'repeat'])

    def test_nested_control_blocks_and_invalid_content_never_leak(self):
        nested = ('<environment_context>outside secret<environment_context>inner secret</environment_context>'
                  'remaining secret</environment_context>direct text')
        malformed = response('unused')
        malformed['payload']['content'] = None
        self.session([response(nested), malformed])
        scan = self.scan()
        self.assertEqual(self.contents(scan), ['direct text'])
        self.assertIn('message_format', ' '.join(scan['warnings']))

    def test_subagent_metadata_and_session_metadata_are_both_enforced(self):
        self.session(source='subagent_spawn')
        self.session(source={'subagent': {'thread_spawn': {}}})
        self.session(metadata_source={'subagent': {'thread_spawn': {}}})
        listing = self.api.projects()
        self.assertEqual(listing['projects'][0]['sessions'], 1)
        self.assertIn('subagent_excluded', ' '.join(listing['warnings']))
        scan = self.api.scan(listing['projects'][0]['project_id'])
        self.assertEqual(scan['candidates'], [])
        self.assertIn('subagent', ' '.join(scan['warnings']))

    def test_traversal_outside_and_symlink_files_are_rejected(self):
        original = self.session()
        outside = self.root / 'outside.jsonl'
        outside.write_bytes(original.read_bytes())
        for bad in (str(outside), 'sessions/../../outside.jsonl', str(self.home / 'sessions/../../outside.jsonl')):
            with closing(sqlite3.connect(self.database)) as db:
                db.execute('UPDATE threads SET rollout_path=?', (bad,)); db.commit()
            result = self.api.projects()
            self.assertEqual(result['projects'], [])
            self.assertTrue(result['warnings'])
        link = self.home / 'sessions' / 'link.jsonl'; link.symlink_to(outside)
        with closing(sqlite3.connect(self.database)) as db:
            db.execute('UPDATE threads SET rollout_path=?', (str(link),)); db.commit()
        self.assertEqual(self.api.projects()['projects'], [])

    def test_symlink_root_parent_home_and_reparse_are_rejected(self):
        path = self.session()
        scan = self.scan()
        moved = path.parent.with_name('original-day')
        path.parent.rename(moved)
        path.parent.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.contents(scan)
        linked_home = self.root / 'home-link'; linked_home.symlink_to(self.home, target_is_directory=True)
        self.assertFalse(CodexHistory(self.store, linked_home).projects()['available'])
        fake = SimpleNamespace(st_mode=0o100600, st_file_attributes=0x400)
        self.assertTrue(history._linked(fake))
        original_lstat = Path.lstat

        def reparse(p):
            return fake if p == self.database else original_lstat(p)

        with patch.object(Path, 'lstat', reparse):
            result = self.api.projects()
        self.assertIn('symlink/reparse', ' '.join(result['warnings']))

    def test_unavailable_and_fallback_inventory_limits_are_explicit(self):
        missing = CodexHistory(self.store, self.root / 'missing')
        self.assertFalse(missing.projects()['available'])
        for _ in range(3):
            self.session()
        self.database.unlink()
        with patch.object(history, 'MAX_INVENTORY', 2):
            listing = self.api.projects()
        self.assertIn('limit', ' '.join(listing['warnings']))

    def test_bad_action_fields_limits_and_unlisted_ids_have_no_effect(self):
        self.session()
        scan = self.scan()
        pid = self.store.get('settings', 'codex_history_scan')['project_id']
        cases = [('projects', {'path': 'sessions/a.jsonl'}), ('scan', {'project_id': pid, 'home': '/tmp'}),
                 ('scan', {'project_id': 'a' * 64}), ('scan', {'project_id': pid, 'limit': True}),
                 ('scan', {'project_id': pid, 'limit': 0}), ('scan', {'project_id': pid, 'limit': 51}),
                 ('scan', {'project_id': pid, 'query': 'a' * 201}), ('scan', {'project_id': pid, 'query': []}),
                 ('read', {'scan_id': scan['scan_id'], 'candidate_id': '/tmp/fake'}),
                 ('import', {'scan_id': scan['scan_id'], 'candidate_ids': [], 'scope': 'shared', 'confirmed': True}),
                 ('import', {'scan_id': scan['scan_id'], 'candidate_ids': [None], 'scope': 'shared', 'confirmed': True}),
                 ('import', {'scan_id': scan['scan_id'], 'candidate_ids': ['a' * 64] * 101, 'scope': 'shared', 'confirmed': True}),
                 ('import', {'scan_id': scan['scan_id'], 'candidate_ids': ['a' * 64], 'scope': 'shared'}),
                 ('import', {'scan_id': scan['scan_id'], 'candidate_ids': ['a' * 64], 'scope': 'shared', 'confirmed': 1}),
                 ('import', {'scan_id': scan['scan_id'], 'candidate_ids': ['a' * 64], 'scope': 'all', 'confirmed': True}),
                 ('unknown', {}), ([], {})]
        before = self.store.snapshot(('profile', 'memories', 'conversations', 'career_documents', 'settings'))
        for action, fields in cases:
            with self.subTest(action=action, fields=fields), self.assertRaises(ValueError):
                self.api.call(action, **fields)
        self.assertEqual(before, self.store.snapshot(before.keys()))

    def test_stale_scan_id_is_rejected_for_read_and_import(self):
        self.session()
        scan = self.scan()
        self.scan()
        with self.assertRaisesRegex(ValueError, 'stale_scan'):
            self.contents(scan)
        with self.assertRaisesRegex(ValueError, 'stale_scan'):
            self.save(scan)
        self.assertEqual(self.store.list('career_documents'), [])

    def test_full_message_hash_change_beyond_preview_is_rejected(self):
        original = 'x' * 550 + 'old ending'
        path = self.session([response(original)])
        scan = self.scan()
        self.assertEqual(len(scan['candidates'][0]['preview']), 500)
        self.assertEqual(scan['candidates'][0]['length'], len(original))
        path.write_bytes(path.read_bytes().replace(b'old ending', b'new ending'))
        with self.assertRaisesRegex(ValueError, 'source_changed'):
            self.save(scan)
        self.assertEqual(self.store.list('career_documents'), [])

    def test_metadata_change_missing_source_and_replaced_inode_rejected(self):
        path = self.session()
        initial = path.read_bytes()
        scan = self.scan()
        path.write_bytes(initial.replace(b'2026-10-14T00:00:00Z', b'2026-10-15T00:00:00Z'))
        with self.assertRaisesRegex(ValueError, 'source_changed'):
            self.contents(scan)
        path.write_bytes(initial)
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'source_changed'):
            self.save(scan)
        path.write_bytes(initial)
        # Keep the old inode allocated so the replacement cannot reuse it.
        scan = self.scan()
        path.rename(path.with_suffix('.old'))
        path.write_bytes(initial)
        with self.assertRaisesRegex(ValueError, 'source_changed'):
            self.save(scan)

    def test_append_is_ok_and_reread_only_reads_selected_record(self):
        path = self.session([response('selected'), response('not selected')])
        scan = self.scan()
        with path.open('ab') as stream:
            stream.write(encoded([response('later append')]))
        self.assertEqual(self.contents(scan), ['selected', 'not selected'])
        result = self.save(scan, ids=[scan['candidates'][0]['id']])
        doc = self.store.get('career_documents', result['documents'][0]['id'])
        self.assertEqual(doc['text'], 'selected')
        self.assertEqual(doc['source']['title'], '합성 대화 제목')
        self.assertEqual((doc['kind'], doc['source_type'], doc['doc_type']),
                         ('reference', 'codex_user_message', 'codex_history'))
        self.assertIn('진술', doc['limitations'])
        self.assertIn('locator', doc['source'])
        self.assertNotIn('text', result['documents'][0])

    def test_mixed_changed_or_missing_source_fails_entire_batch_before_begin(self):
        self.session([response('good')])
        bad = self.session([response('bad')])
        scan = self.scan()
        good_first = list(reversed([c['id'] for c in scan['candidates']]))
        bad.unlink()
        trace = []
        self.store.db.set_trace_callback(trace.append)
        with self.assertRaisesRegex(ValueError, 'source_changed'):
            self.save(scan, ids=good_first)
        self.store.db.set_trace_callback(None)
        self.assertFalse(any(sql.startswith('BEGIN') for sql in trace))
        self.assertEqual(self.store.list('career_documents'), [])
        with self.assertRaises(ValueError):
            self.save(scan, ids=[good_first[0], 'f' * 64])

    def test_database_failure_rolls_back_entire_batch(self):
        self.session([response('first'), response('second')])
        scan = self.scan()
        self.store.db.execute("CREATE TRIGGER fail_second BEFORE INSERT ON records WHEN "
                              "NEW.kind='career_documents' AND json_extract(NEW.data,'$.text')='second' "
                              "BEGIN SELECT RAISE(ABORT, 'synthetic storage error'); END")
        self.store.db.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.save(scan)
        self.assertEqual(self.store.list('career_documents'), [])
        self.assertFalse(self.store.db.in_transaction)

    def test_scan_is_rechecked_inside_writer_transaction(self):
        self.session()
        scan = self.scan()
        original = self.api._reread

        def race(*args):
            result = original(*args)
            setting = self.store.get('settings', 'codex_history_scan')
            self.store.put('settings', dict(setting, scan_id='f' * 32))
            return result

        with patch.object(self.api, '_reread', side_effect=race), self.assertRaisesRegex(ValueError, 'stale_scan'):
            self.save(scan)
        self.assertEqual(self.store.list('career_documents'), [])

    def test_duplicates_scope_narrowing_versions_and_no_personal_expansion(self):
        self.session([response('same text'), response('same text')])
        scan = self.scan()
        first = self.save(scan)
        self.assertEqual(first['count'], 1)
        self.assertEqual(first['already'], [first['documents'][0]['id']])
        self.assertTrue(first['scope_respected'])
        repeated = self.save(scan, ids=[scan['candidates'][0]['id']] * 40)
        self.assertEqual(repeated['count'], 0)
        self.assertEqual(repeated['already'], [first['documents'][0]['id']])
        narrowed = self.save(scan, scope='personal')
        self.assertEqual(narrowed['count'], 1)
        old = self.store.get('career_documents', first['documents'][0]['id'])
        new = self.store.get('career_documents', narrowed['documents'][0]['id'])
        self.assertEqual((old['status'], old['text']), ('superseded', 'same text'))
        self.assertEqual(old['superseded_by'], new['id'])
        self.assertEqual(new['supersedes'], old['id'])
        wider = self.save(scan, scope='shared')
        self.assertEqual(wider['count'], 0)
        self.assertEqual(wider['already'], [new['id']])
        self.assertEqual(self.store.get('career_documents', new['id'])['scope'], 'personal')
        self.assertTrue(wider['scope_respected'])
        scan = self.scan()
        self.assertTrue(all(c['status'] == 'duplicate' for c in scan['candidates']))

    def test_existing_user_document_rules_dedup_across_source_types(self):
        text = 'same reference content'
        old = self.store.create('career_documents', text=text, sha256=history._sha(text), scope='personal',
                                status='active', source_type='user_document', kind='reference')
        self.session([response(text)])
        result = self.save(self.scan(), 'shared')
        self.assertEqual(result['count'], 0)
        self.assertEqual(result['already'], [old['id']])
        self.assertEqual(len(self.store.list('career_documents')), 1)

    def test_independent_processes_dedup_and_preserve_stricter_scope(self):
        self.session()
        scan = self.scan()
        context = multiprocessing.get_context('spawn')
        start = context.Event()
        output = context.Queue()
        processes = [context.Process(target=process_import, args=(str(self.data), str(self.home), scan['scan_id'],
                     [scan['candidates'][0]['id']], scope, start, output)) for scope in ('shared', 'personal')]
        for process in processes:
            process.start()
            self.addCleanup(lambda p=process: p.terminate() if p.is_alive() else None)
        start.set()
        results = [output.get(timeout=20) for _ in processes]
        for process in processes:
            process.join(20)
            self.assertEqual(process.exitcode, 0)
        self.assertTrue(all('error' not in result for result in results), results)
        active = [d for d in self.store.list('career_documents') if d['status'] == 'active']
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]['scope'], 'personal')
        repeated = self.save(scan, 'shared')
        self.assertEqual(repeated['already'], [active[0]['id']])

    def test_same_scope_concurrent_threads_save_once(self):
        self.session()
        scan = self.scan()
        second = Store(self.data, recover=False)
        self.addCleanup(second.close)
        apis = [self.api, CodexHistory(second, self.home)]
        gate = threading.Barrier(2)
        results = []

        def run(api):
            gate.wait(5)
            results.append(self.save(scan, api=api))

        threads = [threading.Thread(target=run, args=(api,)) for api in apis]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(sorted(r['count'] for r in results), [0, 1])
        self.assertEqual(len(self.store.list('career_documents')), 1)

    def test_message_candidate_session_and_unique_import_limits(self):
        self.session([response(f'message {i}') for i in range(105)])
        scan = self.scan()
        self.assertEqual(len(scan['candidates']), 100)
        self.assertTrue(scan['limited'])
        self.assertIn('candidate_limit', ' '.join(scan['warnings']))
        with self.assertRaisesRegex(ValueError, '40'):
            self.save(scan, ids=[c['id'] for c in scan['candidates'][:41]])
        self.assertEqual(self.save(scan, ids=[c['id'] for c in scan['candidates'][:40]])['count'], 40)

    def test_file_total_line_turn_and_time_limits_report_errors(self):
        self.session([response('normal first'), response('normal second')])
        listing = self.api.projects()
        pid = listing['projects'][0]['project_id']
        cases = [('MAX_FILE_BYTES', 1, 'file_bytes_limit'), ('MAX_TOTAL_BYTES', 5, 'metadata_line_limit'),
                 ('MAX_LINE_BYTES', 10, 'session_line_limit'), ('MAX_LINES', 1, 'session_line_limit'),
                 ('MAX_TURNS', 1, 'turn_limit'), ('MAX_TEXT', 1, 'message_limit'),
                 ('MAX_SECONDS', -1, 'time_limit')]
        for name, limit, code in cases:
            with self.subTest(name=name), patch.object(history, name, limit):
                scan = self.api.scan(pid)
                self.assertTrue(scan['limited'])
                self.assertIn(code, ' '.join(scan['warnings']))

    def test_malformed_json_and_metadata_errors_are_explicit(self):
        path = self.session()
        path.write_bytes(path.read_bytes() + b'not json\n')
        scan = self.scan()
        self.assertEqual(len(scan['candidates']), 1)
        self.assertIn('jsonl_error', ' '.join(scan['warnings']))
        path.write_bytes(b'{}\n')
        scan = self.scan()
        self.assertEqual(scan['candidates'], [])
        self.assertIn('session_meta', ' '.join(scan['warnings']))

    def test_history_inputs_and_other_app_collections_remain_untouched(self):
        self.session([response('reference user statement')])
        for kind in ('profile', 'memories', 'conversations'):
            self.store.put(kind, dict(id='synthetic', text='preexisting', scope='personal'))
        before_history = self.input_snapshot()
        before_app = self.store.snapshot(('profile', 'memories', 'conversations'))
        scan = self.scan()
        self.contents(scan)
        self.save(scan, 'personal')
        self.save(scan, 'shared')
        self.assertEqual(before_history, self.input_snapshot())
        self.assertEqual(before_app, self.store.snapshot(before_app.keys()))


if __name__ == '__main__':
    unittest.main()
