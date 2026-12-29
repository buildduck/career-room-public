"""Synthetic discovery contracts; no public network or model calls."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from career_discovery import CareerDiscovery, public_url, PREFIX
from career_keywords import CareerKeywords
from career_fit import empty_requirements
from store import Store
from interviews import ConflictError
from workspace import call_tool
from importers import export_backup
from backups import restore_data


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'data',recover=False); self.addCleanup(self.store.close)
        self.kw=CareerKeywords(self.store)
        self.kw.save(0,[dict(term='서비스 기획',priority='high'),dict(term='Python',priority='excluded')],'keywords-1')
        self.api=CareerDiscovery(self.store)
        page=patch('job_pages.check_candidate',return_value=dict(status='readable',text='합성 원문',url=self.job()['url']))
        page.start();self.addCleanup(page.stop)

    def prepared(self,key='prepare-1'):
        return self.api.prepare(key,self.kw.get()['revision'])['discovery_id']

    def job(self,**overrides):
        return dict(dict(company='합성회사',title='서비스 운영 담당',location='서울',
            url='https://careers.example.org/jobs/123',deadline='',
            excerpt='고객 문의를 분석하고 서비스 이용 흐름을 개선하는 업무를 맡습니다.',
            availability='unknown',reason='서비스 기획 관심과 이용 흐름 개선 업무가 연결됩니다.',
            matched_terms=['서비스 기획'],requirements=empty_requirements(),cautions=['학력·필수 경력은 원문에서 확인하세요.']),**overrides)

    def record(self,did,job=None):
        job=job or self.job()
        return self.api.record(did,[job],['공개 개별 공고를 읽었습니다.'],[job['url']])

    def test_empty_and_all_excluded_block_search(self):
        self.kw.save(1,[dict(term='Python',priority='excluded')],'keywords-excluded')
        with self.assertRaises(ValueError): self.api.begin('none',2)
        self.assertEqual(self.store.list('jobs'),[])

    def test_only_selected_terms_and_public_origins_leave_store(self):
        self.store.save_profile(dict(name='PRIVATE NAME',resume='PRIVATE RESUME',location='PRIVATE ADDRESS'))
        self.store.create('sources',url='https://jobs.example.org/path?q=PRIVATE',kind='manual')
        self.store.create('sources',url='http://localhost:9999/',kind='manual')
        plan=self.api.prepare('prepare-privacy',1)
        context=json.dumps(plan['search_context'])
        self.assertNotIn('PRIVATE',context); self.assertNotIn('localhost',context); self.assertNotIn('Python',context)
        self.assertEqual(plan['search_context']['preferred_sites'],['https://jobs.example.org'])
        self.assertEqual(plan['keywords'],[dict(term='서비스 기획',priority='high')])

    def test_request_replay_conflict_and_active_search_reuse(self):
        a,created=self.api.begin('start-a',1); self.assertTrue(created)
        b,created=self.api.begin('start-a',1); self.assertFalse(created); self.assertEqual(a,b)
        b,created=self.api.begin('start-b',1); self.assertFalse(created); self.assertEqual(a,b)
        with self.assertRaises(ConflictError): self.api.begin('start-a',2)
        self.kw.save(1,[dict(term='회계',priority='normal')],'kw-new')
        with self.assertRaises(ConflictError): self.api.begin('start-new',2)

    def test_source_checks_and_excluded_keyword_rejected_atomically(self):
        did=self.prepared()
        with patch('job_pages.check_candidate',side_effect=ValueError('원문 인용 불일치')):
            result=self.api.record(did,[self.job()],[],[])
        self.assertEqual(result['found_count'],0)
        did=self.prepared('excluded')
        with self.assertRaises(ValueError): self.record(did,self.job(matched_terms=['Python']))
        self.assertEqual(self.store.list('jobs'),[])
        self.assertEqual(self.api.status(did)['status'],'prepared')

    def test_past_closed_duplicate_and_unknown(self):
        did=self.prepared(); j=self.job()
        result=self.api.record(did,[j,j,self.job(url='https://example.org/old',deadline='2001-01-01'),
            self.job(url='https://example.org/closed',availability='closed')],[],
            [j['url'],'https://example.org/old','https://example.org/closed'])
        self.assertEqual(result['found_count'],1); self.assertEqual(len(result['notes']),2)
        self.assertEqual(self.store.list('jobs')[0]['recommendation']['availability'],'unknown')

    def test_saved_and_hidden_jobs_are_preserved(self):
        old=self.store.create('jobs',**{k:v for k,v in self.job().items() if k in ('company','title','location','url')},
            description='사용자가 직접 수정한 원문',active=True)
        hidden=self.store.create('jobs',company='숨김',title='숨김',url='https://example.org/hidden',active=False)
        did=self.prepared()
        r=self.api.record(did,[self.job(),self.job(url=hidden['url'])],[],[self.job()['url'],hidden['url']])
        self.assertEqual(r['job_ids'],[old['id']]); self.assertEqual(len(self.store.list('jobs')),2)
        self.assertEqual(self.store.get('jobs',old['id'])['description'],'사용자가 직접 수정한 원문')
        self.assertFalse(self.store.get('jobs',hidden['id'])['active'])
        self.assertNotIn('recommendation',self.store.get('jobs',hidden['id']))

    def test_record_replay_and_changed_record_fail(self):
        did=self.prepared(); one=self.record(did); self.assertEqual(one,self.record(did))
        with self.assertRaises(ConflictError): self.record(did,self.job(title='다른 제목'))
        self.assertEqual(len(self.store.list('jobs')),1)

    def test_changed_interests_make_previous_recommendations_stale(self):
        did=self.prepared(); self.record(did)
        self.kw.save(1,[dict(term='회계',priority='high')],'new-interests')
        self.assertTrue(self.api.status(did)['stale'])
        self.assertEqual(self.api.get()['discovery']['found_count'],1)

    def test_empty_results_are_honest_success(self):
        did=self.prepared(); r=self.api.record(did,[],['공개로 확인 가능한 공고를 찾지 못했습니다.'],[])
        self.assertEqual(r['status'],'ready'); self.assertEqual(r['found_count'],0)
        self.assertEqual(self.store.list('jobs'),[])

    def test_independent_page_check_rejects_model_open_but_expired_or_unreadable(self):
        did=self.prepared()
        with patch('job_pages.check_candidate',return_value=dict(status='closed',note='원문에 기간 경과 안내')):
            result=self.record(did)
        self.assertEqual(result['found_count'],0)
        self.assertIn('기간 경과',result['notes'][-1])
        did=self.prepared('blocked')
        with patch('job_pages.check_candidate',side_effect=ValueError('로그인 필요')):
            result=self.record(did)
        self.assertEqual(result['found_count'],0)
        self.assertIn('로그인',result['notes'][-1])
        self.assertEqual(self.store.list('jobs'),[])

    def test_worker_forces_second_read_when_search_only_did_not_open_url(self):
        initial,_=self.api.begin('verify-needed',1);job=self.job()
        class Bridge:
            def connect(self,**kw):pass
            def discover_jobs(self,context,model,opened):return dict(jobs=[job],notes=[])
            def verify_discovered_jobs(self,context,model,opened):
                self.candidates=context['candidates'];opened.append(job['url']);return dict(jobs=[job],notes=[])
            def close(self):pass
        bridge=Bridge(); result=self.api.run(initial['discovery_id'],bridge)
        self.assertEqual(result['found_count'],1);self.assertEqual(bridge.candidates,[job])

    def test_web_launch_replay_and_writing_routes_stay_disabled(self):
        from server import CareerApp
        app=CareerApp(Path(self.tmp.name)/'web');self.addCleanup(app.close)
        CareerKeywords(app.store).save(0,[dict(term='서비스 기획',priority='high')],'web-keywords')
        with patch.object(app,'submit') as submit:
            a=app.post('/api/career-discovery',dict(action='start',request_id='a',keyword_revision=1))
            b=app.post('/api/career-discovery',dict(action='start',request_id='b',keyword_revision=1))
        self.assertEqual(submit.call_count,1);self.assertEqual(a[1]['discovery_id'],b[1]['discovery_id'])
        self.assertEqual(app.post('/api/jobs/evaluate',{})[0],410)
        with self.assertRaises(ValueError):app.post('/api/career-discovery',dict(action='record'))

    def test_web_tool_read_failure_defers_to_independent_page_check_not_silent_drop(self):
        start,_=self.api.begin('read-error',1);job=self.job()
        class Bridge:
            def connect(self,**kw):pass
            def discover_jobs(self,*args):return dict(jobs=[job],notes=[])
            def verify_discovered_jobs(self,*args):return dict(jobs=[],notes=['웹 도구에서 읽지 못함. 원문 직접 확인 필요.'])
            def close(self):pass
        with patch('job_pages.check_candidate',return_value=dict(status='readable',text='합성 원문')) as check:
            result=self.api.run(start['discovery_id'],Bridge())
        self.assertEqual(check.call_count,1);self.assertEqual(result['found_count'],1)

    def test_web_state_has_recommendations_with_stale_marker_and_no_search_on_poll(self):
        from server import CareerApp
        app=CareerApp(Path(self.tmp.name)/'web-state');self.addCleanup(app.close)
        k=CareerKeywords(app.store); k.save(0,[dict(term='서비스 기획',priority='high')],'kw')
        d=CareerDiscovery(app.store);did=d.prepare('native',1)['discovery_id'];d.record(did,[self.job()],[],[self.job()['url']])
        with patch.object(CareerDiscovery,'run',side_effect=AssertionError('no search on state')):
            state=app.state();self.assertFalse(state['jobs'][0]['recommendation']['stale'])
            k.save(1,[dict(term='회계',priority='high')],'newkw')
            self.assertTrue(app.state()['jobs'][0]['recommendation']['stale'])

    def test_recovery_and_backup_do_not_restart_model(self):
        r,_=self.api.begin('search-recovery',1)
        portable=export_backup(self.store,'0.12.0')[0]
        restored=Store(Path(self.tmp.name)/'restored',recover=False); self.addCleanup(restored.close)
        restore_data(restored,portable)
        self.assertEqual(CareerDiscovery(restored).status(r['discovery_id'])['status'],'error')
        self.api.recover(); self.assertEqual(self.api.status(r['discovery_id'])['status'],'error')
        self.assertEqual(self.store.list('jobs'),[])

    def test_native_tool_without_web_server(self):
        plan=call_tool(self.store,'career_discover',dict(action='prepare',request_id='native-1',keyword_revision=1))
        r=call_tool(self.store,'career_discover',dict(action='record',discovery_id=plan['discovery_id'],
            jobs=[self.job()],notes=[],opened_urls=[self.job()['url']]))
        self.assertEqual(r['found_count'],1)
        self.assertEqual(call_tool(self.store,'career_discover',dict(action='get'))['discovery']['status'],'ready')

    def test_two_process_connections_only_store_one_result(self):
        did=self.prepared(); results=[]
        def worker():
            other=Store(self.store.directory,recover=False)
            try: results.append(CareerDiscovery(other).record(did,[self.job()],[],[self.job()['url']]))
            finally:other.close()
        threads=[threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        self.assertEqual(len(results),2); self.assertEqual(len(self.store.list('jobs')),1)

    def test_worker_uses_search_trace_not_model_claims(self):
        did,_=self.api.begin('worker-1',1); job=self.job(); outer=self
        class Bridge:
            def connect(self,**kw): self.web=kw['allow_web_search']
            def discover_jobs(self,context,model,opened):
                outer.assertEqual(context['keywords'],[dict(term='서비스 기획',priority='high')])
                opened.append(job['url']); return json.dumps(dict(jobs=[job],notes=[]))
            def close(self): self.closed=True
        b=Bridge(); result=self.api.run(did['discovery_id'],b)
        self.assertEqual(result['found_count'],1); self.assertTrue(b.web); self.assertTrue(b.closed)
        self.assertEqual(len(self.store.list('memories')),0)

    def test_verified_zero_retries_other_sources_with_same_conditions(self):
        from career_fit import CareerFit
        CareerFit(self.store).save('entry',0,'entry',0,'서비스 기획','서울')
        first=self.job(url='https://jobs.example.org/closed')
        second=self.job(url='https://careers.example.org/current',requirements=dict(
            career=dict(track='entry',min_months=0,quote='신입'),
            role=dict(fit='match',quote='서비스 기획'),location=dict(fit='match',quote='서울')))
        calls=[];outer=self
        class Bridge:
            def connect(self,**kw):pass
            def close(self):pass
            def discover_jobs(self,context,model,opened):
                calls.append(context)
                job=first if len(calls)==1 else second
                opened.append(job['url'])
                return dict(jobs=[job],notes=[])
        def check(job):
            if job['url']==first['url']:return dict(status='closed',note='현재 마감된 공고',text='마감')
            return dict(status='readable',text='신입 서비스 기획 서울')
        row,_=self.api.begin('verified-zero',1)
        with patch('job_pages.check_candidate',side_effect=check) as read:
            result=self.api.run(row['discovery_id'],Bridge())
        self.assertEqual(result['fit_counts']['match'],1)
        self.assertEqual(len(calls),2);self.assertEqual(read.call_count,2)
        self.assertEqual(calls[0]['criteria'],calls[1]['criteria'])
        self.assertEqual(calls[1]['excluded_urls'],[first['url']])
        self.assertIn('현재 마감된 공고',' '.join(calls[1]['previous_check_notes']))
        self.assertEqual([j['url'] for j in self.store.list('jobs')],[second['url']])

    def test_matching_first_round_does_not_spend_an_extra_search(self):
        from career_fit import CareerFit
        CareerFit(self.store).save('entry-direct',0,'entry',0,'서비스 기획','서울')
        job=self.job(requirements=dict(career=dict(track='any',min_months=None,quote='경력 무관'),
            role=dict(fit='match',quote='서비스 기획'),location=dict(fit='match',quote='서울')))
        calls=[]
        class Bridge:
            def connect(self,**kw):pass
            def close(self):pass
            def discover_jobs(self,context,model,opened):
                calls.append(context);opened.append(job['url']);return dict(jobs=[job],notes=[])
        row,_=self.api.begin('direct-fit',1)
        with patch('job_pages.check_candidate',return_value=dict(status='readable',text='경력 무관 서비스 기획 서울')):
            result=self.api.run(row['discovery_id'],Bridge())
        self.assertEqual(result['fit_counts']['match'],1);self.assertEqual(len(calls),1)

    def test_retry_is_bounded_and_keeps_verified_uncertain_candidates(self):
        calls=[];job=self.job()
        class Bridge:
            def connect(self,**kw):pass
            def close(self):pass
            def discover_jobs(self,context,model,opened):
                calls.append(context);opened.append(job['url'])
                return dict(jobs=[job] if len(calls)==1 else [],notes=[])
        row,_=self.api.begin('bounded',1)
        with patch('job_pages.check_candidate',return_value=dict(status='readable',text='합성 원문')) as read:
            result=self.api.run(row['discovery_id'],Bridge())
        self.assertEqual(len(calls),2);self.assertEqual(read.call_count,1)
        self.assertEqual(result['found_count'],1);self.assertEqual(result['fit_counts']['check'],1)
        self.assertEqual(result['fit_counts']['match'],0)

    def test_no_candidates_still_stops_after_two_searches(self):
        calls=[]
        class Bridge:
            def connect(self,**kw):pass
            def close(self):pass
            def discover_jobs(self,context,model,opened):
                calls.append(context);return dict(jobs=[],notes=['조건에 맞는 공개 공고 없음'])
        row,_=self.api.begin('still-empty',1)
        result=self.api.run(row['discovery_id'],Bridge())
        self.assertEqual(len(calls),2);self.assertEqual(result['found_count'],0)
        self.assertEqual(result['status'],'ready')

    def test_network_error_is_preserved_and_no_literal_fallback(self):
        did,_=self.api.begin('worker-error',1)
        class Bridge:
            def connect(self,**kw):raise RuntimeError('synthetic offline')
            def close(self):pass
        with self.assertRaisesRegex(RuntimeError,'offline'):self.api.run(did['discovery_id'],Bridge())
        self.assertEqual(self.api.status(did['discovery_id'])['status'],'error')
        self.assertEqual(self.store.list('jobs'),[])

    def test_url_safety_and_tracking_dedup(self):
        for url in ('http://example.org/1','https://127.0.0.1/jobs','https://localhost/1',
                    'https://metadata.google.internal/jobs','https://user:pass@example.org/1',
                    'https://example.org:123/1','https://[::1]/job','https://example.org/white space'):
            with self.subTest(url=url),self.assertRaises(ValueError):public_url(url)
        self.assertEqual(public_url('https://EXAMPLE.org/jobs?id=1&utm_source=test#ref'),'https://example.org/jobs?id=1')

if __name__=='__main__':unittest.main()
