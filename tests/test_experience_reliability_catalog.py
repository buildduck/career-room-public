"""Regressions for identity decisions, incremental grouping and projection races."""
import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from experience_catalog import ExperienceCatalog, FACETS, GROUPING_SCHEMA
from store import Store


class CatalogReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'data',recover=False);self.addCleanup(self.store.close)
        self.api=ExperienceCatalog(self.store)

    def claim(self,text):
        return self.store.save_memory(dict(kind='experience',scope='shared',content=text,source='합성 사용자 원문'))

    def proposal(self,claims,**extra):
        return dict(experience_id='',title='합성 좌석 예약 서비스',claim_ids=[m['id'] for m in claims],
                    labels=[],facets={k:'' for k in FACETS},uncertainty='',**extra)

    def organize(self,request='first'):
        prepared=self.api.prepare(request)
        for index in range(prepared['total']):
            chunk=self.api.chunk(prepared['analysis_id'],index)
            self.api.record(prepared['analysis_id'],index,[self.proposal(chunk['claims'])])
        return self.api.context_all()['items'][0]

    def test_uncertainty_without_magic_prefix_cannot_merge_legacy_proposals(self):
        a=self.claim('합성 Alpha 활동에서 안내 문서를 만들었습니다.')
        b=self.claim('합성 Beta 활동에서 설문을 정리했습니다.')
        p=self.api.prepare('uncertain')
        proposal=self.proposal([a,b]);proposal['uncertainty']='같은 프로젝트인지 아직 알 수 없습니다.'
        self.api.record(p['analysis_id'],0,[proposal])
        self.assertEqual(self.api.list()['total'],2)
        self.assertEqual(self.api.list()['stats']['review_count'],2)
        self.assertEqual(len(self.store.list('experience_suggestions')),1)

    def test_structured_review_without_prose_never_merges_and_schema_requires_decision(self):
        a=self.claim('합성 자료 A를 정리했습니다.');b=self.claim('합성 자료 B를 정리했습니다.')
        p=self.api.prepare('review')
        self.api.record(p['analysis_id'],0,[self.proposal([a,b],decision='review')])
        self.assertEqual(self.api.list()['total'],2)
        self.assertIn('decision',GROUPING_SCHEMA['properties']['groups']['items']['required'])

    def test_new_claim_only_is_sent_and_user_fields_survive_incremental_link(self):
        a=self.claim('합성 좌석 예약 서비스의 예약 기능을 구현했습니다.')
        item=self.organize();before=copy.deepcopy(self.store.get('memories',a['id']))
        self.api.mutate('update',self.api._meta()['revision'],'prefs',id=item['id'],
                        changes=dict(title='사용자 제목',summary='사용자 정정 요약',importance=5))
        b=self.claim('합성 좌석 예약 서비스의 테스트도 작성했습니다.')
        p=self.api.prepare('added')
        self.assertEqual((p['selected_claims'],p['skipped_claims']),(1,1))
        chunk=self.api.chunk(p['analysis_id'],0)
        self.assertEqual([m['id'] for m in chunk['claims']],[b['id']])
        proposal=self.proposal([b]);proposal['experience_id']=item['id']
        self.api.record(p['analysis_id'],0,[proposal])
        latest=self.api.detail(item['id'])['item']
        self.assertEqual((latest['title'],latest['summary'],latest['importance']),('사용자 제목','사용자 정정 요약',5))
        self.assertEqual(latest['claim_count'],2)
        self.assertEqual(self.store.get('memories',a['id']),before)
        self.assertEqual(self.api.prepare('unchanged')['total'],0)
        self.assertEqual(self.api.prepare('explicit-full',full=True)['selected_claims'],2)

    def test_changed_evidence_and_latest_correction_reenter_analysis(self):
        a=self.claim('합성 좌석 예약 서비스를 만들었습니다.');self.organize()
        edited=self.store.get('memories',a['id']);edited['evidence_note']='합성 추가 증빙'
        self.store.put('memories',edited)
        p=self.api.prepare('evidence-change')
        self.assertEqual(p['selected_claims'],1)
        self.api.record(p['analysis_id'],0,[self.proposal([edited])])
        corrected=self.store.save_memory(dict(kind='experience',scope='shared',content='합성 좌석 예약 서비스의 안내만 작성했습니다.',
                                             source='합성 사용자 정정',supersedes=a['id']))
        p=self.api.prepare('correction');chunk=self.api.chunk(p['analysis_id'],0)
        self.assertEqual([m['id'] for m in chunk['claims']],[corrected['id']])

    def test_review_cannot_mix_scopes_and_model_input_is_scope_isolated(self):
        public=self.claim('합성 공개 활동에서 안내 문서를 작성했습니다.')
        private=self.store.save_memory(dict(kind='experience',scope='personal',content='개인보관 비밀활동',source='합성 원문'))
        plan=self.api.prepare('scope-isolated',include_personal=True)
        chunks=[self.api.chunk(plan['analysis_id'],i) for i in range(plan['total'])]
        self.assertEqual(len(chunks),2)
        for chunk in chunks:
            scopes={m['scope'] for m in chunk['claims']}
            self.assertEqual(len(scopes),1)
            self.assertTrue(all(e['scope'] in scopes for e in chunk['experiences']))
        shared=next(c for c in chunks if c['claims'][0]['scope']=='shared')
        proposal=self.proposal([public,private],decision='review');proposal['uncertainty']='개인보관 비밀활동과 연결 확인'
        with self.assertRaisesRegex(ValueError,'개인 보관'):
            self.api.record(plan['analysis_id'],shared['index'],[proposal])
        self.assertNotIn('개인보관 비밀활동',str(self.api.context_all()))

    def test_separate_really_splits_unprotected_automatic_group(self):
        a=self.claim('합성 도서관 안내를 담당했습니다.');b=self.claim('별도 행사 안내를 담당했습니다.')
        self.organize();self.assertEqual(self.api.list()['total'],1)
        p=self.api.prepare('split-auto-group',full=True)
        self.api.record(p['analysis_id'],0,[self.proposal([a],decision='separate'),self.proposal([b],decision='separate')])
        self.assertEqual(self.api.list()['total'],2)
        self.assertEqual(sorted(e['claim_count'] for e in self.api.context_all()['items']),[1,1])

    def test_undo_organization_invalidates_both_incremental_caches(self):
        self.claim('합성 안내를 담당했습니다.');self.organize()
        event=next(e for e in self.store.list('experience_events') if e['action']=='organize')
        self.assertEqual(self.api.prepare('already-done')['total'],0)
        self.api.mutate('undo',self.api._meta()['revision'],'undo-organize',event_id=event['id'])
        pending=self.api.prepare('after-undo')
        self.assertEqual(pending['selected_claims'],1)
        self.assertEqual(pending['status'],'prepared')

    def test_known_alias_outranks_more_than_forty_generic_matches(self):
        target=self.claim('사용자 포털 운영 안내 문서를 작성했습니다.');item=self.organize()
        raw=self.store.get('representative_experiences',item['id']);raw['aliases']=['별칭 아틀라스']
        self.store.put('representative_experiences',raw)
        for i in range(42):
            claim=self.claim('API Python 협업 데이터 자동화 반복 개선 '+str(i))
            self.api.migrate()
        query='별칭 아틀라스 API Python 협업 데이터 자동화 반복 개선'
        self.assertEqual(self.api.context(query=query,limit=1)['items'][0]['id'],item['id'])
        page=self.api.context(limit=20);self.assertEqual(page['next_offset'],20)
        second=self.api.context(limit=20,offset=page['next_offset'])
        self.assertFalse({g['id'] for g in page['items']}&{g['id'] for g in second['items']})
        self.assertEqual(len(self.api.context_all()['items']),43)
        self.assertEqual(self.api.context_for_claims([target['id']])['items'][0]['id'],item['id'])
        added=self.claim('별칭 아틀라스의 API 안내 문서도 작성했습니다.')
        pending=self.api.prepare('new-generic-matches')
        chunks=[self.api.chunk(pending['analysis_id'],i) for i in range(pending['total'])]
        chunk=next(c for c in chunks if added['id'] in {m['id'] for m in c['claims']})
        self.assertTrue(any(g['id']==item['id'] for g in chunk['experiences']))

    def test_export_refreshes_after_wait_instead_of_overwriting_newer_projection(self):
        self.claim('합성 좌석 예약 서비스의 안내 문서를 작성했습니다.');item=self.organize()
        other=Store(self.store.directory,recover=False,create=False);self.addCleanup(other.close)
        newer=ExperienceCatalog(other);read=threading.Event();resume=threading.Event()
        original=self.api.detail;calls=[]
        def pause_first(*args,**kwargs):
            detail=original(*args,**kwargs);calls.append(1)
            if len(calls)==1:
                read.set()
                if not resume.wait(5): raise RuntimeError('synthetic barrier timed out')
            return detail
        with patch.object(self.api,'detail',side_effect=pause_first),ThreadPoolExecutor(1) as pool:
            future=pool.submit(self.api.export,item['id'])
            self.assertTrue(read.wait(5))
            try:
                latest=newer.mutate('update',newer._meta()['revision'],'new-title',id=item['id'],changes={'title':'최신 사용자 제목'})
            finally: resume.set()
            result=future.result(5)
        raw=Path(result['path']).read_bytes()
        self.assertFalse(result['conflict']);self.assertIn('최신 사용자 제목',raw.decode())
        self.assertEqual(result['revision'],latest['revision'])
        metadata=self.store.get('settings','experience_catalog_export:'+item['id'])
        self.assertEqual(metadata['sha256'],hashlib.sha256(raw).hexdigest())
        self.assertEqual(metadata['revision'],latest['revision'])

    def test_detail_reads_only_its_members_and_keeps_current_source_checks(self):
        selected=self.claim('합성 좌석 예약 서비스의 이용 안내를 작성했습니다.');item=self.organize()
        self.claim('관계없는 다른 활동의 기록입니다.')
        original=self.store.memory_records;seen=[]
        def validate(rows=None):
            self.assertIsNotNone(rows)
            seen.extend(r['id'] for r in rows)
            return original(rows)
        with patch.object(self.store,'list',side_effect=AssertionError('no full collection decode')),\
             patch.object(self.store,'memory_records',side_effect=validate):
            result=self.api.detail(item['id'])
        self.assertEqual(seen,[selected['id']])
        self.assertEqual([r['id'] for r in result['claims']],[selected['id']])
        self.assertEqual(result['item']['claim_count'],1)
        self.assertTrue(result['history'])

    def test_detail_keeps_one_snapshot_during_another_connection_update(self):
        self.claim('합성 좌석 예약 서비스의 이용 안내를 작성했습니다.');item=self.organize()
        revision=self.api._meta()['revision']
        other=Store(self.store.directory,recover=False,create=False);self.addCleanup(other.close)
        newer=ExperienceCatalog(other);original=self.store.get;changed=[]
        def update_after_first_read(kind,identifier):
            value=original(kind,identifier)
            if kind=='representative_experiences' and identifier==item['id'] and not changed:
                changed.append(True)
                newer.mutate('update',revision,'concurrent-new-title',id=item['id'],
                             changes=dict(title='새 제목',importance=5))
            return value
        with patch.object(self.store,'get',side_effect=update_after_first_read):
            result=self.api.detail(item['id'])
        self.assertEqual(result['revision'],revision)
        self.assertEqual((result['item']['title'],result['item']['importance']),(item['title'],item['importance']))
        self.assertFalse(self.store.db.in_transaction)
        current=self.api.detail(item['id'])
        self.assertGreater(current['revision'],revision)
        self.assertEqual((current['item']['title'],current['item']['importance']),('새 제목',5))

    def test_detail_reuses_outer_transaction_and_cleans_up_interrupted_read(self):
        self.claim('합성 안내 문서를 작성했습니다.');item=self.organize()
        with self.store.write_transaction():
            self.api.detail(item['id'])
            self.assertTrue(self.store.db.in_transaction)
        with patch.object(self.api,'_detail',side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            self.api.detail(item['id'])
        self.assertFalse(self.store.db.in_transaction)


if __name__=='__main__': unittest.main()
