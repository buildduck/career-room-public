"""Large synthetic archive: bounded responses and metadata-only map rendering."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from experience_catalog import ExperienceCatalog, FACETS
from materials_map import MaterialsMap, MAX_NODES
from store import Store, now


def populate(store,groups=1000,claims_per_group=10):
    rows=[];timestamp=now()
    for index in range(groups):
        gid=f'{index+1:032x}';did=f'{index+1001:032x}'
        body=f'합성 {index} 프로젝트에서 본인 역할과 실행 내용을 정리했습니다. '+('원문에만 보관할 긴 세부 기록입니다. '*80)
        sha=hashlib.sha256(body.encode()).hexdigest()
        doc=dict(id=did,status='active',scope='shared',title=f'가상 경험 {index}.md',doc_type='experience',text=body,sha256=sha,source_type='user_document')
        rows.append(('career_documents',did,json.dumps(doc,ensure_ascii=False)))
        mids=[]
        for part in range(claims_per_group):
            mid=f'{100000+index*claims_per_group+part:032x}';mids.append(mid)
            claim=dict(id=mid,status='active',scope='shared',kind='experience',origin='document',created_at=timestamp,updated_at=timestamp,
                content=f'합성 {index} 프로젝트의 본인 행동 {part}: 자료를 확인하고 결과를 정리했습니다.',source_document_id=did,
                source_sha256=sha,source_text_sha256=sha,source_quote=body[:1000],evidence=[dict(document_id=did,sha256=sha,text_sha256=sha,quote=body[:1000])])
            lid=uuid.uuid5(uuid.NAMESPACE_URL,gid+':'+mid).hex
            rows.extend([('memories',mid,json.dumps(claim,ensure_ascii=False)),('experience_links',lid,json.dumps(dict(id=lid,experience_id=gid,claim_id=mid,status='active',scope='shared')))])
        group=dict(id=gid,title=f'가상 프로젝트 {index} 경험',status='active',scope='shared',summary='',importance=None,
            importance_source='default',user_fields=[],use_for_applications=True,facets={k:'' for k in FACETS},derived_claim_ids=mids)
        rows.append(('representative_experiences',gid,json.dumps(group,ensure_ascii=False)))
    with store.write_transaction() as db:db.executemany('INSERT INTO records VALUES(?,?,?)',rows)
    store.put('settings',dict(id='experience_catalog',initialized=True,revision=1))


class CatalogScaleTests(unittest.TestCase):
    def test_live_read_matches_original_permissions_sources_and_user_edits(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(Path(folder)/'data',recover=False)
            try:
                populate(store,groups=16,claims_per_group=3)
                api=ExperienceCatalog(store)
                for index,changes in enumerate(({'scope':'personal'},{'status':'revoked'},
                        {'sha256':'changed'},{'text':'원문이 변경되었습니다.'},
                        {'doc_type':'posting'},{'source_type':'assistant'})):
                    doc=store.get('career_documents',f'{index+1001:032x}')
                    store.put('career_documents',dict(doc,**changes))
                group=store.get('representative_experiences',f'{1:032x}')
                store.put('representative_experiences',dict(group,scope='personal'))
                for part in range(3):
                    claim=store.get('memories',f'{100000+part:032x}')
                    store.put('memories',dict(claim,scope='personal'))
                for index,changes in enumerate(({'status':'superseded'},
                        {'status':'retracted'},{'origin':'ai_generated'},
                        {'purpose':'interview_practice'},{'kind':'goal'}),start=6):
                    claim=store.get('memories',f'{100000+index*3:032x}')
                    store.put('memories',dict(claim,**changes))
                corrected=store.get('memories',f'{100000+11*3:032x}')
                store.put('memories',dict(corrected,content='최신 사용자 정정: 팀 성과와 본인 행동을 구분했습니다.',
                    verification='user_corrected',origin='user',team_result='팀의 공동 성과',role='자료 확인 담당'))
                group=store.get('representative_experiences',f'{12:032x}')
                store.put('representative_experiences',dict(group,title='사용자 제목',summary='사용자 요약',aliases=['ＳＱＬ 사용자 별칭'],
                    user_fields=['title','summary'],importance=5,importance_source='user',use_for_applications=False))
                # Invalid secondary quotations must disappear without hiding a
                # still-valid primary source or changing document counts.
                secondary=store.get('memories',f'{100000+12*3:032x}')
                extra=[]
                for index in (0,1,2,3,4,5):
                    doc=store.get('career_documents',f'{1001+index:032x}')
                    source=store.get('memories',f'{100000+index*3:032x}')
                    extra.append(dict(document_id=doc['id'],sha256=source['source_sha256'],
                        text_sha256=source['source_text_sha256'],quote='제외할 근거'))
                store.put('memories',dict(secondary,evidence=secondary['evidence']+extra))
                valid=store.get('memories',f'{100000+13*3:032x}')
                other=store.get('memories',f'{100000+14*3:032x}')
                store.put('memories',dict(valid,evidence=valid['evidence']+[{},dict(other['evidence'][0])]))
                empty=store.get('memories',f'{100000+15*3:032x}')
                empty.pop('source_text_sha256')
                empty['evidence']=[]
                store.put('memories',empty)
                unused=f'{100000+13*3+2:032x}'
                lid=uuid.uuid5(uuid.NAMESPACE_URL,f'{14:032x}'+':'+unused).hex
                link=store.get('experience_links',lid)
                store.put('experience_links',dict(link,status='revoked'))
                store.put('experience_labels',dict(id='synthetic-label',experience_id=group['id'],status='active',
                    term='자료 검증',category='skill',reason='합성 원문',claim_ids=[corrected['id']]))

                def original_live(include_personal=False):
                    # Explicit rows exercise the legacy persisted-link SQL gate,
                    # independently of the trusted internal fast path.
                    all_rows=store.memory_records(store.list('memories'))
                    rows=[m for m in all_rows if m.get('status')=='active' and m.get('scope')=='shared']
                    if include_personal:
                        rows += [m for m in all_rows if m.get('status')=='active' and m.get('scope')=='personal']
                    return {m['id']:m for m in rows if m.get('kind')=='experience'
                        and m.get('scope') in ('shared','personal')
                        and m.get('origin') not in ('ai','assistant','ai_generated','interview_practice')
                        and m.get('purpose')!='interview_practice'}

                for personal in (False,True):
                    with self.subTest(include_personal=personal):
                        expected=original_live(personal)
                        self.assertEqual(list(api._live(personal).items()),list(expected.items()))
                        for query in ('','사용자','최신 사용자 정정','합성 12','sql 사용자 별칭','없는 검색어'):
                            for offset,limit in ((0,20),(1,2),(50,1)):
                                with patch.object(api,'_live',side_effect=original_live),\
                                     patch.object(api,'_list_visible',side_effect=api._visible):
                                    before=api.list(include_personal=personal,q=query,offset=offset,limit=limit)
                                self.assertEqual(api.list(include_personal=personal,q=query,offset=offset,limit=limit),before)
                shared=api._live()
                self.assertEqual(shared[corrected['id']]['team_result'],'팀의 공동 성과')
                self.assertEqual(len(shared[secondary['id']]['evidence']),1)
                self.assertEqual(api.list(limit=200)['stats']['unassigned'],1)
                valid_item=next(i for i in api.list(limit=200)['items'] if i['id']==f'{14:032x}')
                self.assertEqual(valid_item['document_count'],2)
                item=next(i for i in api.list(limit=200)['items'] if i['id']==group['id'])
                self.assertEqual((item['title'],item['summary'],item['importance'],item['importance_source'],
                    item['use_for_applications']),('사용자 제목','사용자 요약',5,'user',False))
                # A second reader's source change must be reflected immediately.
                peer=Store(Path(folder)/'data',recover=False)
                try:
                    doc=peer.get('career_documents',corrected['source_document_id'])
                    peer.put('career_documents',dict(doc,status='revoked'))
                    self.assertNotIn(corrected['id'],api._live())
                    self.assertEqual(api._live(),original_live())
                finally:peer.close()
            finally:store.close()

    def test_thousand_experiences_ten_thousand_claims_are_not_loaded_into_every_screen(self):
        with tempfile.TemporaryDirectory() as folder:
            with_store=Store(Path(folder)/'data',recover=False)
            try:
                populate(with_store);api=ExperienceCatalog(with_store);mapping=MaterialsMap(with_store)
                timings={};values={}
                for name,work in [('list',lambda:api.list(limit=20)),('detail',lambda:api.detail(f'{1:032x}')),
                                  ('map',mapping.read),('memory_page',with_store.memory_page),('summary',api.summary)]:
                    start=time.perf_counter();values[name]=work();timings[name]=time.perf_counter()-start
                self.assertEqual(values['list']['total'],1000);self.assertEqual(values['list']['stats']['claims'],10000)
                self.assertEqual(len(values['list']['items']),20);self.assertNotIn('claims',values['list'])
                self.assertEqual(len(values['detail']['claims']),10);self.assertEqual(values['map']['stats']['experiences'],1000)
                self.assertLessEqual(len(values['map']['nodes']),MAX_NODES);self.assertTrue(values['map']['truncated'])
                self.assertEqual(len(values['memory_page']['memories']),100);self.assertEqual(values['memory_page']['total'],10000)
                with patch.object(with_store,'list',side_effect=AssertionError('no full record list for map')),\
                     patch.object(with_store,'get',side_effect=AssertionError('no full record get for map')):
                    self.assertEqual(mapping.read()['stats']['claims'],10000)
                list_records=with_store.list
                def bounded_list(kind):
                    self.assertNotIn(kind,('memories','experience_links'))
                    return list_records(kind)
                with patch.object(api,'_live',side_effect=AssertionError('list must not decode full claims')),\
                     patch.object(with_store,'list',side_effect=bounded_list):
                    self.assertEqual(api.list(limit=20),values['list'])
                print('catalog_scale_seconds='+json.dumps({k:round(v,4) for k,v in timings.items()},sort_keys=True))
                for name,elapsed in timings.items():
                    with self.subTest(name=name):self.assertLess(elapsed,.5)
            finally:with_store.close()


if __name__=='__main__':unittest.main()
