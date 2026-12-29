"""Opt-in past-chat import through HTTP, MCP and the distributed skill; synthetic only."""
import http.client
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import CareerApp, LocalServer
from workspace import call_tool
import build_skill
import importers

ROOT = Path(__file__).resolve().parents[1]


def history_fixture(root):
    home = root / 'codex'; home.mkdir()
    sessions = home / 'sessions'; sessions.mkdir()
    path = sessions / 'fixture.jsonl'
    def message(role, content):
        return dict(type='response_item', timestamp='2026-10-14T01:00:00Z',
                    payload=dict(type='message', role=role, content=[dict(type='input_text', text=content)]))
    rows = [dict(type='session_meta', payload=dict(id='fixture-session', cwd='/fictional/project',
                source='cli', timestamp='2026-10-14T00:00:00Z')),
            message('user', '4인 도서관 예약 프로젝트에서 예약 API의 중복 요청 테스트를 맡았어요.'),
            message('assistant', '가상의 AI 성과 99% 개선을 만들었습니다.'),
            message('user', 'PRIVATE FIXTURE: 이 내용은 개인 보관만 할래요.')]
    path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
    with closing(sqlite3.connect(home / 'state_5.sqlite')) as db:
        db.execute('CREATE TABLE threads(id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, rollout_path TEXT, archived INTEGER, source TEXT)')
        db.execute('INSERT INTO threads VALUES(?,?,?,?,?,?,?)', ('fixture-session', '/fictional/project',
                   '가상 프로젝트 경험', 1791936000, str(path), 0, 'cli'))
        db.commit()
    (home / 'auth.json').write_text('DO NOT READ AUTH FIXTURE', encoding='utf-8')
    return home, path


