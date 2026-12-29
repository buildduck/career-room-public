"""Durable import → claims → representative experiences → keywords → jobs.

HTTP owns one sequential runner. Native Codex follows advance() work contracts;
this module never starts a nested model from MCP. Polling has no side effects.
"""
import hashlib
import json
import uuid

from career_experiences import CareerExperiences, _eligible
from career_keywords import CareerKeywords
from career_discovery import CareerDiscovery, SearchChanged
from career_fit import CareerFit
from experience_catalog import ExperienceCatalog
from interviews import ConflictError
from store import now

KEY = 'career_material_pipeline'
ACTIVE = ('queued', 'running', 'prepared', 'waiting')


class CareerPipeline:
    def __init__(self, store):
        self.store = store

    def _row(self):
        try: return self.store.get('settings', KEY)
        except KeyError: return {}

    def status(self):
        row = self._row()
        if not row: return None
        fields = ('status','phase','generation','keyword_revision','added_keywords','skipped_keywords',
                  'found_count','error','note','updated_at','analysis_id','discovery_id','fit_counts',
                  'catalog_analysis_id','catalog_revision','organize')
        return {k:row[k] for k in fields if k in row}

    def _save(self, **fields):
        row = self._row()
        row.update(fields, updated_at=now())
        self.store.put('settings', row)
        return row

    def enqueue(self, document_ids=None, native=False, retry=False):
        ExperienceCatalog(self.store).migrate()
        with self.store.write_transaction():
            if document_ids is None:
                document_ids = [r[0] for r in self.store.db.execute("SELECT id FROM records WHERE kind='career_documents' AND json_extract(data,'$.scope')='shared'")]
                # Explicit retry preserves selected private documents only.
                document_ids += self._row().get('document_ids', [])
            if not isinstance(document_ids, list) or not all(isinstance(x,str) for x in document_ids):
                raise ValueError('자료 ID 목록을 확인해 주세요.')
            docs = []
            for identifier in dict.fromkeys(document_ids):
                doc = self.store.get('career_documents', identifier)
                if _eligible(doc): docs.append(doc)
            if not docs: return self.status(), False
            incoming = {d['id']:hashlib.sha256(json.dumps([d.get('sha256'), d['text'], d['scope']],ensure_ascii=False).encode()).hexdigest() for d in docs}
            row = self._row()
            tracked = row.get('documents',{})
            active = {}
            for identifier, fingerprint in tracked.items():
                try: document = self.store.get('career_documents',identifier)
                except KeyError: continue
                if _eligible(document): active[identifier] = fingerprint
            # A duplicate can retire another tracked source without changing
            # the returned document. Detect that removal before the retry gate.
            changed = active != tracked or any(active.get(k) != v for k,v in incoming.items())
            if row and not changed and ((row['status'] in ('queued','running') or row['status']=='prepared' and native) or not retry):
                return self.status(), False
            busy = row.get('status') in ('queued','running')
            documents = dict(active if row.get('status') in ACTIVE else {})
            documents.update(incoming)
            generation = row.get('generation',0)+1
            owner = row.get('owner') if busy else None
            organized = {k:row[k] for k in ('catalog_request_id','catalog_analysis_id','catalog_revision','organize') if k in row}
            if changed: organized={}
            row = dict(id=KEY, generation=generation, status=row['status'] if busy else 'prepared' if native else 'queued',
                       phase='experiences', documents=documents, document_ids=list(documents), owner=owner,
                       native=row.get('native',False) if busy else native, error='', note='',
                       updated_at=now(), **organized)
            self.store.put('settings',row)
            # Durable per-document receipts are visible immediately, before scheduling.
            self._prepare_experiences(row, native=row['native'])
            return self.status(), not busy and not native

    def _prepare_experiences(self, row, native):
        domain = CareerExperiences(self.store)
        prepared = []
        for start in range(0,len(row['document_ids']),200):
            prepared.extend(domain.prepare(row['document_ids'][start:start+200],native=native)['prepared_ids'])
        return prepared

    def _experience_jobs(self, row):
        ids = set(row['document_ids'])
        # status() validates source version, scope and eligibility.
        return [j for j in CareerExperiences(self.store).status()['jobs'] if j['document_id'] in ids]

    def fail(self, error, generation=None):
        with self.store.write_transaction():
            row = self._row()
            if not row or (generation is not None and row['generation'] != generation): return
            self._save(status='error',error=str(error)[:1500],owner=None)

    def recover(self):
        if self._row().get('status') in ('queued','running'):
            self.fail('앱이 종료돼 연결 작업이 멈췄어요. 원문·경험·기존 선택은 보존했어요. 이어서 다시 실행해 주세요.')

    def _check(self, generation):
        row = self._row()
        if row.get('generation') != generation:
            raise ConflictError('새 자료가 추가됐어요. 최신 연결 상태를 확인해 주세요.', current_state=self.status())
        return row

    def _keyword_begin(self, generation, native):
        # Native=True prevents an unrelated manual analysis from being adopted.
        result,_ = CareerKeywords(self.store).begin('pipeline-keywords-'+str(generation)+'-'+uuid.uuid4().hex, native=True)
        if not native and result['status']=='prepared':
            self.store.update('settings','career_keyword_analysis:'+result['analysis_id'],status='queued')
        self._save(phase='keywords',analysis_id=result['analysis_id'])
        return CareerKeywords(self.store).analysis(result['analysis_id'])

    def _organize_begin(self, generation):
        catalog = ExperienceCatalog(self.store)
        fresh = 'pipeline-organize-'+str(generation)
        with self.store.write_transaction():
            row = self._check(generation)
            request_id = row.get('catalog_request_id',fresh)
            try: result = catalog.prepare(request_id, include_personal=False)
            except ConflictError: result = None
            # A request replay can still name unfinished work from before a
            # manual edit. Refresh the receipt once; prepare's fingerprints
            # retain completed claims, while a finished analysis stays reusable.
            if (result is None or result['status']=='error'
                    or result['status']!='ready' and result['revision']!=catalog._meta()['revision']):
                request_id = fresh+'-'+uuid.uuid4().hex
                result = catalog.prepare(request_id,include_personal=False)
            self._save(phase='organize', catalog_analysis_id=result['analysis_id'],
                       catalog_request_id=request_id,catalog_revision=result.get('revision'),
                       organize={k:result[k] for k in ('analysis_id','status','revision','total','completed_indices','error') if k in result})
        return result

    def _merge_and_discover(self, generation, native):
        # Serialize with user edits, new imports and simultaneous native advances.
        with self.store.write_transaction():
            row = self._check(generation)
            merged = CareerKeywords(self.store).merge(row['analysis_id'],'pipeline-merge-'+row['analysis_id'])
            self._save(keyword_revision=merged['revision'],added_keywords=merged['added'],skipped_keywords=merged['skipped'])
            if not any(i['priority']!='excluded' for i in merged['items']):
                self._save(status='ready',phase='done',found_count=0,owner=None,
                    note='분석은 끝났지만 사용할 키워드가 없어 공고 검색은 생략했어요. 기존 제외·삭제 선택은 유지했어요.')
                return None
            return self._prepare_search(generation,native)

    def _prepare_search(self, generation, native):
        with self.store.write_transaction():
            row=self._check(generation)
            if not CareerFit(self.store).get().get('confirmed'):
                self._save(status='waiting',phase='preferences',owner=None,error='',
                    note='경험·키워드를 정리했어요. 처음 한 번 경력·희망 직무·지역을 확인하면 공고 추천으로 이어져요.')
                return None
            saved=CareerKeywords(self.store).get()
            if not any(i['priority']!='excluded' for i in saved['items']):
                self._save(status='ready',phase='done',owner=None,found_count=0,error='',
                    note='경험·키워드 정리를 마쳤어요. 사용할 키워드가 없어 공고 검색은 생략했어요.')
                return None
            discovery,_=CareerDiscovery(self.store).begin('pipeline-jobs-'+uuid.uuid4().hex,saved['revision'],native=True,attach=False)
            did=discovery['discovery_id']
            self.store.update('settings','career_job_discovery:'+did,pipeline_generation=generation,
                              status='prepared' if native else 'queued')
            self._save(phase='jobs',discovery_id=did,keyword_revision=saved['revision'],error='')
            return did

    def resume_search(self, native=False):
        """A confirmed preference/keyword edit resumes only search, never analysis."""
        with self.store.write_transaction():
            row=self._row()
            if not row or row.get('phase') not in ('preferences','jobs','done'): return self.status(),False
            if row.get('status') in ('queued','running'): return self.status(),False
            if row.get('status')=='ready' and row.get('discovery_id'):
                if not CareerDiscovery(self.store).status(row['discovery_id'])['stale']:return self.status(),False
            did=self._prepare_search(row['generation'],native)
            if did is None: return self.status(),False
            self._save(status='prepared' if native else 'queued',owner=None,
                       note='저장한 최신 조건으로 공고를 찾고 있어요.')
            return self.status(),not native

    def attach_discovery(self, discovery_id, native):
        """Explicit search retries share onboarding progress, including legacy failures."""
        row=self._row()
        if row and row.get('phase') in ('preferences','jobs','done') and row.get('status') not in ('queued','running'):
            self.store.update('settings','career_job_discovery:'+discovery_id,pipeline_generation=row['generation'])
            self._save(status='prepared' if native else 'queued',phase='jobs',discovery_id=discovery_id,
                       owner=None,error='',note='저장한 조건으로 공고를 찾고 있어요.')

    def _finish(self, generation):
        with self.store.write_transaction():
            row=self._check(generation)
            discovery=CareerDiscovery(self.store).status(row['discovery_id'])
            if discovery['status']!='ready': raise ValueError(discovery.get('error') or '공고 탐색을 마쳐 주세요.')
            if discovery['stale']: raise ConflictError('추천 조건이 변경됐어요. 기존 결과를 보존했어요. 최신 조건으로 다시 실행해 주세요.')
            self._save(status='ready',phase='done',owner=None,found_count=discovery['found_count'],
                       error='',fit_counts=discovery.get('fit_counts'),
                       note='경험·키워드 정리와 공개 공고 탐색을 마쳤어요.' if discovery['found_count'] else
                            '경험·키워드 정리는 완료했지만 확인 가능한 추천 공고가 없어요. 경력·희망 조건을 임의로 넓히지 않았어요.')
            return self.status()

    def run(self, bridge_factory, stop_event=None):
        ExperienceCatalog(self.store).migrate()
        owner=uuid.uuid4().hex
        with self.store.write_transaction():
            row=self._row()
            if row.get('status')!='queued': return self.status()
            self._save(status='running',owner=owner,native=False)
        replacements=0
        while True:
            row=self._row();generation=row['generation']
            try:
                if stop_event and stop_event.is_set(): raise RuntimeError('앱 종료로 작업이 중단됐어요.')
                if row.get('owner')!=owner: return self.status()
                if row['phase']=='experiences':
                    self._prepare_experiences(row,native=False)
                    jobs=[j['id'] for j in self._experience_jobs(row) if j['status']=='queued']
                    if jobs: CareerExperiences(self.store).run(jobs,bridge_factory(),stop_event)
                    if self._row()['generation']!=generation: continue
                    unfinished=[j for j in self._experience_jobs(row) if j['status']!='done']
                    if unfinished: raise RuntimeError(unfinished[0].get('error') or '경험 정리가 아직 끝나지 않았어요.')
                    with self.store.write_transaction():
                        self._check(generation)
                        self._save(phase='organize')
                    row=self._row()
                if row['phase']=='organize':
                    organized=self._organize_begin(generation)
                    if organized['status']!='ready':
                        organized=ExperienceCatalog(self.store).run(organized['analysis_id'],bridge_factory,stop_event)
                    if self._row()['generation']!=generation: continue
                    if organized['status']!='ready':
                        raise RuntimeError(organized.get('error') or '대표경험 정리가 아직 끝나지 않았어요.')
                    with self.store.write_transaction():
                        self._check(generation)
                        self._save(organize={k:organized[k] for k in ('analysis_id','status','revision','total','completed_indices','error') if k in organized},
                                   catalog_revision=organized.get('revision'))
                        self._keyword_begin(generation,native=False)
                    row=self._row()
                if row['phase']=='keywords':
                    aid=row['analysis_id'];analysis=CareerKeywords(self.store).analysis(aid)
                    if analysis['status']!='ready': CareerKeywords(self.store).run_analysis(aid,lambda _:bridge_factory(),stop_event)
                    if self._row()['generation']!=generation: continue
                    if self._merge_and_discover(generation,native=False) is None: return self.status()
                row=self._row();did=row['discovery_id']
                CareerDiscovery(self.store).run(did,bridge_factory(),stop_event)
                return self._finish(generation)
            except SearchChanged:
                if stop_event and stop_event.is_set():
                    self.fail('앱 종료로 작업이 중단됐어요.',generation);return self.status()
                if self._row().get('generation')!=generation: continue
                replacements+=1
                if replacements>3:
                    self._save(status='waiting',phase='jobs',owner=None,error='',
                        note='조건이 여러 번 바뀌어 검색을 잠시 멈췄어요. 편집을 마치면 공고 찾기를 눌러 이어가세요.')
                    return self.status()
                if self._prepare_search(generation,native=False) is None: return self.status()
                self._save(note='조건이 바뀌어 최신 저장본으로 공고 검색만 이어가고 있어요.')
            except Exception as exc:
                # New imports are coalesced, never overwritten by an old failure.
                if self._row().get('generation')!=generation and not (stop_event and stop_event.is_set()): continue
                self.fail(exc,generation)
                raise

    def advance(self, generation):
        """Return the next native work contract; no model/process/server required."""
        ExperienceCatalog(self.store).migrate()
        with self.store.write_transaction():
            row=self._check(generation)
            if row['status'] in ('queued','running'):
                return dict(pipeline=self.status(),next_step='앱에서 같은 연결 작업을 진행 중이에요. 중복 분석하지 말고 상태를 확인하세요.')
            if row['status']=='error': raise ValueError('중단된 작업입니다. prepare로 명시적으로 재시도해 주세요.')
            if row['status']=='ready': return dict(pipeline=self.status(),next_step='완료. 원문·경험·키워드·공고를 조회하세요.')
            if row['phase']=='preferences':
                if not CareerFit(self.store).get().get('confirmed'):
                    return dict(pipeline=self.status(),tool='career_discover',arguments=dict(action='preferences'),
                        next_step='처음 한 번 실제 직무 경력·희망 직무·지역을 사용자에게 확인하고 career_discover save_preferences로 저장한 뒤 같은 generation으로 advance하세요. 기존 자료를 자동 확정하지 마세요.')
                self._save(status='prepared')
                if self._prepare_search(generation,native=True) is None:return dict(pipeline=self.status())
                row=self._row()
            if row['phase']=='experiences':
                prepared=self._prepare_experiences(row,native=True)
                if prepared or any(j['status']!='done' for j in self._experience_jobs(row)):
                    return dict(pipeline=self.status(),tool='career_experiences',arguments=dict(action='prepare',document_ids=row['document_ids'][:200]),
                        job_ids=prepared,next_step='각 job_id의 모든 chunk를 현재 Codex가 읽고 record한 뒤 같은 generation으로 career_pipeline advance를 호출하세요. 별도 모델은 실행하지 않습니다.')
                self._save(phase='organize')
                row=self._row()
            if row['phase']=='organize':
                organized=self._organize_begin(generation)
                if organized['status']!='ready':
                    if organized['status']=='error': raise ValueError(organized.get('error') or '대표경험 정리를 다시 시작해 주세요.')
                    return dict(pipeline=self.status(),tool='career_experience_catalog',analysis=organized,
                        arguments=dict(action='chunk',analysis_id=organized['analysis_id'],
                            index=next((i for i in range(organized['total']) if i not in organized.get('completed_indices',[])),0)),
                        next_step='completed_indices를 제외한 모든 chunk의 claims·experiences를 현재 Codex가 비교하고 groups를 record하세요. 없는 사실·요약을 만들지 말고 모든 조각을 마친 뒤 같은 generation으로 advance하세요. 별도 모델은 실행하지 않습니다.')
                self._keyword_begin(generation,native=True)
                row=self._row()
            if row['phase']=='keywords':
                analysis=CareerKeywords(self.store).analysis(row['analysis_id'])
                if analysis['status']!='ready':
                    if analysis['status']=='error': raise ValueError(analysis['error'])
                    return dict(pipeline=self.status(),tool='career_keywords',analysis=analysis,
                        next_step='analysis_id의 모든 chunk를 읽고 현재 Codex가 의미 분석해 record하세요. 이후 advance를 호출하면 기존 선택을 보존하며 새 키워드를 보통으로 추가합니다.')
                if self._merge_and_discover(generation,native=True) is None:
                    return self.advance(generation) if self._row().get('phase')=='preferences' else dict(pipeline=self.status())
                row=self._row()
            if row['phase']=='jobs':
                discovery=CareerDiscovery(self.store).status(row['discovery_id'])
                if discovery['stale']:
                    if self._prepare_search(generation,native=True) is None:return dict(pipeline=self.status())
                    row=self._row();discovery=CareerDiscovery(self.store).status(row['discovery_id'])
                if discovery['status']=='ready': return dict(pipeline=self._finish(generation))
                if discovery['status']=='error': raise ValueError(discovery['error'])
                from career_discovery import INSTRUCTIONS, RESULT_SCHEMA
                source=CareerDiscovery(self.store)._row(row['discovery_id'])
                context=dict(discovery,instructions=INSTRUCTIONS,output_schema=RESULT_SCHEMA,
                    search_context=CareerDiscovery.search_context(source))
                return dict(pipeline=self.status(),tool='career_discover',discovery=context,
                    next_step='현재 Codex가 공개 검색과 개별 공고 읽기를 수행하고 record한 뒤 advance로 완료를 확인하세요. 검색에 이력서 원문이나 개인 연락처를 보내지 마세요.')

    def call(self, action='status', **args):
        if action=='status' and not args:return dict(pipeline=self.status())
        if action=='prepare' and set(args)<= {'document_ids'}:
            state,_=self.enqueue(native=True,retry=True,**args)
            if state is None:return dict(pipeline=None)
            args=dict(generation=state['generation']);action='advance'
        if action=='advance' and set(args)=={'generation'} and type(args['generation']) is int:
            try:return self.advance(**args)
            except Exception as exc:
                self.fail(exc,args['generation'])
                raise
        raise ValueError('연결 작업과 입력을 확인해 주세요.')
