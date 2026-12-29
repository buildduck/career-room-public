"""Synthetic catalog contracts: provenance, reversible normalization and preferences."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from experience_catalog import ExperienceCatalog, FACETS
from career_experiences import CareerExperiences
from interviews import ConflictError
from materials_map import MaterialsMap, MAX_NODES
from store import Store
from workspace import call_tool


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'data',recover=False);self.addCleanup(self.store.close)
        self.api=ExperienceCatalog(self.store)

    def claim(self,content='도서관 좌석 예약 서비스를 개발하며 중복 예약을 재현했습니다.',scope='shared',doc=None):
        fields=dict(content=content,kind='experience',scope=scope,source='가상 사용자 진술')
        if doc:
            fields.update(origin='document',source_document_id=doc['id'],source_sha256=doc['sha256'],
                source_text_sha256=hashlib.sha256(doc['text'].encode()).hexdigest(),source_quote=content,
                evidence=[dict(document_id=doc['id'],sha256=doc['sha256'],
                    text_sha256=hashlib.sha256(doc['text'].encode()).hexdigest(),quote=content)])
        row=self.store.save_memory(fields)
        return row

    def doc(self,text,scope='shared'):
        return self.store.create('career_documents',text=text,title='합성 자료.md',sha256=hashlib.sha256(text.encode()).hexdigest(),
                                 scope=scope,status='active',source_type='user_document',doc_type='experience')

    def proposal(self,claims,title='도서관 좌석 예약 서비스 개발',target='',labels=None,uncertainty='',facets=None):
        return dict(experience_id=target,title=title,claim_ids=[c['id'] for c in claims],labels=labels or [],
                    facets=facets or {k:'' for k in FACETS},uncertainty=uncertainty)

    def organize(self,claims,title='도서관 좌석 예약 서비스 개발',**kwargs):
        prepared=self.api.prepare('prepare-'+str(len(self.store.list('experience_events'))),full=True)
        self.assertEqual(prepared['total'],1)
        self.api.record(prepared['analysis_id'],0,[self.proposal(claims,title,**kwargs)])
        return self.api.list()['items'][0]

    def update(self,id,**changes):
        return self.api.mutate('update',self.api.list()['revision'],'update-'+str(self.api._meta()['revision']),id=id,changes=changes)

    def test_migration_preserves_originals_ratings_ids_and_restore_point(self):
        row=self.claim();before=copy.deepcopy(self.store.get('memories',row['id']))
        self.store.put('settings',dict(id='experience_map',importance={'memory:'+row['id']:5},positions={'memory:'+row['id']:{'x':23,'y':45}}))
        result=self.api.migrate();first=self.api.list()['items'][0]
        self.assertEqual(result['added'],1);self.assertEqual(first['importance'],5)
        self.assertEqual(self.store.get('memories',row['id']),before)
        self.assertEqual(self.api.migrate()['added'],0)
        self.assertEqual(self.api.list()['items'][0]['id'],first['id'])
        self.assertEqual(len(list((self.store.directory/'experience-restore-points').glob('*.sqlite3'))),1)

    def test_paraphrases_collect_all_originals_and_labels(self):
        texts=['도서관 좌석 예약 서비스에서 예약 기능을 개발했습니다.',
               '도서관 좌석 예약 서비스의 중복 예약 오류를 재현했습니다.',
               '도서관 좌석 예약 서비스의 예약 처리 순서를 수정했습니다.']
        docs=[self.doc(t) for t in texts]
        claims=[self.claim(t,doc=d) for t,d in zip(texts,docs)]
        labels=[dict(term='Python',category='skill',claim_ids=[claims[0]['id']],reason='사용 기술이 아니라 제안 라벨 검증용 합성 입력')]
        item=self.organize(claims,labels=labels)
        detail=self.api.detail(item['id'])
        self.assertEqual((item['claim_count'],item['document_count']),(3,3))
        self.assertEqual(len(detail['claims']),3)
        self.assertEqual(len(self.store.list('memories')),3)
        self.assertEqual(detail['item']['labels'][0]['term'],'Python')
        self.assertTrue(Path(self.api.export(item['id'])['path']).is_file())

    def test_same_company_and_technology_do_not_force_merge(self):
        a=self.claim('같은회사 도서관 좌석 예약 서비스에서 Python으로 예약 기능을 개발했습니다.')
        b=self.claim('같은회사 재고 관리 프로젝트에서 Python으로 발주 자료를 정리했습니다.')
        prep=self.api.prepare('separate-contexts')
        self.api.record(prep['analysis_id'],0,[self.proposal([a]),self.proposal([b],'재고 관리 자료 정리')])
        self.assertEqual(self.api.list()['total'],2)

    def test_user_title_summary_importance_and_exclusion_survive_reorganization(self):
        a=self.claim();item=self.organize([a])
        self.update(item['id'],title='내가 고친 도서관 예약 흐름',summary='직접 확인한 본인 역할',importance=5,use_for_applications=False)
        b=self.claim('도서관 좌석 예약 서비스의 안내 문서도 작성했습니다.')
        self.organize([a,b],title='AI가 새로 붙인 제목',target=item['id'])
        current=self.api.detail(item['id'])['item']
        self.assertEqual((current['title'],current['summary'],current['importance']),('내가 고친 도서관 예약 흐름','직접 확인한 본인 역할',5))
        self.assertFalse(current['use_for_applications']);self.assertEqual(self.api.context()['total'],0)

    def test_merge_rating_conflict_and_undo_restore_both_settings(self):
        a=self.claim();b=self.claim('재고 자료를 정리했습니다.');self.api.migrate()
        items=self.api.list()['items'];self.update(items[0]['id'],importance=2);self.update(items[1]['id'],importance=5)
        before=self.api.list()
        result=self.api.mutate('merge',before['revision'],'merge-ratings',ids=[r['id'] for r in before['items']])
        self.assertEqual(self.api.list()['total'],1)
        merged=self.api.list()['items'][0];self.assertIsNone(merged['importance']);self.assertEqual(merged['importance_source'],'conflict')
        self.api.mutate('undo',result['revision'],'undo-merge',event_id=result['event_id'])
        self.assertEqual(sorted(r['importance'] for r in self.api.list()['items']),[2,5])

    def test_split_is_not_undone_by_later_automatic_link(self):
        a=self.claim();b=self.claim('도서관 서비스의 안내 문서를 작성했습니다.')
        item=self.organize([a,b])
        self.api.mutate('split',self.api.list()['revision'],'split-one',id=item['id'],claim_ids=[b['id']],title='별도 안내 문서 작성')
        prep=self.api.prepare('respect-separation',full=True);chunk=self.api.chunk(prep['analysis_id'],0)
        with self.assertRaisesRegex(ValueError,'분리'):
            self.api.record(prep['analysis_id'],0,[self.proposal([a,b],target=item['id'])])
        self.assertEqual(self.api.list()['total'],2)

    def test_correction_inherits_group_and_superseded_claim_never_returns(self):
        a=self.claim();item=self.organize([a]);self.update(item['id'],importance=4)
        corrected=self.store.save_memory(dict(kind='experience',scope='shared',content='도서관 예약 서비스에서 문서 작성만 맡았습니다.',source='사용자 정정',supersedes=a['id']))
        self.api.migrate();current=self.api.detail(item['id'])
        self.assertEqual(current['item']['importance'],4)
        self.assertEqual([c['id'] for c in current['claims']],[corrected['id']])
        self.assertNotIn(a['content'],json.dumps(self.api.context(),ensure_ascii=False))

    def test_private_group_and_revoked_secondary_evidence_are_not_exposed(self):
        content='도서관 예약 서비스의 안내 문서를 작성했습니다.'
        d1=self.doc(content);d2=self.doc(content+' 별도 사적인 세부 내용입니다.')
        a=self.claim(content,doc=d1)
        raw=self.store.get('memories',a['id']);raw['evidence'].append(dict(document_id=d2['id'],sha256=d2['sha256'],text_sha256=hashlib.sha256(d2['text'].encode()).hexdigest(),quote=d2['text']))
        self.store.put('memories',raw);item=self.organize([a])
        private=self.claim('비공개 세부 경험',scope='personal');self.api.migrate()
        self.store.update('career_documents',d2['id'],scope='personal')
        public=json.dumps(self.api.context(),ensure_ascii=False)+json.dumps(self.api.detail(item['id']),ensure_ascii=False)
        self.assertNotIn('비공개 세부 경험',public);self.assertNotIn('사적인 세부',public)
        self.assertEqual(self.api.detail(item['id'])['item']['document_count'],1)

    def test_removed_member_does_not_leak_generated_title_or_label(self):
        d1=self.doc('공개 자료의 행동입니다.');d2=self.doc('비밀프로젝트 제휴를 진행했습니다.')
        a=self.claim(d1['text'],doc=d1);b=self.claim(d2['text'],doc=d2)
        label=dict(term='비밀프로젝트',category='domain',claim_ids=[b['id']],reason=b['content'])
        item=self.organize([a,b],title='비밀프로젝트 작업',labels=[label])
        self.store.update('career_documents',d2['id'],scope='personal')
        public=json.dumps(self.api.detail(item['id']),ensure_ascii=False)
        self.assertNotIn('비밀프로젝트',public)
        self.assertTrue(self.api.detail(item['id'])['item']['needs_organization'])

    def test_idempotent_requests_conflicts_and_concurrent_write(self):
        row=self.claim();self.api.migrate();item=self.api.list()['items'][0];revision=self.api.list()['revision']
        result=self.api.mutate('update',revision,'stable-request',id=item['id'],changes={'importance':4})
        self.assertEqual(self.api.mutate('update',revision,'stable-request',id=item['id'],changes={'importance':4}),result)
        with self.assertRaises(ConflictError):self.api.mutate('update',revision,'stable-request',id=item['id'],changes={'importance':1})
        with self.assertRaises(ConflictError):self.api.mutate('update',revision,'late-request',id=item['id'],changes={'importance':1})
        other=Store(self.store.directory,recover=False,create=False);self.addCleanup(other.close)
        barrier=threading.Barrier(2);revision=self.api.list()['revision']
        def change(pair):
            index,store=pair;barrier.wait()
            try:ExperienceCatalog(store).mutate('update',revision,'concurrent-'+str(index),id=item['id'],changes={'importance':index+1});return 'saved'
            except ConflictError:return 'conflict'
        with ThreadPoolExecutor(2) as pool: outcomes=list(pool.map(change,enumerate([self.store,other])))
        self.assertEqual(sorted(outcomes),['conflict','saved'])

    def test_late_model_result_cannot_overwrite_user_edit(self):
        row=self.claim();prepared=self.api.prepare('before-user-edit');item=self.api.list()['items'][0]
        self.update(item['id'],title='사용자가 확정한 제목')
        with self.assertRaises(ConflictError):self.api.record(prepared['analysis_id'],0,[self.proposal([row])])
        self.assertEqual(self.api.list()['items'][0]['title'],'사용자가 확정한 제목')

    def test_manual_markdown_edit_is_preserved_with_incoming_copy(self):
        a=self.claim();item=self.organize([a]);path=Path(self.api.export(item['id'])['path'])
        path.write_text('사용자가 수정한 원본 정리본',encoding='utf-8')
        self.update(item['id'],importance=5)
        result=self.api.export(item['id'])
        self.assertTrue(result['conflict']);self.assertEqual(path.read_text(encoding='utf-8'),'사용자가 수정한 원본 정리본')
        self.assertIn('중요도: 5',Path(result['path']).read_text(encoding='utf-8'))

    def test_duplicate_extraction_retains_both_document_quotes(self):
        text='도서관 서비스에서 예약 기능 테스트를 담당했습니다.'
        docs=[self.doc(text),self.doc(text+'\n다른 작성본')];extract=CareerExperiences(self.store)
        for doc in docs:
            prepared=extract.prepare([doc['id']]);extract.record(prepared['prepared_ids'][0],0,[dict(content=text,quote=text,uncertainty='')])
        self.assertEqual(len(self.store.active_memories()),1)
        self.assertEqual(len(self.store.active_memories()[0]['evidence']),2)

    def test_native_catalog_works_without_running_web_server(self):
        a=self.claim();prepare=call_tool(self.store,'career_experience_catalog',dict(action='prepare',request_id='native-prepare'),observe_connection=False)
        result=call_tool(self.store,'career_experience_catalog',dict(action='record',analysis_id=prepare['analysis_id'],index=0,groups=[self.proposal([a])]),observe_connection=False)
        self.assertEqual(result['status'],'ready')
        self.assertEqual(call_tool(self.store,'career_experience_catalog',dict(action='list'),observe_connection=False)['total'],1)

    def test_map_shows_one_representative_and_expands_all_source_links(self):
        texts=['도서관 예약 서비스를 개발했습니다.','도서관 예약 서비스의 오류 재현을 맡았습니다.']
        docs=[self.doc(t) for t in texts];claims=[self.claim(t,doc=d) for t,d in zip(texts,docs)]
        item=self.organize(claims);mapping=MaterialsMap(self.store);nid='experience:'+item['id']
        overview=mapping.read();folders=[n for n in overview['nodes'] if n.get('representative_id')]
        self.assertEqual(len(folders),1);self.assertEqual(folders[0]['document_count'],2)
        self.assertFalse(any(n.get('memory_id') for n in overview['nodes']))
        focused=mapping.focus(nid)
        self.assertTrue(all(any(e['source']==nid and e['target']=='document:'+d['id'] for e in focused['edges']) for d in docs))
        listing=mapping.search('',parent_id=nid)
        self.assertEqual({m['document_id'] for m in listing['matches']},{d['id'] for d in docs})
        changed=mapping.mutate(dict(action='importance',request_id='map-rate',revision=overview['revision'],include_personal=False,node_id=nid,value=5))
        self.assertEqual(self.api.detail(item['id'])['item']['importance'],5)
        self.assertEqual(next(n['importance'] for n in changed['nodes'] if n['id']==nid),5)
        self.update(item['id'],title='사용자가 고친 경험 제목')
        with self.assertRaises(ConflictError):mapping.mutate(dict(action='importance',request_id='stale-map',revision=changed['revision'],include_personal=False,node_id=nid,value=2))

    def test_uncertain_identity_stays_as_review_candidate_without_merging(self):
        a=self.claim();b=self.claim('자료에서 같은 활동인지 확인하기 어려운 별도 행동입니다.')
        prep=self.api.prepare('ambiguous-group')
        self.api.record(prep['analysis_id'],0,[self.proposal([a,b],uncertainty='연결 확인 필요: 같은 프로젝트인지 확인되지 않았습니다.')])
        self.assertEqual(self.api.list()['total'],2)
        self.assertEqual(self.api.list()['stats']['review_count'],2)
        self.assertEqual(self.store.list('experience_suggestions')[0]['kind'],'possible_same_experience')

    def test_claim_aspects_are_sidecar_metadata_preserving_original_claim(self):
        a=self.claim();before=self.store.get('memories',a['id']);prep=self.api.prepare('classify-role')
        proposal=self.proposal([a]);proposal['claim_aspects']=[dict(claim_id=a['id'],aspect='action')]
        self.api.record(prep['analysis_id'],0,[proposal])
        item=self.api.list()['items'][0]
        self.assertEqual(self.api.detail(item['id'])['claims'][0]['aspect'],'action')
        self.assertEqual(self.store.get('memories',a['id']),before)

    def test_corrections_follow_latest_active_membership_after_repeated_splits(self):
        a=self.claim();b=self.claim('안내 자료를 작성했습니다.');c=self.claim('안내 자료의 예제를 검토했습니다.')
        item=self.organize([a,b,c]);self.update(item['id'],importance=5)
        split=self.api.mutate('split',self.api.list()['revision'],'first-split',
                              id=item['id'],claim_ids=[b['id'],c['id']],title='별도 안내 자료')
        first=split['item']['id'];self.update(first,importance=4)
        corrected=self.store.save_memory(dict(kind='experience',scope='shared',content='안내 자료는 검토만 했습니다.',
                                             source='사용자 정정',supersedes=b['id']))
        memories=copy.deepcopy(self.store.list('memories'));self.api.migrate()
        owners=[r['id'] for r in self.api.context()['items'] if corrected['id'] in r['claim_ids']]
        self.assertEqual(owners,[first]);self.assertEqual(self.api.detail(first)['item']['importance'],4)
        prepared=self.api.prepare('organize-after-first-correction',full=True)
        self.api.record(prepared['analysis_id'],0,[self.proposal([a],target=item['id']),
                                                self.proposal([corrected,c],target=first)])
        second=self.api.mutate('split',self.api.list()['revision'],'second-split',
                               id=first,claim_ids=[corrected['id']],title='검토 역할')
        latest=self.store.save_memory(dict(kind='experience',scope='shared',content='안내 자료의 표현만 검토했습니다.',
                                          source='후속 정정',supersedes=corrected['id']))
        expected=copy.deepcopy(self.store.list('memories'));self.api.migrate()
        owners=[r['id'] for r in self.api.context()['items'] if latest['id'] in r['claim_ids']]
        self.assertEqual(owners,[second['item']['id']])
        self.assertEqual(self.store.list('memories'),expected)
        self.assertEqual(self.api.detail(item['id'])['item']['importance'],5)
        self.assertEqual(next(m for m in memories if m['id']==b['id'])['status'],'superseded')

    def test_mcp_receipt_retry_rejects_now_private_experience_without_title(self):
        secret='비밀제휴 프로젝트의 안내를 작성했습니다.';doc=self.doc(secret);claim=self.claim(secret,doc=doc)
        item=self.organize([claim],title='비밀제휴 프로젝트')
        args=dict(action='update',id=item['id'],revision=self.api.list()['revision'],
                  request_id='public-receipt',changes={'importance':4})
        result=call_tool(self.store,'career_experience_catalog',args,observe_connection=False)
        self.assertEqual(result['item']['title'],'비밀제휴 프로젝트')
        self.store.update('career_documents',doc['id'],scope='personal')
        self.assertEqual(self.api.list()['total'],0)
        before=self.store.snapshot(('settings','experience_events','representative_experiences','experience_links'))
        with self.assertRaises(KeyError) as caught:
            call_tool(self.store,'career_experience_catalog',args,observe_connection=False)
        self.assertNotIn('비밀제휴',str(caught.exception))
        self.assertEqual(self.store.snapshot(tuple(before)),before)
        self.assertEqual(self.store.get('representative_experiences',item['id'])['importance'],4)

    def test_receipt_retry_uses_current_redacted_view_after_partial_scope_change(self):
        texts=['공개 안내서를 작성했습니다.','비밀제휴 자료를 검토했습니다.']
        docs=[self.doc(t) for t in texts];claims=[self.claim(t,doc=d) for t,d in zip(texts,docs)]
        item=self.organize(claims,title='비밀제휴 경험')
        self.update(item['id'],summary='비밀제휴 자료를 검토한 사용자 요약')
        revision=self.api.list()['revision']
        first=self.api.mutate('update',revision,'partial-receipt',id=item['id'],changes={'importance':5})
        self.store.update('career_documents',docs[1]['id'],scope='personal')
        before=self.store.snapshot(('settings','experience_events','representative_experiences'))
        replay=self.api.mutate('update',revision,'partial-receipt',id=item['id'],changes={'importance':5})
        self.assertEqual(replay['event_id'],first['event_id'])
        self.assertEqual(replay['item']['title'],'사용 범위가 바뀐 경험 · 다시 정리 필요')
        self.assertNotIn('비밀제휴',json.dumps(replay,ensure_ascii=False))
        self.assertEqual(self.store.snapshot(tuple(before)),before)
        fresh=self.update(item['id'],importance=4)
        self.assertNotIn('비밀제휴',json.dumps(fresh,ensure_ascii=False))
        raw=self.store.get('representative_experiences',item['id'])
        self.assertEqual(raw['title'],'비밀제휴 경험');self.assertIn('사용자 요약',raw['summary'])

    def test_undo_rejects_later_correction_before_and_after_migration(self):
        a=self.claim();b=self.claim('교육 진행을 담당했습니다.');self.api.migrate()
        ids=[r['id'] for r in self.api.context()['items']]
        merged=self.api.mutate('merge',self.api.list()['revision'],'merge-before-correction',ids=ids)
        corrected=self.store.save_memory(dict(kind='experience',scope='shared',content='교육 준비만 담당했습니다.',
                                             source='사용자 정정',supersedes=b['id']))
        for migrated in (False,True):
            if migrated:self.api.migrate()
            before=self.store.snapshot(('memories','settings','representative_experiences','experience_links','experience_events'))
            with self.assertRaises(ConflictError):
                self.api.mutate('undo',self.api.list()['revision'],'unsafe-undo-'+str(migrated),event_id=merged['event_id'])
            self.assertEqual(self.store.snapshot(tuple(before)),before)
            self.assertFalse(self.store.get('experience_events',merged['event_id']).get('undone_by'))
        self.assertEqual([r['id'] for r in self.api.context()['items'] if corrected['id'] in r['claim_ids']],
                         [merged['item']['id']])
        self.assertEqual(self.store.get('memories',a['id'])['status'],'active')

    def test_undo_rejects_additive_link_from_another_connection_without_revision_change(self):
        a=self.claim();b=self.claim('교육 자료를 작성했습니다.');self.api.migrate()
        merged=self.api.mutate('merge',self.api.list()['revision'],'merge-before-link',
                               ids=[r['id'] for r in self.api.context()['items']])
        extra=self.claim('새로운 안내 자료를 추가했습니다.')
        other=Store(self.store.directory,recover=False,create=False);self.addCleanup(other.close)
        link=other.create('experience_links',experience_id=merged['item']['id'],claim_id=extra['id'],scope='shared',status='active')
        self.assertEqual(self.api.list()['revision'],merged['revision'])
        before=self.store.snapshot(('memories','settings','representative_experiences','experience_links','experience_events'))
        with self.assertRaises(ConflictError):
            self.api.mutate('undo',merged['revision'],'undo-after-additive-link',event_id=merged['event_id'])
        self.assertEqual(self.store.snapshot(tuple(before)),before)
        self.assertEqual(other.get('experience_links',link['id'])['status'],'active')

    def test_undo_allows_unrelated_group_edit_and_preserves_its_importance(self):
        a=self.claim();b=self.claim('별도 교육 자료 작성');c=self.claim('독립 재고 관리 경험');self.api.migrate()
        items=self.api.context()['items'];by_claim={mid:r['id'] for r in items for mid in r['claim_ids']}
        merged=self.api.mutate('merge',self.api.list()['revision'],'merge-independent',ids=[by_claim[a['id']],by_claim[b['id']]])
        self.update(by_claim[c['id']],importance=5)
        self.api.mutate('undo',self.api.list()['revision'],'undo-independent',event_id=merged['event_id'])
        self.assertEqual(self.api.list()['total'],3)
        self.assertEqual(self.api.detail(by_claim[c['id']])['item']['importance'],5)

    def test_legacy_undo_accepts_unchanged_membership_but_rejects_added_claim(self):
        a=self.claim();b=self.claim('다른 안내 자료 작성');self.api.migrate()
        ids=[r['id'] for r in self.api.context()['items']]
        first=self.api.mutate('merge',self.api.list()['revision'],'legacy-merge',ids=ids)
        event=self.store.get('experience_events',first['event_id']);event.pop('undo_memberships',None);event.pop('undo_claims',None)
        self.store.put('experience_events',event)
        self.api.mutate('undo',self.api.list()['revision'],'legacy-undo',event_id=first['event_id'])
        self.assertEqual(self.api.list()['total'],2)
        second=self.api.mutate('merge',self.api.list()['revision'],'legacy-merge-new-link',ids=ids)
        event=self.store.get('experience_events',second['event_id']);event.pop('undo_memberships',None);event.pop('undo_claims',None)
        self.store.put('experience_events',event)
        extra=self.claim('나중에 추가한 검토 진술')
        self.store.create('experience_links',experience_id=ids[0],claim_id=extra['id'],scope='shared',status='active')
        before=self.store.snapshot(('settings','representative_experiences','experience_links','experience_events'))
        with self.assertRaises(ConflictError):
            self.api.mutate('undo',self.api.list()['revision'],'legacy-unsafe-undo',event_id=second['event_id'])
        self.assertEqual(self.store.snapshot(tuple(before)),before)

    def test_merge_split_and_nested_undo_keep_claim_aspects_and_original_memories(self):
        a=self.claim();b=self.claim('오류를 해결했습니다.');c=self.claim('설계 판단을 배웠습니다.')
        originals=copy.deepcopy(self.store.list('memories'));prepared=self.api.prepare('aspect-transfers')
        first=self.proposal([a],title='서비스 개발');first['claim_aspects']=[dict(claim_id=a['id'],aspect='action')]
        second=self.proposal([b,c],title='별도 검토');second['claim_aspects']=[dict(claim_id=b['id'],aspect='result'),dict(claim_id=c['id'],aspect='learning')]
        call_tool(self.store,'career_experience_catalog',dict(action='record',analysis_id=prepared['analysis_id'],index=0,groups=[first,second]),observe_connection=False)
        items=self.api.context()['items'];by_claim={mid:r['id'] for r in items for mid in r['claim_ids']}
        merged=self.api.mutate('merge',self.api.list()['revision'],'merge-aspects',ids=[by_claim[a['id']],by_claim[b['id']]])
        expected={a['id']:'action',b['id']:'result',c['id']:'learning'}
        self.assertEqual({r['id']:r['aspect'] for r in self.api.detail(merged['item']['id'])['claims']},expected)
        split=self.api.mutate('split',self.api.list()['revision'],'split-aspects',id=merged['item']['id'],claim_ids=[b['id'],c['id']],title='검토 결과')
        self.assertEqual({r['id']:r['aspect'] for r in self.api.detail(split['item']['id'])['claims']},
                         {b['id']:'result',c['id']:'learning'})
        self.api.mutate('undo',self.api.list()['revision'],'undo-aspect-split',event_id=split['event_id'])
        self.api.mutate('undo',self.api.list()['revision'],'undo-aspect-merge',event_id=merged['event_id'])
        self.assertEqual({r['id']:r['aspect'] for r in self.api.detail(by_claim[b['id']])['claims']},
                         {b['id']:'result',c['id']:'learning'})
        self.assertEqual(self.store.list('memories'),originals)

    def test_split_preserves_titles_user_summary_importance_and_undo_history(self):
        a=self.claim();b=self.claim('별도 안내 자료를 작성했습니다.');c=self.claim('별도 안내 자료를 검토했습니다.')
        item=self.organize([a,b,c]);self.update(item['id'],title='사용자 확정 활동',summary='사용자가 남긴 활동 요약',importance=5)
        original=copy.deepcopy(self.store.get('representative_experiences',item['id']))
        memories=copy.deepcopy(self.store.list('memories'));history=copy.deepcopy(self.store.list('experience_events'))
        split=self.api.mutate('split',self.api.list()['revision'],'split-user-fields',id=item['id'],claim_ids=[b['id'],c['id']],title='별도 자료 작성')
        old=self.api.detail(item['id'])['item'];new=self.api.detail(split['item']['id'])['item']
        self.assertEqual((old['title'],old['summary'],old['importance']),('사용자 확정 활동','사용자가 남긴 활동 요약',5))
        self.assertEqual(new['title'],'별도 자료 작성');self.assertIsNone(new['importance'])
        self.assertEqual(self.store.get('representative_experiences',item['id'])['derived_claim_ids'],[a['id']])
        self.assertEqual(set(self.store.get('representative_experiences',new['id'])['derived_claim_ids']),{b['id'],c['id']})
        self.assertEqual(self.store.list('memories'),memories)
        self.assertTrue(all(self.store.get('experience_events',e['id'])==e for e in history))
        self.api.mutate('undo',self.api.list()['revision'],'undo-user-fields',event_id=split['event_id'])
        self.assertEqual(self.store.get('representative_experiences',item['id']),original)

    def test_scope_and_deletion_after_split_still_redact_titles_and_summaries(self):
        texts=['공개 구현 내용','공개 안내 내용','개인제휴 상세 내용','삭제제휴 상세 내용']
        docs=[self.doc(t) for t in texts];claims=[self.claim(t,doc=d) for t,d in zip(texts,docs)]
        item=self.organize(claims,title='삭제제휴의 원래 제목');self.update(item['id'],summary='삭제제휴에 관한 사용자 요약')
        split=self.api.mutate('split',self.api.list()['revision'],'split-before-revocation',id=item['id'],
                              claim_ids=[claims[1]['id'],claims[2]['id']],title='개인제휴의 분리 제목')
        self.store.update('career_documents',docs[2]['id'],scope='personal')
        self.store.update('career_documents',docs[3]['id'],status='deleted')
        for gid in (item['id'],split['item']['id']):
            detail=self.api.detail(gid);public=json.dumps(detail,ensure_ascii=False)
            self.assertEqual(detail['item']['title'],'사용 범위가 바뀐 경험 · 다시 정리 필요')
            self.assertNotIn('개인제휴',public);self.assertNotIn('삭제제휴',public)
        self.assertEqual(self.store.get('representative_experiences',item['id'])['summary'],'삭제제휴에 관한 사용자 요약')
        self.assertEqual(self.store.get('representative_experiences',split['item']['id'])['title'],'개인제휴의 분리 제목')

    def test_split_refuses_already_hidden_basis_instead_of_reexposing_user_summary(self):
        texts=['공개 구현 내용','공개 검토 내용','비밀제휴 원문']
        docs=[self.doc(t) for t in texts];claims=[self.claim(t,doc=d) for t,d in zip(texts,docs)]
        item=self.organize(claims,title='비밀제휴 활동');self.update(item['id'],summary='비밀제휴의 사용자 요약')
        self.store.update('career_documents',docs[2]['id'],scope='personal')
        before=self.store.snapshot(('settings','representative_experiences','experience_links','experience_events'))
        with self.assertRaises(ConflictError):
            self.api.mutate('split',self.api.list()['revision'],'split-hidden-basis',id=item['id'],claim_ids=[claims[1]['id']],title='공개 검토 활동')
        self.assertEqual(self.store.snapshot(tuple(before)),before)
        self.assertNotIn('비밀제휴',json.dumps(self.api.context(),ensure_ascii=False))
        self.assertEqual(self.store.get('representative_experiences',item['id'])['summary'],'비밀제휴의 사용자 요약')

    def test_grouping_bridge_includes_only_accessible_legacy_groups_in_model_payload(self):
        from codex_bridge import CodexBridge
        from unittest.mock import patch
        doc=self.doc('합성 안내 경험');self.claim(doc['text'],doc=doc)
        self.store.put('settings',dict(id='experience_map',groups=[
            dict(id='group:'+'a'*32,title='사용자 자료 묶음',scope='shared',document_ids=[doc['id']]),
            dict(id='group:'+'b'*32,title='비공개 자료 묶음',scope='personal',document_ids=[doc['id']])]))
        prepared=self.api.prepare('legacy-model-input');chunk=self.api.chunk(prepared['analysis_id'],0)
        self.assertEqual(len(chunk['legacy_groups']),1)
        bridge=CodexBridge(self.tmp.name)
        with patch.object(bridge,'_run',return_value='{"groups":[]}') as run:
            bridge.experience_grouping(chunk)
        self.assertEqual(run.call_args.args[1]['legacy_groups'],chunk['legacy_groups'])
        self.assertEqual(run.call_args.args[1]['claims'],chunk['claims'])
        self.assertNotIn('비공개 자료 묶음',json.dumps(run.call_args.args[1],ensure_ascii=False))

    def test_record_rejects_rejoining_both_corrected_sides_of_user_separation(self):
        a=self.claim();b=self.claim('안내 자료를 작성했습니다.');item=self.organize([a,b])
        split=self.api.mutate('split',self.api.list()['revision'],'split-before-descendants',
                              id=item['id'],claim_ids=[b['id']],title='별도 안내 자료')
        a2=self.store.save_memory(dict(kind='experience',scope='shared',content='예약 안내를 검토했습니다.',source='정정',supersedes=a['id']))
        b2=self.store.save_memory(dict(kind='experience',scope='shared',content='안내 자료는 검토만 했습니다.',source='정정',supersedes=b['id']))
        self.api.migrate()
        b3=self.store.save_memory(dict(kind='experience',scope='shared',content='안내 자료의 표현을 검토했습니다.',source='추가 정정',supersedes=b2['id']))
        prepared=self.api.prepare('rejoin-corrected-descendants')
        before=self.store.snapshot(('settings','memories','representative_experiences','experience_links','experience_labels','experience_events'))
        with self.assertRaisesRegex(ValueError,'분리'):
            self.api.record(prepared['analysis_id'],0,[self.proposal([a2,b3],target=split['item']['id'])])
        self.assertEqual(self.store.snapshot(tuple(before)),before)
        self.api.record(prepared['analysis_id'],0,[self.proposal([a2],target=item['id']),
                                                 self.proposal([b3],target=split['item']['id'])])
        self.assertEqual(self.api.list()['total'],2)
        self.assertEqual(self.api.detail(split['item']['id'])['item']['claim_ids'],[b3['id']])

    def test_record_cannot_rejoin_corrected_claim_through_existing_target_members(self):
        a=self.claim();b=self.claim('안내 자료를 작성했습니다.');item=self.organize([a,b])
        split=self.api.mutate('split',self.api.list()['revision'],'split-before-target-rejoin',
                              id=item['id'],claim_ids=[b['id']],title='별도 안내 자료')
        b2=self.store.save_memory(dict(kind='experience',scope='shared',content='안내 자료는 검토만 했습니다.',source='정정',supersedes=b['id']))
        prepared=self.api.prepare('target-rejoin',full=True)
        before=self.store.snapshot(('settings','memories','representative_experiences','experience_links','experience_labels','experience_events'))
        with self.assertRaisesRegex(ValueError,'분리'):
            self.api.record(prepared['analysis_id'],0,[self.proposal([a],target=split['item']['id']),
                                                     self.proposal([b2],target=split['item']['id'])])
        self.assertEqual(self.store.snapshot(tuple(before)),before)

    def test_record_still_rejects_shared_personal_group_after_correction(self):
        a=self.claim();private=self.claim('개인 보관 검토 경험',scope='personal')
        corrected=self.store.save_memory(dict(kind='experience',scope='personal',content='개인 보관 자료를 검토했습니다.',
                                             source='개인 정정',supersedes=private['id']))
        prepared=self.api.prepare('mixed-scope-correction',include_personal=True)
        before=self.store.snapshot(('settings','memories','representative_experiences','experience_links','experience_events'))
        with self.assertRaisesRegex(ValueError,'개인 보관'):
            self.api.record(prepared['analysis_id'],0,[self.proposal([a,corrected])])
        self.assertEqual(self.store.snapshot(tuple(before)),before)

    def test_split_partitions_shared_and_moved_label_evidence_and_undo_restores_originals(self):
        a=self.claim();b=self.claim('안내 자료의 오류를 재현했습니다.')
        labels=[dict(term=term,category='skill',claim_ids=ids,reason='선택한 진술의 행동에 근거한 합성 라벨')
                for term,ids in [('Python',[a['id'],b['id']]),('문서 작성',[a['id']]),
                                 ('오류 재현',[b['id']]),('보조 검토',[b['id']])]]
        item=self.organize([a,b],labels=labels)
        excluded=next(r for r in self.store.list('experience_labels') if r['term']=='보조 검토')
        self.store.update('experience_labels',excluded['id'],status='excluded')
        originals={r['id']:r for r in self.store.list('experience_labels')}
        memories=copy.deepcopy(self.store.list('memories'))
        split=self.api.mutate('split',self.api.list()['revision'],'split-label-evidence',id=item['id'],
                              claim_ids=[b['id']],title='안내 자료 검토')
        remaining={r['term']:r for r in self.api.detail(item['id'])['item']['labels']}
        moved={r['term']:r for r in self.api.detail(split['item']['id'])['item']['labels']}
        self.assertEqual(set(remaining),{'Python','문서 작성'})
        self.assertEqual(set(moved),{'Python','오류 재현'})
        self.assertTrue(all(r['claim_ids']==[a['id']] for r in remaining.values()))
        self.assertTrue(all(r['claim_ids']==[b['id']] for r in moved.values()))
        self.assertNotEqual(remaining['Python']['id'],moved['Python']['id'])
        self.assertEqual(self.store.get('experience_labels',excluded['id'])['status'],'excluded')
        self.assertTrue(any(r['experience_id']==split['item']['id'] and r['term']=='보조 검토' and r['status']=='excluded'
                            for r in self.store.list('experience_labels')))
        event=self.store.get('experience_events',split['event_id'])
        source_python=next(r for r in originals.values() if r['term']=='Python')
        self.assertTrue(any(c['kind']=='experience_labels' and c['id']==source_python['id'] and c['before']==source_python
                            and c['after']['claim_ids']==[a['id']] for c in event['changes']))
        self.api.mutate('undo',self.api.list()['revision'],'undo-label-evidence',event_id=split['event_id'])
        self.assertTrue(all(self.store.get('experience_labels',rid)==row for rid,row in originals.items()))
        self.assertEqual({r['id'] for r in self.store.list('experience_labels') if r['status']=='active'},
                         {rid for rid,row in originals.items() if row['status']=='active'})
        self.assertEqual(self.store.list('memories'),memories)


    def test_mutation_reports_projection_conflict_without_overwriting_user_file(self):
        claim=self.claim();self.organize([claim]);item=self.api.list()['items'][0]
        exported=self.api.export(item['id']);path=Path(exported['path'])
        path.write_text('사용자가 직접 고친 정리본\n',encoding='utf-8')
        result=self.api.mutate('update',self.api.list()['revision'],'custom-file-warning',
            id=item['id'],changes={'title':'직접 수정한 경험 이름'})
        self.assertEqual(path.read_text(encoding='utf-8'),'사용자가 직접 고친 정리본\n')
        self.assertEqual(len(result['export_warnings']),1)
        warning=result['export_warnings'][0];self.assertTrue(warning['conflict'])
        self.assertIn('.incoming-',warning['path'])
        self.assertIn('직접 수정한 경험 이름',Path(warning['path']).read_text(encoding='utf-8'))
        self.assertEqual(self.api.detail(item['id'])['item']['title'],'직접 수정한 경험 이름')

if __name__=='__main__':unittest.main()
