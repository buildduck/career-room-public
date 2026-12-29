"""Synthetic sidecar integration: no user DB, global config, network or model."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from career import Career
from career_discovery import CareerDiscovery, SearchChanged
from career_fit import CareerFit, signature
from career_keywords import CareerKeywords
from career_pipeline import CareerPipeline
from career_experiences import CareerExperiences
from experience_catalog import ExperienceCatalog
from interviews import ConflictError
from store import Store

FACETS = ('project','organization','period_start','period_end','role')
BODY = '합성 예약 서비스에서 반복 문의를 분류하고 이용 안내 문서를 작성했습니다.'


class CatalogFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.environment=patch.dict(os.environ,{'CODEX_HOME':str(self.root/'empty-codex-config')})
        self.environment.start();self.addCleanup(self.environment.stop)
        self.store=Store(self.root/'data',recover=False);self.addCleanup(self.store.close)
        self.catalog=ExperienceCatalog(self.store)
        self.keywords=CareerKeywords(self.store)
        self.pipeline=CareerPipeline(self.store)

    def doc(self, body=BODY, scope='shared'):
        return self.store.create('career_documents',text=body,title='합성 경험',scope=scope,
            status='active',source_type='user_document',sha256='synthetic')

    def claim(self, content=BODY, scope='shared', **extra):
        return self.store.create('memories',content=content,scope=scope,kind='experience',
            status='active',origin='user',**extra)

    def groups(self, chunk, labels=()):
        return [dict(experience_id='',title='합성 예약 서비스 안내 개선',
            claim_ids=[c['id'] for c in chunk['claims']],facets={k:'' for k in FACETS},uncertainty='',
            labels=[dict(term=term,category=category,claim_ids=[chunk['claims'][0]['id']],reason='본인 행동에 근거한 가능성 제안입니다.')
                    for term,category in labels])]

    def organize(self, labels=()):
        plan=self.catalog.prepare('organize-'+str(len(self.store.list('settings'))))
        for index in range(plan['total']):
            self.catalog.record(plan['analysis_id'],index,self.groups(self.catalog.chunk(plan['analysis_id'],index),labels))
        return self.catalog.context()['items'][0]

    def importance(self, item, value):
        return self.catalog.mutate('update',self.catalog.list()['revision'],
            'importance-'+str(self.catalog.list()['revision']),id=item['id'],changes=dict(importance=value))

    def candidate(self, source, term):
        return dict(term=term,category='skill',reason='원문에 나타난 본인의 안내 문서 작성 행동입니다.',
            evidence=[dict(source_id=source['source_id'],quote=source['text'][:100])])

    def test_web_pipeline_calls_grouping_outside_transaction_before_keywords(self):
        self.doc();events=[];owner=self
        class Bridge:
            def connect(self,**kw): return {'connected':True}
            def close(self): pass
            def experience_suggestions(self,chunk,model='',**kw):
                events.append('experiences')
                return {'candidates':[dict(content=BODY,quote=BODY,uncertainty='')]}
            def experience_grouping(self,chunk,model='',**kw):
                owner.assertFalse(owner.store.db.in_transaction)
                events.append('organize')
                return {'groups':owner.groups(chunk,[('서비스 운영','role')])}
            def keyword_suggestions(self,sources,model='',**kw):
                events.append('keywords')
                owner.assertTrue(owner.catalog.context()['items'])
                return {'candidates':[owner.candidate(sources[0],'문서 작성')]}
        self.pipeline.enqueue()
        result=self.pipeline.run(Bridge)
        self.assertEqual(events,['experiences','organize','keywords'])
        self.assertEqual((result['status'],result['phase']),('waiting','preferences'))
        self.assertEqual(result['organize']['completed_indices'],[0])

    def test_missing_grouping_bridge_is_an_error_without_keyword_success_fallback(self):
        self.doc();owner=self
        class LegacyBridge:
            def connect(self,**kw): return {'connected':True}
            def close(self): pass
            def experience_suggestions(self,chunk,model='',**kw):
                return {'candidates':[dict(content=BODY,quote=BODY,uncertainty='')]}
            def keyword_suggestions(self,*args,**kw): owner.fail('grouping failure must stop the pipeline')
        self.pipeline.enqueue()
        with self.assertRaises(AttributeError): self.pipeline.run(LegacyBridge)
        self.assertEqual((self.pipeline.status()['status'],self.pipeline.status()['phase']),('error','organize'))
        self.assertEqual(self.keywords.get()['items'],[])
        self.assertEqual(self.store.active_memories(True)[0]['content'],BODY)

    def test_grouping_retry_reuses_completed_chunks_and_preserves_user_importance(self):
        for i in range(65): self.claim(f'합성 경험 {i}: '+BODY)
        doc=self.doc();self.catalog.migrate()
        preferred=self.catalog.context()['items'][0];self.importance(preferred,5)
        calls=[];broken=[True];owner=self
        class Bridge:
            def connect(self,**kw): return {'connected':True}
            def close(self): pass
            def experience_suggestions(self,*args,**kw): return {'candidates':[]}
            def experience_grouping(self,chunk,model='',**kw):
                calls.append(chunk['index'])
                if broken[0] and chunk['index']==1: return {'groups':[]}
                return {'groups':owner.groups(chunk)}
            def keyword_suggestions(self,*args,**kw): return {'candidates':[]}
        self.pipeline.enqueue([doc['id']])
        with self.assertRaises(ValueError): self.pipeline.run(Bridge)
        first=self.pipeline.status()['catalog_analysis_id']
        self.assertEqual(self.catalog.analysis(first)['completed_indices'],[0])
        self.assertEqual(calls,[0,1,1])
        broken[0]=False;self.pipeline.enqueue(retry=True)
        self.pipeline.run(Bridge)
        self.assertEqual(calls,[0,1,1,1,2])
        self.assertEqual(self.pipeline.status()['organize']['completed_indices'],[0,1,2])
        self.assertEqual(len(self.store.active_memories(True)),65)
        self.assertTrue(any(i['importance']==5 and i['importance_source']=='user' for i in self.catalog.context(limit=200)['items']))

    def test_all_candidates_and_evidence_survive_across_chunks_and_eighty_selections(self):
        self.doc((BODY+'\n')*1900)
        original=self.store.snapshot(('career_documents','memories'))
        chosen=[dict(term='기존 선택 '+str(i),priority='high') for i in range(90)]
        chosen += [dict(term='완료 제안0-0',priority='excluded'),dict(term='삭제 표현',priority='normal')]
        self.keywords.save(0,chosen,'choices');self.keywords.save(1,chosen[:-1],'remove')
        plan=self.keywords.extract();self.assertGreater(plan['progress']['total'],1)
        total=0
        for index in range(plan['progress']['total']):
            source=self.keywords.chunk(plan['analysis_id'],index)['sources'][0]
            candidates=[self.candidate(source,f'완료 제안{index}-{i}') for i in range(40)]
            if index==0: candidates[1]=self.candidate(source,'삭제 표현')
            done=self.keywords.record(plan['analysis_id'],index,candidates);total+=40
        self.assertGreater(total,80);self.assertEqual(len(done['candidates']),total)
        self.assertFalse(done['list_window']['truncated'])
        merged=self.keywords.merge(plan['analysis_id'],'merge')
        self.assertEqual(merged['items'][:91],chosen[:-1])
        self.assertEqual(merged['added'],total-2)
        self.assertNotIn('삭제 표현',[i['term'] for i in merged['items']])
        self.assertEqual(original,self.store.snapshot(('career_documents','memories')))

    def test_native_retry_keeps_recorded_organize_chunks_without_starting_a_model(self):
        for i in range(35): self.claim(f'합성 기록 {i}: '+BODY)
        doc=self.doc();state,_=self.pipeline.enqueue([doc['id']],native=True)
        extraction=CareerExperiences(self.store)
        for jid in extraction.prepare([doc['id']],native=True)['prepared_ids']:
            extraction.record(jid,0,[])
        step=self.pipeline.advance(state['generation'])
        self.assertEqual(step['tool'],'career_experience_catalog')
        aid=step['analysis']['analysis_id']
        self.catalog.record(aid,0,self.groups(self.catalog.chunk(aid,0)))
        self.pipeline.fail('합성 네이티브 작업 중단')
        retry,_=self.pipeline.enqueue(retry=True,native=True)
        next_step=self.pipeline.advance(retry['generation'])
        self.assertEqual(next_step['analysis']['analysis_id'],aid)
        self.assertEqual(next_step['analysis']['completed_indices'],[0])
        self.assertEqual(next_step['arguments']['index'],1)

    def test_keyword_candidate_links_only_existing_grounded_experience_ids(self):
        memory=self.claim();item=self.organize([('서비스 운영','role')])
        plan=self.keywords.extract()
        for index in range(plan['progress']['total']):
            chunk=self.keywords.chunk(plan['analysis_id'],index)
            source=next(s for s in chunk['sources'] if s['source_id']=='memory:'+memory['id'])
            done=self.keywords.record(plan['analysis_id'],index,[self.candidate(source,'문서 작성')])
        candidate=done['candidates'][0]
        self.assertEqual(candidate['experience_ids'],[item['id']])
        self.assertEqual(candidate['evidence'][0]['source_id'],'memory:'+memory['id'])

    def test_context_has_catalog_evidence_importance_staleness_and_frozen_submission(self):
        self.claim();private=self.claim('PRIVATE 원문으로 개인 사생활을 기록했습니다.',scope='personal')
        item=self.organize();self.importance(item,5)
        career=Career(self.store);job=self.store.create('jobs',company='합성 회사',title='서비스 운영',description='이용 안내 업무')
        context=career.context(job_id=job['id'])
        self.assertNotIn(private['content'],json.dumps(context,ensure_ascii=False))
        self.assertNotIn(private['id'],json.dumps(context,ensure_ascii=False))
        representative=next(e for e in context['evidence_catalog'].values() if e['source_type']=='experience_catalog')
        self.assertEqual(representative['experience_id'],item['id'])
        self.assertEqual(representative['importance'],5);self.assertTrue(representative['source_evidence_ids'])
        self.assertIn('실제 자격',context['experience_selection_instructions'])
        first=career.application_save('draft',job['id'],[dict(number=1,question='경험',text='확인한 행동만 작성합니다.')],context_id=context['context_id'])
        submitted=career.submitted_version(first['application_id'],'submitted')
        frozen=copy.deepcopy(self.store.get('application_versions',submitted['id']))
        body=Path(submitted['path']).read_bytes()
        self.importance(item,1)
        updated=career.application_save('priority-only',job['id'],[dict(number=1,question='경험',text='새 초안')],
            application_id=first['application_id'],revision=1,context_id=context['context_id'])
        self.assertEqual(updated['answers'][0]['text'],'새 초안')
        self.assertEqual(self.catalog.detail(item['id'])['item']['importance'],1)
        self.assertEqual(self.store.get('application_versions',submitted['id']),frozen)
        self.assertEqual(Path(submitted['path']).read_bytes(),body)

    def test_catalog_evidence_rebinds_to_same_claims_in_a_new_draft_context(self):
        self.claim();self.organize()
        career=Career(self.store);job=self.store.create('jobs',company='합성',title='서비스 운영',description='안내 업무')
        context=career.context(job_id=job['id'])
        eid=next(k for k,e in context['evidence_catalog'].items() if e['source_type']=='experience_catalog')
        ref=dict(evidence_id=eid,quote=context['evidence_catalog'][eid]['text'][:20])
        first=career.application_save('first',job['id'],[dict(number=1,question='경험',text='안내 문서를 작성했습니다.')],
            context_id=context['context_id'],evidence_refs=[ref])
        fresh=career.context(application_id=first['application_id'])
        updated=career.application_save('second',job['id'],[dict(number=1,question='경험',text='안내 문서의 구조를 설명합니다.')],
            application_id=first['application_id'],revision=first['revision'],context_id=fresh['context_id'])
        saved=self.store.get('application_versions',updated['version_id'])
        self.assertEqual(len(saved['evidence_refs']),1)
        newref=saved['evidence_refs'][0]
        self.assertEqual(fresh['evidence_catalog'][newref['evidence_id']]['claim_ids'],
                         context['evidence_catalog'][eid]['claim_ids'])

    def test_correction_keeps_importance_and_excludes_superseded_claims_from_current_context(self):
        old=self.claim('합성 서비스에서 개발과 안내 업무를 모두 담당했습니다.')
        item=self.organize();self.importance(item,5)
        corrected=self.store.save_memory(dict(content='정정: 합성 서비스에서 안내 문서 작성만 맡았고 개발은 담당하지 않았습니다.',
            kind='experience',scope='shared',supersedes=old['id']))
        career=Career(self.store);job=self.store.create('jobs',company='합성',title='서비스 운영',description='안내 업무')
        context=career.context(job_id=job['id'])
        current=next(i for i in context['experience_catalog']['items'] if i['id']==item['id'])
        self.assertEqual(current['importance'],5)
        self.assertEqual(current['claim_ids'],[corrected['id']])
        self.assertIn(corrected['content'],current['summary'])
        self.assertNotIn(old['content'],json.dumps(context['evidence_catalog'],ensure_ascii=False))

    def test_public_search_uses_only_grounded_general_labels_and_keeps_exclusions(self):
        self.store.save_profile(dict(name='PRIVATE NAME',role='서비스 운영',location='서울'))
        self.claim('PRIVATE_PROJECT 프로젝트에서 SQL 문의 분석과 Python 안내 작업을 수행했습니다.')
        item=self.organize([('SQL','skill'),('Python','skill'),('React','skill'),('PRIVATE_PROJECT','role')])
        self.importance(item,5)
        self.claim('PRIVATE_SECRET 개인 원문입니다.',scope='personal');self.catalog.migrate()
        self.keywords.save(0,[dict(term='서비스 운영',priority='normal'),dict(term='Python',priority='excluded'),dict(term='React',priority='normal')],'selected')
        self.keywords.save(1,self.keywords.get()['items'][:-1],'deleted')
        plan=CareerDiscovery(self.store).prepare('public',2)
        context=plan['search_context'];encoded=json.dumps(context,ensure_ascii=False)
        for secret in ('PRIVATE','합성 예약 서비스 안내 개선',item['id'],'experience_ids','claim_ids','Python','React'):
            self.assertNotIn(secret,encoded)
        self.assertIn(dict(term='SQL',priority='normal'),context['keywords'])
        self.assertEqual(context['experience_preferences'],[dict(term='SQL',category='skill',importance=5,importance_source='user_preference')])
        before=signature(self.store);self.importance(item,2)
        self.assertNotEqual(signature(self.store),before)
        self.assertTrue(CareerDiscovery(self.store).status(plan['discovery_id'])['stale'])
        with self.assertRaises(SearchChanged): CareerDiscovery(self.store).record(plan['discovery_id'],[],[],[])

    def test_required_career_conditions_rank_before_experience_importance(self):
        self.claim();item=self.organize([('SQL','skill')]);self.importance(item,5)
        self.keywords.save(0,[dict(term='서비스 운영',priority='normal')],'interests')
        CareerFit(self.store).save('confirmed',0,'entry',0,'서비스 운영','서울')
        discovery=CareerDiscovery(self.store);plan=discovery.prepare('search',1)
        jobs=[]
        for name,quote,track,months,term in [('senior','SQL 담당 직무 경력 3년 이상 필수','experienced',36,'SQL'),
                                           ('entry','신입 지원 또는 경력 무관','entry_or_experienced',None,'서비스 운영')]:
            jobs.append(dict(company='합성 '+name,title='서비스 운영',location='서울',url='https://careers.example.org/'+name,
                deadline='',availability='unknown',reason='관심 업무와 연결됩니다.',matched_terms=[term],cautions=[],
                excerpt=quote+'. 서비스 운영 업무를 서울에서 담당합니다.',
                requirements=dict(career=dict(track=track,min_months=months,quote=quote),
                    role=dict(fit='match',quote='서비스 운영 업무'),location=dict(fit='match',quote='서울'))))
        with patch('job_pages.check_candidate',side_effect=lambda j:dict(status='readable',text=j['excerpt'])):
            result=discovery.record(plan['discovery_id'],jobs,[],[j['url'] for j in jobs])
        saved=[self.store.get('jobs',jid) for jid in result['job_ids']]
        self.assertEqual(saved[0]['company'],'합성 entry')
        self.assertEqual(saved[1]['recommendation']['eligibility']['status'],'mismatch')


if __name__=='__main__': unittest.main()
