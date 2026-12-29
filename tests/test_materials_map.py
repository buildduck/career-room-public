"""Synthetic SQLite contracts for the bounded experience/material sidecar."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import multiprocessing
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backups
import importers
from interviews import ConflictError
import materials_map
from materials_map import MaterialsMap
from store import Store


def _process_mutation(directory, payload, gate, results):
    """Spawned workers open only the test's temporary SQLite store."""
    store = Store(directory, recover=False, create=False)
    try:
        gate.wait(timeout=15)
        try:
            result = MaterialsMap(store).mutate(payload)
            results.put(('ok', result['revision']))
        except ConflictError as exc:
            results.put(('conflict', exc.current_state['revision']))
        except Exception as exc:
            results.put(('error', repr(exc)))
    finally:
        store.close()


class MaterialsMapTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-materials-map-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.store = Store(self.directory / 'source', recover=False)
        self.addCleanup(self.store.close)
        self.graph = MaterialsMap(self.store)

    def document(self, identifier='doc', **fields):
        row = dict(id=identifier, scope='shared', status='active', doc_type='reference',
                   text='[합성] 저장한 참고 원문; 자동으로 확인된 경험이 아닙니다.',
                   source=dict(path='synthetic/folder/reference.md'))
        row.update(fields)
        return self.store.put('career_documents', row)

    def memory(self, identifier='experience', **fields):
        row = dict(id=identifier, scope='shared', status='active', kind='experience',
                   content='[합성] 테스트 프로젝트에서 구현을 담당했다.', subject='self')
        row.update(fields)
        return self.store.put('memories', row)

    def mutate(self, action, **fields):
        data = dict(action=action, request_id=uuid.uuid4().hex,
                    revision=self.graph.read()['revision'], include_personal=False)
        data.update(fields)
        return self.graph.mutate(data)

    def group(self, **fields):
        data = dict(title='[합성] 경험 폴더', document_ids=['doc'], scope='shared')
        data.update(fields)
        result = self.mutate('create_group', **data)
        return next(node['id'] for node in reversed(result['nodes']) if node['id'].startswith('group:'))

    @staticmethod
    def nodes(snapshot):
        return {node['id']: node for node in snapshot['nodes']}

    def state(self):
        return self.store.get('settings', 'experience_map')

    def test_default_empty_read_is_pure_and_schema_is_stable(self):
        with patch.object(self.store, 'put', side_effect=AssertionError('no writes')):
            result = self.graph.read()
        self.assertEqual(result, dict(revision=0, nodes=[dict(id='root', label='내 경험과 자료',
            kind='root', scope='shared', importance=3, importance_source='default')], edges=[],
            stats=dict(documents=0, experiences=0, unassigned=0), truncated=False))
        self.assertEqual(self.store.list('settings'), [])
        self.assertFalse(self.store.db.in_transaction)

    def test_catalog_projection_keeps_current_sources_corrections_and_user_metadata_read_only(self):
        import hashlib
        import importlib.util
        from experience_catalog import ExperienceCatalog
        spec=importlib.util.spec_from_file_location('map_scale_fixture',Path(__file__).with_name('test_experience_catalog_performance.py'))
        fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
        fixture.populate(self.store,groups=5,claims_per_group=2)
        gid=f'{1:032x}';nid='experience:'+gid
        corrected=self.store.save_memory(dict(kind='experience',scope='shared',content='합성 사용자가 정정한 본인 역할',supersedes=f'{100000:032x}'))
        ExperienceCatalog(self.store).migrate()
        group=self.store.get('representative_experiences',gid)
        group.update(title='합성 사용자 수정 제목',summary='합성 사용자 수정 요약',importance=5,importance_source='user',
                     user_fields=['title','summary','importance'],derived_claim_ids=[corrected['id'],f'{100001:032x}'])
        self.store.put('representative_experiences',group)
        self.store.update('career_documents',f'{1002:032x}',scope='personal')
        self.store.update('career_documents',f'{1003:032x}',status='deleted')
        self.store.update('career_documents',f'{1004:032x}',text='합성 원문 변경, 이전 sha 보존')
        source=self.store.get('career_documents',f'{1001:032x}')
        memory=self.store.get('memories',f'{100008:032x}')
        memory['evidence'].append(dict(document_id=source['id'],sha256=source['sha256'],text_sha256=hashlib.sha256(source['text'].encode()).hexdigest()))
        self.store.put('memories',memory)
        before=self.store.db.execute('SELECT kind,id,data FROM records ORDER BY kind,id').fetchall()
        self.store.db.execute('PRAGMA query_only=ON')
        try:
            with patch.object(self.store,'list',side_effect=AssertionError('metadata only')),patch.object(self.store,'get',side_effect=AssertionError('metadata only')):
                overview=self.graph.read();focused=self.graph.focus(nid)
            nodes=self.nodes(overview)
            self.assertEqual(nodes[nid]['label'],'합성 사용자 수정 제목')
            self.assertEqual(nodes[nid]['description'],'합성 사용자 수정 요약')
            self.assertEqual((nodes[nid]['importance'],nodes[nid]['importance_source']),(5,'user'))
            self.assertEqual(overview['stats']['claims'],4)
            for index in (2,3,4):self.assertNotIn('experience:'+f'{index:032x}',nodes)
            self.assertEqual(nodes['experience:'+f'{5:032x}']['document_count'],2)
            self.assertIn('document:'+source['id'],self.nodes(focused))
            self.assertEqual(before,self.store.db.execute('SELECT kind,id,data FROM records ORDER BY kind,id').fetchall())
        finally:self.store.db.execute('PRAGMA query_only=OFF')
        self.store.update('career_documents',source['id'],scope='personal')
        fresh=self.nodes(self.graph.read())
        self.assertNotIn(nid,fresh)
        self.assertEqual(fresh['experience:'+f'{5:032x}']['document_count'],1)

    def test_catalog_streamed_secondary_projection_deduplicates_and_keeps_source_gates(self):
        import importlib.util
        spec=importlib.util.spec_from_file_location('map_secondary_fixture',Path(__file__).with_name('test_experience_catalog_performance.py'))
        fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
        fixture.populate(self.store,groups=4,claims_per_group=2)
        gid=f'{1:032x}';nid='experience:'+gid
        original=self.store.get('memories',f'{100000:032x}')
        secondary=self.store.get('memories',f'{100002:032x}')['evidence'][0]
        posting=self.store.get('memories',f'{100004:032x}')['evidence'][0]
        generated=self.store.get('memories',f'{100006:032x}')['evidence'][0]
        self.store.put('memories',dict(original,evidence=[original['evidence'][0]]*2+
            [secondary,secondary,dict(secondary,sha256='bad'),dict(secondary,text_sha256='bad'),posting,generated]))
        # No primary is also valid: its secondary link must still be checked.
        no_primary=self.store.get('memories',f'{100001:032x}')
        self.store.put('memories',dict(no_primary,source_document_id=None,evidence=[secondary]))
        self.store.update('career_documents',f'{1003:032x}',doc_type='posting')
        self.store.update('career_documents',f'{1004:032x}',source_type='assistant')
        before=self.store.db.execute('SELECT kind,id,data FROM records ORDER BY kind,id').fetchall()
        self.store.db.execute('PRAGMA query_only=ON')
        try:
            nodes=self.nodes(self.graph.read())
            self.assertEqual(nodes[nid]['claim_count'],2)
            self.assertEqual(nodes[nid]['document_count'],2)
            focused=self.graph.focus(nid)
            endpoints={e['target'] for e in focused['edges'] if e['source']==nid}
            self.assertEqual(endpoints,{'document:'+f'{1001:032x}','document:'+f'{1002:032x}'})
            self.assertEqual(before,self.store.db.execute('SELECT kind,id,data FROM records ORDER BY kind,id').fetchall())
        finally:self.store.db.execute('PRAGMA query_only=OFF')
        self.store.update('career_documents',f'{1002:032x}',status='revoked')
        self.assertEqual(self.nodes(self.graph.read())[nid]['document_count'],1)
        self.store.update('career_documents',f'{1002:032x}',status='active',scope='personal')
        self.assertEqual(self.nodes(self.graph.read())[nid]['document_count'],1)

    def test_active_sources_only_and_notes_do_not_become_experiences(self):
        self.document('doc', doc_type='experience')
        self.document('old', status='superseded')
        self.document('deleted', status='deleted')
        self.document('unknown-status', status=None)
        self.document('unknown-scope', scope='unknown')
        self.memory()
        self.memory('old-memory', status='superseded')
        for kind in ('context', 'fact', 'goal', 'preference', 'note'):
            self.memory('note-' + kind, kind=kind)
        self.store.put('conversations', dict(id='note', message='[합성] 프로젝트를 했다.', memory_status='pending'))
        result = self.graph.read()
        self.assertEqual(set(self.nodes(result)), {'root', 'document:doc', 'memory:experience',
                                                 'collection:experience', 'collection:unassigned'})
        self.assertEqual(result['stats'], dict(documents=1, experiences=1, unassigned=1))
        self.assertEqual(self.nodes(result)['collection:experience']['kind'], 'collection')
        self.assertNotIn('reference', {edge['relation'] for edge in result['edges']})
        self.assertTrue(all(edge['label'] == '보관' for edge in result['edges'] if edge['source'] == 'root'))

    def test_document_labels_and_memory_descriptions_are_safe_bounded_metadata(self):
        self.document('source-title', title='ignored', source=dict(title='[합성] 원래 제목', path='/private/hidden/source.md'),
                      text='RAW-DOCUMENT-BODY', description='DO-NOT-PROJECT')
        self.document('basename', source=dict(path=r'C:\private\nested\safe.md'))
        self.document('fallback', source={})
        self.memory(content='M' * 900, evidence=[{'quote': 'RAW-MEMORY-EVIDENCE'}])
        result = self.graph.read()
        nodes = self.nodes(result)
        self.assertEqual(nodes['document:source-title']['label'], '[합성] 원래 제목')
        self.assertEqual(nodes['document:basename']['label'], 'safe.md')
        self.assertEqual(nodes['document:fallback']['label'], '자료')
        self.assertEqual(len(nodes['memory:experience']['description']), 800)
        serialized = json.dumps(result)
        for secret in ('RAW-DOCUMENT-BODY', 'DO-NOT-PROJECT', 'RAW-MEMORY-EVIDENCE', '/private/', 'C:'):
            self.assertNotIn(secret, serialized)

    def test_type_buckets_are_explicit_classification_not_semantic_matches(self):
        for typ in ('resume', 'portfolio', 'application', 'past_application', 'experience', 'reference', 'posting', 'unknown'):
            self.document(typ, doc_type=typ)
        self.memory(content='[합성] 이력서 포트폴리오 자기소개서 경험 자료와 같은 단어')
        result = self.graph.read()
        nodes = self.nodes(result)
        self.assertNotIn('collection:unknown', nodes)
        for typ in ('resume', 'portfolio', 'application', 'experience', 'reference', 'posting'):
            self.assertEqual(nodes['collection:' + typ]['kind'], 'collection')
        self.assertTrue(any(edge['source'] == 'collection:application' and edge['target'] == 'document:past_application'
                            and edge['origin'] == 'grouping' and edge['label'] == '자료 유형' for edge in result['edges']))
        self.assertFalse(any(edge['source'] == 'memory:experience' and edge['target'].startswith('document:')
                             for edge in result['edges']))
        self.assertEqual(result['stats']['unassigned'], 8)

    def test_personal_sources_collections_titles_and_ids_are_opt_in(self):
        self.document()
        self.document('secret-document-id', scope='personal', source=dict(title='SECRET TITLE'))
        self.memory('secret-memory-id', scope='personal', content='SECRET MEMORY')
        group_id = self.group(title='SECRET GROUP', document_ids=['doc', 'secret-document-id'],
                              scope='personal', include_personal=True)
        result = self.graph.read()
        serialized = json.dumps(result)
        for secret in ('SECRET', 'secret-document-id', 'secret-memory-id', group_id, 'collection:personal'):
            self.assertNotIn(secret, serialized)
        self.assertEqual(result['stats'], dict(documents=1, experiences=0, unassigned=1))
        private = self.graph.read(include_personal=True)
        self.assertEqual(private['stats'], dict(documents=2, experiences=2, unassigned=0))
        self.assertEqual(self.nodes(private)[group_id]['scope'], 'personal')
        self.assertIn('collection:personal:reference', self.nodes(private))

    def test_scope_is_strict_boolean_and_personal_cannot_be_escalated(self):
        self.document('private', scope='personal')
        for value in (None, 0, 1, 'false', 'true', [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'include_personal'):
                self.graph.read(value)
        for include, scope in ((False, 'shared'), (False, 'personal'), (True, 'shared')):
            with self.subTest(include=include, scope=scope), self.assertRaises(ValueError):
                self.group(document_ids=['private'], scope=scope, include_personal=include)
        with self.assertRaises(ValueError):
            self.group(document_ids=[], scope='personal')
        self.assertEqual(self.store.list('settings'), [])

    def test_user_folder_confirmation_and_links_never_write_memories_or_facts(self):
        self.document()
        self.memory()
        memories = self.store.list('memories')
        group_id = self.group()
        self.assertTrue(self.state()['groups'][0]['confirmed_by_user'])
        result = self.mutate('link', source_id='memory:experience', target_id='document:doc')
        user_edge = next(edge for edge in result['edges'] if edge['relation'] == 'reference')
        self.assertEqual(user_edge['origin'], 'user')
        self.assertIn('사용자', user_edge['label'])
        self.assertEqual(self.nodes(result)[group_id]['kind'], 'experience')
        self.assertEqual(self.store.list('memories'), memories)
        self.assertEqual({kind for kind, in self.store.db.execute('SELECT DISTINCT kind FROM records')},
                         {'career_documents', 'memories', 'settings'})

    def test_importance_positions_are_user_overrides_and_roundtrip(self):
        self.document()
        result = self.mutate('importance', node_id='document:doc', value=5)
        node = self.nodes(result)['document:doc']
        self.assertEqual((node['importance'], node['importance_source']), (5, 'user'))
        self.mutate('position', node_id='document:doc', x=-5000, y=5000.0)
        other = Store(self.store.directory, recover=False, create=False)
        self.addCleanup(other.close)
        node = self.nodes(MaterialsMap(other).read())['document:doc']
        self.assertEqual(node['position'], dict(x=-5000, y=5000.0))
        self.assertEqual((node['importance'], node['importance_source']), (5, 'user'))
        self.assertEqual(self.nodes(self.graph.read())['root']['importance_source'], 'default')

    def test_validation_rejects_bad_payloads_without_any_write(self):
        self.document()
        base = dict(action='position', node_id='document:doc', x=0, y=0, revision=0,
                    include_personal=False, request_id='valid')
        invalid = {'x': [True, None, '1', [], {}, 5000.001, -5001, float('nan'), float('inf'), 10 ** 1000],
                   'y': [False, float('-inf')], 'revision': [True, -1, 1.0, '0', None, 2 ** 53],
                   'request_id': ['', ' ', 'a' * 129, 'bad\nid', 'bad\0id', 1],
                   'include_personal': [1, 0, None, 'true'], 'node_id': ['', 'document:missing', 'memory:missing']}
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, type=type(value).__name__), self.assertRaises(ValueError):
                    self.graph.mutate(dict(base, **{field: value}))
        for value in (True, 0, 6, 1.0, '3', None):
            with self.subTest(importance=value), self.assertRaises(ValueError):
                self.mutate('importance', node_id='document:doc', value=value)
        for value in (None, [], '', 1):
            with self.subTest(payload=value), self.assertRaises(ValueError):
                self.graph.mutate(value)
        for key in base:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                self.graph.mutate({k: v for k, v in base.items() if k != key})
        with self.assertRaises(ValueError):
            self.graph.mutate(dict(base, hidden='extra'))
        self.assertEqual(self.store.list('settings'), [])

    def test_group_validation_actual_sources_title_ids_and_size(self):
        self.document()
        self.document('old', status='superseded')
        for fields in (dict(title=''), dict(title='x' * 81), dict(title='bad\ntitle'),
                       dict(document_ids='doc'), dict(document_ids=['doc', 'doc']),
                       dict(document_ids=['missing']), dict(document_ids=['old']),
                       dict(document_ids=[1]), dict(document_ids=['doc'] * 41), dict(scope='unknown')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.group(**fields)
        self.assertEqual(self.store.list('settings'), [])
        empty = self.group(title='[합성] 빈 폴더', document_ids=[])
        self.assertEqual(self.nodes(self.graph.read())[empty]['kind'], 'experience')

    def test_link_directions_unlink_only_user_reference_and_unassigned_count(self):
        self.document()
        self.memory()
        for source, target in [('document:doc', 'memory:experience'), ('root', 'document:doc'),
                               ('collection:reference', 'document:doc'), ('memory:missing', 'document:doc'),
                               ('memory:experience', 'document:missing'), ('memory:experience', 'root')]:
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                self.mutate('link', source_id=source, target_id=target)
        initial = self.graph.read()
        for edge in initial['edges']:
            with self.assertRaisesRegex(ValueError, '참조 연결'):
                self.mutate('unlink', edge_id=edge['id'])
        linked = self.mutate('link', source_id='memory:experience', target_id='document:doc')
        self.assertEqual(linked['stats']['unassigned'], 0)
        self.mutate('link', source_id='memory:experience', target_id='document:doc')
        self.assertEqual(len(self.state()['manual_edges']), 1)
        edge_id = self.state()['manual_edges'][0]['id']
        result = self.mutate('unlink', edge_id=edge_id)
        self.assertEqual(result['stats']['unassigned'], 1)
        self.assertFalse(any(edge['relation'] == 'reference' for edge in result['edges']))
        group_id = self.group()
        membership = next(edge for edge in self.graph.read()['edges'] if edge['source'] == group_id)
        with self.assertRaisesRegex(ValueError, '참조 연결'):
            self.mutate('unlink', edge_id=membership['id'])

    def test_link_to_personal_source_tightens_group_and_hides_linked_ids(self):
        self.document()
        self.document('private', scope='personal', source=dict(title='PRIVATE'))
        group_id = self.group()
        with self.assertRaises(ValueError):
            self.mutate('link', source_id=group_id, target_id='document:private')
        self.mutate('link', source_id=group_id, target_id='document:private', include_personal=True)
        self.assertEqual(self.state()['groups'][0]['scope'], 'personal')
        self.assertNotIn(group_id, json.dumps(self.graph.read()))
        self.assertNotIn('private', json.dumps(self.graph.read()))
        self.assertEqual(self.graph.read()['stats'], dict(documents=1, experiences=0, unassigned=1))

    def test_scope_change_and_missing_sources_fail_safe_even_above_quota(self):
        self.document()
        self.document('zz-private')
        group_id = self.group(title='SECRET GROUP', document_ids=['doc', 'zz-private'])
        self.store.update('career_documents', 'zz-private', scope='personal')
        for index in range(430):
            self.document('bulk-%04d' % index)
        result = self.graph.read()
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(result['nodes']), materials_map.MAX_NODES)
        self.assertNotIn(group_id, json.dumps(result))
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertNotIn('zz-private', json.dumps(result))
        self.assertEqual(result['stats'], dict(documents=431, experiences=0, unassigned=431))
        private = self.graph.read(True)
        self.assertEqual(self.nodes(private)[group_id]['scope'], 'personal')
        self.store.update('career_documents', 'zz-private', status='superseded')
        self.assertNotIn(group_id, self.nodes(self.graph.read(True)))
        for action, fields in [('importance', dict(node_id=group_id, value=4)),
                               ('create_group', dict(title='retry', document_ids=['zz-private'], scope='personal'))]:
            with self.assertRaises(ValueError):
                self.mutate(action, include_personal=True, **fields)

    def test_deleted_memory_document_and_hidden_edges_cannot_be_mutated(self):
        self.document()
        self.memory()
        self.mutate('link', source_id='memory:experience', target_id='document:doc')
        edge_id = self.state()['manual_edges'][0]['id']
        self.store.update('memories', 'experience', status='superseded')
        self.assertFalse(any(edge['relation'] == 'reference' for edge in self.graph.read()['edges']))
        with self.assertRaises(ValueError):
            self.mutate('unlink', edge_id=edge_id)
        with self.assertRaises(ValueError):
            self.mutate('importance', node_id='memory:experience', value=4)
        self.store.update('career_documents', 'doc', status='deleted')
        with self.assertRaises(ValueError):
            self.mutate('position', node_id='document:doc', x=0, y=0)

    def test_private_memory_links_never_change_public_unassigned_counts(self):
        self.document()
        self.memory(scope='personal')
        self.mutate('link', source_id='memory:experience', target_id='document:doc', include_personal=True)
        public = self.graph.read()
        self.assertEqual(public['stats'], dict(documents=1, experiences=0, unassigned=1))
        self.assertFalse(any(edge['relation'] == 'reference' for edge in public['edges']))
        self.assertEqual(self.graph.read(True)['stats']['unassigned'], 0)

    def test_idempotent_retry_returns_current_snapshot_and_payload_reuse_conflicts(self):
        self.document()
        payload = dict(action='create_group', title='[합성] 멱등 폴더', document_ids=['doc'], scope='shared',
                       request_id='retry-1', revision=0, include_personal=False)
        first = self.graph.mutate(payload)
        self.assertEqual(self.graph.mutate(dict(reversed(list(payload.items())))), first)
        current = self.mutate('importance', node_id='document:doc', value=5)
        self.assertEqual(self.graph.mutate(payload), current)
        self.assertEqual(len(self.state()['groups']), 1)
        for change in (dict(title='다른 제목'), dict(revision=2), dict(include_personal=True)):
            with self.assertRaises(ConflictError) as caught:
                self.graph.mutate(dict(payload, **change))
            self.assertEqual(caught.exception.current_state, {'revision': 2})
            self.assertEqual(caught.exception.request_id, 'retry-1')
        self.store.update('career_documents', 'doc', status='deleted')
        self.assertEqual(self.graph.mutate(payload), self.graph.read())

    def test_stale_revision_conflict_does_not_change_any_state(self):
        self.document()
        self.mutate('importance', node_id='document:doc', value=4)
        before = self.state()
        with self.assertRaises(ConflictError) as caught:
            self.mutate('position', node_id='document:doc', x=1, y=2, revision=0)
        self.assertEqual(caught.exception.current_state, {'revision': 1})
        self.assertEqual(self.state(), before)

    def test_one_write_transaction_no_put_and_outer_transaction_can_roll_back(self):
        self.document()
        with patch.object(self.store, 'put', side_effect=AssertionError('put commits early')), \
             patch.object(self.store, 'write_transaction', wraps=self.store.write_transaction) as transaction:
            self.mutate('importance', node_id='document:doc', value=4)
            self.assertEqual(transaction.call_count, 1)
        before = self.state()
        with self.assertRaisesRegex(RuntimeError, 'outer rollback'):
            with self.store.write_transaction():
                self.mutate('position', node_id='document:doc', x=1, y=2)
                self.assertTrue(self.store.db.in_transaction)
                raise RuntimeError('outer rollback')
        self.assertEqual(self.state(), before)

    def test_sql_failure_rolls_back_revision_receipt_and_group(self):
        self.document()
        self.mutate('importance', node_id='document:doc', value=4)
        before = self.state()
        self.store.db.execute("""CREATE TEMP TRIGGER fail_map BEFORE UPDATE ON records
            WHEN NEW.kind='settings' AND NEW.id='experience_map'
            BEGIN SELECT RAISE(ABORT, 'synthetic map failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'synthetic map failure'):
            self.group()
        self.assertEqual(self.state(), before)
        self.assertFalse(self.store.db.in_transaction)

    def test_no_source_bodies_or_full_records_are_deserialized(self):
        self.document(text='RAW-BODY-SENTINEL' * 100000,
                      source=dict(path='folder/file.md', secret='DO-NOT-LOAD-SOURCE-OBJECT'))
        self.memory(content='M' * 20000, evidence=[dict(quote='MEMORY-EVIDENCE-SENTINEL')])
        self.mutate('importance', node_id='document:doc', value=5)
        original = json.loads
        parsed = []
        def guarded(raw, *args, **kwargs):
            self.assertNotIn('RAW-BODY-SENTINEL', raw)
            self.assertNotIn('DO-NOT-LOAD-SOURCE-OBJECT', raw)
            self.assertNotIn('MEMORY-EVIDENCE-SENTINEL', raw)
            self.assertNotIn('M' * 801, raw)
            parsed.append(raw)
            return original(raw, *args, **kwargs)
        with patch.object(materials_map.json, 'loads', side_effect=guarded), \
             patch.object(self.store, 'get', side_effect=AssertionError('no full get')), \
             patch.object(self.store, 'list', side_effect=AssertionError('no full list')), \
             patch.object(self.store, 'snapshot', side_effect=AssertionError('no full snapshot')):
            result = self.graph.read()
            self.mutate('position', node_id='document:doc', x=10, y=20)
        self.assertEqual(len(result['nodes']), 5)
        self.assertEqual(len(parsed), 3)  # settings only: read, helper read, mutation

    def test_quota_is_honest_and_personal_only_overflow_does_not_leak(self):
        self.document()
        for index in range(420):
            self.document('private-%04d' % index, scope='personal')
        shared = self.graph.read()
        self.assertFalse(shared['truncated'])
        self.assertEqual(shared['stats'], dict(documents=1, experiences=0, unassigned=1))
        result = self.graph.read(True)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['stats']['documents'], 421)
        ids = set(self.nodes(result))
        self.assertLessEqual(len(ids), materials_map.MAX_NODES)
        self.assertTrue(all(edge['source'] in ids and edge['target'] in ids for edge in result['edges']))

    def test_settings_limits_fail_closed_without_evicting_idempotence_receipts(self):
        self.document()
        self.mutate('importance', node_id='document:doc', value=4, request_id='first')
        with patch.object(materials_map, 'MAX_REQUESTS', 1):
            with self.assertRaisesRegex(ValueError, '요청 기록 한도'):
                self.mutate('position', node_id='document:doc', x=0, y=0)
            replay = self.graph.mutate(dict(action='importance', node_id='document:doc', value=4,
                request_id='first', revision=0, include_personal=False))
            self.assertEqual(replay['revision'], 1)
        self.assertEqual(set(self.state()['requests']), {'first'})

    def test_portable_backup_roundtrip_includes_settings_and_request_receipts(self):
        self.document()
        self.document('private', scope='personal')
        self.memory()
        self.group()
        private_group = self.group(title='PRIVATE GROUP', document_ids=['private'], scope='personal', include_personal=True)
        self.mutate('importance', node_id=private_group, value=5, include_personal=True)
        self.mutate('position', node_id='document:doc', x=12.5, y=-7)
        retry = dict(action='link', source_id='memory:experience', target_id='document:doc',
                     request_id='backup-retry', revision=self.graph.read()['revision'], include_personal=False)
        self.graph.mutate(retry)
        raw, manifest = importers.export_backup(self.store, 'synthetic-map-test')
        self.assertEqual(manifest['counts']['settings'], 1)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertEqual(json.loads(archive.read('settings.json'))[0], self.state())
        target = Store(self.directory / 'restored', recover=False)
        self.addCleanup(target.close)
        added = backups.restore_data(target, raw)
        self.assertEqual(added['added']['settings'], 1)
        restored = MaterialsMap(target)
        self.assertEqual(restored.read(), self.graph.read())
        self.assertEqual(restored.read(True), self.graph.read(True))
        self.assertEqual(target.get('settings', 'experience_map'), self.state())
        self.assertEqual(restored.mutate(retry), restored.read())

    def test_multi_statement_read_keeps_one_cross_connection_snapshot(self):
        self.document()
        group_id = self.group()
        before = self.graph.read()
        second = Store(self.store.directory, recover=False, create=False)
        self.addCleanup(second.close)
        sources = self.graph._sources
        def change_scope(*args):
            second.update('career_documents', 'doc', scope='personal')
            return sources(*args)
        with patch.object(self.graph, '_sources', side_effect=change_scope):
            result = self.graph.read()
        self.assertEqual(result, before)
        self.assertNotIn(group_id, self.nodes(self.graph.read()))
        self.assertEqual(self.graph.read()['stats']['documents'], 0)

    def install_navigation_state(self, groups=(), manual_edges=()):
        self.store.put('settings', dict(id='experience_map', revision=7, importance={}, positions={},
            groups=list(groups), manual_edges=list(manual_edges), requests={'retained': 'a' * 64}))

    def late_navigation_sources(self):
        for index in range(1205):
            self.document('bulk-%04d' % index, source=dict(title='자료 %04d' % index,
                path='/private/DO-NOT-EXPOSE/source.md'), text='RAW-BODY-DO-NOT-EXPOSE')
        for index in range(405):
            self.memory('exp-%04d' % index, content='저장된 경험 %04d' % index)
        return 'document:bulk-1204', 'memory:exp-0404'

    def test_late_importance_position_and_retries_preserve_selection_and_receipts(self):
        document, memory = self.late_navigation_sources()
        self.assertNotIn(document, self.nodes(self.graph.read()))
        self.assertIn(document, self.nodes(self.graph.focus(document)))
        importance = dict(action='importance', node_id=document, value=5, revision=0,
                          include_personal=False, request_id='late-importance')
        saved = self.graph.mutate(importance)
        self.assertEqual(self.nodes(saved)[document]['importance'], 5)
        self.assertEqual(saved['revision'], 1)
        self.assertTrue(saved['truncated'])
        self.assertLessEqual(len(saved['nodes']), materials_map.MAX_NODES)
        before = self.state()
        self.assertEqual(self.graph.mutate(importance), saved)
        self.assertEqual(self.state(), before)
        position = dict(action='position', node_id=document, x=12.5, y=-30, revision=1,
                        include_personal=False, request_id='late-position')
        moved = self.graph.mutate(position)
        self.assertEqual(self.nodes(moved)[document]['position'], dict(x=12.5, y=-30))
        self.assertEqual(self.nodes(moved)[document]['importance'], 5)
        self.assertEqual(moved['revision'], 2)
        self.assertEqual(self.graph.mutate(position), moved)
        self.assertEqual(self.graph.mutate(importance), moved)  # current state, not the original reply
        self.assertEqual(set(self.state()['requests']), {'late-importance', 'late-position'})
        self.assertTrue(all(len(digest) == 64 for digest in self.state()['requests'].values()))
        self.assertNotIn(document, self.nodes(self.graph.read()))
        serialized = json.dumps(moved)
        for secret in ('/private/', 'DO-NOT-EXPOSE', 'RAW-BODY'):
            self.assertNotIn(secret, serialized)
        before = self.state()
        for payload in (dict(position, request_id='stale-position', revision=0),
                        dict(importance, value=4), dict(position, include_personal=True)):
            with self.subTest(payload=payload), self.assertRaises(ConflictError):
                self.graph.mutate(payload)
            self.assertEqual(self.state(), before)

    def test_late_link_unlink_validate_both_endpoints_outside_overview(self):
        document, memory = self.late_navigation_sources()
        # Assigned documents outrank experiences, so the new 500th assigned
        # document and its experience both remain outside the normal overview.
        existing = [dict(id='edge:' + uuid.uuid4().hex, source='memory:exp-0000',
                         target='document:bulk-%04d' % index) for index in range(499)]
        self.install_navigation_state(manual_edges=existing)
        for identifier in (document, memory):
            self.assertNotIn(identifier, self.nodes(self.graph.read()))
        link = dict(action='link', source_id=memory, target_id=document, revision=7,
                    include_personal=False, request_id='late-link')
        linked = self.graph.mutate(link)
        self.assertEqual(linked['revision'], 8)
        self.assertEqual(linked['stats']['unassigned'], 705)
        self.assertEqual(self.nodes(linked)[memory]['document_count'], 1)
        self.assertIn(document, self.nodes(linked))
        edge = next(edge for edge in linked['edges'] if edge['source'] == memory and edge['target'] == document)
        self.assertEqual((edge['origin'], edge['relation']), ('user', 'reference'))
        before = self.state()
        self.assertEqual(self.graph.mutate(link), linked)
        self.assertEqual(self.state(), before)
        for identifier in (document, memory):
            self.assertNotIn(identifier, self.nodes(self.graph.read()))
        unlink = dict(action='unlink', edge_id=edge['id'], revision=8,
                      include_personal=False, request_id='late-unlink')
        unlinked = self.graph.mutate(unlink)
        self.assertEqual(unlinked['revision'], 9)
        self.assertIn(memory, self.nodes(unlinked))
        self.assertEqual(self.nodes(unlinked)[memory]['document_count'], 0)
        self.assertEqual(unlinked['stats']['unassigned'], 706)
        self.assertFalse(any(item['id'] == edge['id'] for item in unlinked['edges']))
        self.assertEqual(self.state()['manual_edges'], existing)
        before = self.state()
        # Removed edges have no persisted endpoint hint: retry keeps the existing
        # current-snapshot contract without replaying or changing the receipt.
        self.assertEqual(self.graph.mutate(unlink), self.graph.read())
        self.assertEqual(self.state(), before)
        self.assertEqual(set(before['requests']), {'retained', 'late-link', 'late-unlink'})
        with self.assertRaises(ConflictError):
            self.graph.mutate(dict(link, target_id='document:bulk-1203'))
        self.assertEqual(self.state(), before)

    def test_late_mutations_keep_scope_active_and_group_validation_fail_closed(self):
        document, memory = self.late_navigation_sources()
        self.document('private-late', scope='personal')
        self.document('unknown-late', scope='unknown')
        self.document('inactive-late', status='superseded')
        self.memory('private-late', scope='personal')
        self.memory('inactive-late', status='deleted')
        self.memory('wrong-kind-late', kind='fact')
        group = dict(id='group:' + uuid.uuid4().hex, title='PRIVATE GROUP', scope='shared',
                     document_ids=['bulk-1204', 'private-late'], confirmed_by_user=True)
        hidden_edge = dict(id='edge:' + uuid.uuid4().hex, source='memory:private-late', target=document)
        self.install_navigation_state(groups=[group], manual_edges=[hidden_edge])
        before = self.state()
        operations = [('importance', dict(node_id=identifier, value=4)) for identifier in
                      ('document:private-late', 'document:unknown-late', 'document:inactive-late',
                       'document:missing', 'memory:private-late', 'memory:inactive-late',
                       'memory:wrong-kind-late', group['id'])]
        operations += [('position', dict(node_id='document:inactive-late', x=1, y=2)),
                       ('link', dict(source_id=memory, target_id='document:private-late')),
                       ('link', dict(source_id='memory:private-late', target_id=document)),
                       ('link', dict(source_id=group['id'], target_id=document)),
                       ('unlink', dict(edge_id=hidden_edge['id']))]
        for action, fields in operations:
            with self.subTest(action=action, fields=fields), self.assertRaises(ValueError) as caught:
                self.mutate(action, **fields)
            self.assertEqual(str(caught.exception), materials_map._UNAVAILABLE)
            self.assertEqual(self.state(), before)
        for identifier in ('document:unknown-late', 'document:inactive-late', 'memory:wrong-kind-late'):
            with self.subTest(include_personal=True, identifier=identifier), self.assertRaises(ValueError):
                self.mutate('importance', node_id=identifier, value=4, include_personal=True)
            self.assertEqual(self.state(), before)
        allowed = self.mutate('position', node_id='document:private-late', x=10, y=20, include_personal=True)
        self.assertEqual(self.nodes(allowed)['document:private-late']['position'], dict(x=10, y=20))
        self.assertNotIn('private-late', json.dumps(self.graph.read()))
        self.assertNotIn('PRIVATE GROUP', json.dumps(self.graph.read()))

    def test_late_successful_retries_use_current_visibility_without_writing(self):
        document, memory = self.late_navigation_sources()
        importance = dict(action='importance', node_id=document, value=5, revision=0,
                          include_personal=False, request_id='late-importance')
        self.graph.mutate(importance)
        position = dict(action='position', node_id=document, x=1, y=2, revision=1,
                        include_personal=False, request_id='late-position')
        self.graph.mutate(position)
        link = dict(action='link', source_id=memory, target_id=document, revision=2,
                    include_personal=False, request_id='late-link')
        self.graph.mutate(link)
        before = self.state()
        self.store.update('career_documents', 'bulk-1204', scope='personal')
        for payload in (importance, position, link):
            with self.subTest(action=payload['action']):
                result = self.graph.mutate(payload)
                self.assertNotIn(document, json.dumps(result))
                self.assertEqual(result['revision'], 3)
                self.assertEqual(self.state(), before)
                if payload['action'] == 'link':
                    self.assertIn(memory, self.nodes(result))
                    self.assertEqual(self.nodes(result)[memory]['document_count'], 0)
        self.store.update('memories', 'exp-0404', status='deleted')
        replay = self.graph.mutate(link)
        self.assertNotIn(memory, json.dumps(replay))
        self.assertEqual(replay, self.graph.read())
        self.assertEqual(self.state(), before)

    def test_mutations_inside_overview_preserve_normal_response_order(self):
        self.document()
        self.memory()
        for action, fields in [('importance', dict(node_id='document:doc', value=4)),
                               ('position', dict(node_id='document:doc', x=2, y=3)),
                               ('link', dict(source_id='memory:experience', target_id='document:doc'))]:
            with self.subTest(action=action):
                result = self.mutate(action, **fields)
                self.assertEqual(result, self.graph.read())
        edge_id = self.state()['manual_edges'][0]['id']
        self.assertEqual(self.mutate('unlink', edge_id=edge_id), self.graph.read())

    def test_global_search_and_focus_reach_far_sources_and_explicit_neighbors(self):
        # More than one display quota of assigned documents keeps BOTH ends of
        # the last explicit edge outside the initial overview.
        for index in range(1205):
            self.document('bulk-%04d' % index, doc_type='certificate' if index == 1204 else 'reference',
                source=dict(title='마지막 Straße 한글' if index == 1204 else '자료 %04d' % index))
        for index in range(500):
            self.memory('exp-%04d' % index, content='저장된 경험 %04d' % index)
        links = [dict(id='edge:' + uuid.uuid4().hex, source='memory:exp-%04d' % index,
            target='document:bulk-%04d' % (1204 if index == 499 else index)) for index in range(500)]
        self.install_navigation_state(manual_edges=links)
        before = self.state()
        overview = self.graph.read()
        self.assertNotIn('document:bulk-1204', self.nodes(overview))
        self.assertNotIn('memory:exp-0499', self.nodes(overview))
        self.assertEqual(self.nodes(overview)['root']['document_count'], 1205)
        self.assertEqual(self.nodes(overview)['collection:reference']['document_count'], 1204)
        self.assertEqual(self.nodes(overview)['collection:unassigned']['document_count'], 705)
        self.assertEqual(self.nodes(overview)['collection:certificate']['document_count'], 1)
        for query in ('마지막', 'STRASSE', '한글', 'bulk-1204'):
            with self.subTest(query=query):
                result = self.graph.search(query)
                self.assertEqual([node['id'] for node in result['matches']], ['document:bulk-1204'])
                self.assertEqual((result['total'], result['offset'], result['limit'], result['has_more']), (1, 0, 30, False))
        for selected in ('document:bulk-1204', 'memory:exp-0499', 'collection:certificate'):
            with self.subTest(selected=selected):
                result = self.graph.focus(selected)
                nodes = self.nodes(result)
                self.assertIn(selected, nodes)
                self.assertIn('document:bulk-1204', nodes)
                self.assertTrue(result['truncated'])
                self.assertLessEqual(len(nodes), materials_map.MAX_NODES)
                self.assertLessEqual(len(result['edges']), materials_map.MAX_EDGES)
                self.assertEqual(result['revision'], 7)
                if selected != 'collection:certificate':
                    self.assertIn('memory:exp-0499', nodes)
                    self.assertEqual(nodes['memory:exp-0499']['document_count'], 1)
                    edge = next(edge for edge in result['edges'] if edge['id'] == links[-1]['id'])
                    self.assertEqual((edge['source'], edge['target'], edge['origin'], edge['relation']),
                                     ('memory:exp-0499', 'document:bulk-1204', 'user', 'reference'))
                expected = materials_map._edge('collection:certificate', 'document:bulk-1204', '자료 유형', 'grouping')
                self.assertIn(expected, result['edges'])
                self.assertEqual(result, self.graph.focus(selected))
        self.assertEqual(self.state(), before)

    def test_search_literal_wildcards_unicode_and_metadata_only(self):
        for identifier, title in [('percent', '진행률 100%'), ('underscore', 'Build_Duck'),
                                  ('bracket', '[한글]'), ('quote', "it's literal"),
                                  ('unicode', 'ÉCOLE Straße 한국어')]:
            self.document(identifier, source=dict(title=title))
        self.document('plain', source=dict(path='/private/PRIVATE-PATH-ONLY/report.md'),
                      text='RAW-BODY-ONLY', description='RAW-DESCRIPTION-ONLY')
        self.memory('bounded', content='안전한 경험 ' + 'M' * 900 + 'TAIL-ONLY',
                    evidence=[dict(quote='RAW-EVIDENCE-ONLY')])
        for query, identifier in [('%', 'percent'), ('_', 'underscore'), ('[', 'bracket'),
                                  ("it's", 'quote'), ('école STRASSE', 'unicode'), ('report.md', 'plain')]:
            with self.subTest(query=query):
                self.assertEqual([n['document_id'] for n in self.graph.search(query)['matches']], [identifier])
        for query in ('PRIVATE-PATH-ONLY', '/private/', 'RAW-BODY-ONLY', 'RAW-DESCRIPTION-ONLY',
                      'RAW-EVIDENCE-ONLY', 'TAIL-ONLY', "%' OR 1=1 --"):
            with self.subTest(query=query):
                self.assertEqual(self.graph.search(query)['total'], 0)
        matches = self.graph.search('안전한 경험')['matches']
        self.assertEqual(matches[0]['memory_id'], 'bounded')
        self.assertEqual(len(matches[0]['description']), 800)
        response = json.dumps(self.graph.search(''), ensure_ascii=False)
        for secret in ('/private/', 'PRIVATE-PATH-ONLY', 'RAW-BODY-ONLY', 'RAW-DESCRIPTION-ONLY', 'RAW-EVIDENCE-ONLY'):
            self.assertNotIn(secret, response)
        self.assertEqual(self.store.list('settings'), [])

    def test_parent_pagination_counts_and_stored_group_title(self):
        for index in range(75):
            self.document('item-%03d' % index, doc_type='past_application' if index == 0 else 'application')
        self.memory('experience')
        group = self.group(title='사용자가 지정한 묶음', document_ids=['item-000', 'item-001'])
        self.mutate('link', source_id=group, target_id='document:item-001')  # duplicate membership is counted once
        self.mutate('link', source_id=group, target_id='document:item-002')
        self.mutate('link', source_id='memory:experience', target_id='document:item-003')
        self.mutate('link', source_id='memory:experience', target_id='document:item-004')
        snapshot = self.graph.read()
        self.assertEqual(self.nodes(snapshot)[group]['document_count'], 3)
        self.assertEqual(self.nodes(snapshot)['memory:experience']['document_count'], 2)
        self.assertEqual(self.nodes(snapshot)['collection:application']['document_count'], 75)
        self.assertEqual(self.nodes(snapshot)['collection:unassigned']['document_count'], 70)
        found = self.graph.search('사용자가 지정한 묶음')['matches']
        self.assertEqual([(node['id'], node['label'], node['document_count']) for node in found],
                         [(group, '사용자가 지정한 묶음', 3)])
        identifiers = []
        for offset in (0, 30, 60):
            page = self.graph.search('', parent_id='collection:application', offset=offset)
            self.assertEqual((page['total'], page['offset'], page['limit'], page['has_more']),
                             (75, offset, 30, offset < 60))
            identifiers.extend(node['document_id'] for node in page['matches'])
        self.assertEqual(identifiers, ['item-%03d' % index for index in range(75)])
        self.assertEqual(self.graph.search(' ', parent_id='collection:application', limit=60)['total'], 75)
        for parent, expected in ((group, ['item-001', 'item-002']), ('memory:experience', ['item-004'])):
            page = self.graph.search('', parent_id=parent, offset=1, limit=2)
            self.assertEqual([node['document_id'] for node in page['matches']], expected)
            self.assertFalse(page['has_more'])
        filtered = self.graph.search('item-002', parent_id=group)
        self.assertEqual([node['document_id'] for node in filtered['matches']], ['item-002'])
        self.assertEqual(self.graph.search('item-004', parent_id=group)['total'], 0)
        self.assertEqual(self.graph.search('item-000', parent_id='collection:unassigned')['total'], 0)
        self.assertEqual(self.graph.search('', parent_id='root'), self.graph.search('', parent_id='all'))
        beyond = self.graph.search('', parent_id=group, offset=10 ** 100)
        self.assertEqual((beyond['total'], beyond['matches'], beyond['has_more']), (3, [], False))

    def test_navigation_exact_scopes_active_experiences_and_fail_closed_groups(self):
        self.document('shared', source=dict(title='공개 자료'))
        self.document('private', scope='personal', source=dict(title='SECRET 자료'))
        self.document('unknown', scope='unknown', source=dict(title='HIDDEN unknown'))
        self.document('missing-scope', scope=None)
        self.document('inactive', status='superseded')
        self.memory('shared-memory', content='공개 경험')
        self.memory('private-memory', scope='personal', content='SECRET 경험')
        self.memory('unknown-memory', scope='unknown')
        self.memory('inactive-memory', status='deleted')
        self.memory('not-experience', kind='fact')
        groups = [dict(id='group:' + uuid.uuid4().hex, title=title, scope='shared', document_ids=ids,
                       confirmed_by_user=True) for title, ids in (
                           ('SECRET 혼합', ['shared', 'private']), ('HIDDEN unknown', ['shared', 'unknown']),
                           ('HIDDEN missing', ['missing']), ('HIDDEN inactive', ['inactive']))]
        edges = [dict(id='edge:' + uuid.uuid4().hex, source='memory:private-memory', target='document:shared')]
        self.install_navigation_state(groups, edges)
        for result in (self.graph.search(''), self.graph.focus('document:shared')):
            serialized = json.dumps(result, ensure_ascii=False)
            for secret in ('SECRET', 'HIDDEN', 'private', 'unknown', 'inactive', 'missing', 'not-experience'):
                self.assertNotIn(secret, serialized)
        private = self.graph.search('', include_personal=True)
        private_nodes = {node['id']: node for node in private['matches']}
        self.assertEqual(private_nodes[groups[0]['id']]['scope'], 'personal')
        self.assertEqual(private_nodes[groups[0]['id']]['label'], 'SECRET 혼합')
        self.assertEqual(private_nodes[groups[0]['id']]['document_count'], 2)
        self.assertEqual([node['document_id'] for node in self.graph.search('', parent_id=groups[0]['id'],
                          include_personal=True)['matches']], ['private', 'shared'])
        self.assertEqual(self.nodes(self.graph.focus('document:shared'))['collection:unassigned']['document_count'], 1)
        hidden = ['document:private', 'document:unknown', 'document:inactive', 'memory:private-memory',
                  'memory:unknown-memory', 'memory:inactive-memory', 'memory:not-experience',
                  groups[0]['id'], groups[1]['id'], groups[2]['id'], groups[3]['id'],
                  'collection:personal:reference', 'document:missing']
        errors = []
        for identifier in hidden:
            with self.subTest(identifier=identifier), self.assertRaises(ValueError) as caught:
                self.graph.focus(identifier)
            errors.append(str(caught.exception))
        self.assertEqual(set(errors), {materials_map._UNAVAILABLE})
        for identifier in ('memory:private-memory', 'memory:not-experience', groups[0]['id'],
                           groups[1]['id'], 'collection:personal:reference', 'document:shared'):
            with self.subTest(parent=identifier), self.assertRaisesRegex(ValueError, '^' + materials_map._UNAVAILABLE + '$'):
                self.graph.search('', parent_id=identifier)
        for identifier in ('document:unknown', 'memory:inactive-memory', groups[1]['id']):
            with self.subTest(include_personal=True, identifier=identifier), self.assertRaises(ValueError):
                self.graph.focus(identifier, include_personal=True)

    def test_collection_membership_does_not_join_a_memory_with_the_same_source_id(self):
        self.document('same-id', doc_type='portfolio')
        self.memory('same-id')
        self.document('actual-reference', doc_type='reference')
        page = self.graph.search('', parent_id='collection:reference')
        self.assertEqual(page['total'], 1)
        self.assertEqual([node['document_id'] for node in page['matches']], ['actual-reference'])
        page = self.graph.search('', parent_id='collection:portfolio')
        self.assertEqual(page['total'], 1)
        self.assertEqual([node['document_id'] for node in page['matches']], ['same-id'])

    def test_search_focus_only_bounded_sql_projections_without_source_loads(self):
        self.document(text='RAW-BODY-SENTINEL' * 100000,
                      source=dict(path='/private/SECRET-DIRECTORY/file.md', secret='RAW-SOURCE-OBJECT'))
        self.memory(content='M' * 20000, evidence=[dict(quote='RAW-EVIDENCE')])
        self.mutate('importance', node_id='document:doc', value=5)
        before = self.state()
        original = json.loads
        parsed = []
        def guarded(raw, *args, **kwargs):
            for sentinel in ('RAW-BODY-SENTINEL', 'RAW-SOURCE-OBJECT', 'RAW-EVIDENCE', 'M' * 801):
                self.assertNotIn(sentinel, raw)
            parsed.append(raw)
            return original(raw, *args, **kwargs)
        with patch.object(materials_map.json, 'loads', side_effect=guarded), \
             patch.object(self.store, 'get', side_effect=AssertionError('no full get')), \
             patch.object(self.store, 'list', side_effect=AssertionError('no full list')), \
             patch.object(self.store, 'snapshot', side_effect=AssertionError('no full snapshot')), \
             patch.object(self.store, 'put', side_effect=AssertionError('read action must not write')):
            search = self.graph.search('file.md')
            focus = self.graph.focus('document:doc')
        self.assertEqual(len(parsed), 2)  # settings only, never source JSON
        self.assertEqual(search['matches'][0]['importance'], 5)
        for response in (search, focus):
            serialized = json.dumps(response)
            for sentinel in ('/private/', 'SECRET-DIRECTORY', 'RAW-BODY', 'RAW-SOURCE', 'RAW-EVIDENCE'):
                self.assertNotIn(sentinel, serialized)
        self.assertEqual(self.state(), before)

    def test_search_count_and_page_keep_one_database_snapshot(self):
        self.document('doc', source=dict(title='일치 자료'))
        other = Store(self.store.directory, recover=False, create=False)
        self.addCleanup(other.close)
        navigation = self.graph._navigation
        def change_scope(*args):
            result = navigation(*args)
            other.update('career_documents', 'doc', scope='personal')
            return result
        with patch.object(self.graph, '_navigation', side_effect=change_scope):
            page = self.graph.search('일치')
        self.assertEqual(page['total'], 1)
        self.assertEqual([node['id'] for node in page['matches']], ['document:doc'])
        self.assertEqual(self.graph.search('일치')['total'], 0)

    def test_navigation_validation_is_safe_and_never_creates_receipts(self):
        self.document()
        invalid = {'query': [None, True, 0, [], {}, 'q' * 201, 'bad\x00query'],
                   'offset': [True, -1, 1.0, '0', None],
                   'limit': [False, 0, 61, 1.5, '30', None],
                   'include_personal': [1, 0, None, 'false'],
                   'parent_id': [False, 1, [], {}, '', 'document:', 'memory:bad\nid',
                                 'collection:unknown', 'collection:shared:reference', 'group:bad']}
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    arguments = dict(query='')
                    arguments[field] = value
                    self.graph.search(**arguments)
        for identifier in (None, True, 1, {}, [], '', 'all', 'document:', 'document:' + 'x' * 161,
                           'memory:bad\nid', 'group:bad', 'collection:unknown'):
            with self.subTest(focus=identifier), self.assertRaises(ValueError):
                self.graph.focus(identifier)
        for value in (None, 0, 1, 'true'):
            with self.subTest(include_personal=value), self.assertRaises(ValueError):
                self.graph.focus('document:doc', include_personal=value)
        for payload in (None, [], {}, dict(action='search'), dict(action='focus'),
                        dict(action='search', query='', raw_text='forbidden'),
                        dict(action='focus', node_id='document:doc', revision=0)):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.graph.navigate(payload)
        self.assertEqual(self.store.list('settings'), [])

    def test_authenticated_http_search_focus_and_validation(self):
        from server import CareerApp, LocalServer
        # Exercise the real handler/dispatch without starting application workers
        # or connecting any user workspace. Only this test's temporary store exists.
        app = object.__new__(CareerApp)
        app.store, app.token = self.store, 'synthetic-map-token'
        server = LocalServer(0, app)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        def stop():
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        self.addCleanup(stop)
        self.document(source=dict(title='HTTP 자료'))
        self.document('private', scope='personal')
        endpoint = 'http://127.0.0.1:%d/api/materials/map' % server.server_address[1]
        def request(payload, token=app.token, **headers):
            headers['Content-Type'] = 'application/json'
            if token is not None:
                headers['X-Career-Token'] = token
            return urlopen(Request(endpoint, data=json.dumps(payload).encode(), headers=headers), timeout=5)
        for payload in (dict(action='search', query='HTTP'), dict(action='focus', node_id='document:doc')):
            for token in (None, 'invalid'):
                with self.subTest(action=payload['action'], token=token), self.assertRaises(HTTPError) as caught:
                    request(payload, token=token)
                self.assertEqual(caught.exception.code, 403)
            with request(payload) as response:
                result = json.load(response)
                self.assertEqual(response.status, 200)
                self.assertNotIn('document:private', json.dumps(result))
                self.assertIn('document:doc', json.dumps(result))
            with self.assertRaises(HTTPError) as caught:
                request(payload, Origin='https://untrusted.example')
            self.assertEqual(caught.exception.code, 403)
        for payload in (dict(action='search', query='', limit=61), dict(action='search', query='', include_personal=1),
                        dict(action='focus', node_id='document:private'), dict(action='focus', node_id='document:missing')):
            with self.subTest(payload=payload), self.assertRaises(HTTPError) as caught:
                request(payload)
            self.assertEqual(caught.exception.code, 400)
        self.assertEqual(self.store.list('settings'), [])

    def test_two_connections_atomic_revision_and_same_request(self):
        self.document()
        second = Store(self.store.directory, recover=False, create=False)
        self.addCleanup(second.close)
        gate = threading.Barrier(2)
        def save(graph, request_id):
            gate.wait(timeout=5)
            try:
                return graph.mutate(dict(action='position', node_id='document:doc', x=1, y=2,
                    request_id=request_id, revision=0, include_personal=False))['revision']
            except ConflictError:
                return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(save, graph, request_id) for graph, request_id in
                       [(self.graph, 'first'), (MaterialsMap(second), 'second')]]
            self.assertCountEqual([result.result(timeout=10) for result in results], [1, 'conflict'])
        # A second pair with identical payloads creates exactly one new revision.
        gate = threading.Barrier(2)
        payload = dict(action='create_group', title='once', document_ids=['doc'], scope='shared',
                       request_id='same', revision=1, include_personal=False)
        def repeat(graph):
            gate.wait(timeout=5)
            return graph.mutate(payload)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(repeat, self.graph)
            b = pool.submit(repeat, MaterialsMap(second))
            self.assertEqual(a.result(timeout=10), b.result(timeout=10))
        self.assertEqual(len(self.state()['groups']), 1)
        self.assertEqual(self.state()['revision'], 2)

    def process_race(self, payloads):
        context = multiprocessing.get_context('spawn')
        gate, results = context.Barrier(2), context.Queue()
        workers = []
        try:
            for payload in payloads:
                worker = context.Process(target=_process_mutation,
                                         args=(str(self.store.directory), payload, gate, results))
                workers.append(worker)
                worker.start()
            actual = [results.get(timeout=25) for _ in workers]
            for worker in workers:
                worker.join(timeout=10)
                self.assertEqual(worker.exitcode, 0)
            return actual
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                    worker.join(timeout=5)
            results.close()
            results.join_thread()

    def test_cross_process_revision_race(self):
        self.document()
        payloads = [dict(action='importance', node_id='document:doc', value=index + 4,
                         request_id='process-' + str(index), revision=0, include_personal=False) for index in range(2)]
        self.assertCountEqual(self.process_race(payloads), [('ok', 1), ('conflict', 1)])
        self.assertEqual(self.state()['revision'], 1)
        self.assertEqual(len(self.state()['requests']), 1)

    def test_cross_process_identical_request_creates_exactly_one_group(self):
        self.document()
        payload = dict(action='create_group', title='[합성] 프로세스 멱등 폴더', document_ids=['doc'], scope='shared',
                       request_id='same-process-request', revision=0, include_personal=False)
        self.assertEqual(self.process_race([payload, payload]), [('ok', 1), ('ok', 1)])
        self.assertEqual(self.state()['revision'], 1)
        self.assertEqual(len(self.state()['groups']), 1)
        self.assertEqual(len(self.state()['requests']), 1)

    def test_cross_process_reused_request_id_with_different_payload_conflicts(self):
        self.document()
        payload = dict(action='importance', node_id='document:doc', value=4,
                       request_id='colliding-process-request', revision=0, include_personal=False)
        self.assertCountEqual(self.process_race([payload, dict(payload, value=5)]), [('ok', 1), ('conflict', 1)])
        self.assertEqual(self.state()['revision'], 1)
        self.assertEqual(len(self.state()['requests']), 1)


if __name__ == '__main__':
    unittest.main()
