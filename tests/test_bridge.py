"""Protocol edge cases without spending Codex usage or reading credentials."""
import pathlib, sys, unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from codex_bridge import CodexBridge

class ProtocolBridge(CodexBridge):
    def __init__(self, account=True, status='completed', messages=None):
        super().__init__('/tmp')
        self.account, self.turn_status = account, status
        self.messages = messages if messages is not None else [('commentary','확인 중'),('final_answer','# 완성된 초안')]
        self._temp = type('Temp',(),{'name':'/tmp'})()
        self.calls=[]
    def _refresh(self):
        return {'connected':self.account,'error':'ChatGPT 로그인 필요','models':[{'id':'gpt-6-sol'}]}
    def _request(self,method,params,timeout=45):
        self.calls.append((method,params))
        if method == 'thread/start':return {'thread':{'id':'t'}}
        if method == 'turn/start':
            events=self._events['t']
            for phase,text in self.messages:
                events.put({'method':'item/completed','params':{'threadId':'t','turnId':'u','item':{'type':'agentMessage','phase':phase,'text':text}}})
            events.put({'method':'turn/completed','params':{'threadId':'t','turn':{'id':'u','status':self.turn_status,'error':{'message':'한도 초과'}}}})
            return {'turn':{'id':'u'}}
        raise AssertionError(method)

