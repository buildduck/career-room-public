import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from store import Store
from workspace import Workspace, capture, hook, call_tool, command

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.store=Store(self.root);self.ws=Workspace(self.root);self.ws.ensure()
    def tearDown(self):self.store.close();self.temp.cleanup()
    def test_idempotent_setup_and_user_edits_preserved(self):
        path=self.ws.path/'AGENTS.md';path.write_text('user edit',encoding='utf-8')
        self.ws.ensure();self.assertEqual(path.read_text(encoding='utf-8'),'user edit')
        self.assertTrue((self.ws.path/'.codex/config.toml').is_file())
        import tomllib
        cfg=tomllib.loads((self.ws.path/'.codex/config.toml').read_text(encoding='utf-8'))
        self.assertIn('personal_brain',cfg['mcp_servers'])
    def test_existing_foreign_folder_not_overwritten(self):
        other=self.root/'other';(other/'나의 비서').mkdir(parents=True);(other/'나의 비서'/'file').write_text('preserve',encoding='utf-8')
        with self.assertRaises(ValueError):Workspace(other).ensure()
    def test_export_and_platform_fallback(self):
        self.store.create('conversations',message='사용자 원문',text='AI 답변',status='done')
        with patch('workspace.sys.platform','win32'):
            r=self.ws.open(self.store)
        self.assertFalse(r['opened']);self.assertIn('사용자 원문',(self.ws.path/'내보내기/웹대화.md').read_text(encoding='utf-8'))
    def test_hook_scope_and_idempotence(self):
        event=dict(cwd=str(self.ws.path),prompt='나는 기획자다',session_id='s',turn_id='t',hook_event_name='UserPromptSubmit')
        hook(self.root,event);hook(self.root,event)
        self.assertEqual(len(self.store.list('conversations')),1)
        event['cwd']=str(self.root/'unrelated');hook(self.root,event)
        self.assertEqual(len(self.store.list('conversations')),1)
    def test_connector_does_not_interrupt_live_tasks(self):
        task=self.store.create('tasks',status='running')
        other=Store(self.root,recover=False);other.close()
        self.assertEqual(self.store.get('tasks',task['id'])['status'],'running')
    def test_codex_commit_visible_to_web_and_web_memory_visible_to_codex(self):
        row=capture(self.store,'나는 디자이너야','s','t')
        other=Store(self.root,recover=False)
        candidate=dict(source_quote=row['message'],subject='self',kind='fact',scope='shared',supersedes='',duplicate_of='')
        ids=call_tool(other,'memory_commit',dict(conversation_id=row['id'],candidates=[candidate]))['memory_ids']
        self.assertEqual(self.store.get('memories',ids[0])['content'],row['message'])
        self.store.save_memory(dict(content='웹에서 등록',kind='goal',scope='shared',source='사용자'))
        self.assertTrue(any(m['content']=='웹에서 등록' for m in call_tool(other,'memory_search',{'query':'웹'})['memories']))
        other.close()
    def test_parallel_commit_once(self):
        row=capture(self.store,'동시 저장','s','t');candidate=dict(source_quote=row['message'],subject='self',kind='fact',scope='shared',supersedes='',duplicate_of='')
        errors=[]
        def run():
            other=Store(self.root,recover=False)
            try:other.apply_extraction(row['id'],[candidate])
            except Exception as exc:errors.append(str(exc))
            finally:other.close()
        threads=[threading.Thread(target=run) for _ in range(3)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(errors,[]);self.assertEqual(len(self.store.list('memories')),1)
    def test_stdio_protocol_in_fresh_process(self):
        requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05'}},
                  {'jsonrpc':'2.0','id':2,'method':'tools/list'},
                  {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'memory_search','arguments':{'query':'기억'}}}]
        result=subprocess.run(command(self.root,'--mcp'),input='\n'.join(map(json.dumps,requests))+'\n',text=True,encoding='utf-8',capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr[-2000:])
        responses=[json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(responses),3);self.assertEqual(responses[1]['result']['tools'][0]['name'],'memory_search')
        self.assertNotIn('error',responses[2])
    def test_web_record_cannot_be_committed_through_codex_tool(self):
        row=self.store.create('conversations',message='웹 사용자',status='done')
        with self.assertRaises(ValueError):call_tool(self.store,'memory_commit',dict(conversation_id=row['id'],candidates=[]))

    def test_hook_db_failure_recovers_from_spool(self):
        event=dict(cwd=str(self.ws.path),prompt='복구할 원문',session_id='s',turn_id='recover',hook_event_name='UserPromptSubmit')
        with patch('workspace.Store',side_effect=RuntimeError('busy')):
            result=hook(self.root,event)
        self.assertIn('지연',result['systemMessage'])
        self.assertEqual(len(list((self.root/'codex-inbox').glob('*.json'))),1)
        pending=call_tool(self.store,'memory_pending',{})['conversations']
        self.assertEqual(pending[0]['message'],'복구할 원문')
        self.assertEqual(list((self.root/'codex-inbox').glob('*.json')),[])
    def test_mac_open_uses_fixed_workspace_no_shell(self):
        with patch('workspace.sys.platform','darwin'), patch('codex_bridge.find_codex',return_value='/trusted/codex'), patch('workspace.subprocess.run') as run:
            run.return_value.returncode=0
            result=self.ws.open(self.store)
        self.assertTrue(result['opened'])
        self.assertEqual(run.call_args.args[0],['/trusted/codex','app',str(self.ws.path)])
