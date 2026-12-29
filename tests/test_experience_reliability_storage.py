"""Storage regressions using synthetic /tmp databases; no model or user configuration."""
import copy
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backups
from experience_catalog import ExperienceCatalog
from store import AfterCommitError, Store
from update_guard import isolated_self_test


class ExperienceReliabilityStorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='career-storage-reliability-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.enterContext(isolated_self_test(self.root))
        self.source = self.new_store('source')
        self.target = self.new_store('target')

    def new_store(self, name):
        store = Store(self.root / name, recover=False)
        self.addCleanup(store.close)
        return store

    def seed(self, store, count=2):
        gid = 'a' * 32
        claims = [store.create('memories', kind='experience', scope='shared', status='active',
                               origin='user', content='합성 원문 ' + str(index)) for index in range(count)]
        group = dict(id=gid, title='합성 원래 제목', summary='합성 사용자 요약',
                     user_fields=['title', 'summary', 'importance'], scope='shared', status='active',
                     importance=4, importance_source='user', use_for_applications=True,
                     derived_claim_ids=[claim['id'] for claim in claims], revision=1,
                     aliases=[], facets={}, parent_id=None)
        store.put('representative_experiences', group)
        for claim in claims:
            store.put('experience_links', dict(id=gid + ':' + claim['id'], experience_id=gid,
                                               claim_id=claim['id'], scope='shared', status='active'))
        store.put('settings', dict(id='experience_catalog', revision=1, initialized=True))
        return gid, claims

    def backup(self, store=None):
        return backups.export_backup(store or self.source, 'synthetic')[0]

    def test_trusted_memory_metadata_matches_legacy_without_memory_requery(self):
        from test_experience_catalog_performance import populate
        populate(self.source,groups=3,claims_per_group=2)
        rows=self.source.list('memories')
        # Both valid and revoked secondary evidence must use the same checks.
        secondary=self.source.get('career_documents',f'{1002:032x}')
        secondary.update(status='revoked')
        self.source.put('career_documents',secondary)
        row=next(r for r in rows if r['source_document_id']==f'{1001:032x}')
        linked=next(r for r in rows if r['source_document_id']==secondary['id'])
        row['evidence']+=copy.deepcopy(linked['evidence'])
        self.source.put('memories',row)
        expected=self.source.memory_records(copy.deepcopy(rows))
        statements=[]
        self.source.db.set_trace_callback(statements.append)
        try:
            actual=self.source.memory_records(copy.deepcopy(rows),_persisted=True)
        finally:self.source.db.set_trace_callback(None)
        self.assertEqual(actual,expected)
        self.assertEqual(len(statements),1)
        self.assertIn("kind='career_documents'",statements[0])
        self.assertNotIn("kind='memories'",statements[0])
        self.assertEqual(self.source.memory_records([],_persisted=True),[])

    def test_arbitrary_memory_rows_cannot_introduce_unpersisted_source_links(self):
        from test_experience_catalog_performance import populate
        populate(self.source,groups=2,claims_per_group=1)
        original=self.source.get('memories',f'{100000:032x}')
        unrelated=self.source.get('memories',f'{100001:032x}')
        forged=dict(copy.deepcopy(unrelated),id=original['id'])
        checked=self.source.memory_records([forged])[0]
        self.assertEqual(checked['status'],'source_stale')
        self.assertTrue(checked['source_stale'])
        self.assertEqual(checked['evidence'],[])
        self.assertEqual(self.source.get('memories',original['id']),original)
        # Evidence-only substitution is also rejected, retaining the valid main source.
        forged=dict(copy.deepcopy(original),evidence=copy.deepcopy(unrelated['evidence']))
        checked=self.source.memory_records([forged])[0]
        self.assertEqual(checked['status'],'active')
        self.assertEqual(checked['evidence'],[])

    def test_catalog_live_snapshot_and_next_read_see_peer_link_change_and_revocation(self):
        from test_experience_catalog_performance import populate
        populate(self.source,groups=2,claims_per_group=1)
        peer=Store(self.source.directory,recover=False,create=False)
        self.addCleanup(peer.close)
        api=ExperienceCatalog(self.source)
        original=self.source.get('memories',f'{100000:032x}')
        replacement=self.source.get('memories',f'{100001:032x}')
        corrected=dict(copy.deepcopy(replacement),id=original['id'],content='합성 최신 원문 연결 정정')
        validate=self.source.memory_records

        def concurrent_change(rows,**kwargs):
            self.assertTrue(self.source.db.in_transaction)
            peer.put('memories',corrected)
            doc=peer.get('career_documents',original['source_document_id'])
            peer.put('career_documents',dict(doc,status='revoked'))
            return validate(rows,**kwargs)

        with patch.object(self.source,'memory_records',side_effect=concurrent_change):
            snapshot=api._live()
        self.assertEqual(snapshot[original['id']]['content'],original['content'])
        self.assertFalse(self.source.db.in_transaction)
        current=api._live()[original['id']]
        self.assertEqual(current['content'],corrected['content'])
        self.assertEqual(current['source_document_id'],replacement['source_document_id'])
        doc=peer.get('career_documents',replacement['source_document_id'])
        peer.put('career_documents',dict(doc,status='revoked'))
        self.assertNotIn(original['id'],api._live())
        self.assertFalse(self.source.db.in_transaction)

    def test_catalog_live_reuses_caller_transaction_and_rolls_back_only_its_own(self):
        from test_experience_catalog_performance import populate
        populate(self.source,groups=1,claims_per_group=1)
        api=ExperienceCatalog(self.source)
        identifier=f'{100000:032x}'
        for rollback in (False,True):
            with self.subTest(rollback=rollback):
                before=self.source.get('memories',identifier)
                try:
                    with self.source.write_transaction():
                        changed=dict(before,content='합성 호출자 변경 '+str(rollback))
                        self.source.put('memories',changed)
                        self.assertEqual(api._live()[identifier]['content'],changed['content'])
                        self.assertTrue(self.source.db.in_transaction)
                        with patch.object(self.source,'memory_records',side_effect=RuntimeError('synthetic read failure')):
                            with self.assertRaises(RuntimeError):api._live()
                        self.assertTrue(self.source.db.in_transaction)
                        if rollback:raise ValueError('synthetic caller rollback')
                except ValueError:
                    if not rollback:raise
                self.assertEqual(self.source.get('memories',identifier),before if rollback else changed)
                self.assertFalse(self.source.db.in_transaction)
        with patch.object(self.source,'memory_records',side_effect=RuntimeError('synthetic standalone failure')):
            with self.assertRaises(RuntimeError):api._live()
        self.assertFalse(self.source.db.in_transaction)

    def test_memory_records_default_keeps_legacy_persisted_link_query(self):
        from test_experience_catalog_performance import populate
        populate(self.source,groups=1,claims_per_group=1)
        statements=[]
        self.source.db.set_trace_callback(statements.append)
        try:self.source.memory_records()
        finally:self.source.db.set_trace_callback(None)
        metadata=next(sql for sql in statements if "kind='career_documents'" in sql)
        self.assertIn("kind='memories'",metadata)

    def test_list_projection_keeps_snapshot_refreshes_peers_and_preserves_caller_transaction(self):
        from test_experience_catalog_performance import populate
        populate(self.source,groups=2,claims_per_group=1)
        peer=Store(self.source.directory,recover=False,create=False)
        self.addCleanup(peer.close)
        api=ExperienceCatalog(self.source)
        original=self.source.get('memories',f'{100000:032x}')
        replacement=self.source.get('memories',f'{100001:032x}')
        corrected=dict(copy.deepcopy(replacement),id=original['id'],content='목록의 최신 원문 연결 정정')
        before=api.list()
        validate=self.source.memory_records
        def concurrent_change(rows,**kwargs):
            self.assertTrue(self.source.db.in_transaction)
            peer.put('memories',corrected)
            old=peer.get('career_documents',original['source_document_id'])
            peer.put('career_documents',dict(old,status='revoked'))
            return validate(rows,**kwargs)
        with patch.object(self.source,'memory_records',side_effect=concurrent_change):
            self.assertEqual(api.list(),before)
        self.assertFalse(self.source.db.in_transaction)
        current=next(i for i in api.list()['items'] if i['id']==f'{1:032x}')
        self.assertEqual(current['summary'],corrected['content'])
        document=peer.get('career_documents',replacement['source_document_id'])
        peer.put('career_documents',dict(document,status='revoked'))
        self.assertEqual(api.list()['stats']['claims'],0)
        for rollback in (False,True):
            try:
                with self.source.write_transaction():
                    self.source.put('career_documents',dict(document,status='active'))
                    self.assertEqual(api.list()['stats']['claims'],2)
                    with patch.object(self.source,'memory_records',side_effect=RuntimeError('synthetic list failure')):
                        with self.assertRaises(RuntimeError):api.list()
                    self.assertTrue(self.source.db.in_transaction)
                    self.source.put('career_documents',dict(document,status='revoked'))
                    if rollback:raise ValueError('synthetic caller rollback')
            except ValueError:
                if not rollback:raise
            self.assertFalse(self.source.db.in_transaction)
            self.assertEqual(api.list()['stats']['claims'],0)
        with patch.object(self.source,'memory_records',side_effect=RuntimeError('synthetic list failure')):
            with self.assertRaises(RuntimeError):api.list()
        self.assertFalse(self.source.db.in_transaction)

    def test_public_list_keeps_title_labels_and_revision_in_one_snapshot(self):
        from test_experience_catalog_performance import populate
        populate(self.source,groups=1,claims_per_group=1)
        gid=f'{1:032x}'
        label=dict(id='synthetic-snapshot-label',experience_id=gid,status='active',
                   term='합성 이전 라벨',category='skill',claim_ids=[f'{100000:032x}'])
        self.source.put('experience_labels',label)
        peer=Store(self.source.directory,recover=False,create=False)
        self.addCleanup(peer.close)
        api=ExperienceCatalog(self.source)
        before=api.list()
        visible=api._list_visible

        def change_after_visible(include_personal):
            result=visible(include_personal)
            with peer.write_transaction():
                group=peer.get('representative_experiences',gid)
                peer.put('representative_experiences',dict(group,title='합성 새 제목'))
                peer.put('experience_labels',dict(label,term='합성 새 라벨'))
                meta=peer.get('settings','experience_catalog')
                peer.put('settings',dict(meta,revision=before['revision']+1))
            return result

        with patch.object(api,'_list_visible',side_effect=change_after_visible):
            self.assertEqual(api.list(),before)
        self.assertFalse(self.source.db.in_transaction)
        after=api.list()
        self.assertEqual(after['revision'],before['revision']+1)
        self.assertEqual(after['items'][0]['title'],'합성 새 제목')
        self.assertEqual(after['items'][0]['labels'][0]['term'],'합성 새 라벨')
        self.assertFalse(self.source.db.in_transaction)

    def assert_existing_preserved(self, store, before):
        for kind, rows in before.items():
            for row in rows:
                self.assertEqual(store.get(kind, row['id']), row, (kind, row['id']))

    def test_put_and_store_writes_join_parent_transaction_and_rollback(self):
        row = self.source.create('jobs', title='합성 원래 제목')
        before = self.source.snapshot(backups.BACKUP_KINDS)
        peer = Store(self.source.directory, recover=False, create=False)
        self.addCleanup(peer.close)
        with self.assertRaisesRegex(ValueError, 'rollback'):
            with self.source.write_transaction():
                self.source.put('jobs', dict(row, title='합성 미완료 변경'))
                self.source.save_profile({'name': '합성 미완료 이름'})
                self.source.save_memory(dict(kind='experience', scope='shared', content='합성 미완료 원문'))
                self.assertTrue(self.source.db.in_transaction)
                self.assertEqual(peer.get('jobs', row['id']), row)
                raise ValueError('rollback')
        self.assertEqual(self.source.snapshot(backups.BACKUP_KINDS), before)

    def test_base_exceptions_rollback_and_cannot_be_committed_by_a_later_put(self):
        original = self.source.create('jobs', title='합성 원본')
        called = []
        for error in (KeyboardInterrupt, SystemExit, BaseException):
            with self.subTest(error=error.__name__):
                with self.assertRaises(error):
                    with self.source.write_transaction():
                        self.source.put('jobs', dict(original, title='합성 중단된 변경'))
                        self.source.after_commit(lambda: called.append('should not run'))
                        raise error('synthetic interruption')
                self.assertFalse(self.source.db.in_transaction)
                self.source.put('settings', {'id': 'unrelated', 'value': 1})
                self.assertEqual(self.source.get('jobs', original['id']), original)
                self.assertEqual(called, [])

    def test_caught_nested_abort_discards_its_rows_and_callbacks_only(self):
        called = []
        with self.source.write_transaction():
            self.source.put('settings', {'id': 'outer'})
            self.source.after_commit(lambda: called.append('outer'))
            with self.assertRaises(KeyboardInterrupt):
                with self.source.write_transaction():
                    self.source.put('settings', {'id': 'inner'})
                    self.source.after_commit(lambda: called.append('inner'))
                    raise KeyboardInterrupt('synthetic nested interruption')
            self.assertTrue(self.source.db.in_transaction)
            self.assertEqual(called, [])
        self.assertEqual(called, ['outer'])
        with self.assertRaises(KeyError):
            self.source.get('settings', 'inner')
        self.assertEqual(self.source.get('settings', 'outer')['id'], 'outer')

    def test_callbacks_wait_for_outer_commit_and_run_after_unlock(self):
        observations = []

        def callback():
            acquired = []

            def check_lock():
                got_lock = self.source.lock.acquire(timeout=1)
                acquired.append(got_lock)
                if got_lock:
                    self.source.lock.release()

            worker = threading.Thread(target=check_lock)
            worker.start()
            worker.join(timeout=2)
            observations.append((acquired, self.source.db.in_transaction,
                                 self.source.get('settings', 'committed')['value']))

        with self.source.write_transaction():
            self.source.put('settings', {'id': 'committed', 'value': 7})
            with self.source.write_transaction():
                self.source.after_commit(callback)
            self.assertEqual(observations, [])
        self.assertEqual(observations, [([True], False, 7)])

    def test_callbacks_run_immediately_without_transaction_and_failure_is_committed(self):
        called = []
        self.source.after_commit(lambda: called.append('immediate'))
        failure = RuntimeError('synthetic private callback detail')

        def fail():
            raise failure

        with self.assertRaises(AfterCommitError) as caught:
            with self.source.write_transaction():
                self.source.put('settings', {'id': 'saved'})
                self.source.after_commit(fail)
                self.source.after_commit(lambda: called.append('following'))
        self.assertTrue(caught.exception.committed)
        self.assertEqual(caught.exception.errors, (failure,))
        self.assertNotIn(str(failure), str(caught.exception))
        self.assertEqual(called, ['immediate', 'following'])
        self.assertEqual(self.source.get('settings', 'saved')['id'], 'saved')
        self.assertFalse(self.source.db.in_transaction)
        with self.assertRaises(AfterCommitError) as immediate:
            self.source.after_commit(fail)
        self.assertTrue(immediate.exception.committed)

    def test_commit_failure_discards_callbacks_and_rolls_back(self):
        connection = self.source.db
        called = []

        class FailedCommit:
            def __getattr__(self, name):
                return getattr(connection, name)

            def commit(self):
                raise RuntimeError('synthetic commit failure')

        with patch.object(self.source, 'db', FailedCommit()):
            with self.assertRaisesRegex(RuntimeError, 'synthetic commit failure'):
                with self.source.write_transaction():
                    self.source.put('settings', {'id': 'not-saved'})
                    self.source.after_commit(lambda: called.append('should not run'))
        self.assertEqual(called, [])
        self.assertFalse(connection.in_transaction)
        with self.assertRaises(KeyError):
            self.source.get('settings', 'not-saved')

    def test_catalog_nested_mutation_rollback_leaks_no_projection_or_metadata(self):
        for existing_file in (False, True):
            with self.subTest(existing_file=existing_file):
                store = self.new_store('nested-catalog-' + str(existing_file))
                gid, _ = self.seed(store, 1)
                api = ExperienceCatalog(store)
                folder = store.directory / 'experience-catalog'
                if existing_file:
                    api.export(gid)
                files = {file.name: file.read_bytes() for file in folder.iterdir()} if folder.exists() else {}
                before = store.snapshot(backups.BACKUP_KINDS)
                with self.assertRaisesRegex(ValueError, 'synthetic outer rollback'):
                    with store.write_transaction():
                        api.mutate('update', api.list()['revision'], 'nested-catalog-change',
                                   id=gid, changes={'title': '합성 취소되어야 할 제목'})
                        self.assertTrue(store.db.in_transaction)
                        self.assertEqual({file.name: file.read_bytes() for file in folder.iterdir()}
                                         if folder.exists() else {}, files)
                        raise ValueError('synthetic outer rollback')
                self.assertEqual(store.snapshot(backups.BACKUP_KINDS), before)
                self.assertEqual({file.name: file.read_bytes() for file in folder.iterdir()}
                                 if folder.exists() else {}, files)
                if not existing_file:
                    self.assertFalse(folder.exists())

    def test_catalog_interruption_cannot_leak_changes_into_a_later_put(self):
        gid, _ = self.seed(self.source, 1)
        api = ExperienceCatalog(self.source)
        before = self.source.snapshot(backups.BACKUP_KINDS)
        with patch.object(api, '_event', side_effect=KeyboardInterrupt('synthetic interruption')):
            with self.assertRaises(KeyboardInterrupt):
                api.mutate('update', api.list()['revision'], 'interrupted-catalog-update',
                           id=gid, changes={'title': '합성 중단된 제목'})
        self.assertFalse(self.source.db.in_transaction)
        self.assertEqual(self.source.snapshot(backups.BACKUP_KINDS), before)
        self.source.put('settings', {'id': 'later-unrelated-write'})
        self.assert_existing_preserved(self.source, before)
        self.assertFalse((self.source.directory / 'experience-catalog').exists())

    def test_generated_random_incoming_and_legacy_names_roundtrip_exactly(self):
        gid, _ = self.seed(self.source)
        api = ExperienceCatalog(self.source)
        path = Path(api.export(gid)['path'])
        manual = '합성 사용자가 직접 수정한 원문\r\n'.encode()
        path.write_bytes(manual)
        incoming = Path(api.export(gid)['path'])
        self.assertTrue(incoming.name.startswith(gid + '.incoming-'))
        self.assertTrue(backups.PROJECTION_NAME.fullmatch(incoming.name))
        legacy = path.parent / (gid + '.incoming-0.md')
        legacy.write_bytes(b'legacy synthetic bytes\r\n')
        nested = path.parent / (incoming.stem + '.restored-' + 'c' * 64 + '-1.restored-' + 'd' * 64 + '-2.md')
        nested.write_bytes(b'nested restored synthetic bytes\r\n')
        originals = {file.name: file.read_bytes() for file in path.parent.iterdir()}
        raw = self.backup()
        receipt = backups.restore_data(self.target, raw)
        self.assertFalse(receipt['projection_files']['errors'])
        for name, content in originals.items():
            self.assertEqual((self.target.directory / 'experience-catalog' / name).read_bytes(), content)
        target_file = self.target.directory / 'experience-catalog' / incoming.name
        target_file.write_bytes(b'current synthetic manual edit')
        nested_target = self.target.directory / 'experience-catalog' / nested.name
        nested_target.write_bytes(b'current synthetic nested manual edit')
        conflicted = backups.restore_data(self.target, raw)['projection_files']
        self.assertEqual(len(conflicted['conflicts']), 2)
        self.assertEqual(target_file.read_bytes(), b'current synthetic manual edit')
        self.assertEqual(nested_target.read_bytes(), b'current synthetic nested manual edit')
        file_names = {file.name for file in target_file.parent.iterdir()}
        repeated = backups.restore_data(self.target, raw)['projection_files']
        self.assertEqual(repeated['restored'], 0)
        self.assertEqual({file.name for file in target_file.parent.iterdir()}, file_names)
        third = self.new_store('third')
        again = backups.restore_data(third, self.backup(self.target))
        self.assertFalse(again['projection_files']['errors'])
        files = self.target.directory / 'experience-catalog'
        for file in files.iterdir():
            self.assertEqual((third.directory / 'experience-catalog' / file.name).read_bytes(), file.read_bytes())
        self.assertEqual(path.read_bytes(), manual)

    def test_divergent_split_restore_preserves_current_edits_exclusion_and_owner(self):
        gid, claims = self.seed(self.source)
        backups.restore_data(self.target, self.backup())
        self.target.update('representative_experiences', gid, title='현재 사용자 제목',
                           summary='현재 사용자 요약', importance=5, use_for_applications=False)
        before = copy.deepcopy(self.target.snapshot(backups.BACKUP_KINDS))
        child = 'b' * 32
        self.source.put('representative_experiences', dict(self.source.get('representative_experiences', gid),
                        id=child, title='합성 백업 분리 제목', derived_claim_ids=[claims[1]['id']]))
        self.source.update('experience_links', gid + ':' + claims[1]['id'], status='superseded')
        self.source.put('experience_links', dict(id='split-link', experience_id=child,
                        claim_id=claims[1]['id'], scope='shared', status='active'))
        self.source.put('experience_suggestions', dict(id='backup-separation', kind='separation',
                        left=[claims[0]['id']], right=[claims[1]['id']], status='active'))
        raw = self.backup()
        receipt = backups.restore_data(self.target, raw)
        self.assert_existing_preserved(self.target, before)
        self.assertTrue(receipt['catalog_conflicts'])
        self.assertEqual(self.target.get('experience_links', 'split-link')['status'], 'restore_conflict')
        self.assertEqual(self.target.get('representative_experiences', child)['status'], 'restore_conflict')
        self.assertEqual(self.target.get('experience_suggestions', 'backup-separation')['status'], 'restore_conflict')
        api = ExperienceCatalog(self.target)
        api.migrate()
        self.assertEqual(api.context()['items'], [])
        owners = [row for row in self.target.list('experience_links')
                  if row.get('status') == 'active' and row['claim_id'] == claims[1]['id']]
        self.assertEqual([row['experience_id'] for row in owners], [gid])
        after = self.target.snapshot(backups.BACKUP_KINDS)
        backups.restore_data(self.target, raw)
        self.assertEqual(self.target.snapshot(backups.BACKUP_KINDS), after)
        self.assertNotIn('현재 사용자', str(receipt['catalog_conflicts']))
        third = self.new_store('conflict-roundtrip')
        backups.restore_data(third, self.backup(self.target))
        self.assertEqual(third.get('experience_links', 'split-link')['status'], 'restore_conflict')
        self.assertEqual(ExperienceCatalog(third).context()['items'], [])

    def test_existing_separation_blocks_new_link_even_without_a_current_owner(self):
        gid, claims = self.seed(self.source)
        self.target.put('representative_experiences', self.source.get('representative_experiences', gid))
        for claim in claims:
            self.target.put('memories', claim)
        link_id = gid + ':' + claims[0]['id']
        self.target.put('experience_links', self.source.get('experience_links', link_id))
        self.target.put('experience_suggestions', dict(id='separation', kind='separation', status='active',
                        left=[claims[0]['id']], right=[claims[1]['id']]))
        self.source.put('experience_links', dict(id='branch-link', experience_id=gid,
                        claim_id=claims[1]['id'], scope='shared', status='active'))
        before = self.target.snapshot(backups.BACKUP_KINDS)
        receipt = backups.restore_data(self.target, self.backup())
        self.assert_existing_preserved(self.target, before)
        self.assertEqual(self.target.get('experience_links', 'branch-link')['status'], 'restore_conflict')
        self.assertTrue(any(row['reason'] == 'current_separation' for row in receipt['catalog_conflicts']))

    def test_exclusion_survives_a_branch_with_no_remaining_active_owner(self):
        gid, claims = self.seed(self.source, 1)
        backups.restore_data(self.target, self.backup())
        self.target.update('representative_experiences', gid, use_for_applications=False)
        self.target.update('experience_links', gid + ':' + claims[0]['id'], status='superseded')
        child = 'b' * 32
        self.source.put('representative_experiences', dict(self.source.get('representative_experiences', gid), id=child))
        self.source.update('experience_links', gid + ':' + claims[0]['id'], status='superseded')
        self.source.put('experience_links', dict(id='excluded-branch-link', experience_id=child,
                        claim_id=claims[0]['id'], scope='shared', status='active'))
        before = self.target.snapshot(backups.BACKUP_KINDS)
        receipt = backups.restore_data(self.target, self.backup())
        self.assert_existing_preserved(self.target, before)
        self.assertTrue(any(row['reason'] == 'current_exclusion' for row in receipt['catalog_conflicts']))
        self.assertEqual(self.target.get('experience_links', 'excluded-branch-link')['status'], 'restore_conflict')
        self.assertEqual(ExperienceCatalog(self.target).context()['items'], [])

    def test_divergent_correction_stays_preserved_but_inactive_after_migration(self):
        gid, claims = self.seed(self.source, 1)
        backups.restore_data(self.target, self.backup())
        current = self.target.save_memory(dict(kind='experience', scope='shared', content='합성 현재 정정',
                                               supersedes=claims[0]['id']))
        ExperienceCatalog(self.target).migrate()
        other = self.source.save_memory(dict(kind='experience', scope='shared', content='합성 다른 분기 정정',
                                             supersedes=claims[0]['id']))
        self.source.put('experience_links', dict(id='branch-correction-link', experience_id=gid,
                        claim_id=other['id'], scope='shared', status='active'))
        before = self.target.snapshot(backups.BACKUP_KINDS)
        backups.restore_data(self.target, self.backup())
        self.assert_existing_preserved(self.target, before)
        imported = self.target.get('memories', other['id'])
        self.assertEqual(imported['content'], other['content'])
        self.assertEqual(imported['status'], 'restore_conflict')
        ExperienceCatalog(self.target).migrate()
        self.assertEqual([row['id'] for row in self.target.active_memories()], [current['id']])

    def test_nonconflicting_link_addition_keeps_current_group_fields(self):
        gid, _ = self.seed(self.source, 1)
        backups.restore_data(self.target, self.backup())
        self.target.update('representative_experiences', gid, title='현재 제목', summary='현재 요약',
                           importance=5, use_for_applications=False)
        before = self.target.snapshot(backups.BACKUP_KINDS)
        extra = self.source.create('memories', kind='experience', scope='shared', status='active',
                                   origin='user', content='합성 새 근거')
        self.source.put('experience_links', dict(id='new-link', experience_id=gid,
                        claim_id=extra['id'], scope='shared', status='active'))
        receipt = backups.restore_data(self.target, self.backup())
        self.assertNotIn('catalog_conflicts', receipt)
        self.assert_existing_preserved(self.target, before)
        self.assertEqual(self.target.get('experience_links', 'new-link')['status'], 'active')
        self.assertEqual(ExperienceCatalog(self.target).context()['items'], [])

    def test_ambiguous_new_archive_owners_are_all_held_and_evidence_is_preserved(self):
        gid, claims = self.seed(self.source, 1)
        other = 'b' * 32
        self.source.put('representative_experiences', dict(self.source.get('representative_experiences', gid), id=other))
        self.source.put('experience_links', dict(id='duplicate-owner', experience_id=other,
                        claim_id=claims[0]['id'], scope='shared', status='active'))
        receipt = backups.restore_data(self.target, self.backup())
        self.assertTrue(receipt['catalog_conflicts'])
        self.assertFalse(any(row.get('status') == 'active' for row in self.target.list('experience_links')))
        self.assertEqual(self.target.get('memories', claims[0]['id'])['content'], claims[0]['content'])
        ExperienceCatalog(self.target).migrate()
        self.assertEqual(ExperienceCatalog(self.target).context()['items'], [])


if __name__ == '__main__':
    unittest.main()