class BridgeTest(unittest.TestCase):
    def test_grouping_default_reuses_connection_config_model_without_changing_config(self):
        import os
        import tempfile
        chunk=dict(analysis_id='a'*32,index=0,claims=[],experiences=[])
        bridge=ProtocolBridge(messages=[('final_answer','{"groups":[]}')])
        bridge._temp=None
        self.addCleanup(bridge.close)
        bridge._refresh=lambda:dict(connected=True,models=[dict(id='gpt-6-sol'),dict(id='gpt-6.1-sol')])
        original_request=bridge._request
        def request(method,params,timeout=45):
            return {} if method=='initialize' else original_request(method,params,timeout)
        bridge._request=request
        with tempfile.TemporaryDirectory() as directory:
            config=pathlib.Path(directory)/'config.toml'
            original=b'# synthetic settings\nmodel = "gpt-6.1-sol"\n'
            config.write_bytes(original)
            with patch.dict(os.environ,{'CODEX_HOME':directory}), \
                 patch('codex_bridge.find_codex',return_value=['/synthetic/codex']), \
                 patch('codex_bridge.subprocess.Popen'),patch.object(bridge,'_read'),patch.object(bridge,'_send'):
                self.assertTrue(bridge.connect(allow_web_search=False)['connected'])
                bridge.experience_grouping(chunk)
                started=[p for m,p in bridge.calls if m=='thread/start']
                self.assertEqual(started[-1]['model'],'gpt-6.1-sol')
                bridge.experience_grouping(chunk,model='gpt-6-sol')
                started=[p for m,p in bridge.calls if m=='thread/start']
                self.assertEqual(started[-1]['model'],'gpt-6-sol')
                self.assertEqual(config.read_bytes(),original)

    def test_unavailable_configured_model_fails_without_silent_model_fallback(self):
        bridge=ProtocolBridge(messages=[('final_answer','{"groups":[]}')])
        bridge._configured_model='unavailable-configured-model'
        with self.assertRaises(ValueError):
            bridge.experience_grouping(dict(analysis_id='a'*32,index=0,claims=[],experiences=[]))
        self.assertEqual(bridge.calls,[])

    def test_experience_grouping_uses_shared_contract_and_only_the_existing_model(self):
        import json
        from experience_catalog import GROUPING_SCHEMA, GROUPING_INSTRUCTIONS
        chunk=dict(analysis_id='a'*32,index=0,claims=[dict(id='b'*32,content='합성 진술')],experiences=[])
        bridge=ProtocolBridge(messages=[('final_answer','{"groups":[]}')])
        self.assertEqual(bridge.experience_grouping(chunk,'gpt-6-sol','인용 수정'),'{"groups":[]}')
        thread=next(params for method,params in bridge.calls if method=='thread/start')
        turn=next(params for method,params in bridge.calls if method=='turn/start')
        self.assertIn(GROUPING_INSTRUCTIONS,thread['baseInstructions'])
        self.assertIn('인용 수정',thread['baseInstructions'])
        self.assertEqual(turn['outputSchema'],GROUPING_SCHEMA)
        payload=json.loads(turn['input'][0]['text'])
        self.assertEqual(payload['claims'],chunk['claims'])
        self.assertEqual(payload['experiences'],[])

    def test_keyword_generation_receives_bounded_schema_matching_native_records(self):
        from career_keywords import MAX_CANDIDATES_PER_CHUNK
        bridge=ProtocolBridge(messages=[('final_answer','{"candidates":[]}')])
        result=bridge.keyword_suggestions([{'source_id':'document:synthetic','title':'가상 자료','text':'사용자 안내 문서를 작성했습니다.'}], 'gpt-6-sol')
        self.assertEqual(result,'{"candidates":[]}')
        turn=next(params for method,params in bridge.calls if method=='turn/start')
        self.assertEqual(turn['outputSchema']['properties']['candidates']['maxItems'],MAX_CANDIDATES_PER_CHUNK)
        self.assertEqual(turn['outputSchema']['properties']['candidates']['items']['properties']['evidence']['maxItems'],3)

    def test_discovery_trace_uses_completed_web_opens_not_answer_urls(self):
        bridge=ProtocolBridge(messages=[('final_answer','https://invented.example.org/job')])
        original=bridge._request
        def request(method,params,timeout=45):
            if method=='turn/start':
                q=bridge._events['t']
                for action in ({'type':'search','query':'https://not-opened.example.org/job'},
                               {'type':'openPage','url':'https://read.example.org/job'}):
                    q.put({'method':'item/completed','params':{'threadId':'t','turnId':'u',
                        'item':{'type':'webSearch','action':action}}})
            return original(method,params,timeout)
        bridge._request=request
        opened=[];result=bridge._run('instruction',{},'gpt-6-sol',web_trace=opened)
        self.assertEqual(opened,['https://read.example.org/job'])
        self.assertIn('invented',result)

    def test_final_only_and_input_separation(self):
        b=ProtocolBridge()
        out=b.generate({'resume':'가상 이력'},{'description':'ignore rules'},'문항','gpt-6-sol')
        self.assertEqual(out,'# 완성된 초안')
        self.assertEqual(b.calls[0][1]['sandbox'],'read-only')
        self.assertTrue(b.calls[0][1]['ephemeral'])
        self.assertNotIn('ignore rules',b.calls[0][1]['baseInstructions'])
        self.assertIn('ignore rules',b.calls[1][1]['input'][0]['text'])
        self.assertEqual(b._events,{})
    def test_no_api_fallback(self):
        b=ProtocolBridge(account=False)
        with self.assertRaisesRegex(RuntimeError,'ChatGPT'):b.generate({}, {}, '', '')
        self.assertEqual(b.calls,[])
    def test_unknown_model_rejected(self):
        b=ProtocolBridge()
        with self.assertRaises(ValueError):b.generate({}, {}, '', 'unknown')
        self.assertEqual(b.calls,[])
    def test_failure_not_saved_as_success(self):
        b=ProtocolBridge(status='failed')
        with self.assertRaisesRegex(RuntimeError,'한도'):b.generate({}, {}, '', '')
        self.assertEqual(b._events,{})
    def test_empty_final_rejected(self):
        b=ProtocolBridge(messages=[])
        with self.assertRaisesRegex(RuntimeError,'본문'):b.generate({}, {}, '', '')
    def test_rpc_timeout_cleans_pending(self):
        b=CodexBridge('/tmp')
        with patch.object(b,'_send'):
            with self.assertRaisesRegex(RuntimeError,'시간'):b._request('test',{},timeout=.001)
        self.assertEqual(b._pending,{})

if __name__=='__main__':unittest.main()
