"""No HTTP/GUI/account: run real skill helper processes against isolated synthetic data."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from store import Store
from workspace import Workspace, hook, call_tool
from server import CareerApp

HELPER=Path(__file__).resolve().parents[1]/'skills/career-room/scripts/career_room.py'

class SkillOnlyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.project=self.root/'커리어룸';self.counter=0
        self.cli('setup','--project',str(self.project))
        self.data=self.project/'.career-room/data'
    def tearDown(self): self.temp.cleanup()
    def cli(self,*args,ok=True):
        result=subprocess.run([sys.executable,str(HELPER),*args],capture_output=True,text=True,encoding='utf-8',timeout=20)
        if ok:self.assertEqual(result.returncode,0,result.stderr)
        else:self.assertNotEqual(result.returncode,0)
        return json.loads(result.stdout if ok else result.stderr)
    def call(self,tool,**args):
        self.counter+=1;p=self.root/f'args{self.counter}.json';p.write_text(json.dumps(args,ensure_ascii=False),encoding='utf-8')
        return self.cli('call','--project',str(self.project),'--tool',tool,'--input',str(p))
    def project_configuration(self):
        return {name:(self.project/name).read_bytes() for name in
                ('.career-room-project.json','.career-room-owned.json','AGENTS.md','.codex/config.toml','.codex/hooks.json')}

    def test_explicit_missing_or_empty_data_fails_without_creating_paths_or_changing_configuration(self):
        (self.project/'AGENTS.md').write_bytes('사용자 규칙\r\n'.encode('utf-8'))
        (self.project/'.codex/config.toml').write_bytes(b'# user configuration\r\n')
        (self.project/'.codex/hooks.json').write_bytes(b'{"hooks": {}}\r\n')
        before=self.project_configuration()
        missing=self.root/'missing-parent'/'data'
        empty=self.root/'empty-data';empty.mkdir()
        for data in (missing,empty):
            for project in (self.root/'new-project',self.project):
                with self.subTest(data=data.name,existing_project=project==self.project):
                    result=self.cli('setup','--project',str(project),'--data-dir',str(data),ok=False)
                    self.assertFalse(result['saved'])
                    self.assertIn('빈 DB는 만들지 않습니다',result['error'])
                    self.assertFalse((self.root/'new-project').exists())
                    self.assertFalse(missing.parent.exists())
                    self.assertEqual(list(empty.iterdir()),[])
                    self.assertEqual(self.project_configuration(),before)

    def test_explicit_database_must_be_a_real_regular_career_store(self):
        for kind in ('directory','symlink','empty-file'):
            with self.subTest(kind=kind):
                data=self.root/kind;data.mkdir();database=data/'career.sqlite3'
                if kind=='directory':database.mkdir()
                elif kind=='symlink':
                    try:database.symlink_to(self.data/'career.sqlite3')
                    except (OSError,NotImplementedError):continue
                else:database.touch()
                project=self.root/f'project-{kind}'
                result=self.cli('setup','--project',str(project),'--data-dir',str(data),ok=False)
                self.assertFalse(result['saved'])
                self.assertFalse(project.exists())
                self.assertEqual([p.name for p in data.iterdir()],['career.sqlite3'])
                if kind=='directory':self.assertTrue(database.is_dir())
                elif kind=='symlink':self.assertTrue(database.is_symlink())
                else:self.assertEqual(database.read_bytes(),b'')

    def test_explicit_existing_data_connects_without_replacing_records(self):
        data=self.root/'existing-data';store=Store(data,recover=False)
        try:
            memory=store.save_memory({'content':'기존 합성 경력','kind':'experience','scope':'shared','source':'사용자'})
        finally:store.close()
        project=self.root/'existing-project'
        result=self.cli('setup','--project',str(project),'--data-dir',str(data))
        self.assertTrue(result['local_access_verified'])
        self.assertEqual(result['data_dir'],str(data.resolve()))
        self.assertEqual(json.loads((project/'.career-room-project.json').read_text(encoding='utf-8'))['data_dir'],str(data.resolve()))
        self.assertFalse((project/'.career-room/data').exists())
        store=Store(data,recover=False,create=False)
        try:self.assertEqual(store.list('memories'),[memory])
        finally:store.close()

    def test_explicit_data_cannot_retarget_existing_project(self):
        data=self.root/'other-existing-data';Store(data,recover=False).close()
        before=self.project_configuration()
        result=self.cli('setup','--project',str(self.project),'--data-dir',str(data),ok=False)
        self.assertFalse(result['saved'])
        self.assertEqual(self.project_configuration(),before)
        self.assertFalse((data/'career-project.json').exists())
        self.assertTrue((self.data/'career.sqlite3').is_file())

    def test_default_setup_creates_a_new_store(self):
        project=self.root/'new-default-project'
        result=self.cli('setup','--project',str(project))
        data=project/'.career-room/data'
        self.assertTrue(result['local_access_verified'])
        self.assertEqual(result['data_dir'],str(data.resolve()))
        self.assertTrue((data/'career.sqlite3').is_file())
        self.assertEqual(result['materials']['counts']['active'],0)

    def test_import_then_application_partial_revision_and_submission_without_web(self):
        folder=self.root/'이력';folder.mkdir();raw='가상 도서관 좌석 예약 프로젝트에서 예약 API를 맡고 중복 예약 테스트를 작성했습니다.'
        source=folder/'경험.md';source.write_text(raw,encoding='utf-8');before=hashlib.sha256(source.read_bytes()).hexdigest()
        scan=self.call('career_materials',action='scan',folder=str(folder))
        imported=self.call('career_materials',action='import',scan_id=scan['scan_id'],paths=['경험.md'],scope='shared')
        self.assertEqual(imported['saved'],1)
        self.assertEqual(self.call('career_materials',action='read',document_id=imported['documents'][0]['id'])['text'],raw)
        job=self.call('career_job_save',request_id='job-synthetic',fields={'company':'가상 회사','title':'신입 개발자','description':'협업 경험과 본인 역할을 설명해주세요.'})
        context=self.call('career_context',job_id=job['job_id'],query='예약 경험')
        evidence=next(x for x in context['evidence_catalog'].values() if x.get('document_id'))
        answers=[{'number':1,'question':'본인 역할','text':raw},{'number':2,'question':'다음 목표','text':'예약 기능의 오류를 이해하고 테스트를 보강하고 싶습니다.'}]
        saved=self.call('career_application_save',request_id='app-one',job_id=job['job_id'],context_id=context['context_id'],questions='1. 본인 역할\n2. 다음 목표',answers=answers,evidence_refs=[{'evidence_id':evidence['id'],'quote':raw}])
        same=self.call('career_application_save',request_id='app-one',job_id=job['job_id'],context_id=context['context_id'],questions='1. 본인 역할\n2. 다음 목표',answers=answers,evidence_refs=[{'evidence_id':evidence['id'],'quote':raw}])
        self.assertTrue(same.pop('replay'));self.assertEqual(saved,same)
        submitted=self.call('career_submitted_version',application_id=saved['application_id'],request_id='submitted-one')
        latest=self.call('career_context',application_id=saved['application_id'],query='다음 목표 수정')
        changed=self.call('career_application_save',request_id='app-two',job_id=job['job_id'],application_id=saved['application_id'],revision=saved['revision'],context_id=latest['context_id'],questions='1. 본인 역할\n2. 다음 목표',answers=[{'number':2,'question':'다음 목표','text':'실제 사용자 조건을 살펴본 뒤 테스트를 보강하겠습니다.'}])
        now=self.call('career_context',application_id=saved['application_id'],query='면접')
        self.assertEqual(now['application']['answers'][0]['text'],raw)
        self.assertIn('테스트를 보강하겠습니다.',changed['copy_ready_markdown'])
        self.assertNotIn(raw,changed['copy_ready_markdown'])
        prepared=self.call('career_interview_prepare',application_id=saved['application_id'])
        self.assertEqual(prepared['basis_type'],'submitted')
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),before)
        store=Store(self.data,recover=False)
        try:
            self.assertEqual(store.list('memories'),[])
            self.assertEqual(len(store.list('application_versions')),3)
            self.assertEqual(store.get('application_versions',submitted['id'])['kind'],'submitted')
            self.assertNotIn('codex_connection',[x['id'] for x in store.list('settings')])
        finally: store.close()
    def test_personal_scope_and_concurrent_scan_fail_without_hidden_widening(self):
        one=self.root/'one';two=self.root/'two';one.mkdir();two.mkdir()
        (one/'개인.md').write_text('가상 개인 기록입니다. 취업용 지원서에 사용하지 않는 개인 보관 자료입니다.',encoding='utf-8');(two/'자료.md').write_text('다른 자료이며 가상 회사의 지원을 준비할 때 참고할 수 있는 문서입니다.',encoding='utf-8')
        scan=self.call('career_materials',action='scan',folder=str(one))
        result=self.call('career_materials',action='import',scan_id=scan['scan_id'],paths=['개인.md'],scope='personal')
        doc=result['documents'][0]['id']
        self.counter+=1;p=self.root/'private.json';p.write_text(json.dumps({'action':'read','document_id':doc}),encoding='utf-8')
        self.cli('call','--project',str(self.project),'--tool','career_materials','--input',str(p),ok=False)
        self.assertIn('가상 개인',self.call('career_materials',action='read',document_id=doc,include_personal=True)['text'])
        self.call('career_materials',action='scan',folder=str(two))
        p.write_text(json.dumps({'action':'import','scan_id':scan['scan_id'],'paths':['개인.md'],'scope':'shared'}),encoding='utf-8')
        self.cli('call','--project',str(self.project),'--tool','career_materials','--input',str(p),ok=False)
        self.assertEqual(self.call('career_materials',action='status')['counts']['shared'],0)
    def test_legacy_project_configuration_and_data_survive_new_career_project(self):
        data=self.root/'legacy-data';ws=Workspace(data,product='space');ws.ensure()
        custom=ws.path/'AGENTS.md';custom.write_text('기존 사용자 규칙\r\n',encoding='utf-8',newline='')
        original=custom.read_bytes()
        store=Store(data,recover=False);store.save_memory({'content':'기존 가상 경험','kind':'experience','scope':'shared','source':'사용자'});store.close()
        new=self.root/'new-career';self.cli('setup','--project',str(new),'--data-dir',str(data))
        self.assertEqual(custom.read_bytes(),original)
        # GUI on same data follows the selected project, original personal-space remains available.
        app=CareerApp(data)
        try:
            self.assertEqual(app.workspace.path,new.resolve())
            self.assertEqual(app.state()['product_mode'],'career')
            self.assertEqual(len(app.store.list('memories')),1)
        finally:app.close()
        app=CareerApp(data,product='space')
        try:self.assertEqual(app.workspace.path,ws.path)
        finally:app.close()
        for project,turn in [(new,'new'),(ws.path,'old')]:
            hook(data,dict(cwd=str(project),prompt='가상 사용자 발언',session_id='s',turn_id=turn,hook_event_name='UserPromptSubmit'),project_path=project)
        store=Store(data,recover=False)
        try:self.assertEqual(len(store.list('conversations')),2)
        finally:store.close()

    def test_missing_existing_data_is_an_error_and_never_creates_an_empty_store(self):
        moved=self.root/'moved-data'
        self.data.rename(moved)
        (self.project/'AGENTS.md').write_bytes('사용자 규칙\r\n'.encode('utf-8'))
        (self.project/'.codex/config.toml').write_bytes(b'# user configuration\r\n')
        (self.project/'.codex/hooks.json').write_bytes(b'{"hooks": {}}\r\n')
        before=self.project_configuration()
        p=self.root/'missing.json';p.write_text('{"action":"status"}',encoding='utf-8')
        result=self.cli('call','--project',str(self.project),'--tool','career_materials','--input',str(p),ok=False)
        self.assertFalse(result['saved'])
        self.assertFalse(self.data.exists())
        self.cli('setup','--project',str(self.project),ok=False)
        self.assertFalse(self.data.exists())
        self.cli('setup','--project',str(self.project),'--data-dir',str(self.data),ok=False)
        self.assertFalse(self.data.exists())
        self.assertEqual(self.project_configuration(),before)
        connector=Path(__file__).resolve().parents[1]/'workspace.py'
        result=subprocess.run([sys.executable,str(connector),'--mcp','--data-dir',str(self.data),'--require-data'],
            input='',text=True,capture_output=True,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(self.data.exists())
        self.assertTrue((moved/'career.sqlite3').is_file())

    def test_missing_data_hook_preserves_raw_spool_without_replacing_database(self):
        original=Store(self.data,recover=False)
        original.save_memory({'content':'원래 가상 경험','kind':'experience','scope':'shared','source':'사용자'})
        original.close()
        moved=self.root/'moved-hook-data';self.data.rename(moved)
        for name in ('SessionStart','UserPromptSubmit','Stop'):
            result=hook(self.data,dict(cwd=str(self.project),hook_event_name=name,
                prompt='원본으로 보존해야 하는 가상 입력',session_id='missing',turn_id='one'),project_path=self.project)
            self.assertIn('빈 DB를 만들지 않았고',result['systemMessage'])
            self.assertFalse((self.data/'career.sqlite3').exists())
        spool=list((self.data/'codex-inbox').glob('*.json'))
        self.assertEqual(len(spool),1)
        self.assertEqual(json.loads(spool[0].read_text(encoding='utf-8'))['prompt'],'원본으로 보존해야 하는 가상 입력')
        # Restore only the original synthetic DB; the pending raw input survives and drains once.
        (moved/'career.sqlite3').rename(self.data/'career.sqlite3')
        hook(self.data,dict(cwd=str(self.project),hook_event_name='SessionStart'),project_path=self.project)
        store=Store(self.data,recover=False,create=False)
        try:
            self.assertEqual(len(store.list('memories')),1)
            self.assertEqual(len(store.list('conversations')),1)
            self.assertEqual(list((self.data/'codex-inbox').glob('*.json')),[])
        finally:store.close()

    def test_utf8_cli_under_non_utf8_console_encoding(self):
        env=dict(os.environ,PYTHONIOENCODING='cp1252')
        project=self.root/'새 커리어룸'
        result=subprocess.run([sys.executable,str(HELPER),'setup','--project',str(project)],
            capture_output=True,encoding='utf-8',env=env,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(result.stdout)
        self.assertTrue(data['local_access_verified'])
        self.assertEqual(data['project'],str(project.resolve()))

if __name__=='__main__':unittest.main()
