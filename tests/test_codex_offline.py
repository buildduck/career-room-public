"""End-to-end native MCP without any web server or AI subprocess."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from career import Career
from server import CareerApp,NativeCodex
from store import Store
from workspace import command

class OfflineIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def rpc(self,name,args):
        req=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=args))
        p=subprocess.run(command(self.root,'--mcp'),input=json.dumps(req,ensure_ascii=False)+'\n',capture_output=True,text=True,encoding='utf-8',timeout=20)
        self.assertEqual(p.returncode,0,p.stderr)
        result=json.loads(p.stdout)['result'];self.assertFalse(result.get('isError'),result)
        return json.loads(result['content'][0]['text'])
    def test_actual_mcp_create_edit_freeze_prepare_web_closed(self):
        store=Store(self.root);store.save_profile(dict(name='가상',role='백엔드',resume='예약 API의 중복 요청 테스트를 담당했다.'));store.close()
        saved=self.rpc('career_job_save',dict(request_id='offline-job',fields=dict(company='가상회사',title='신입',description='Python 테스트 경험')))
        jobid=saved['job_id'];ctx=self.rpc('career_context',dict(job_id=jobid,query='지원서 준비'))
        eid=next(k for k,e in ctx['evidence_catalog'].items() if e['source_type']=='resume')
        refs=[dict(evidence_id=eid,quote='중복 요청 테스트를 담당했다.')]
        answer='예약 API의 중복 요청 테스트를 맡았습니다.\n\n문제를 재현하고 확인했습니다.'
        created=self.rpc('career_application_save',dict(request_id='offline-create',job_id=jobid,context_id=ctx['context_id'],answers=[dict(number=1,question='경험',text=answer),dict(number=2,question='동기',text='확인한 경험을 활용하고 싶습니다.')],evidence_refs=refs))
        appid=created['application_id'];self.assertEqual(created['answers'][0]['text'],answer)
        edited=self.rpc('career_application_save',dict(request_id='offline-edit',job_id=jobid,context_id=ctx['context_id'],application_id=appid,revision=1,answers=[dict(number=2,question='동기',text='수정된 동기\n다음 문단')]))
        self.assertEqual(edited['answers'][0]['text'],answer);self.assertEqual(edited['revision'],2)
        submitted=self.rpc('career_submitted_version',dict(request_id='offline-submitted',application_id=appid))
        context=self.rpc('career_interview_prepare',dict(application_id=appid))
        self.assertEqual(context['basis_type'],'submitted');self.assertEqual(context['basis_version_id'],submitted['id'])
        store=Store(self.root,recover=False)
        try:
            app=store.get('applications',appid);self.assertEqual(Path(edited['path']).read_text(encoding='utf-8'),app['markdown'])
            self.assertEqual(len(store.list('application_versions')),3)
        finally:store.close()
        # First web opening after offline saves must preserve all data, and spawn no bridge.
        with patch('codex_bridge.CodexBridge',side_effect=AssertionError('web AI must not start')):
            app=CareerApp(self.root)
            try:self.assertEqual(app.state()['applications'][0]['answers'][1]['text'],'수정된 동기\n다음 문단')
            finally:app.close()
    def test_web_execution_routes_rejected_and_no_ai_queue(self):
        app=CareerApp(self.root)
        try:
            self.assertIsInstance(app.bridge,NativeCodex);self.assertFalse(app.scheduler.is_alive())
            routes=['/api/assistant','/api/applications','/api/jobs/evaluate','/api/codex/login','/api/codex/reconnect','/api/import/propose','/api/cross-check','/api/applications/'+('a'*32)+'/interview','/api/applications/'+('a'*32)+'/edit']
            for route in routes:
                with self.subTest(route=route):
                    status,result=app.post(route,{});self.assertEqual(status,410);self.assertEqual(result['code'],'CODEX_ONLY')
            self.assertEqual(app.store.list('tasks'),[]);self.assertEqual(app.store.list('conversations'),[])
        finally:app.close()
