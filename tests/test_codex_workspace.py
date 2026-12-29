"""Native stdio connector tests: no HTTP server, UI, account or AI process."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store
import workspace


class CodexWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root, recover=False)
        self.ws = workspace.Workspace(self.root)
        self.ws.ensure()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def rpc(self, requests):
        result = subprocess.run(workspace.command(self.root, '--mcp'),
                                input='\n'.join(json.dumps(r, ensure_ascii=False) for r in requests)+'\n',
                                text=True, encoding='utf-8', capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    @staticmethod
    def request(identifier, name, **args):
        return dict(jsonrpc='2.0', id=identifier, method='tools/call', params=dict(name=name, arguments=args))

    @staticmethod
    def payload(response):
        return json.loads(response['result']['content'][0]['text'])

    def test_custom_files_remain_identical_and_existing_install_gets_rules(self):
        custom = {'AGENTS.md': b'user instructions\r\n', '.codex/config.toml': b'[mcp_servers.custom]\ncommand="/old/custom/bin"\n',
                  '.codex/hooks.json': b'{"user":"approved custom hooks"}\n'}
        for relative, data in custom.items():
            (self.ws.path/relative).write_bytes(data)
        (self.ws.path/'지원서_작업규칙.md').unlink()
        self.ws.ensure()
        for relative, data in custom.items():
            self.assertEqual((self.ws.path/relative).read_bytes(), data)
        self.assertIn('career_context', (self.ws.path/'지원서_작업규칙.md').read_text(encoding='utf-8'))
        self.assertIn('지원서_작업규칙.md', workspace.TOOLS[0]['description'])

    def test_owned_defaults_refresh_without_claiming_foreign_absolute_config(self):
        config=self.ws.path/'.codex/config.toml'
        with patch('workspace.command', return_value=['/upgraded/tool', '--mcp', '--data-dir', str(self.root)]):
            self.ws.ensure()
        self.assertIn('/upgraded/tool', config.read_text(encoding='utf-8'))
        foreign=self.root/'foreign'; folder=foreign/'나의 비서'; folder.mkdir(parents=True)
        (folder/'.personal-assistant-workspace').write_text('1\n')
        (folder/'.codex').mkdir()
        absolute=b'[mcp_servers.personal_brain]\ncommand="/existing/custom/connector"\nargs=[]\n'
        (folder/'.codex/config.toml').write_bytes(absolute)
        workspace.Workspace(foreign).ensure()
        self.assertEqual((folder/'.codex/config.toml').read_bytes(), absolute)

    def test_owned_rules_update_but_user_edited_rules_remain(self):
        doc=self.ws.path/'지원서_작업규칙.md'
        with patch('workspace.RULES', workspace.RULES+'\n새 버전\n'):
            self.ws.ensure()
        self.assertIn('새 버전', doc.read_text(encoding='utf-8'))
        doc.write_bytes(b'custom document')
        self.ws.ensure()
        self.assertEqual(doc.read_bytes(), b'custom document')

    def test_skill_installed_refreshed_and_user_edits_preserved(self):
        skill=self.ws.path/'.agents/skills/career-room/SKILL.md'
        metadata=self.ws.path/'.agents/skills/career-room/agents/openai.yaml'
        self.assertTrue(skill.is_file());self.assertTrue(metadata.is_file())
        self.assertTrue(self.ws.info()['skill_installed'])
        # Start from an existing install predating skill support.
        skill.unlink();metadata.unlink()
        self.ws.ensure()
        self.assertTrue(skill.is_file());self.assertTrue(metadata.is_file())
        originals=workspace.career_skill_files()
        updated={name:body+'\nUpdated public content\n' for name,body in originals.items()}
        with patch('workspace.career_skill_files',return_value=updated):self.ws.ensure()
        self.assertEqual(skill.read_bytes(),updated['.agents/skills/career-room/SKILL.md'].encode('utf-8'))
        custom=b'---\r\nname: career-room\r\ndescription: my own skill\r\n---\r\ncustom'
        skill.write_bytes(custom)
        self.ws.ensure()
        self.assertEqual(skill.read_bytes(),custom)
        self.assertTrue((self.ws.path/'지원서_작업규칙.md').is_file())

    def test_linked_skill_directory_never_written_or_claimed(self):
        import shutil
        container=self.ws.path/'.agents/skills'
        shutil.rmtree(container)
        foreign=self.root/'foreign-skills';foreign.mkdir()
        try:container.symlink_to(foreign,target_is_directory=True)
        except OSError:self.skipTest('Symlinks unavailable')
        self.ws.ensure()
        self.assertEqual(list(foreign.iterdir()),[])
        self.assertFalse(self.ws.info()['skill_installed'])
        self.assertTrue((self.ws.path/'.codex/config.toml').is_file())

    def test_setup_capture_and_hook_never_claim_mcp_handshake(self):
        self.assertEqual(self.ws.info()['connection'], 'configured')
        self.assertIsNone(self.ws.info()['last_mcp_call'])
        workspace.call_tool(self.store, 'memory_capture', {'message':'원문','session_id':'s','turn_id':'t'})
        event=dict(cwd=str(self.ws.path), session_id='s', turn_id='hook', prompt='원문2', hook_event_name='UserPromptSubmit')
        response=workspace.hook(self.root,event)
        self.assertIn('지원서_작업규칙.md', response['hookSpecificOutput']['additionalContext'])
        self.assertIsNone(self.ws.info()['last_mcp_call'])
        workspace.call_tool(self.store, 'memory_search', {'query':'원문'})
        observed=self.ws.info()['last_mcp_call']
        self.assertEqual(observed['tool'], 'memory_search')
        workspace.call_tool(self.store, 'memory_capture', {'message':'원문3'})
        self.assertEqual(self.ws.info()['last_mcp_call'], observed)

    def test_schema_types_rejected_before_dispatch(self):
        for name, args in [('memory_search',{'query':7}),('memory_capture',{'message':'원문','session_id':False}),
                           ('career_list',{'kind':'memories'}),('career_confirm_experience',
                            {'conversation_id':'x','source_quote':'x','request_id':'r','confirmed':1}),
                           ('career_application_save',{'job_id':'x','request_id':'r','answers':[], 'revision':True})]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                workspace.call_tool(self.store,name,args)
        self.assertEqual(self.store.list('conversations'), [])
        self.assertEqual(self.store.list('settings'), [])

    def test_interview_guard_rejects_even_empty_or_already_processed_turn(self):
        row=self.store.create('conversations',message='연습 답변',origin='codex',purpose='interview_native',memory_status='done',memory_ids=[])
        before=self.store.get('conversations',row['id'])
        for candidates in ([], [dict(source_quote='연습 답변',subject='self',kind='experience',scope='shared',supersedes='',duplicate_of='')]):
            with self.assertRaises(ValueError): self.store.apply_extraction(row['id'], candidates)
        self.assertEqual(self.store.get('conversations',row['id']), before)
        self.assertEqual(self.store.list('memories'), [])
        self.assertEqual(workspace.call_tool(self.store,'memory_pending',{})['conversations'], [])

    def test_actual_stdio_memory_with_web_closed(self):
        text='저는 네이티브 도구를 사용합니다'
        identifier=hashlib.sha256(('native\0turn\0'+text).encode()).hexdigest()[:32]
        candidate=dict(source_quote=text,subject='self',kind='preference',scope='shared',supersedes='',duplicate_of='')
        responses=self.rpc([
            dict(jsonrpc='2.0',id=1,method='initialize',params={'protocolVersion':'2024-11-05'}),
            dict(jsonrpc='2.0',id=2,method='tools/list'),
            self.request(3,'memory_capture',message=text,session_id='native',turn_id='turn'),
            self.request(4,'memory_commit',conversation_id=identifier,candidates=[candidate]),
            self.request(5,'memory_search',query='네이티브'),
            self.request(6,'career_list',kind='jobs')])
        self.assertEqual(len(responses), 6)
        for response in responses:
            self.assertNotIn('error', response)
            self.assertFalse(response['result'].get('isError'), response)
        self.assertEqual(self.payload(responses[2])['id'], identifier)
        ids=self.payload(responses[3])['memory_ids']
        self.assertEqual(self.store.get('memories',ids[0])['source_quote'],text)
        self.assertEqual(self.ws.info()['last_mcp_call']['tool'], 'career_list')
        names={tool['name'] for tool in responses[1]['result']['tools']}
        self.assertIn('career_interview_save',names)
        schema=workspace._TOOL_SCHEMAS['career_interview_save']
        self.assertIn('context_id',schema['required'])
        self.assertFalse(schema['properties']['plan']['additionalProperties'])

    def test_actual_stdio_training_capture_excluded_and_commit_blocked(self):
        job=self.store.create('jobs',company='테스트',title='직무',description='공고 원문')
        app=self.store.create('applications',job_id=job['id'],company='테스트',title='직무',revision=0)
        def cid(turn, message):
            return hashlib.sha256(('practice-native\0'+turn+'\0'+message).encode()).hexdigest()[:32]
        first=cid('start','면접 시작');answer=cid('answer','실제 경험으로 확인할 연습 원문');end=cid('finish','연습 종료')
        candidate=dict(source_quote='실제 경험으로 확인할 연습 원문',subject='self',kind='experience',scope='shared',supersedes='',duplicate_of='')
        results=self.rpc([
            self.request(1,'memory_capture',message='면접 시작',session_id='practice-native',turn_id='start'),
            self.request(2,'career_practice',conversation_id=first,application_id=app['id'],action='start',request_id='practice-start'),
            self.request(3,'memory_capture',message='실제 경험으로 확인할 연습 원문',session_id='practice-native',turn_id='answer'),
            self.request(4,'memory_pending'),
            self.request(5,'memory_commit',conversation_id=answer,candidates=[candidate]),
            self.request(6,'memory_capture',message='연습 종료',session_id='practice-native',turn_id='finish'),
            self.request(7,'career_practice',conversation_id=end,action='finish',request_id='practice-finish'),
            self.request(8,'memory_capture',message='일반 대화로 복귀',session_id='practice-native',turn_id='after'),
            self.request(9,'memory_pending')])
        self.assertTrue(self.payload(results[2])['purpose'].startswith('interview'))
        self.assertEqual(self.payload(results[3])['conversations'],[])
        self.assertTrue(results[4]['result']['isError'])
        self.assertEqual(self.store.list('memories'),[])
        self.assertEqual(self.store.get('conversations',first)['purpose'],'interview_practice')
        self.assertEqual(self.store.get('conversations',answer)['message'],'실제 경험으로 확인할 연습 원문')
        self.assertEqual([r['message'] for r in self.payload(results[8])['conversations']],['일반 대화로 복귀'])
        receipt=workspace.call_tool(self.store,'career_confirm_experience',dict(conversation_id=answer,
            source_quote='실제 경험으로 확인할 연습 원문',request_id='confirmed-experience',confirmed=True))
        self.assertEqual(self.store.get('memories',receipt['memory_ids'][0])['scope'],'personal')
        with self.assertRaises(ValueError): self.store.apply_extraction(answer,[])

    def test_context_exact_refs_and_all_long_chunks_before_save(self):
        job=self.store.create('jobs',company='테스트',title='직무',description='공고 원문')
        self.store.save_memory(dict(content='공유 경력',kind='experience',scope='shared',source='사용자'))
        self.store.save_memory(dict(content='사적 경험',kind='experience',scope='personal',source='사용자'))
        self.store.save_profile({'resume':'긴 원문 '+('근거 문장. '*4500)})
        context=workspace.call_tool(self.store,'career_context',dict(job_id=job['id'],query='경력'))
        encoded=json.dumps(context,ensure_ascii=False)
        self.assertIn('공유 경력',encoded);self.assertNotIn('사적 경험',encoded)
        long=[(eid,e) for eid,e in context['evidence_catalog'].items() if e['text'] is None]
        self.assertTrue(long)
        args=dict(job_id=job['id'],request_id='save-unread',context_id=context['context_id'],
                  answers=[dict(number=1,question='지원 동기',text='본문')])
        # An unrelated unread original must not block a plain draft. Explicitly
        # selecting the long source still requires reading all of its chunks.
        self.assertTrue(workspace.call_tool(self.store,'career_application_save',args)['application_id'])
        longid,_=long[0]
        with self.assertRaises(ValueError):
            workspace.call_tool(self.store,'career_application_save',dict(args,request_id='save-selected-unread',
                evidence_refs=[dict(evidence_id=longid,quote='근거 문장.')]))
        for eid,evidence in long:
            parts=[]
            for index in range(evidence['chunk_count']):
                chunk=workspace.call_tool(self.store,'career_evidence_chunk',dict(context_id=context['context_id'],evidence_id=eid,chunk_index=index))
                parts.append(chunk['text'])
            self.assertTrue(all(parts))
        eid,evidence=next((eid,e) for eid,e in context['evidence_catalog'].items() if e['text'] and '공유 경력' in e['text'])
        args.update(request_id='save-read',evidence_refs=[dict(evidence_id=eid,quote='공유 경력')])
        receipt=workspace.call_tool(self.store,'career_application_save',args)
        self.assertTrue(Path(receipt['path']).is_file())
        with self.assertRaises(ValueError):workspace.call_tool(self.store,'career_application_save',dict(args,request_id='save-without-revision',application_id=receipt['application_id']))
        with self.assertRaises(ValueError):workspace.call_tool(self.store,'career_application_save',dict(args,request_id='bad-quote',evidence_refs=[dict(evidence_id=eid,quote='만든 경험')]))
        status=workspace.call_tool(self.store,'career_application_status',dict(application_id=receipt['application_id'],status='applied',request_id='status-applied'))
        self.assertEqual(status['pipeline'],'applied')

    def test_open_returns_starter_and_unverified_launch_with_readonly_legacy_export(self):
        row=self.store.create('conversations',message='과거 사용자',text='AI 참고 답변',status='done')
        before=self.store.get('conversations',row['id'])
        with patch('workspace.sys.platform','win32'):
            result=self.ws.open(self.store)
        self.assertFalse(result['opened'])
        self.assertFalse(result['open_verified'])
        self.assertIn('지원서_작업규칙.md',result['starter_prompt'])
        self.assertEqual(result['path'],str(self.root.resolve()/'커리어룸'))
        exported=(self.ws.path/'내보내기/웹대화.md').read_text(encoding='utf-8')
        self.assertIn('읽기 전용 AI 참고',exported)
        self.assertIn('AI 참고 답변',exported)
        self.assertEqual(self.store.get('conversations',row['id']),before)
        with patch('workspace.sys.platform','darwin'), patch('codex_bridge.find_codex',return_value='/trusted/codex'), patch('workspace.subprocess.run') as run:
            run.return_value.returncode=0
            result=self.ws.open(self.store)
        self.assertTrue(result['opened'])
        self.assertFalse(result['open_verified'])
        self.assertEqual(run.call_args.args[0],['/trusted/codex','app',str(self.ws.path)])


if __name__ == '__main__': unittest.main()