class HistoryFixtureTest(unittest.TestCase):
    def test_fixture_closes_and_commits_its_metadata_connection(self):
        connections = []
        real_connect = sqlite3.connect

        def connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connections.append(connection)
            return connection

        with tempfile.TemporaryDirectory(prefix='career-history-closed-fixture-') as directory:
            with patch.object(sqlite3, 'connect', side_effect=connect):
                home, _ = history_fixture(Path(directory))
            self.assertEqual(len(connections), 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                connections[0].execute('SELECT 1')
            database = home / 'state_5.sqlite'
            with closing(real_connect(database.as_uri() + '?mode=ro', uri=True)) as db:
                self.assertEqual(db.execute('SELECT id FROM threads').fetchall(), [('fixture-session',)])
            database.unlink()


class HistoryIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-history-integration-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home, self.transcript = history_fixture(self.root)
        self.env = patch.dict(os.environ, CODEX_HOME=str(self.home)); self.env.start()
        self.addCleanup(self.env.stop)
        self.app = CareerApp(self.root / 'data')
        self.addCleanup(self.app.close)

    def call(self, action, **args):
        return call_tool(self.app.store, 'career_codex_history', dict(action=action, **args), observe_connection=False)

    def scan(self):
        project = self.call('projects')['projects'][0]
        return self.call('scan', project_id=project['project_id'])

    def test_http_authority_lazy_scan_and_no_fake_mcp_connection(self):
        server = LocalServer(0, self.app)
        thread = threading.Thread(target=server.serve_forever); thread.start()
        try:
            def request(action, token=True, origin=None):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_address[1], timeout=5)
                headers = {'Content-Type':'application/json'}
                if token: headers['X-Career-Token'] = self.app.token
                if origin: headers['Origin'] = origin
                connection.request('POST', '/api/codex-history', json.dumps(dict(action=action)), headers)
                response = connection.getresponse(); data = json.loads(response.read()); code=response.status
                connection.close(); return code, data
            with patch('codex_history.CodexHistory.projects', side_effect=AssertionError('state must not scan history')):
                self.app.state()
            self.assertEqual(request('projects', token=False)[0],403)
            self.assertEqual(request('projects', origin='https://outside.invalid')[0],403)
            status, result = request('projects'); self.assertEqual(status,200); self.assertEqual(len(result['projects']),1)
            self.assertNotIn('PRIVATE FIXTURE',json.dumps(result))
            with self.assertRaises(KeyError): self.app.store.get('settings','codex_connection')
        finally:
            server.shutdown(); thread.join(); server.server_close()

    def test_import_scope_origin_context_and_backup(self):
        before = self.transcript.read_bytes(); scan = self.scan()
        ids = [c['id'] for c in scan['candidates']]
        self.assertEqual(len(ids),2)
        for identifier, scope in zip(ids, ('shared','personal')):
            saved=self.call('import',scan_id=scan['scan_id'],candidate_ids=[identifier],scope=scope,confirmed=True)
            self.assertEqual(saved['count'],1)
        savedjob = call_tool(self.app.store,'career_job_save',dict(request_id='history-job',
            fields=dict(company='가상회사',title='개발',description='테스트 경험')),observe_connection=False)
        ctx=call_tool(self.app.store,'career_context',dict(job_id=savedjob['job_id'],query='테스트'),observe_connection=False)
        body=json.dumps(ctx,ensure_ascii=False)
        self.assertNotIn('PRIVATE FIXTURE',body)
        self.assertNotIn('99%',body)
        evidence=[e for e in ctx['evidence_catalog'].values() if e.get('origin_type')=='codex_user_message']
        self.assertEqual(len(evidence),1)
        self.assertIn('완료',evidence[0]['limitations'])
        self.assertEqual(evidence[0]['source']['session_id'],'fixture-session')
        self.assertEqual(self.app.store.list('memories'),[])
        self.assertEqual(self.app.store.list('conversations'),[])
        raw, _ = importers.export_backup(self.app.store,'0.12.0')
        with zipfile.ZipFile(__import__('io').BytesIO(raw)) as archive:
            settings=json.loads(archive.read('settings.json'))
            self.assertFalse(any(r['id'].startswith('codex_history_') for r in settings))
            documents=json.loads(archive.read('career_documents.json'))
            self.assertEqual(len(documents),2)
            self.assertTrue(any('PRIVATE FIXTURE' in r['text'] for r in documents))
        state=json.dumps(self.app.state(),ensure_ascii=False)
        self.assertNotIn('PRIVATE FIXTURE',state)
        self.assertNotIn('codex_history_scan',state)
        self.assertEqual(self.transcript.read_bytes(),before)

    def test_actual_skill_bundle_helper_and_stdio_mcp(self):
        archive=self.root/'CareerRoom-skill.zip';build_skill.build(archive,project=ROOT)
        with zipfile.ZipFile(archive) as bundle:
            self.assertIn('career-room/scripts/runtime/codex_history.py',bundle.namelist())
            bundle.extractall(self.root/'installed')
        helper=self.root/'installed/career-room/scripts/career_room.py'
        project=self.root/'new-project'
        env=dict(os.environ,CODEX_HOME=str(self.home),PYTHONPATH='',PYTHONIOENCODING='utf-8')
        setup=subprocess.run([sys.executable,str(helper),'setup','--project',str(project)],capture_output=True,text=True,encoding='utf-8',env=env,timeout=30)
        self.assertEqual(setup.returncode,0,setup.stderr)
        installed=project/'.agents/skills/career-room/scripts/career_room.py'
        payload=self.root/'input.json';payload.write_text('{"action":"projects"}',encoding='utf-8')
        result=subprocess.run([sys.executable,str(installed),'call','--project',str(project),'--tool','career_codex_history','--input',str(payload)],capture_output=True,text=True,encoding='utf-8',env=env,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(len(json.loads(result.stdout)['projects']),1)
        pointer=json.loads((project/'.career-room-project.json').read_text(encoding='utf-8'))
        runtime=project/'.agents/skills/career-room/scripts/runtime/workspace.py'
        req=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name='career_codex_history',arguments=dict(action='projects')))
        result=subprocess.run([sys.executable,str(runtime),'--mcp','--data-dir',pointer['data_dir'],'--require-data'],input=json.dumps(req)+'\n',capture_output=True,text=True,encoding='utf-8',env=env,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        reply=json.loads(result.stdout)['result'];self.assertFalse(reply.get('isError'),reply)
        self.assertEqual(len(json.loads(reply['content'][0]['text'])['projects']),1)


if __name__ == '__main__': unittest.main()
