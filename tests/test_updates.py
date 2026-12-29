"""Real standalone runtime fixtures; never use the developer's DB or signing keys."""
import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import release_info
from release_feed import FeedError
from store import Store
from update_guard import RuntimeLease, UpdateBusy, registry, install_registry
from update_guard import active_in, lease_active
from updates import UpdateManager, db_fingerprint, load_json, write_json, verify_package
from workspace import Workspace, career_skill_files, hook


class Crash(BaseException): pass


class UpdatesTest(unittest.TestCase):
    def future_release(self, offset=1):
        major,minor,patch=map(int,release_info.VERSION.split('.'))
        version=f'{major}.{minor}.{patch+offset}'
        return dict(version=version,release_id='careerroom-'+version,
                    sequence=release_info.RELEASE_SEQUENCE+offset)

    def release_runtime(self, code, metadata):
        for symbol,key in (('VERSION','version'),('RELEASE_ID','release_id'),('RELEASE_SEQUENCE','sequence')):
            old=f'{symbol} = {getattr(release_info,symbol)!r}'
            self.assertIn(old,code)
            code=code.replace(old,f'{symbol} = {metadata[key]!r}')
        return code

    def setUp(self):
        self.next_release=self.future_release()
        self.temp=tempfile.TemporaryDirectory(prefix='career-update-test-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.data=self.root/'data';self.project=self.root/'project'
        store=Store(self.data)
        store.save_profile({'name':'가상 지원자','role':'백엔드','resume':'가상 기존 이력','preferences':'서울'})
        for kind,value in [('memories',{'id':'experience','text':'내가 정정한 실제 역할','scope':'shared','status':'active'}),
                           ('documents',{'id':'source','text':'가상 근거 원문','status':'active','scope':'shared'}),
                           ('settings',{'id':'career_keywords','items':[{'text':'Python','priority':'high'},{'text':'영업','excluded':True}]}),
                           ('settings',{'id':'materials_map','positions':{'experience':{'x':30,'y':50}}}),
                           ('application_versions',{'id':'submitted','text':'가상 제출본','confirmed':True})]: store.put(kind,value)
        store.close()
        Workspace(self.data,product='career',project_path=self.project).ensure()
        (self.project/'내보내기'/'가상지원서.md').write_text('문항 1\n가상 기존 답변', encoding='utf-8')
        (self.data/'original.txt').write_text('가상 원본', encoding='utf-8')
        self.target=self.project/'.agents/skills/career-room'
        self.addCleanup(lambda:shutil.rmtree(install_registry(self.target),ignore_errors=True))
        self.private=Ed25519PrivateKey.generate()
        self.keys={'fixture':base64.b64encode(self.private.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode()}
        self.manager=UpdateManager(self.data,self.project,keys=self.keys)
        self.before=db_fingerprint(self.data)

    def package(self, changes=None, metadata=None, raw_extra=None):
        prefix='.agents/skills/career-room/'
        files={k.removeprefix(prefix):v.encode() for k,v in career_skill_files().items()}
        meta=dict(release_info.metadata('skill'),**self.next_release)
        meta.update(metadata or {})
        files[release_info.RELEASE_FILE]=json.dumps(meta).encode()
        runtime=self.release_runtime(files['scripts/runtime/release_info.py'].decode(),meta)
        files['scripts/runtime/release_info.py']=runtime.encode()
        files['SKILL.md']+=b'\nNew upstream update example.\n'
        if changes: files.update(changes)
        manifest=dict(format=release_info.UPDATE_FORMAT,**{k:meta[k] for k in ('kind','version','release_id','sequence','data_schema','read_schema_min','read_schema_max','contract_version')},
                      min_updater=1,platform='any',arch='any',channel='stable',summary='가상 테스트 업데이트',files={})
        for name,raw in files.items():
            manifest['files'][name]={'type':'file','size':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'mode':0o644}
        raw=json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()
        signature={'key_id':'fixture','signature':base64.b64encode(self.private.sign(raw)).decode()}
        path=self.root/('update-'+str(len(list(self.root.glob('update-*.zip'))))+'.zip')
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('update-manifest.json',raw);bundle.writestr('update-signature.json',json.dumps(signature))
            for name,raw in files.items():bundle.writestr('payload/'+name,raw)
            if raw_extra:bundle.writestr(*raw_extra)
        return path

    def assert_preserved(self):
        self.assertEqual(db_fingerprint(self.data),self.before)
        self.assertEqual((self.data/'original.txt').read_text(encoding='utf-8'),'가상 원본')
        self.assertEqual((self.project/'내보내기/가상지원서.md').read_text(encoding='utf-8'),'문항 1\n가상 기존 답변')

    def test_windows_lease_inspection_permission_race_never_claims_idle(self):
        identifier='d'*32+'.lock'
        path=registry(self.data)/'leases'/identifier
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'0')
        with patch('update_guard.file_lock',side_effect=PermissionError(13,'Synthetic Windows delete-pending handle')):
            self.assertIn(identifier,active_in(registry(self.data)))
            self.assertTrue(lease_active(self.data,identifier))
        # Other I/O failures must remain visible instead of being treated as a
        # known sharing race or falsely authorizing maintenance.
        with patch('update_guard.file_lock',side_effect=OSError(5,'Synthetic I/O failure')):
            with self.assertRaises(OSError):active_in(registry(self.data))

    def test_windows_stale_lease_unlink_permission_race_is_conservative(self):
        identifier='e'*32+'.lock'
        path=registry(self.data)/'leases'/identifier
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'0')
        original_unlink=Path.unlink
        def unlink(candidate,*args,**kwargs):
            if candidate==path:raise PermissionError(13,'Synthetic concurrent close')
            return original_unlink(candidate,*args,**kwargs)
        with patch.object(Path,'unlink',unlink):
            self.assertIn(identifier,active_in(registry(self.data)))
        self.assertTrue(path.exists())
        self.assertNotIn(identifier,active_in(registry(self.data)))

    def test_lease_stat_denial_is_active_and_only_missing_is_inactive(self):
        identifier='f'*32+'.lock'
        with patch.object(Path,'stat',side_effect=PermissionError(13,'Synthetic denied lease attributes')):
            self.assertTrue(lease_active(self.data,identifier))
        with patch.object(Path,'stat',side_effect=FileNotFoundError(2,'Synthetic closed lease')):
            self.assertFalse(lease_active(self.data,identifier))
        with patch.object(Path,'stat',side_effect=OSError(5,'Synthetic filesystem failure')):
            with self.assertRaises(OSError):lease_active(self.data,identifier)

    def test_actual_skill_update_preserves_all_records_and_project(self):
        response=self.manager.prepare(self.package())
        result=self.manager.apply_pending(response['transaction']['id'],timeout=0)
        self.assertEqual(result['status'],'complete',result['message'])
        self.assertEqual(result['installed']['version'],self.next_release['version'])
        self.assertFalse(result['mcp_version_verified'])
        self.assertTrue(result['reconnect_required'])
        self.assert_preserved()
        snapshot=Path(result['transaction']['backup_path'])
        self.assertEqual(db_fingerprint(snapshot/'data'),self.before)
        self.assertTrue((snapshot/'project/내보내기/가상지원서.md').is_file())

    def signed_feed(self, package=None, *, sequence=1, changes=None):
        package = package or self.package()
        now = datetime.now(timezone.utc).replace(microsecond=0)
        meta = load_json(zipfile.ZipFile(package).read('update-manifest.json'))
        artifact = {k:meta[k] for k in ('kind','platform','arch','min_updater','data_schema','read_schema_min','read_schema_max','contract_version')}
        artifact.update(name='CareerRoom-skill-update.zip',
                        url='https://github.com/fixture/career-room/releases/download/v'+meta['version']+'/CareerRoom-skill-update.zip',
                        size=package.stat().st_size,sha256=hashlib.sha256(package.read_bytes()).hexdigest(),signing_key_id='fixture')
        index = dict(format='career-room-release-index/1',repository='fixture/career-room',channel='stable',index_sequence=sequence,
                     published_at=now.isoformat(),expires_at=(now+timedelta(days=90)).isoformat(),
                     releases=[dict(version=meta['version'],release_id=meta['release_id'],sequence=meta['sequence'],summary='가상 변경 사항',artifacts=[artifact])],
                     withdrawn_release_ids=[],revoked_key_ids=[])
        if changes: changes(index)
        raw=json.dumps(index,sort_keys=True,separators=(',',':')).encode()
        signature=json.dumps({'signatures':[{'key_id':'fixture','signature':base64.b64encode(self.private.sign(raw)).decode()}]}).encode()
        return [json.dumps({'sha':'a'*40}).encode(),raw,signature]

    def test_second_web_open_preserves_live_codex_work_and_import_progress(self):
        from server import CareerApp
        import career_pipeline
        live=Store(self.data,recover=False,create=False)
        try:
            live.put('tasks',dict(id='active-codex-work',status='running',detail='가상 작성 중'))
            live.put('settings',dict(id='import',status='reading',paths=[]))
            live.put('settings',dict(id=career_pipeline.KEY,status='running',phase='experiences',generation=3))
            original={kind:live.get(kind,identifier) for kind,identifier in [('tasks','active-codex-work'),('settings','import')]}
            pipeline_before=live.get('settings',career_pipeline.KEY)
            app=CareerApp(self.data)
            try:
                self.assertFalse(app.store.recovery_permitted)
                self.assertEqual(app.store.get('tasks','active-codex-work'),original['tasks'])
                self.assertEqual(app.store.get('settings','import'),original['settings'])
                self.assertEqual(app.store.get('settings',career_pipeline.KEY),pipeline_before)
            finally: app.close()
        finally: live.close()
        restarted=Store(self.data,create=False)
        try:
            self.assertTrue(restarted.recovery_permitted)
            self.assertEqual(restarted.get('tasks','active-codex-work')['status'],'error')
        finally: restarted.close()

    def test_online_private_copy_cannot_change_to_another_signed_release(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        package=self.package()
        substitute=self.package(metadata=self.future_release(2))
        with patch('updates.fetch',side_effect=self.signed_feed(package)):
            _,candidate=manager.refresh_index()
        original_copy=shutil.copyfile
        def replace_source(source,destination,*args,**kwargs):
            return original_copy(substitute if Path(destination).name=='package.zip' else source,destination,*args,**kwargs)
        with patch('updates.shutil.copyfile',side_effect=replace_source):
            with self.assertRaisesRegex(ValueError,'공식 배포 목록'): manager.prepare(package,online_candidate=candidate)
        self.assertIsNone(manager.current())
        self.assertEqual(manager.installed()['version'],release_info.VERSION)
        self.assert_preserved()

    def test_official_feed_is_cached_and_isolated_from_app_and_offline_failure(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        with patch('updates.fetch',side_effect=self.signed_feed()) as fetch:
            self.assertEqual(manager.check()['available']['version'],self.next_release['version'])
            self.assertTrue(manager.check()['online_available'])
            self.assertEqual(fetch.call_count,3)
            self.assertIn('/'+'a'*40+'/',fetch.call_args_list[1].args[0])
            self.assertIn('/'+'a'*40+'/',fetch.call_args_list[2].args[0])
        app=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room',kind='app',install_root=self.root/'CareerRoom.app')
        self.assertIsNone(app.status()['available'])
        with patch('updates.MANUAL_CHECK_INTERVAL',0),patch('updates.fetch',side_effect=TimeoutError('Synthetic network timeout')):
            state=manager.check(force=True)
        self.assertIn('조회하지 못했어요',state['message'])
        self.assertEqual(state['available']['version'],self.next_release['version'])
        self.assertFalse(state['online_available'])
        self.assertEqual(state['feed_error_code'],'offline')
        with patch('updates.fetch') as fetch:
            with self.assertRaises(ValueError): manager.download()
            fetch.assert_not_called()
        self.assert_preserved()

    def test_official_feed_rejects_other_repository_asset_and_insecure_redirect(self):
        from updates import check_official_url
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        def change(index): index['releases'][0]['artifacts'][0]['url']=f'https://github.com/other/repository/releases/download/v{self.next_release["version"]}/CareerRoom-skill-update.zip'
        with patch('updates.fetch',side_effect=self.signed_feed(changes=change)):
            state=manager.check(force=True)
            self.assertIsNone(state['available'])
            self.assertEqual(state['feed_error_code'],'repository_mismatch')
        for address in ('http://github.com/fixture/career-room','https://example.com/file.zip','https://github.com@invalid.example.com/file.zip',
                        'https://raw.githubusercontent.com/fixture/career-room/updates/stable/release-index.json'):
            with self.assertRaises(ValueError):check_official_url(address)
        self.assert_preserved()

    def test_official_download_uses_selected_feed_and_full_signature_verification(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        package=self.package()
        address=f'https://github.com/fixture/career-room/releases/download/v{self.next_release["version"]}/CareerRoom-skill-update.zip'
        feed=self.signed_feed(package)
        with patch('updates.fetch',side_effect=feed+[package.read_bytes()]) as fetch:
            state=manager.download()
        self.assertEqual(fetch.call_args_list[3].args[0],address)
        self.assertEqual(state['status'],'verified')
        self.assertEqual(state['transaction']['source'],'online')
        self.assertEqual(state['transaction']['manifest']['version'],self.next_release['version'])
        with patch('updates.fetch',side_effect=feed):
            result=manager.apply_pending(state['transaction']['id'],timeout=0)
        self.assertEqual(result['status'],'complete',result)
        self.assert_preserved()

    def test_download_rejects_hash_mismatch_before_creating_transaction(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        package=self.package()
        with patch('updates.fetch',side_effect=self.signed_feed(package)+[package.read_bytes()+b'x']):
            with self.assertRaisesRegex(ValueError,'공식 배포 목록'): manager.download()
        self.assertIsNone(manager.current())
        self.assert_preserved()

    def test_online_withdrawal_checked_again_before_install(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        package=self.package()
        with patch('updates.fetch',side_effect=self.signed_feed(package)+[package.read_bytes()]): state=manager.download()
        def withdraw(index): index['withdrawn_release_ids']=[self.next_release['release_id']]
        with patch('updates.fetch',side_effect=self.signed_feed(package,sequence=2,changes=withdraw)):
            result=manager.apply_pending(state['transaction']['id'],timeout=0)
        self.assertEqual(result['status'],'verified')
        self.assertTrue(result['transaction']['online_check_required'])
        self.assertEqual(result['installed']['version'],release_info.VERSION)
        with self.assertRaisesRegex(ValueError,'철회'): manager.prepare(package)
        self.assert_preserved()

    def test_signed_index_replay_cannot_replace_high_water_mark(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        package=self.package()
        with patch('updates.fetch',side_effect=self.signed_feed(package,sequence=2)): manager.refresh_index()
        with patch('updates.fetch',side_effect=self.signed_feed(package,sequence=1)):
            index,available=manager.refresh_index()
        self.assertIsNone(index);self.assertIsNone(available)
        self.assertEqual(manager.status()['feed_error_code'],'rollback')
        self.assertEqual(manager.previous_index()['index_sequence'],2)
        self.assertFalse(manager.status()['online_available'])
        self.assert_preserved()

    def test_only_initial_checkpoint_absence_allows_first_feed(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        self.assertIsNone(manager.previous_index())
        with patch('updates.fetch',side_effect=self.signed_feed(sequence=2)):
            index,available=manager.refresh_index()
        self.assertEqual(index['index_sequence'],2)
        self.assertIsNotNone(available)
        self.assertEqual(manager.previous_index()['index_sequence'],2)
        self.assert_preserved()

    def test_normal_minimal_legacy_and_expired_checkpoints_are_preserved(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        feed=self.signed_feed(sequence=2)
        full=dict(load_json(feed[1]),_sha256=hashlib.sha256(feed[1]).hexdigest())
        expired=dict(full,published_at='2026-01-01T00:00:00Z',expires_at='2026-01-02T00:00:00Z')
        for previous in (full,{'index_sequence':2},{'index_sequence':2,'sha256':'a'*64},expired):
            with self.subTest(previous=previous):
                write_json(manager.trust_file,previous)
                before=manager.trust_file.read_bytes()
                self.assertEqual(manager.previous_index(),previous)
                self.assertEqual(manager.trust_file.read_bytes(),before)
                with patch('updates.fetch',side_effect=self.signed_feed(sequence=1)):
                    self.assertEqual(manager.refresh_index(),(None,None))
                self.assertEqual(manager.cached_feed()['error_code'],'rollback')
                self.assertEqual(manager.trust_file.read_bytes(),before)
                manager.feed_file.unlink()  # Remove only this fixture's retry cooldown.
        self.assert_preserved()

    def test_invalid_checkpoint_bytes_and_shapes_fail_closed_without_rewriting(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        package=self.package()
        write_json(manager.feed_file,{'available':{'version':'cached-fixture'},'checked_at':123})
        cached=manager.feed_file.read_bytes()
        invalid=(b'{broken',b'\xff',b'',b'null',b'[]',b'{}',b'{"index_sequence":true}',
                 b'{"index_sequence":0}',b'{"index_sequence":NaN}',
                 b'{"index_sequence":2,"index_sequence":1}',
                 b'{"index_sequence":2,"_sha256":"bad"}',
                 b'{"index_sequence":2,"revoked_key_ids":null}',
                 b'{"index_sequence":2,"withdrawn_release_ids":"fixture-release"}',
                 b'{"index_sequence":2,"revoked_key_ids":["fixture","fixture"]}',
                 b'{"index_sequence":2,"note":"\\ud800"}',
                 '{"index_sequence":2}'.encode('utf-16'))
        for raw in invalid:
            with self.subTest(raw=raw):
                manager.trust_file.write_bytes(raw)
                with self.assertRaises(FeedError) as caught:manager.previous_index()
                self.assertEqual(caught.exception.code,'checkpoint_invalid')
                with self.assertRaises(FeedError) as caught:manager.prepare(package)
                self.assertEqual(caught.exception.code,'checkpoint_invalid')
                self.assertIn('기록을 삭제하지 말고',str(caught.exception))
                self.assertEqual(manager.trust_file.read_bytes(),raw)
                self.assertEqual(manager.feed_file.read_bytes(),cached)
                self.assertIsNone(manager.current())
        self.assert_preserved()

    def test_non_file_checkpoint_is_rejected_before_reading(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        manager.trust_file.parent.mkdir(parents=True,exist_ok=True)
        manager.trust_file.mkdir()
        with patch.object(Path,'read_bytes',side_effect=AssertionError('must not open a non-file checkpoint')):
            with self.assertRaises(FeedError) as caught:manager.previous_index()
        self.assertEqual(caught.exception.code,'checkpoint_invalid')
        self.assertTrue(manager.trust_file.is_dir())
        manager.trust_file.rmdir()
        if os.name!='nt':
            manager.trust_file.symlink_to(self.root/'nonexistent-checkpoint')
            with self.assertRaises(FeedError) as caught:manager.previous_index()
            self.assertEqual(caught.exception.code,'checkpoint_invalid')
            self.assertTrue(manager.trust_file.is_symlink())
        self.assert_preserved()

    def test_checkpoint_stat_and_read_errors_never_reset_trust(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        write_json(manager.trust_file,{'index_sequence':2,'revoked_key_ids':['old-fixture']})
        before=manager.trust_file.read_bytes()
        for method,errors in (('lstat',(PermissionError(13,'synthetic private path'),OSError(5,'synthetic I/O failure'),UnicodeError('synthetic Unicode failure'))),
                              ('read_bytes',(PermissionError(13,'synthetic private path'),OSError(5,'synthetic I/O failure'),UnicodeError('synthetic Unicode failure'),FileNotFoundError(2,'synthetic disappeared after stat')))):
            original=getattr(Path,method)
            for error in errors:
                with self.subTest(method=method,error=type(error).__name__):
                    cached={'available':{'version':'cached-fixture'},'index_sequence':2}
                    write_json(manager.feed_file,cached)
                    feed=self.signed_feed(sequence=1)
                    def fail(path,*args,**kwargs):
                        if path==manager.trust_file:raise error
                        return original(path,*args,**kwargs)
                    with patch.object(Path,method,fail):
                        with self.assertRaises(FeedError) as caught:manager.previous_index()
                        with patch('updates.fetch',side_effect=feed):
                            self.assertEqual(manager.refresh_index(),(None,None))
                    self.assertEqual(caught.exception.code,'checkpoint_invalid')
                    self.assertNotIn('synthetic',str(caught.exception))
                    self.assertEqual(manager.cached_feed()['error_code'],'checkpoint_invalid')
                    self.assertEqual(manager.cached_feed()['available'],cached['available'])
                    self.assertEqual(manager.cached_feed()['index_sequence'],2)
                    self.assertFalse(manager.status()['online_available'])
                    self.assertEqual(manager.trust_file.read_bytes(),before)
        self.assert_preserved()

    def test_corrupt_checkpoint_cannot_replay_withdrawn_feed_or_prepare_offline_zip(self):
        manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/career-room')
        package=self.package()
        release_id=load_json(zipfile.ZipFile(package).read('update-manifest.json'))['release_id']
        def withdraw(index):index['withdrawn_release_ids']=[release_id]
        with patch('updates.fetch',side_effect=self.signed_feed(package,sequence=2,changes=withdraw)):
            index,available=manager.refresh_index()
        self.assertIsNone(available)
        self.assertEqual(index['index_sequence'],2)
        with self.assertRaisesRegex(ValueError,'철회'):manager.prepare(package)
        corrupt=b'{synthetic interrupted checkpoint'
        manager.trust_file.write_bytes(corrupt)
        with patch('updates.fetch',side_effect=self.signed_feed(package,sequence=1)):
            self.assertEqual(manager.refresh_index(),(None,None))
        self.assertEqual(manager.cached_feed()['error_code'],'checkpoint_invalid')
        self.assertEqual(manager.cached_feed()['index_sequence'],2)
        self.assertIn('기록을 삭제하지 말고',manager.cached_feed()['error'])
        self.assertFalse(manager.status()['online_available'])
        with self.assertRaises(FeedError) as caught:manager.prepare(package)
        self.assertEqual(caught.exception.code,'checkpoint_invalid')
        self.assertEqual(manager.trust_file.read_bytes(),corrupt)
        self.assertIsNone(manager.current())
        self.assert_preserved()

    def test_checkpoint_corruption_after_prepare_blocks_code_switch(self):
        prepared=self.manager.prepare(self.package())
        corrupt=b'\xffsynthetic corrupt checkpoint'
        self.manager.trust_file.write_bytes(corrupt)
        with patch.object(self.manager,'health') as health:
            result=self.manager.apply_pending(prepared['transaction']['id'],timeout=0)
        health.assert_not_called()
        self.assertEqual(result['status'],'error')
        self.assertEqual(result['installed']['version'],prepared['transaction']['installed']['version'])
        self.assertIn('기록을 삭제하지 말고',result['transaction']['error'])
        self.assertEqual(self.manager.trust_file.read_bytes(),corrupt)
        self.assert_preserved()

    def test_unpublished_and_rate_limited_feed_do_not_touch_existing_data(self):
        for code,reason in ((404,'not_published'),(429,'rate_limited')):
            manager=UpdateManager(self.data,self.project,keys=self.keys,feed='fixture/repo'+str(code))
            with patch('updates.fetch',side_effect=HTTPError('https://api.github.com/',code,'fixture',{'Retry-After':'120'},None)):
                state=manager.check(force=True)
            self.assertEqual(state['feed_error_code'],reason)
            self.assertFalse(state['online_available'])
            with patch('updates.fetch') as fetch: manager.check(force=True);fetch.assert_not_called()
        self.assert_preserved()

    def test_user_skill_rules_hooks_config_and_unknown_file_preserved(self):
        edits={'SKILL.md':'My own skill instructions\n', 'scripts/my-custom-tool.py':'print("mine")\n'}
        for name,text in edits.items():
            path=self.target/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text, encoding='utf-8')
        preserved={'.codex/config.toml':'# custom\n','.codex/hooks.json':'{"custom":true}','지원서_작업규칙.md':'내가 수정한 규칙'}
        for name,text in preserved.items():(self.project/name).write_text(text, encoding='utf-8')
        ownership_before=load_json((self.project/'.career-room-owned.json').read_bytes())
        response=self.manager.prepare(self.package())
        result=self.manager.apply_pending(response['transaction']['id'],timeout=0)
        self.assertEqual(result['status'],'partial',result)
        for name,text in edits.items():self.assertEqual((self.target/name).read_text(encoding='utf-8'),text)
        for name,text in preserved.items():self.assertEqual((self.project/name).read_text(encoding='utf-8'),text)
        ownership=load_json((self.project/'.career-room-owned.json').read_bytes())
        self.assertEqual(ownership['.agents/skills/career-room/SKILL.md'],ownership_before['.agents/skills/career-room/SKILL.md'])
        self.assertNotIn('.agents/skills/career-room/scripts/my-custom-tool.py',ownership)
        self.assertTrue((Path(result['transaction']['proposals_path'])/'SKILL.md').is_file())
        self.assertTrue(any((Path(path)/'지원서_작업규칙.md').is_file() for path in result['transaction']['proposal_paths']))
        self.assert_preserved()

    def test_busy_store_defers_and_no_new_store_during_maintenance(self):
        response=self.manager.prepare(self.package());identifier=response['transaction']['id']
        store=Store(self.data,recover=False)
        try:result=self.manager.apply_pending(identifier,timeout=0)
        finally:store.close()
        self.assertEqual(result['status'],'verified')
        self.assertEqual(self.manager.installed()['version'],release_info.VERSION)
        self.assertFalse((registry(self.data)/'maintenance.json').exists())
        def stop(phase):
            if phase=='backed_up':
                with self.assertRaises(UpdateBusy):Store(self.data,recover=False)
                raise Crash()
        with self.assertRaises(Crash):self.manager.apply_pending(identifier,timeout=0,checkpoint=stop)
        self.manager.recover()
        self.assert_preserved()

    def test_process_crash_between_renames_recovers_old_code(self):
        response=self.manager.prepare(self.package())
        def stop(phase):
            if phase=='old_moved':raise Crash()
        with self.assertRaises(Crash):self.manager.apply_pending(response['transaction']['id'],timeout=0,checkpoint=stop)
        self.assertFalse(self.target.exists())
        result=self.manager.recover()
        self.assertEqual(result['status'],'rolled_back')
        self.assertEqual(result['installed']['version'],release_info.VERSION)
        self.assert_preserved()
        self.assertFalse((registry(self.data)/'maintenance.json').exists())

    def test_final_health_failure_rolls_back(self):
        response=self.manager.prepare(self.package())
        original=self.manager.health
        def health(target,journal):
            if Path(target)==self.target:raise ValueError('Synthetic post-switch health failure')
            return original(target,journal)
        with patch.object(self.manager,'health',side_effect=health):
            result=self.manager.apply_pending(response['transaction']['id'],timeout=0)
        self.assertEqual(result['status'],'rolled_back')
        self.assertEqual(result['installed']['version'],release_info.VERSION)
        self.assert_preserved()

    def test_new_data_never_rewound_on_recovery(self):
        response=self.manager.prepare(self.package())
        def stop(phase):
            if phase=='new_moved':raise Crash()
        with self.assertRaises(Crash):self.manager.apply_pending(response['transaction']['id'],timeout=0,checkpoint=stop)
        # Simulate a pre-bridge/unmanaged writer; normal new Store access is gated.
        with closing(sqlite3.connect(self.data/'career.sqlite3')) as db, db:
            db.execute('INSERT INTO records VALUES(?,?,?)',('applications','newly-written','{"id":"newly-written","text":"must survive"}'))
        result=self.manager.recover()
        self.assertEqual(result['status'],'recovery_required')
        with closing(sqlite3.connect(self.data/'career.sqlite3')) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM records WHERE id='newly-written'").fetchone()[0],1)
        self.assertTrue((registry(self.data)/'maintenance.json').is_file())

    def test_signature_and_unsigned_zip_rejected_before_changes(self):
        package=self.package()
        manager=UpdateManager(self.data,self.project,keys={})
        with self.assertRaisesRegex(ValueError,'서명키'):manager.prepare(package)
        bad=self.root/'unsigned.zip'
        with zipfile.ZipFile(bad,'w') as bundle:bundle.writestr('payload/SKILL.md','unsafe')
        with self.assertRaisesRegex(ValueError,'서명'):self.manager.prepare(bad)
        self.assertIsNone(self.manager.current());self.assert_preserved()

    def test_payload_tamper_and_extra_path_rejected(self):
        package=self.package(raw_extra=('payload/../../escape','no'))
        with self.assertRaisesRegex(ValueError,'목록'):self.manager.prepare(package)
        package=self.package()
        with zipfile.ZipFile(package,'r') as bundle:entries={n:bundle.read(n) for n in bundle.namelist()}
        entries['payload/SKILL.md']+=b'changed'
        with zipfile.ZipFile(package,'w') as bundle:
            for name,raw in entries.items():bundle.writestr(name,raw)
        with self.assertRaisesRegex(ValueError,'크기|변조'):self.manager.prepare(package)
        self.assert_preserved()

    def test_signed_path_traversal_and_wrong_schema_rejected(self):
        with self.assertRaisesRegex(ValueError,'경로'):self.manager.prepare(self.package(changes={'../escape':b'not allowed'}))
        with self.assertRaisesRegex(ValueError,'호환'):self.manager.prepare(self.package(metadata={'data_schema':2}))
        for metadata in ({'version':'0.0.0'},
                         {'version':release_info.VERSION},
                         {'sequence':release_info.RELEASE_SEQUENCE},
                         {'sequence':release_info.RELEASE_SEQUENCE-1}):
            with self.subTest(metadata=metadata):
                with self.assertRaisesRegex(ValueError,'이전 버전'):
                    self.manager.prepare(self.package(metadata=metadata))

    def test_zip_path_aliases_are_rejected_before_windows_normalization(self):
        for replacement in (b'payload\\SKILL.md', b'payload/SKILL\x00md'):
            with self.subTest(alias=replacement):
                package=self.package()
                original=b'payload/SKILL.md'
                raw=package.read_bytes()
                self.assertGreaterEqual(raw.count(original),2)
                self.assertEqual(len(replacement),len(original))
                package.write_bytes(raw.replace(original,replacement))
                with self.assertRaisesRegex(ValueError,'경로|목록'):
                    self.manager.prepare(package)
                self.assertIsNone(self.manager.current())
                self.assert_preserved()

    def test_disk_full_and_modified_private_package_fail_safely(self):
        with patch('updates.shutil.disk_usage',return_value=type('Usage',(),{'free':0})()):
            with self.assertRaisesRegex(ValueError,'공간'):self.manager.prepare(self.package())
        prepared=self.manager.prepare(self.package());journal=prepared['transaction']
        (Path(journal['work'])/'package.zip').write_bytes(b'corruption')
        result=self.manager.apply_pending(journal['id'],timeout=0)
        self.assertEqual(result['status'],'error');self.assert_preserved()

    def test_hook_spools_original_during_update_without_false_ack(self):
        write_json(registry(self.data)/'maintenance.json',{'transaction':'fixture'})
        result=hook(self.data,{'cwd':str(self.project),'hook_event_name':'UserPromptSubmit','session_id':'fictional','turn_id':'fixture','prompt':'가상 새로운 본인 경험'},self.project)
        self.assertIn('수집함',result['systemMessage'])
        files=list((self.data/'codex-inbox').glob('*.json'));self.assertEqual(len(files),1)
        self.assertEqual(load_json(files[0].read_bytes())['prompt'],'가상 새로운 본인 경험')
        self.assert_preserved()

    def test_duplicate_apply_cannot_replay_and_source_checkout_is_excluded(self):
        prepared=self.manager.prepare(self.package());identifier=prepared['transaction']['id']
        self.assertEqual(self.manager.apply_pending(identifier,timeout=0)['status'],'complete')
        with self.assertRaisesRegex(ValueError,'적용할'):self.manager.apply_pending(identifier,timeout=0)
        manager=UpdateManager(self.data,self.project,install_root=Path(__file__).resolve().parents[1],kind='app',keys=self.keys)
        self.assertFalse(manager.supported())
        with self.assertRaisesRegex(ValueError,'체크아웃'):manager.prepare(self.package())

    def test_completed_crash_cleanup_leaves_database_usable(self):
        prepared=self.manager.prepare(self.package());identifier=prepared['transaction']['id']
        self.manager.apply_pending(identifier,timeout=0)
        write_json(registry(self.data)/'maintenance.json',{'transaction':identifier})
        self.assertEqual(self.manager.recover()['status'],'complete')
        store=Store(self.data,recover=False);store.close()

    def test_new_skill_runtime_application_flow_and_actual_mcp_with_web_closed(self):
        import subprocess,sys
        from tests import test_skill_only as skill_tests
        prepared=self.manager.prepare(self.package())
        self.assertEqual(self.manager.apply_pending(prepared['transaction']['id'],timeout=0)['status'],'complete')
        # Reuse the actual novice flow through installed CLI processes, with no HTTP server.
        flow=skill_tests.SkillOnlyTests(methodName='test_import_then_application_partial_revision_and_submission_without_web')
        with patch.object(skill_tests,'HELPER',self.target/'scripts/career_room.py'):
            flow.setUp()
            try:flow.test_import_then_application_partial_revision_and_submission_without_web()
            finally:flow.tearDown()
        requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
                  {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'career_materials','arguments':{'action':'status'}}},
                  {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'career_update','arguments':{'action':'status'}}}]
        output=subprocess.run([sys.executable,str(self.target/'scripts/runtime/workspace.py'),'--mcp','--require-data','--data-dir',str(self.data)],
                              input='\n'.join(json.dumps(r) for r in requests)+'\n',capture_output=True,text=True,timeout=20, encoding='utf-8')
        self.assertEqual(output.returncode,0,output.stderr)
        values=[json.loads(line) for line in output.stdout.splitlines()]
        self.assertEqual(values[0]['result']['serverInfo']['version'],self.next_release['version'])
        payload=json.loads(values[2]['result']['content'][0]['text'])
        self.assertEqual(payload['runtime']['release_id'],self.next_release['release_id'])
        self.assertTrue(payload['mcp_version_verified'])
        self.assertFalse(self.manager.status()['mcp_version_verified'])  # The real MCP process has exited.

    def test_external_recovery_entry_works_after_target_disappears(self):
        import subprocess,sys
        prepared=self.manager.prepare(self.package());journal=prepared['transaction']
        recovery=Path(journal['recovery_path'])
        self.assertTrue(recovery.is_file())
        def stop(phase):
            if phase=='old_moved':raise Crash()
        with self.assertRaises(Crash):self.manager.apply_pending(journal['id'],timeout=0,checkpoint=stop)
        self.assertFalse(self.target.exists())
        output=subprocess.run(journal['runner_command']+['--recover'],capture_output=True,text=True,timeout=20, encoding='utf-8',
                              env=dict(os.environ,PYTHONIOENCODING='cp1252'))
        self.assertEqual(output.returncode,0,output.stderr)
        state=json.loads(output.stdout)
        self.assertEqual(state['status'],'rolled_back')
        self.assertEqual(state['installed']['version'],release_info.VERSION)
        self.assert_preserved()

    def test_windows_recovery_cmd_text_handles_utf8_literal_paths_and_exit_status(self):
        data=self.root/'가상 자료 %PATH% !PATH! & 보존'
        project=self.root/'복구 프로젝트 %PATH% !PATH! & 보존'
        work=self.root/'복구 도구 %PATH% !PATH! & 보존';work.mkdir()
        manager=UpdateManager(data,project,keys=self.keys)
        journal={'id':'c'*32,'work':str(work)}
        # Replace only this module's OS view; pathlib and the host OS stay native.
        with patch('updates.os',wraps=os) as windows_os:
            windows_os.name='nt'
            command=manager.ensure_runner(journal)
        recovery=Path(journal['recovery_path'])
        self.assertEqual(recovery.suffix,'.cmd')
        raw=recovery.read_bytes()
        self.assertNotIn(b'\r\r\n',raw)
        self.assertEqual(raw.count(b'\n'),raw.count(b'\r\n'))
        lines=raw.decode('utf-8').splitlines()
        self.assertEqual(lines[:3],['@echo off','setlocal DisableDelayedExpansion','chcp 65001 >nul'])
        self.assertEqual(lines[3],' '.join('"'+arg.replace('%','%%')+'"' for arg in command+['--recover']))
        self.assertIn('%%PATH%% !PATH! & 보존',lines[3])
        self.assertEqual(lines[4:],[
            'set "careerroom_update_exit_code=%errorlevel%"','pause',
            'endlocal & exit /b %careerroom_update_exit_code%'])

    @unittest.skipUnless(os.name=='nt','Requires actual Windows cmd.exe')
    def test_windows_generated_recovery_cmd_recovers_literal_paths_and_preserves_exit_status(self):
        import subprocess
        data=self.root/'가상 자료 %PATH% !PATH! & 보존'
        project=self.root/'복구 프로젝트 %PATH% !PATH! & 보존'
        self.data.rename(data);self.project.rename(project)
        self.data=data;self.project=project;self.target=project/'.agents/skills/career-room'
        self.manager=UpdateManager(data,project,keys=self.keys)
        prepared=self.manager.prepare(self.package());journal=prepared['transaction']
        recovery=Path(journal['recovery_path'])
        self.assertEqual(recovery.suffix,'.cmd')
        before_code={p.relative_to(self.target).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in self.target.rglob('*') if p.is_file()}
        def stop(phase):
            if phase=='old_moved':raise Crash()
        with self.assertRaises(Crash):self.manager.apply_pending(journal['id'],timeout=0,checkpoint=stop)
        self.assertFalse(self.target.exists())
        # Start with delayed expansion enabled to prove the wrapper disables it.
        # Only the ASCII basename goes through /c; cwd carries the literal path.
        command=[os.environ.get('COMSPEC','cmd.exe'),'/d','/v:on','/c',recovery.name]
        output=subprocess.run(command,cwd=project,input='\n',capture_output=True,text=True,
                              encoding='utf-8',timeout=30)
        self.assertEqual(output.returncode,0,output.stderr)
        states=[load_json(line) for line in output.stdout.splitlines() if line.startswith('{')]
        self.assertEqual(len(states),1,output.stdout)
        self.assertEqual(states[0]['status'],'rolled_back')
        self.assertEqual(states[0]['transaction']['data_dir'],str(data))
        self.assertEqual(self.manager.status()['status'],'rolled_back')
        self.assertEqual(before_code,{p.relative_to(self.target).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in self.target.rglob('*') if p.is_file()})
        self.assert_preserved()
        self.assertFalse((registry(data)/'maintenance.json').exists())
        # A controlled error in the disposable source helper must survive PAUSE.
        Path(journal['runner_command'][1]).write_text('raise SystemExit(37)\n',encoding='utf-8')
        output=subprocess.run(command,cwd=project,input='\n',capture_output=True,text=True,
                              encoding='utf-8',timeout=30)
        self.assertEqual(output.returncode,37,output.stderr)
        self.assert_preserved()

    def test_schedule_can_retry_and_prepare_failure_returns_to_verified(self):
        prepared=self.manager.prepare(self.package());journal=prepared['transaction']
        with patch('updates.subprocess.Popen') as spawn:
            self.manager.schedule(journal['id'])
            self.assertEqual(Path(spawn.call_args.kwargs['cwd']), Path(journal['work']))
            self.assertFalse(Path(spawn.call_args.kwargs['cwd']).is_relative_to(self.target))
            self.manager.save(journal,status='verified')  # Same persisted state as an idle-wait timeout.
            self.assertEqual(self.manager.schedule(journal['id'])['status'],'waiting_for_idle')
        self.manager.save(journal,status='verified')
        with patch.object(self.manager,'ensure_runner',side_effect=OSError('synthetic copy failure')):
            with self.assertRaises(OSError):self.manager.schedule(journal['id'])
        self.assertEqual(self.manager.current()['status'],'verified')

    def test_file_directory_conflict_aborts_without_changing_user_file(self):
        (self.target/'user-config').write_text('my original settings', encoding='utf-8')
        prepared=self.manager.prepare(self.package(changes={'user-config/default.json':b'{}'}))
        result=self.manager.apply_pending(prepared['transaction']['id'],timeout=0)
        self.assertEqual(result['status'],'error')
        self.assertIn('충돌',result['transaction']['error'])
        self.assertEqual((self.target/'user-config').read_text(encoding='utf-8'),'my original settings')
        self.assertEqual(self.manager.installed()['version'],release_info.VERSION)

    def test_other_data_folder_using_same_install_also_blocks_switch(self):
        other=self.root/'other-data';other.mkdir()
        lease=RuntimeLease(other,install_root=self.target)
        try:
            prepared=self.manager.prepare(self.package())
            result=self.manager.apply_pending(prepared['transaction']['id'],timeout=0)
            self.assertEqual(result['status'],'verified')
            self.assertEqual(self.manager.installed()['version'],release_info.VERSION)
        finally:lease.close()

    def test_native_threaded_self_test_allows_only_new_synthetic_database(self):
        from launcher import self_test
        write_json(install_registry(self.target)/'maintenance.json',{'transaction':'fixture'})
        with patch('release_info.installation_root',return_value=self.target):
            with self.assertRaises(UpdateBusy):Store(self.data,recover=False)
            self.assertTrue(self_test()['ok'])  # HTTP handler threads must share the synthetic-only scope.
            with self.assertRaises(UpdateBusy):Store(self.data,recover=False)
        (install_registry(self.target)/'maintenance.json').unlink()

    def test_native_connection_status_io_error_keeps_safe_close_poll_alive(self):
        import ast,queue,threading,types
        source=ast.parse((Path(__file__).resolve().parents[1]/'launcher.py').read_text(encoding='utf-8'))
        function=next(node for node in ast.walk(source) if isinstance(node,ast.FunctionDef) and node.name=='poll')
        scheduled=[];messages=[];destroyed=[]
        workspace=types.SimpleNamespace(info=lambda:(_ for _ in ()).throw(OSError('Synthetic full disk')))
        bindings={'app':types.SimpleNamespace(workspace=workspace),'closing':False,'queue':queue,
                  'errors':queue.Queue(),'pick_requests':queue.Queue(),'update_close_requested':threading.Event(),
                  'status':types.SimpleNamespace(set=messages.append),
                  'root':types.SimpleNamespace(after=lambda delay,callback:scheduled.append((delay,callback)),destroy=lambda:destroyed.append(True))}
        exec(compile(ast.Module(body=[function],type_ignores=[]),'launcher-poll-behavior','exec'),bindings)
        bindings['poll']()
        self.assertIn('확인하지 못했어요',messages[-1])
        self.assertEqual(scheduled[0][0],400)
        bindings['closing']=True;bindings['errors'].put('__closed__')
        scheduled[0][1]()
        self.assertEqual(destroyed,[True])

    def test_real_helper_schedules_detached_signed_update_and_checks_new_runtime(self):
        import subprocess,sys,time,re
        # Simulate a transition release with a pinned PUBLIC test key. No private
        # key is copied into a runtime, package, project or runner.
        code=(self.target/'scripts/runtime/release_info.py').read_text(encoding='utf-8')
        code=re.sub(r'^TRUSTED_UPDATE_KEYS = .*$',lambda match:'TRUSTED_UPDATE_KEYS = '+repr(self.keys),code,flags=re.M)
        # Match Workspace.atomic_write: the owned source bytes must match its
        # recorded hash, without Windows text-mode LF -> CRLF translation.
        (self.target/'scripts/runtime/release_info.py').write_bytes(code.encode('utf-8'))
        ownership_path=self.project/'.career-room-owned.json'
        ownership=load_json(ownership_path.read_bytes())
        ownership['.agents/skills/career-room/scripts/runtime/release_info.py']=hashlib.sha256(code.encode()).hexdigest()
        write_json(ownership_path,ownership)
        newcode=self.release_runtime(code,self.next_release)
        package=self.package(changes={'scripts/runtime/release_info.py':newcode.encode()})
        helper=self.target/'scripts/career_room.py'
        def cli(*args):
            # Launch from inside the installation: an inherited runner cwd locks
            # that directory against replacement on actual Windows.
            result=subprocess.run([sys.executable,str(helper),'update','--project',str(self.project),*args],cwd=self.target,capture_output=True,text=True,timeout=20, encoding='utf-8')
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)
        prepared=cli('--action','prepare','--package',str(package))
        result=cli('--action','apply','--transaction',prepared['transaction']['id'])
        self.assertEqual(result['status'],'waiting_for_idle')
        end=time.monotonic()+15
        while time.monotonic()<end:
            # The target is intentionally absent very briefly. Read the receipt
            # outside it while waiting, as the visible recovery entry does.
            result=self.manager.status()
            if result['status'] in ('complete','partial','error','rolled_back'):break
            time.sleep(.1)
        self.assertEqual(result['status'],'complete',result['transaction'].get('error') or result['message'])
        final=cli('--action','status')
        self.assertEqual(final['installed']['version'],self.next_release['version'])
        self.assertEqual(final['runtime']['version'],self.next_release['version'])
        self.assertTrue(final['runtime_matches_installed'])
        self.assertFalse(final['mcp_version_verified'])
        self.assert_preserved()


if __name__=='__main__':unittest.main()
