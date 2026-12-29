"""Synthetic boundary failures; no real Codex, user data or external network."""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backups import export_backup, restore_data
from career import Career
from interviews import ConflictError
from store import Store
from update_guard import isolated_self_test
from workspace import Workspace, capture, drain_spool, hook, pending_rows


class RuntimeBoundaryHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='career-boundaries-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        isolated=isolated_self_test(self.root)
        isolated.__enter__();self.addCleanup(isolated.__exit__,None,None,None)
        self.store=Store(self.root/'data',recover=False)
        self.addCleanup(lambda:self.store.close())
        self.api=Career(self.store)
        self.job=self.store.create('jobs',company='합성 회사',title='신입 운영',description='합성 공고')
        self.answers=[dict(number=1,question='역할',text='문의 유형을 분류했습니다.'),
                      dict(number=2,question='결과',text='확인한 내용을 안내 문서로 남겼습니다.')]
        self.questions='[문항 1] 역할\n[문항 2] 결과'

    def application(self,request='initial'):
        return self.api.application_save(request,self.job['id'],self.answers,questions=self.questions)

    def start(self,app,session='native-synthetic',request='start'):
        turn=capture(self.store,'면접을 연습합니다.',session,request)
        self.api.practice(turn['id'],'start',request,app['application_id'])
        return turn

    def delayed_hook_at_finish(self,start,legacy=False):
        original_drain=drain_spool
        message='가상 면접 답변: 매출 8억 원을 달성했다고 가정합니다.'
        def after_scan(directory,store):
            original_drain(directory,store)
            if legacy:
                inbox=Path(directory)/'codex-inbox';inbox.mkdir(exist_ok=True)
                (inbox/'legacy.json').write_text(json.dumps(dict(prompt=message,session_id=start['session_id'],turn_id='late-answer')),encoding='utf-8')
            else:
                ws=Workspace(directory)
                with patch('workspace.Store',side_effect=sqlite3.OperationalError('database is locked')):
                    result=hook(directory,dict(cwd=str(ws.path),hook_event_name='UserPromptSubmit',
                        session_id=start['session_id'],turn_id='late-answer',prompt=message),project_path=ws.path)
                self.assertIn('지연',result['systemMessage'])
                event=json.loads(next((Path(directory)/'codex-inbox').glob('*.json')).read_text(encoding='utf-8'))
                self.assertIn('captured_at',event)
        with patch('workspace.drain_spool',side_effect=after_scan):
            self.api.practice(start['id'],'finish','finish')
        return message

    def test_late_actual_hook_is_excluded_after_finish_and_normal_chat_resumes(self):
        start=self.start(self.application())
        self.delayed_hook_at_finish(start)
        drain_spool(self.store.directory,self.store)
        late=next(r for r in self.store.list('conversations') if r.get('turn_id')=='late-answer')
        self.assertEqual(late['purpose'],'interview_practice')
        self.assertEqual(late['memory_status'],'excluded')
        self.assertNotIn(late['id'],{r['id'] for r in pending_rows(self.store)})
        with self.assertRaisesRegex(ValueError,'면접 연습'):
            self.store.apply_extraction(late['id'],[dict(source_quote=late['message'],subject='self',kind='experience',scope='shared')])
        normal=capture(self.store,'실제 목표를 기록합니다.',start['session_id'],'after')
        self.assertEqual(normal['memory_status'],'pending')
        self.assertNotIn('purpose',normal)
        ids=self.store.apply_extraction(normal['id'],[dict(source_quote=normal['message'],subject='self',kind='goal',scope='personal')])
        self.assertEqual(len(ids),1)

    def test_legacy_spool_write_time_survives_restart_and_later_practice(self):
        first=self.application();start=self.start(first)
        self.delayed_hook_at_finish(start,legacy=True)
        self.store.close()
        self.store=Store(self.root/'data',recover=False);self.api=Career(self.store)
        second=self.application('second')
        self.start(second,request='next-start')
        drain_spool(self.store.directory,self.store)
        late=next(r for r in self.store.list('conversations') if r.get('turn_id')=='late-answer')
        self.assertEqual(late['practice_application_id'],first['application_id'])
        self.assertEqual(late['memory_status'],'excluded')

    def test_normal_pending_before_practice_is_not_reclassified_as_simulation(self):
        ordinary=capture(self.store,'실제 경험 원문입니다.','native-synthetic','before')
        self.start(self.application())
        self.assertIn(ordinary['id'],{r['id'] for r in pending_rows(self.store)})
        ids=self.store.apply_extraction(ordinary['id'],[dict(source_quote=ordinary['message'],subject='self',kind='experience',scope='personal')])
        self.assertEqual(len(ids),1)

    def test_legacy_binding_without_timestamps_keeps_practice_guard_and_can_finish(self):
        app=self.application();native='legacy-without-times'
        self.store.put('career_practice_bindings',dict(id=hashlib.sha256(native.encode()).hexdigest()[:32],
            session_id=native,active=True,application_id=app['application_id']))
        answer=capture(self.store,'구형 세션의 가상 답변입니다.',native,'legacy-answer')
        self.assertEqual(answer['memory_status'],'excluded')
        with self.assertRaisesRegex(ValueError,'면접'):
            self.store.apply_extraction(answer['id'],[])
        self.api.practice(answer['id'],'finish','legacy-finish')
        late=capture(self.store,'이전에 수집한 가상 답변입니다.',native,'legacy-late',captured_at=answer['captured_at'])
        self.assertEqual(late['purpose'],'interview_practice')
        normal=capture(self.store,'이후의 실제 일반 대화입니다.',native,'legacy-normal')
        self.assertEqual(normal['memory_status'],'pending')

    def test_db_failure_after_file_write_can_retry_after_review_metadata_changes(self):
        prepared=self.api.reader_review(action='prepare',request_id='reader-prepare',job_id=self.job['id'],answers=self.answers,questions=self.questions)
        self.api.reader_review(action='record',request_id='reader-record',review_id=prepared['review_id'],mode='self',issues=[])
        first=self.api.application_save('initial-reviewed',self.job['id'],self.answers,questions=self.questions,reader_review_id=prepared['review_id'])
        before=self.store.snapshot(('applications','application_versions'))
        original=Path(first['path']).read_bytes();writes=[]
        put=self.api.domain._put_raw;write=self.api._write
        def fail(db,kind,row):
            if kind=='application_versions':raise sqlite3.OperationalError('synthetic disk full after file write')
            return put(db,kind,row)
        def track(*args):
            path=write(*args);writes.append(path);return path
        args=dict(request_id='retry-after-db-failure',job_id=self.job['id'],application_id=first['application_id'],revision=1,answers=self.answers[1:])
        with patch.object(self.api.domain,'_put_raw',side_effect=fail),patch.object(self.api,'_write',side_effect=track):
            with self.assertRaises(sqlite3.OperationalError):self.api.application_save(**args)
        orphan=Path(writes[-1]);orphan_body=orphan.read_bytes()
        self.assertEqual(self.store.snapshot(tuple(before)),before)
        child=self.api.reader_review(action='prepare',request_id='reader-child',job_id=self.job['id'],answers=self.answers[:1],questions=self.questions,parent_review_id=prepared['review_id'])
        self.api.reader_review(action='record',request_id='reader-child-record',review_id=child['review_id'],mode='self',issues=[dict(number=1,quote='문의 유형',category='missing_context',reason='합성 후속 검토: 어떤 문의인지 확인합니다.',suggestion='확인한 범위를 설명하세요.')])
        retried=self.api.application_save(**args)
        self.assertEqual(retried['revision'],2)
        self.assertNotEqual(Path(retried['path']),orphan)
        self.assertEqual(orphan.read_bytes(),orphan_body)
        self.assertEqual(Path(first['path']).read_bytes(),original)
        replay=self.api.application_save(**args)
        self.assertTrue(replay['replay']);self.assertEqual(replay['version_id'],retried['version_id'])
        self.assertEqual(self.store.get('applications',first['application_id'])['answers'],self.answers)

    def test_backup_restore_regenerates_preserved_original_path_and_keeps_exact_bytes(self):
        original='  구버전 초안 전체입니다.\r\n문항에 배정하지 않은 원문도 보존합니다.😀  '
        old=self.store.create('applications',job_id=self.job['id'],company=self.job['company'],title=self.job['title'],status='done',revision=0,questions=self.questions,markdown=original)
        ctx=self.api.context(application_id=old['id'])
        args=dict(request_id='legacy-partial',job_id=self.job['id'],application_id=old['id'],revision=0,context_id=ctx['context_id'],answers=self.answers[1:])
        first=self.api.application_save(**args)
        snapshot=copy.deepcopy(self.store.get('application_versions',first['preserved_draft_version_id']))
        raw,_=export_backup(self.store,'synthetic-preserved-path')
        self.store.close()
        (self.root/'data').rename(self.root/'source-offline')
        self.store=Store(self.root/'restored',recover=False);restore_data(self.store,raw)
        self.api=Career(self.store)
        replay=self.api.application_save(**args)
        self.assertTrue(replay['replay'])
        self.assertTrue(Path(replay['path']).is_file())
        preserved=Path(replay['preserved_draft_path'])
        self.assertTrue(preserved.is_relative_to(self.root/'restored'))
        self.assertEqual(preserved.read_bytes(),original.encode('utf-8'))
        self.assertEqual(self.store.get('application_versions',first['preserved_draft_version_id']),snapshot)

    def test_completed_output_modified_externally_is_still_preserved(self):
        first=self.application();path=Path(first['path']);external=path.read_bytes()+b'\nexternal edit'
        path.write_bytes(external)
        before=self.store.snapshot(('applications','application_versions'))
        with self.assertRaisesRegex(ConflictError,'외부'):
            self.application()
        self.assertEqual(path.read_bytes(),external)
        self.assertEqual(self.store.snapshot(tuple(before)),before)

    def test_missing_codex_on_mac_explains_setup_without_starting_a_process(self):
        ws=Workspace(self.store.directory);ws.ensure(report=False)
        with patch('workspace.sys.platform','darwin'),patch('codex_bridge.find_codex',return_value=None),patch('workspace.subprocess.run') as run:
            result=ws.open(self.store)
        run.assert_not_called()
        self.assertFalse(result['opened']);self.assertFalse(result['open_verified'])
        self.assertEqual(result['path'],str(ws.path))
        self.assertIn('설치하고 로그인',result['message'])

    def test_restored_output_labels_cannot_write_outside_application(self):
        first=self.application();version=self.store.get('application_versions',first['version_id'])
        with self.store.write_transaction():
            self.store.update('application_versions',version['id'],file_label='../../escaped')
        with self.assertRaisesRegex(ValueError,'output label'):self.application()
        self.assertFalse((Workspace(self.store.directory).path/'escaped.md').exists())


if __name__=='__main__':unittest.main()
