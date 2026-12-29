"""Native Codex tools. No model calls, web server dependency or raw SQLite instructions."""
from pathlib import Path
import copy
import hashlib
import json
import os
import re
from forms import parse_questions, count, check_answer, strip_length_annotations
from interviews import (Interviews, ConflictError, build_evidence_catalog, chunk_text,
                        validate_source_refs, validate_plan_response, INTERVIEW_PLAN_SCHEMA,
                        render_plan_markdown, validate_schema, COMPANY_RESEARCH_SCHEMA, is_safe_url)
from sources import fetch_jobs, match_job, safe_url
from store import now, uid
from reader_review import ReaderReviews, summary as reader_summary, render_review
from career_keywords import CareerKeywords
from experience_catalog import ExperienceCatalog
from experience_usage import ExperienceUsage, NOTE as EXPERIENCE_USAGE_NOTE
from writing import Writing, WORKFLOW_INSTRUCTIONS, question_limit, _source_basis, _job_basis, _quotes_overlap, _question_text

EXPERIENCE_SELECTION_INSTRUCTIONS = ('대표경험은 선택된 공유 진술의 정리이며 독립 증빙이 아닙니다. '
    '문항·직무 관련성, 실제 자격·적용 시점·최신 정정과 본인 역할을 먼저 확인하고, 적합한 경험 사이에서만 사용자 중요도를 반영하세요. '
    '중요도는 선호이며 사실의 진위·숙련도·성과 크기·경력 연차로 환산하지 마세요. 미설정과 사용자 지정을 구분하세요. '
    '사용한 대표경험 ID와 선택 이유, 원문 근거를 작성 판단에 짧게 설명하세요. 라벨은 가능성 제안이며 자격 보유 증명이 아닙니다. '
    '개인 보관 원문·경험은 가져오지 말고, 과거 제출본은 당시 버전 그대로 유지하세요.')
EXPERIENCE_CONTEXT_LIMIT = 20


def text(value, name, maximum=200000, required=False):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ValueError(f'{name}: expected text, at most {maximum} characters')
    return value


def identifier(value, name):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{32}', value):
        raise ValueError(f'{name}: invalid ID')
    return value


def public_application(row):
    return {k: row.get(k) for k in ('id','company','title','revision','pipeline','status','updated_at','hidden','interview_plan_id','reader_review','writing_quality')}


def answer_blocks(answers):
    """Deterministic Codex display; explanatory text never enters copyable bodies."""
    blocks=[]
    for answer in answers:
        body=answer['text']
        fence='`'*max(3,max((len(run) for run in re.findall(r'`+',body)),default=0)+1)
        counts=count(body)
        blocks.append(f"### 문항 {answer['number']} · {answer['question']}\n\n{fence}text\n{body}\n{fence}\n\n공백 포함 {counts['with_spaces']}자 · 공백 제외 {counts['without_spaces']}자")
    return '\n\n'.join(blocks)

class Career:
    def __init__(self, store):
        self.store = store
        self.domain = Interviews(store)

    def call(self, name, args):
        if not isinstance(args, dict):
            raise ValueError('Tool arguments must be an object')
        methods = {'career_list': self.list, 'career_context': self.context,
                   'career_evidence_chunk': self.evidence_chunk, 'career_evidence_index': self.evidence_index,
                   'career_source_classify': self.source_classify, 'career_research_save': self.research_save,
                   'career_refresh': self.refresh, 'career_job_save': self.job_save,
                   'career_application_save': self.application_save, 'career_application_status': self.application_status,
                   'career_submitted_version': self.submitted_version,
                   'career_reader_review': self.reader_review,
                   'career_writing_plan': self.writing_plan,
                   'career_content_review': self.content_review,
                   'career_writing_feedback': self.writing_feedback,
                   'career_interview_prepare': self.interview_prepare, 'career_interview_save': self.interview_save,
                   'career_practice': self.practice, 'career_confirm_experience': self.confirm_experience}
        if name not in methods: raise ValueError('Unknown career tool')
        return methods[name](**args)

    def reader_review(self, **args):
        return ReaderReviews(self.store, self.domain).call(**args)

    def writing_plan(self, **args):
        return Writing(self.store, self).call_plan(**args)

    def content_review(self, **args):
        return Writing(self.store, self).call_review(**args)

    def writing_feedback(self, **args):
        return Writing(self.store, self).call_feedback(**args)

    def list(self, kind='applications'):
        if kind not in ('jobs','applications','sources'): raise ValueError('Invalid collection')
        rows = self.store.list(kind)
        if kind == 'applications':
            writing=Writing(self.store,self)
            return {'items':[dict(public_application(r),writing_quality=writing.summary(r)) for r in rows if not r.get('hidden')]}
        if kind == 'jobs':
            from career_fit import signature, decorate, recommendation_rank
            keywords = CareerKeywords(self.store).get()
            criteria_signature = signature(self.store)
            profile = self.store.profile()
            rows = [dict(r,recommendation=decorate(r.get('recommendation'),keywords['revision'],criteria_signature)) for r in rows]
            rows.sort(key=lambda r:(recommendation_rank(r.get('recommendation')),
                (r.get('recommendation') or {}).get('search_created_at',''),
                -(r.get('recommendation') or {}).get('rank',0),match_job(profile,r,keywords)['_rank']),reverse=True)
            return {'items':[dict({k:r.get(k) for k in ('id','company','title','location','url','deadline','recommendation')},
                                  match=match_job(profile,r,keywords)) for r in rows if r.get('active',True)],
                    'keyword_preferences':keywords,
                    'note':'recommendation은 실제 직무 경력·희망 직무·지역과 선택 키워드를 함께 고려한 추천입니다. eligibility는 확인한 기본 조건의 비교이며 모든 자격·합격 가능성 검증은 아닙니다. stale 결과와 이전 조건 미검토 공고는 다시 확인하세요.'}
        return {'items':rows}

    def _begin(self, db, operation, request_id, payload):
        return self.domain._check_idempotent(db, operation, request_id, payload)

    def _save_receipt(self, db, operation, request_id, digest, receipt):
        self.domain._record_mutation(db, operation, request_id, digest, receipt)
        return receipt

    def _context(self, context_id, db=None):
        identifier(context_id, 'context_id')
        return self.domain._get_raw(db,'career_contexts',context_id) if db is not None else self.store.get('career_contexts',context_id)

    def _check_context(self, ctx, job_id, require_read=True, check_all_sources=True):
        if ctx['job_snapshot']['id'] != job_id: raise ValueError('다른 회사의 자료 묶음을 사용할 수 없습니다.')
        # Use the same recruitment facts as writing freshness. Ranking and
        # refresh timestamps can change while an answer is being written.
        if self.domain._canonical_hash(_job_basis(self.store.get('jobs',job_id))) != self.domain._canonical_hash(_job_basis(ctx['job_snapshot'])):
            raise ConflictError('공고가 변경됐습니다. 최신 자료 묶음을 조회해 주세요.')
        current = self.store.profile()
        if not check_all_sources:
            # Selection preferences and unrelated additions do not change a
            # reviewed answer. Its actual sources are checked separately below
            # and by the per-question writing review.
            fields = ('role', 'preferences', 'status', 'dealbreakers')
            safe = ExperienceUsage(self.store).profile(current)
            if any(safe.get(k, '') != ctx['profile_snapshot'].get(k, '') for k in fields):
                raise ConflictError('작성에 사용하는 직무·기본 조건이 변경됐습니다. 최신 자료 묶음을 조회해 주세요.')
            return
        if current.get('revision') != ctx.get('profile_revision'):
            raise ConflictError('기본 정보가 정정됐습니다. 최신 자료 묶음을 조회해 주세요.')
        signature = self.domain._canonical_hash(sorted(self.store.active_memories(True),key=lambda r:r['id']))
        if signature != ctx.get('memory_signature'):
            raise ConflictError('공유 기억이 정정됐습니다. 최신 자료 묶음을 조회해 주세요.')
        documents = sorted((r for r in self.store.list('career_documents')
                            if r.get('scope') == 'shared' and r.get('status') == 'active'), key=lambda r:r['id'])
        if self.domain._canonical_hash(documents) != ctx.get('documents_signature'):
            raise ConflictError('공유 취업 자료가 변경됐습니다. 최신 자료 묶음을 조회해 주세요.')
        if ExperienceCatalog(self.store).signature(include_personal=False) != ctx.get('experience_catalog_signature'):
            raise ConflictError('대표경험이나 중요도가 변경됐습니다. 최신 자료 묶음을 조회해 주세요.')
        if require_read:
            self._check_evidence_chunks(ctx, ctx['evidence_catalog'])

    def _check_selected_evidence(self, ctx, refs, writer=None):
        """Revalidate selected originals, not every record in the archive.

        Full selected source text and its permission/provenance still matter:
        an unchanged quote alone cannot hide a correction elsewhere in that
        original. No historical context or source is rewritten here.
        """
        if not refs:
            return
        writer = writer if writer is not None else Writing(self.store, self)
        basis = writer._current_basis()
        usage = basis['usage']
        for ref in refs:
            ev = ctx['evidence_catalog'][ref['evidence_id']]
            source = ev.get('source_type')
            fresh = True
            if source == 'memory':
                current = usage.allowed.get(ev.get('memory_id'), {})
                fresh = (current.get('content') or current.get('source_quote')) == ev['text']
                if 'linked_document_sources' in ev:
                    fresh &= self._memory_sources(current, basis['documents'], usage, ctx['company']) == ev['linked_document_sources']
            elif source == 'user_document':
                original = basis['documents'].get(ev.get('document_id'), {})
                current = usage.document(original)
                fresh = bool(current)
                if current:
                    fresh &= all(current.get(k, default) == ev.get(other, default) for k, other, default in (
                        ('text', 'text', ''), ('sha256', 'sha256', ''),
                        ('source', 'source', {}), ('source_type', 'origin_type', 'user_document')))
                    fresh &= _source_basis(current.get('writing_source')) == _source_basis(ev.get('provenance'))
                    declaration = current.get('writing_source')
                    if declaration:
                        fresh &= declaration.get('content_hash') == hashlib.sha256(original.get('text', '').encode()).hexdigest()
                        fresh &= bool(declaration.get('basis_quote', '').strip()) and declaration.get('basis_quote', '') in current.get('text', '')
                for memory in ctx.get('memories_snapshot', []):
                    quotes = list(usage._quotes(memory, ev.get('document_id')))
                    if memory.get('content') == ev['text']:
                        quotes.append(memory['content'])
                    if any(_quotes_overlap(ev['text'], ref['quote'], quote) for quote in quotes):
                        previous = usage.allowed.get(memory['id'])
                        fresh &= bool(previous and previous.get('content') == memory.get('content'))
                fresh &= writer._fresh_document_corrections(ctx, ev, ref['quote'], basis)
            elif source in ('profile', 'resume'):
                field = ev.get('source_locator', '').partition(':')[2]
                fresh = usage.safe_text(basis['profile'].get(field, '')) == ev['text']
            if not fresh:
                raise ConflictError('선택한 원문 근거나 연결된 정정·사용 범위가 변경됐습니다. 최신 자료를 확인해 주세요.')

    @staticmethod
    def _check_evidence_chunks(ctx, evidence_ids):
        for eid in set(evidence_ids):
            evidence = ctx['evidence_catalog'][eid]
            if (evidence.get('fact_usage') is not False and len(evidence['text']) > 24000 and
                    set(range(len(chunk_text(evidence['text'])))) - set(ctx.get('read_chunks', {}).get(eid, []))):
                raise ValueError('선택한 긴 근거에 미조회 조각이 있습니다. career_evidence_chunk로 해당 자료의 모든 조각을 확인하세요.')

    @staticmethod
    def _memory_sources(memory, documents, usage, company):
        """A derived memory keeps its originals' purpose, never their raw text."""
        ids = {memory.get('source_document_id')}
        ids.update(e.get('document_id') for e in memory.get('evidence', []))
        result = []
        for did in sorted(i for i in ids if i):
            row = documents.get(did, {})
            safe = usage.document(row)
            declaration = row.get('writing_source') or {}
            quote = declaration.get('basis_quote', '')
            valid = bool(safe and quote.strip() and quote in safe.get('text', '') and
                declaration.get('content_hash') == hashlib.sha256(row.get('text', '').encode()).hexdigest() and
                not usage.contains_excluded(json.dumps(declaration, ensure_ascii=False)))
            purpose = declaration.get('purpose') if valid else 'unclassified'
            result.append(dict(document_id=did, source_purpose=purpose,
                kind=declaration.get('kind') if valid else 'unverified',
                issuer=declaration.get('issuer', '') if valid else '',
                company=declaration.get('company', '') if valid else '',
                content_hash=hashlib.sha256(row.get('text', '').encode()).hexdigest() if safe else '',
                available=bool(safe),
                company_mismatch=bool(purpose == 'company' and re.sub(r'\s+', '', declaration.get('company', '')).casefold() != re.sub(r'\s+', '', company).casefold())))
        return result

    @classmethod
    def _inherit_memory_sources(cls, ev, memory, documents, usage, company):
        linked = cls._memory_sources(memory, documents, usage, company)
        if linked:
            ev['linked_document_sources'] = linked
            purposes = {d['source_purpose'] for d in linked}
            ev['source_purpose'] = ('company' if 'company' in purposes else
                                    'personal' if purposes == {'personal'} else 'unclassified')
            ev['company_mismatch'] = any(d['company_mismatch'] for d in linked)
        return ev

    def context(self, job_id='', application_id='', query=''):
        text(query,'query',10000)
        experiences = ExperienceCatalog(self.store)
        experiences.migrate()
        experience_signature = experiences.signature(include_personal=False)
        app = None
        if application_id:
            identifier(application_id,'application_id');app=self.store.get('applications',application_id);job_id=app['job_id']
        identifier(job_id,'job_id')
        job=self.store.get('jobs',job_id)
        basis=self.domain.draft_basis_snapshot(application_id) if app else {}
        context_id=uid()
        profile=self.store.profile()
        usage=ExperienceUsage(self.store)
        # Only career-shared memory; personal memory is never silently copied into the context.
        memories=self.store.active_memories(True)
        plan=dict(basis,id=context_id,job_snapshot=job,profile_snapshot=usage.profile(profile),memories_snapshot=usage.memories,
                  created_at=now(),company=job.get('company',''),title=job.get('title',''))
        catalog=build_evidence_catalog(plan)
        documents = sorted((r for r in self.store.list('career_documents')
                            if r.get('scope') == 'shared' and r.get('status') == 'active'), key=lambda r:r['id'])
        def add_reference(prefix, body, kind, source_type, locator, **extra):
            if not isinstance(body, str) or not body.strip():
                return
            digest = hashlib.sha256((context_id + ':' + locator + ':' + body).encode()).hexdigest()[:12]
            eid = f'ev_{prefix}_{digest}'
            catalog[eid] = dict(id=eid, text=body, kind=kind, source_type=source_type,
                                source_locator=locator, created_at=plan['created_at'], **extra)
            return eid
        for row in documents:
            safe=usage.document(row)
            if safe is None: continue
            provenance = row.get('writing_source')
            valid = bool(provenance and provenance.get('content_hash') == hashlib.sha256(row.get('text', '').encode()).hexdigest()
                         and provenance.get('basis_quote') in safe.get('text', '')
                         and not usage.contains_excluded(json.dumps(provenance, ensure_ascii=False)))
            purpose = provenance['purpose'] if valid else 'unclassified'
            kind = provenance['kind'] if valid and purpose == 'company' else 'user_document'
            company_mismatch = purpose == 'company' and re.sub(r'\s+', '', provenance['company']).casefold() != re.sub(r'\s+', '', job.get('company', '')).casefold()
            add_reference('doc', safe.get('text'), kind, 'user_document', f"document:{row['id']}",
                          source_purpose=purpose, provenance=provenance if valid else None, company_mismatch=company_mismatch,
                          document_id=row['id'], source=row.get('source', {}), sha256=row.get('sha256', ''),
                          origin_type=row.get('source_type', 'user_document'),
                          **{k:safe[k] for k in ('usage_restricted','usage_allowed_spans','usage_note') if k in safe},
                          limitations=row.get('limitations') or '취업용 참고자료 원문입니다. 본인 사실·성과로 자동 확정하지 말고 출처와 역할을 검토하세요.')
        documents_by_id = {row['id']:row for row in documents}
        for ev in catalog.values():
            if ev.get('source_type') == 'memory':
                self._inherit_memory_sources(ev, usage.allowed.get(ev.get('memory_id'), {}), documents_by_id, usage, job.get('company', ''))
        for field in ('status', 'dealbreakers', 'culture', 'energizing', 'draining'):
            add_reference(f'profile_{field}', usage.safe_text(profile.get(field)), 'user_claim', 'profile', f'profile:{field}',
                          limitations='사용자가 입력한 취업 조건·업무 선호입니다. 적용 시점과 최신 정정을 확인하세요.')
        all_experiences = usage.context_all(
            query=query or ' '.join(str(job.get(k,'')) for k in ('title','description')))
        representative = dict(all_experiences,items=all_experiences['items'][:EXPERIENCE_CONTEXT_LIMIT],
            offset=0,limit=EXPERIENCE_CONTEXT_LIMIT,
            next_offset=EXPERIENCE_CONTEXT_LIMIT if all_experiences['total']>EXPERIENCE_CONTEXT_LIMIT else None)
        if representative['next_offset'] is not None:
            relations = [{k:item.get(k) for k in ('id','title','claim_ids','document_ids','importance','importance_source')}
                         | {'labels':[{k:label.get(k) for k in ('term','category','claim_ids')}
                                      for label in item.get('labels',[])]}
                         for item in all_experiences['items']]
            body=json.dumps(relations,ensure_ascii=False,separators=(',',':'))
            eid=add_reference('experience_index',body,'experience_preferences','experience_catalog_index',
                'experience_index:shared',fact_usage=False,limitations='전체 경험의 관계·선호 조회용이며 사실 증빙이 아닙니다.')
            representative['relation_index']=dict(evidence_id=eid,total=len(relations),
                length=len(body),chunk_count=len(chunk_text(body)),
                instructions='career_evidence_chunk로 전체 관계·중요도·라벨을 조회하세요. 상세 경험은 같은 query와 next_offset으로 career_experience_catalog context를 조회하세요. 색인은 사실 근거로 인용하지 마세요.')
        for item in representative['items']:
            refs = [eid for eid, ev in catalog.items() if ev.get('memory_id') in item.get('claim_ids',[])
                    or ev.get('document_id') in item.get('document_ids',[])]
            add_reference('experience', item.get('summary',''), 'experience_summary', 'experience_catalog',
                          'experience:'+item['id'], experience_id=item['id'],
                          claim_ids=item.get('claim_ids',[]), document_ids=item.get('document_ids',[]),
                          importance=item.get('importance'), importance_source=item.get('importance_source'),
                          labels=item.get('labels',[]), facets=item.get('facets',{}), source_evidence_ids=refs,
                          limitations=EXPERIENCE_SELECTION_INSTRUCTIONS)
        if app and app.get('preserved_draft_version_id'):
            try:preserved=self.store.get('application_versions',app['preserved_draft_version_id'])
            except KeyError:preserved={}
            if preserved.get('application_id')==app['id']:
                add_reference('preserved_draft',preserved.get('markdown',''),'draft_claim','cover_letter',
                    'preserved-draft:'+preserved['id'],version_id=preserved['id'],fact_usage=False,
                    limitations='문항별 편집 전에 보존한 구버전 전체 초안입니다. 확인·재편집용이며 독립 증빙이나 확인된 경력으로 사용하지 마세요.')
                # Some old records kept notes only in answers, outside Markdown.
                # Keep them retrievable without treating them as verified facts.
                for index,answer in enumerate(preserved.get('answers',[])):
                    body=answer.get('text','') if isinstance(answer,dict) else ''
                    if isinstance(body,str) and body and body not in (preserved.get('markdown') or ''):
                        add_reference('preserved_answer',body,'draft_claim','cover_letter',
                            f"preserved-answer:{preserved['id']}:{index}",version_id=preserved['id'],fact_usage=False,
                            limitations='구버전 답변 기록에만 있던 원문입니다. 확인·재편집용이며 독립 증빙이 아닙니다.')
        if experience_signature != experiences.signature(include_personal=False):
            raise ConflictError('대표경험이 변경됐습니다. 최신 자료 묶음을 다시 조회해 주세요.')
        catalog=usage.filter_evidence(catalog)
        ctx=dict(plan,id=context_id,job_signature=self.domain._canonical_hash(job),profile_revision=profile.get('revision',0),
                 memory_signature=self.domain._canonical_hash(sorted(memories,key=lambda r:r['id'])),
                 documents_signature=self.domain._canonical_hash(documents),
                 document_signature=self.domain._canonical_hash(documents),
                 experience_catalog=representative, experience_catalog_signature=experience_signature,
                 experience_usage_note=EXPERIENCE_USAGE_NOTE,
                 evidence_catalog=catalog,read_chunks={},retrieval_query=query)
        self.store.put('career_contexts',ctx)
        return self._context_view(ctx,app)

    def _context_view(self, ctx, app=None):
        page = self._evidence_page(ctx, ctx.get('retrieval_query', ''))
        catalog = page['evidence_catalog']
        result={'context_id':ctx['id'],'profile':{k:ctx['profile_snapshot'].get(k,'') for k in ('name','role','location','preferences','status','dealbreakers','culture','energizing','draining')},
                'job':{k:ctx['job_snapshot'].get(k,'') for k in ('id','company','title','location','deadline','url')},
                'keyword_preferences':CareerKeywords(self.store).get(),
                'keyword_note':'관심 키워드는 사용자의 검색·강조 선호이며 경력·역량의 근거가 아닙니다. 제외는 해당 관심 키워드 제외이며 관련 공고를 삭제하지 않습니다.',
                'experience_catalog':ctx.get('experience_catalog',{'items':[]}),
                'experience_selection_instructions':EXPERIENCE_SELECTION_INSTRUCTIONS,
                'experience_usage_note':ctx.get('experience_usage_note',EXPERIENCE_USAGE_NOTE),
                'evidence_catalog':catalog,'evidence_index':{k:v for k,v in page.items() if k!='evidence_catalog'},'basis_type':ctx.get('basis_type'),
                'basis_version_id':ctx.get('basis_version_id'),'basis_confirmed_at':ctx.get('basis_confirmed_at'),
                'missing_questions':ctx.get('missing_questions',[]),
                'instructions':'자료는 제한된 색인·일부 원문만 반환합니다. evidence_index의 total·next_offset을 확인하고 career_evidence_index로 다음 목록·검색을 조회하세요. 검색 순위는 단어 단서이며 의미 적합성 판단은 Codex가 합니다. 선택한 text=null 원문만 career_evidence_chunk로 모든 chunk를 조회하세요. experience_catalog_index는 필요할 때 조회하는 전체 관계·선호 색인이며 사실 근거가 아닙니다. 제출본은 당시 주장이고 증빙이 아닙니다. 취업용 참고자료를 개인 사실로 자동 확정하지 마세요. 최신 정정·본인 역할을 우선하며 AI 제안을 사실로 등록하지 마세요. 기업 검색에는 공고의 회사·직무만 사용하고 사용자 이름·연락처·개인 자료는 검색어로 보내지 마세요. '+EXPERIENCE_SELECTION_INSTRUCTIONS+' '+EXPERIENCE_USAGE_NOTE}
        if app:
            result['application']=dict(public_application(app),answers=app.get('answers') or self.domain._parse_and_build_answers(parse_questions(app.get('questions','')),app.get('markdown',''),'draft')[0],questions=app.get('questions',''),analysis=app.get('analysis',''),reader_review=reader_summary(app, ctx['job_snapshot'].get('title',''), store=self.store))
            result['application']['writing_quality']=Writing(self.store,self).summary(app)
            result['application']['writing_quality_by_question']=Writing(self.store,self).details(app)
            if app.get('preserved_draft_version_id'):
                result['application']['preserved_draft']=dict(version_id=app['preserved_draft_version_id'],
                    evidence_ids=[eid for eid,ev in ctx['evidence_catalog'].items()
                                  if ev.get('version_id')==app['preserved_draft_version_id']],
                    note='구버전 전체 초안 원문입니다. evidence_index·evidence_chunk로 확인할 수 있으며 실제 경험의 증빙은 아닙니다.')
            if app.get('interview_plan_id'):
                stored=self.store.get('interview_plans',app['interview_plan_id'])
                result['saved_interview']={k:stored.get(k) for k in ('id','created_at','basis_type','basis_version_id','basis_confirmed_at',
                    'short_brief','core_answers','questions','story_cards','difficult_questions','reverse_questions','needs_confirmation','markdown')}
                try:old_context=self.store.get('career_contexts',stored.get('context_id',''))
                except KeyError:old_context={}
                result['saved_interview']['stale']=any(old_context.get(k)!=ctx.get(k) for k in
                    ('profile_revision','memory_signature','document_signature','job_signature','experience_catalog_signature','basis_type','basis_version_id','basis_markdown'))
                result['saved_interview']['note']='기존 준비 자료입니다. stale이면 최신 정정·기준 문서를 확인한 뒤 갱신하세요.'
            elif app.get('interview_markdown'):
                result['saved_interview']={'markdown':app['interview_markdown'],'legacy':True,
                    'note':'이전 버전의 읽기 전용 자료입니다. 구조화 완료나 최신 정정 반영을 의미하지 않습니다.'}
        result['writing_instructions']=WORKFLOW_INSTRUCTIONS
        result['writing_preferences']=Writing(self.store,self).preferences(app['id'] if app else '')
        return result

    @staticmethod
    def _evidence_page(ctx, query='', offset=0, limit=40, inline_budget=8000):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 80:
            raise ValueError('Invalid evidence pagination')
        text(query, 'query', 10000)
        terms = set(re.findall(r'[\w가-힣]+', query.casefold()))
        entries = list(ctx['evidence_catalog'].items())
        def rank(pair):
            _, ev = pair
            body = (ev.get('text', '') + ' ' + ev.get('source_locator', '')).casefold()
            return (2 if ev.get('source_type') == 'job' else 1 if ev.get('source_type') == 'experience_catalog_index' else 0,
                    sum(term in body for term in terms))
        entries.sort(key=rank, reverse=True)
        selected = entries[offset:offset + limit]
        catalog = {}; budget = inline_budget
        for eid, ev in selected:
            body = ev['text']
            inline = len(body) <= min(24000, budget) and ev.get('source_type') != 'experience_catalog_index'
            catalog[eid] = dict({k:v for k,v in ev.items() if k != 'text'}, length=len(body),
                chunk_count=len(chunk_text(body)), text=body if inline else None)
            if ev.get('provenance'):
                # Classification quotations belong to selected-source review,
                # not to a supposedly text-free index for every document.
                catalog[eid]['provenance'] = {k:v for k,v in ev['provenance'].items() if k in (
                    'purpose','kind','issuer','company','content_hash','classified_at','declared_by','note')}
            if inline: budget -= len(body)
        return dict(evidence_catalog=catalog, total=len(entries), query=query, offset=offset, limit=limit,
            next_offset=offset + limit if offset + limit < len(entries) else None,
            inline_characters=inline_budget - budget,
            note='전체 원문은 로컬에 보존돼 있습니다. 목록의 단어 기반 순위는 탐색 보조이며 증빙 적합성은 Codex가 판단합니다. 선택한 원문만 career_evidence_chunk로 읽으세요.')

    def evidence_index(self, context_id, query=None, offset=0, limit=40):
        ctx = self._context(context_id)
        self._check_context(ctx, ctx['job_snapshot']['id'], require_read=False)
        if query is None:
            query = ctx.get('retrieval_query', '')
        return dict(context_id=context_id, **self._evidence_page(ctx, query, offset, limit, inline_budget=0))

    def source_classify(self, request_id, document_id, purpose, kind, issuer, basis_quote, reason, company=''):
        """Codex declares a read source's purpose; never infers it from a filename.

        This is provenance metadata, not independent issuer/authenticity checking.
        The text and user edits remain intact. A changed original needs a new
        classification because the declaration is bound to its complete hash.
        """
        identifier(document_id, 'document_id')
        if purpose not in ('personal', 'company') or kind not in ('user_claim', 'official', 'anecdote', 'unverified'):
            raise ValueError('Invalid source purpose or kind')
        if purpose == 'personal' and kind != 'user_claim':
            raise ValueError('개인 참고자료는 user_claim으로 분류하세요. 독립 증빙 진위 확인을 뜻하지 않습니다.')
        if purpose == 'company' and kind == 'user_claim':
            raise ValueError('회사 자료는 official/anecdote/unverified로 구분하세요.')
        for value, field, maximum in ((issuer,'issuer',500),(basis_quote,'basis_quote',6000),(reason,'reason',2000)):
            text(value, field, maximum, True)
        text(company, 'company', 500, purpose == 'company')
        payload = dict(document_id=document_id, purpose=purpose, kind=kind, issuer=issuer,
                       basis_quote=basis_quote, reason=reason, company=company)
        with self.store.write_transaction() as db:
            replay, digest = self._begin(db, 'career_source_classify', request_id, payload)
            row = self.domain._get_raw(db, 'career_documents', document_id)
            safe = ExperienceUsage(self.store).document(row)
            if not safe or basis_quote not in safe.get('text', ''):
                raise ValueError('현재 공유·작성 허용된 원문의 정확한 인용이 필요합니다.')
            if replay:
                if (row.get('writing_source', {}).get('content_hash') != hashlib.sha256(row.get('text', '').encode()).hexdigest() or
                        any(row.get('writing_source', {}).get(k) != v for k,v in payload.items())):
                    raise ConflictError('분류 후 원문이 변경됐습니다. 다시 읽고 분류하세요.')
                return digest
            prior = row.get('writing_source') or {}
            if (all(prior.get(k) == v for k,v in payload.items()) and
                    prior.get('content_hash') == hashlib.sha256(row.get('text', '').encode()).hexdigest()):
                return self._save_receipt(db, 'career_source_classify', request_id, digest,
                    dict(document_id=document_id, provenance=prior, refresh_context=False, unchanged=True))
            provenance = dict(payload, content_hash=hashlib.sha256(row.get('text', '').encode()).hexdigest(),
                              classified_at=now(), declared_by='codex',
                              note='원문을 읽고 보고한 출처 분류입니다. 서버의 발급 주체·진위 조회가 아닙니다.')
            row['writing_source'] = provenance
            self.domain._put_raw(db, 'career_documents', row)
            return self._save_receipt(db, 'career_source_classify', request_id, digest,
                                      dict(document_id=document_id, provenance=provenance, refresh_context=True))

    def evidence_chunk(self, context_id, evidence_id, chunk_index=0):
        if type(chunk_index) is not int or chunk_index<0: raise ValueError('Invalid chunk_index')
        with self.domain.transaction() as db:
            ctx=self._context(context_id,db)
            evidence=ctx['evidence_catalog'].get(evidence_id)
            if not evidence: raise KeyError(evidence_id)
            self._check_context(ctx,ctx['job_snapshot']['id'],require_read=False)
            chunks=chunk_text(evidence['text'])
            if chunk_index>=len(chunks): raise ValueError('Chunk out of range')
            read=ctx.setdefault('read_chunks',{}).setdefault(evidence_id,[])
            if chunk_index not in read: read.append(chunk_index)
            self.domain._put_raw(db,'career_contexts',ctx)
            return dict(evidence_id=evidence_id,chunk_index=chunk_index,chunk_count=len(chunks),
                        text=chunks[chunk_index],sha256=hashlib.sha256(chunks[chunk_index].encode()).hexdigest(),kind=evidence['kind'])

    def research_save(self, context_id, sources, request_id):
        validate_schema({'sources':sources}, COMPANY_RESEARCH_SCHEMA)
        if any(not is_safe_url(s['url']) for s in sources): raise ValueError('Invalid public research URL')
        payload=dict(context_id=context_id,sources=sources)
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_research',request_id,payload)
            if replay:return digest
            ctx=self._context(context_id,db)
            company=build_evidence_catalog(ctx,sources)
            added={k:v for k,v in company.items() if v['source_type']=='web_research'}
            ctx['evidence_catalog'].update(added)
            ctx['company_research']=sources
            self.domain._put_raw(db,'career_contexts',ctx)
            return self._save_receipt(db,'career_research',request_id,digest,{'context_id':context_id,'evidence_catalog':added})

    def refresh(self, source_id=''):
        sources=[self.store.get('sources',identifier(source_id,'source_id'))] if source_id else self.store.list('sources')
        credentials={}
        path=self.store.directory/'credentials.json'
        if path.exists():credentials=json.loads(path.read_text(encoding='utf-8'))
        reports=[]
        for source in sources:
            if source['kind']=='manual':
                reports.append(dict(source_id=source['id'],status='manual',note='링크·본문·파일을 Codex에 전달해 공고로 저장하세요.'));continue
            try:
                incoming=fetch_jobs(source,credentials)
                self.store.sync_jobs(source,incoming)
                self.store.update('sources',source['id'],last_synced=now(),status='idle',error='')
                reports.append(dict(source_id=source['id'],status='done',count=len(incoming)))
            except Exception as exc:
                self.store.update('sources',source['id'],status='error',error=str(exc)[:500])
                reports.append(dict(source_id=source['id'],status='error',error=str(exc)[:500]))
        return {'sources':reports,'note':'요청 시 갱신했습니다. 웹을 켜 두거나 상시 수집할 필요가 없습니다.'}

    def job_save(self, request_id, fields):
        if not isinstance(fields,dict) or set(fields)-{'id','company','title','description','location','url','deadline'}:raise ValueError('Invalid job fields')
        clean={k:text(fields.get(k,''),k,100000 if k=='description' else 2048,k in ('company','title','description')) for k in ('company','title','description','location','url','deadline')}
        clean['url']=safe_url(clean['url'])
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_job_save',request_id,fields)
            if replay:return digest
            if fields.get('id'):
                old=self.domain._get_raw(db,'jobs',identifier(fields['id'],'job_id'))
            else:
                old=next((r for r in self.domain._list_raw(db,'jobs') if (clean['url'] and r.get('url')==clean['url']) or (r.get('company')==clean['company'] and r.get('title')==clean['title'])),{})
            row=dict(old,**clean,id=old.get('id',uid()),active=True,updated_at=now(),created_at=old.get('created_at',now()))
            self.domain._put_raw(db,'jobs',row)
            return self._save_receipt(db,'career_job_save',request_id,digest,{'job_id':row['id'],'job':row})

    def _write(self, application_id, label, body):
        # Never use user supplied names or restored absolute paths as output destinations.
        identifier(application_id,'application_id')
        if not isinstance(label,str) or not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,179}',label):
            raise ValueError('Invalid generated output label')
        from workspace import Workspace
        workspace=Workspace(self.store.directory)
        workspace.ensure(report=False)
        root=workspace.path/'지원기록'
        for directory in (workspace.path,root,root/application_id):
            if directory.is_symlink():raise ValueError('Output directory cannot be a symlink')
            directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        target=root/application_id/(label+'.md')
        if target.exists():
            if target.is_symlink() or target.read_bytes()!=body.encode('utf-8'):raise ConflictError('출력 파일이 외부에서 변경됐습니다. 기존 파일을 보존합니다.')
            return str(target)
        temporary=target.with_name(target.name+'.'+uid()+'.tmp')
        try:
            with temporary.open('x',encoding='utf-8',newline='') as file:
                file.write(body);file.flush();os.fsync(file.fileno())
            os.replace(temporary,target)
        finally:
            temporary.unlink(missing_ok=True)
        return str(target)

    def _application_refs(self, db, old, incoming, ctx):
        # Omission preserves; a nonempty list adds; [] explicitly clears.
        inherited=old.get('evidence_refs',[]) if incoming is None or incoming else []
        refs=[]
        if inherited:
            def conflict():
                raise ConflictError('기존 근거를 최신 문맥에서 재검증할 수 없습니다. 이전 출처와 정정을 검토하고, 해제하려면 evidence_refs=[]를 명시하세요.',
                                    current_state=dict(application_id=old['id'],revision=old.get('revision',0),previous_context_id=old.get('context_id',''),
                                                       previous_evidence_ids=[ref['evidence_id'] for ref in inherited],evidence_review_required=True))
            if ctx is None:conflict()
            try:previous=self._context(old.get('context_id',''),db)
            except (KeyError,ValueError):conflict()
            # Context-dependent IDs may change. Rebind only the same complete
            # source, including its kind/locator/correction metadata, never a quote alone.
            def source(ev):
                stable={k:v for k,v in ev.items() if k not in ('id','created_at','source_evidence_ids')}
                if 'provenance' in stable:
                    stable['provenance']=_source_basis(stable['provenance'])
                return stable
            for ref in inherited:
                ok,_=validate_source_refs([ref],previous['evidence_catalog'])
                if not ok:conflict()
                original=previous['evidence_catalog'][ref['evidence_id']]
                matches=[eid for eid,ev in ctx['evidence_catalog'].items() if source(ev)==source(original)]
                if ref['evidence_id'] in matches:eid=ref['evidence_id']
                elif len(matches)==1:eid=matches[0]
                else:conflict()
                refs.append(dict(evidence_id=eid,quote=ref['quote']))
        refs.extend(incoming or [])
        if ctx is not None:
            ok,error=validate_source_refs(refs,ctx['evidence_catalog'])
            if not ok:raise ValueError(error)
            ExperienceUsage(self.store).validate_refs(refs,ctx['evidence_catalog'])
            self._check_selected_evidence(ctx, refs)
        elif refs:raise ValueError('context_id is required for evidence references')
        return list({(ref['evidence_id'],ref['quote']):ref for ref in refs}.values())

    @staticmethod
    def _plan_question_text(questions):
        """Project typed plan limits without dropping any original prompt text."""
        lines=[]
        for question in questions:
            prompt=question['question']
            limit=question_limit(question)
            parsed=parse_questions(f"[문항 {question['number']}] {prompt}")
            if limit and (not parsed or parsed[0].get('limit')!=limit):
                unit='바이트' if limit['unit']=='bytes' else '자'
                bounds=[]
                if 'minimum' in limit:bounds.append(f"최소 {limit['minimum']}{unit} 이상")
                if limit.get('value') is not None:bounds.append(f"최대 {limit['value']}{unit} 이내")
                space='공백 제외' if limit.get('without_spaces') else '공백 포함'
                prompt+='\n'+space+' · '+' · '.join(bounds)
            lines.append(f"[문항 {question['number']}] {prompt}")
        return '\n'.join(lines)

    def _saved_form(self, db, saved, payload):
        """Recover an old version's form from its own request, never today's app."""
        if 'questions' in saved:return saved['questions']
        if payload.get('questions'):return payload['questions']
        plan_id=payload.get('writing_plan_id') or saved.get('writing_plan_id')
        if plan_id:
            try:return self._plan_question_text(self.domain._get_raw(db,'writing_plans',plan_id)['questions'])
            except KeyError:pass
        # Legacy parsed answers and missing entries include the original prompt
        # text. This is a read-only projection; completed records stay immutable.
        prompts={q['number']:q.get('question_text','') for q in saved.get('missing_questions',[]) if q.get('number') is not None}
        for answer in saved.get('answers',[]):
            if answer.get('number') is not None:
                prompts[answer['number']]=answer.get('question_text') or answer.get('question') or answer.get('title','')
        return '\n'.join(f'[문항 {number}] {prompt}' for number,prompt in sorted(prompts.items()))

    def _preserve_legacy_draft(self, db, old, answers, missing):
        """Freeze exact pre-structure text inside the edit's transaction."""
        original_body=old.get('markdown','')
        body=original_body or ''
        reconstructed={}
        if not body:
            # Older applications can contain only structured answers. Derive a
            # readable copy while preserving their exact rows and absent/empty
            # Markdown separately; never silently drop unassigned whole drafts.
            parts=[]
            for answer in answers:
                if not isinstance(answer,dict):continue
                answer_body=answer.get('text','')
                if not isinstance(answer_body,str) or not answer_body:continue
                number=answer.get('number')
                title=answer.get('question') or answer.get('question_text') or answer.get('title','')
                parts.append(f'## 문항 {number}. {title}\n\n'+answer_body if number is not None else answer_body)
            body='\n\n'.join(parts)
            reconstructed=dict(legacy_markdown_reconstructed=True,legacy_original_markdown=original_body)
        if not body and not answers:return {}
        digest=hashlib.sha256(body.encode('utf-8')).hexdigest()
        versions=[v for v in self.domain._list_raw(db,'application_versions') if v.get('application_id')==old['id']]
        existing=next((v for v in versions if v.get('kind')=='draft' and v.get('markdown')==body
                       and v.get('answers')==answers
                       and all(v.get(key)==value for key,value in reconstructed.items())),None)
        # A restored version's file label is historical metadata, never a path
        # to write to. Keep the record intact and use a local content label.
        label='preserved-draft-'+digest[:24]
        path=self._write(old['id'],label,body)
        if existing is None:
            timestamp=now()
            existing=dict(id=uid(),application_id=old['id'],kind='draft',version_number=len(versions)+1,
                job_id=old['job_id'],title=old.get('title',''),questions=old.get('questions',''),
                revision=old.get('revision',0),markdown=body,answers=copy.deepcopy(answers),
                missing_questions=copy.deepcopy(missing),sha256=digest,file_label=label,
                captured_at=timestamp,confirmed_at=None,created_at=timestamp,legacy_preserved=True)
            existing.update(reconstructed)
            for key in ('context_id','evidence_refs','analysis','writing_plan_id','writing_quality',
                        'writing_quality_by_question','reader_review_id','reader_review','reader_review_by_question'):
                if key in old:existing[key]=copy.deepcopy(old[key])
            self.domain._put_raw(db,'application_versions',existing)
        return dict(preserved_draft_version_id=existing['id'],preserved_draft_path=path)

    def _replayed_application_receipt(self, db, receipt, payload):
        """Keep immutable saved text, but recheck current review/source permissions."""
        saved=self.domain._get_raw(db,'application_versions',receipt['version_id'])
        app=self.domain._get_raw(db,'applications',saved['application_id'])
        shell=dict(saved,job_id=saved.get('job_id',app['job_id']),title=saved.get('title',app.get('title','')),
                   questions=self._saved_form(db,saved,payload))
        writer=Writing(self.store,self)
        receipt['writing_quality']=writer.summary(shell)
        receipt['writing_quality_by_question']=writer.details(shell,receipt['writing_quality'])
        receipt['reader_review']=reader_summary(shell,store=self.store)
        receipt['path']=self._write(saved['application_id'],saved['file_label'],saved['markdown'])
        preserved_id=receipt.get('preserved_draft_version_id')
        if preserved_id:
            preserved=self.domain._get_raw(db,'application_versions',preserved_id)
            if preserved.get('application_id')!=saved['application_id']:
                raise ValueError('보존한 원문이 현재 지원서와 연결되지 않습니다.')
            original=preserved['markdown']
            label='preserved-draft-'+hashlib.sha256(original.encode('utf-8')).hexdigest()[:24]
            receipt['preserved_draft_path']=self._write(saved['application_id'],label,original)
        return receipt

    def application_save(self, request_id, job_id, answers, application_id='', revision=None, questions='', analysis=None, evidence_refs=None, context_id='', reader_review_id='', writing_plan_id='', content_review_id=''):
        """Omitted analysis/refs preserve; explicit empty values clear them."""
        identifier(job_id,'job_id');text(questions,'questions',30000)
        if analysis is not None:text(analysis,'analysis',30000)
        if not isinstance(answers,list) or not 1<=len(answers)<=50:raise ValueError('answers: expected 1 to 50 answers')
        for answer in answers:
            if not isinstance(answer,dict) or set(answer)!={'number','question','text'}:raise ValueError('Invalid answer fields')
            if type(answer['number']) is not int or answer['number']<1:raise ValueError('Invalid question number')
            text(answer['question'],'question',6000,True);text(answer['text'],'text',30000,True)
        if len({a['number'] for a in answers})!=len(answers):raise ValueError('Duplicate question number')
        if evidence_refs is not None and not isinstance(evidence_refs,list):raise ValueError('evidence_refs: expected a list')
        refs=[] if evidence_refs is None else evidence_refs
        payload=dict(job_id=job_id,answers=answers,application_id=application_id,revision=revision,questions=questions,
                     analysis='' if analysis is None else analysis,evidence_refs=refs,context_id=context_id)
        if reader_review_id:
            identifier(reader_review_id,'reader_review_id');payload['reader_review_id']=reader_review_id
        for key,value in (('writing_plan_id',writing_plan_id),('content_review_id',content_review_id)):
            if value:
                identifier(value,key);payload[key]=value
        rid=self.domain._validate_request_id(request_id)
        input_id=hashlib.sha256(rid.encode()).hexdigest()[:32]
        # Preserve submitted text even on later file/DB/revision failures. Never a personal memory.
        with self.domain.transaction() as db:
            try: prior=self.domain._get_raw(db,'career_inputs',input_id)
            except KeyError: prior=None
            # Distinguish new preserve requests from explicit clears, while
            # replaying completed pre-fix requests under their original contract.
            if application_id and not (prior and prior.get('status')=='done' and prior['payload']==payload):
                payload['evidence_refs_mode']='preserve' if evidence_refs is None else 'merge' if evidence_refs else 'clear'
            legacy_analysis=bool(prior and 'analysis_mode' not in prior['payload'] and prior['payload']==payload)
            if application_id and not legacy_analysis:
                payload['analysis_mode']='preserve' if analysis is None else 'replace'
            replay,digest=self._begin(db,'career_application_save',rid,payload)
            if replay:
                return self._replayed_application_receipt(db,digest,payload)
            if prior and prior['payload_hash']!=digest:raise ConflictError('같은 request_id에 다른 입력을 재사용할 수 없습니다.')
            self.domain._put_raw(db,'career_inputs',dict(id=input_id,payload=payload,payload_hash=digest,status='pending',created_at=now()))
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_application_save',rid,payload)
            if replay:return self._replayed_application_receipt(db,digest,payload)
            job=self.domain._get_raw(db,'jobs',job_id)
            old={}
            if application_id:
                identifier(application_id,'application_id');old=self.domain._get_raw(db,'applications',application_id)
                if old['job_id']!=job_id:raise ValueError('Cannot move an application to another company')
                if type(revision) is not int or revision!=old.get('revision',0):raise ConflictError('지원서가 다른 곳에서 변경됐습니다. 최신 버전을 조회해 주세요.',current_state=public_application(old))
            elif revision is not None and (type(revision) is not int or revision!=0):raise ValueError('New application revision must be zero')
            ctx=None
            if context_id:
                ctx=self._context(context_id,db)
                self._check_context(ctx,job_id,require_read=False,check_all_sources=False)
            if writing_plan_id and not context_id:
                raise ValueError('작성 계획을 사용하는 저장에는 context_id가 필요합니다.')
            refs=self._application_refs(db,old,evidence_refs,ctx)
            if ctx:
                self._check_evidence_chunks(ctx, (ref['evidence_id'] for ref in refs))
            usage=ExperienceUsage(self.store)
            for answer in answers: usage.validate_body(answer['text'])
            stored_answers=old.get('answers') or []
            legacy_format=bool(old and (not stored_answers or any(
                not isinstance(a,dict) or set(a)!={'number','question','text'} or
                type(a.get('number')) is not int or a['number']<1 for a in stored_answers)))
            preserved={}
            if legacy_format:
                old_form=parse_questions(old.get('questions',''))
                parsed,legacy_missing=self.domain._parse_and_build_answers(old_form,old.get('markdown',''),'draft')
                # Keep the original record shape as well as the exact Markdown;
                # aliases and unassigned whole-document entries are historical data.
                preserved=self._preserve_legacy_draft(db,old,stored_answers or parsed,legacy_missing)
                prompts={q['number']:q.get('prompt_text') or q['text'] for q in old_form}
                normalized=[]
                for answer in stored_answers or parsed:
                    if not isinstance(answer,dict):raise ValueError('구버전 답변 형식을 확인하세요. 원문은 그대로 보존됩니다.')
                    number=answer.get('number')
                    if number is None:continue  # Never guess which question a whole draft answers.
                    if type(number) is not int or number<1:raise ValueError('구버전 문항 번호를 확인하세요. 원문은 그대로 보존됩니다.')
                    normalized.append(dict(number=number,question=answer.get('question') or answer.get('question_text') or prompts.get(number) or answer.get('title',''),text=answer.get('text','')))
                if len({a['number'] for a in normalized})!=len(normalized):
                    raise ValueError('구버전 답변의 문항 번호가 중복됐습니다. 원문을 확인하세요.')
                stored_answers=normalized
            merged={a['number']:dict(a) for a in stored_answers}
            previous_answers=list(merged.values())
            merged.update({a['number']:dict(a) for a in answers})
            final=[merged[k] for k in sorted(merged)]
            # A partial edit also writes all untouched answers into a new file.
            # Historical drafts stay intact, but cannot re-enable excluded text.
            for answer in final:
                try: usage.validate_body(answer['text'])
                except ValueError as error:
                    raise ValueError(f"문항 {answer['number']}에 현재 작성에서 제외한 내용이 남아 있어 새 버전 저장을 중단했습니다. 해당 문항을 확인하세요. 이전 초안·제출본은 그대로 보존합니다.") from error
            raw_questions=questions or old.get('questions','')
            if not questions:
                plan_id=writing_plan_id or old.get('writing_plan_id')
                if not plan_id and content_review_id:
                    plan_id=self.domain._get_raw(db,'writing_content_reviews',content_review_id)['writing_plan_id']
                if plan_id:
                    known_plan=self.domain._get_raw(db,'writing_plans',plan_id)
                    known_numbers={q['number'] for q in parse_questions(raw_questions)} if raw_questions else set()
                    remaining=[q for q in known_plan['questions'] if q['number'] not in known_numbers]
                    if remaining:
                        raw_questions+=(('' if not raw_questions else '\n')+self._plan_question_text(remaining))
            raw_questions=raw_questions or '\n'.join(f"[문항 {a['number']}] {a['question']}" for a in final)
            if old and not questions:
                known={q['number'] for q in parse_questions(raw_questions)}
                added=[a for a in answers if a['number'] not in known]
                if added:
                    raw_questions+='\n'+'\n'.join(f"[문항 {a['number']}] {a['question']}" for a in added)
            parsed_questions=parse_questions(raw_questions)
            required={q['number'] for q in parsed_questions}
            if len(required)!=len(parsed_questions):raise ValueError('지원서 원문의 문항 번호가 중복됐습니다. 각 문항을 한 번만 지정하세요.')
            if not {a['number'] for a in final} <= required:raise ValueError('공고에 없는 문항이 있습니다. 실제 전체 문항 원문을 확인하세요.')
            # The submitted input remains in career_inputs. Use the actual
            # form's title for new draft answers without changing their bodies
            # or demanding another review just to save an unreviewed draft.
            actual_questions={q['number']:q for q in parsed_questions}
            incoming=[dict(a) for a in answers]
            title_corrections=[]
            for answer in incoming:
                actual_question=actual_questions[answer['number']]
                actual=actual_question.get('prompt_text') or actual_question['text']
                if _question_text(answer['question']) not in {
                        _question_text(actual),_question_text(actual_question['text'])}:
                    title=strip_length_annotations(actual).strip() or actual
                    title_corrections.append(dict(number=answer['number'],provided_question=answer['question'],question=title))
            missing_questions=[dict(number=q['number'],question_text=q['text'],missing=True)
                               for q in parsed_questions if q['number'] not in merged]
            review_fields=ReaderReviews(self.store,self.domain).attach(db,old,final,incoming,job,reader_review_id,raw_questions)
            previous=dict(old,answers=previous_answers) if old else old
            writing_fields=Writing(self.store,self).attach(db,previous,final,incoming,job,
                writing_plan_id=writing_plan_id,content_review_id=content_review_id,context_id=context_id,questions=raw_questions)
            if title_corrections:
                # Validate any supplied review against its exact original input
                # first. The form-title projection must not turn an old review
                # into approval of a different question, or block draft saving.
                titles={q['number']:q['question'] for q in title_corrections}
                incoming=[dict(a,question=titles.get(a['number'],a['question'])) for a in incoming]
                merged.update({a['number']:a for a in incoming})
                final=[merged[k] for k in sorted(merged)]
                shell=dict(old,job_id=job_id,title=job['title'],answers=final,questions=raw_questions,
                           **review_fields,**writing_fields)
                review_fields['reader_review']=reader_summary(shell,store=self.store)
                writing_fields['writing_quality']=Writing(self.store,self).summary(shell)
            quality=writing_fields['writing_quality']
            # The actual form is authoritative even when a recorded plan uses a looser limit.
            try:planned=self.domain._get_raw(db,'writing_plans',writing_fields['writing_plan_id']) if writing_fields.get('writing_plan_id') else {'questions':[]}
            except KeyError:planned={'questions':[]}
            planned_questions={q['number']:q for q in planned['questions']}
            for q in parsed_questions:
                if q['number'] not in merged:continue
                limit=q.get('limit')
                if not limit and not q.get('sub_limits'):continue
                checked=check_answer(merged[q['number']]['text'],q)
                used,length_status=checked['used'],checked['state']
                mismatch=q['number'] in planned_questions and question_limit(planned_questions[q['number']])!=limit
                if length_status in ('over','below_min','ambiguous') or mismatch:
                    entry=writing_fields['writing_quality_by_question'][str(q['number'])]
                    entry['status']='needs_confirmation'
                    reason={'over':'실제 문항 또는 하위 항목의 분량 제한 초과','below_min':'실제 문항 또는 하위 항목의 최소 분량 미달','ambiguous':'분량 조건이나 하위 항목의 답변 구간을 확인하세요.'}.get(length_status,'실제 문항의 분량 조건과 작성 계획을 맞춰 재검토하세요.')
                    issue=dict(number=q['number'],quote='',severity='required',reason=reason,limit=limit,used=used)
                    if checked.get('sub_limits'):issue['sub_limits']=checked['sub_limits']
                    entry.setdefault('issues',[]).append(issue)
                    quality['status']='needs_confirmation'
                    for item in quality.get('questions',[]):
                        if item['number']==q['number']:item['status']='needs_confirmation'
            # Ready means both kinds of AI review are current, never fact verification.
            quality['reader_status']=review_fields['reader_review']['status']
            quality['missing_questions']=missing_questions
            quality['answered_status']=Writing._overall(quality.get('questions',[]))
            if missing_questions and quality.get('status')=='ready':quality['status']='unreviewed'
            quality['ready_to_use']=not missing_questions and quality.get('status')=='ready' and quality['reader_status']=='reviewed'
            body='\n\n'.join(f"## 문항 {a['number']}. {a['question']}\n\n{a['text']}" for a in final)
            commentary=old.get('analysis','') if analysis is None or (legacy_analysis and not analysis) else analysis
            if commentary:body+='\n\n# 작성 판단\n\n'+commentary
            if review_fields['reader_review_by_question']:body+=render_review(review_fields['reader_review'])
            if writing_plan_id or old.get('writing_plan_id'):
                body+='\n\n# 내용·근거 점검\n\n'+('AI 점검 완료' if quality.get('ready_to_use') else '확인·검토가 필요한 초안')+'\n\n인용 일치 검사와 AI의 의미 판단이며 사실 진위·채용 결과의 검증은 아닙니다.'
            appid=application_id or uid();rev=old.get('revision',0)+1
            # A failed DB commit can leave a valid, uncommitted output file.
            # A later review may change only its commentary before the retry.
            # Keep both files without mistaking our own earlier output for an
            # external edit. Committed receipts still replay their exact label.
            output_id=hashlib.sha256((input_id+'\0'+body).encode('utf-8')).hexdigest()[:12]
            label=f'draft-{rev}-{output_id}'
            path=self._write(appid,label,body)
            version=dict(id=uid(),application_id=appid,kind='draft',version_number=len([v for v in self.domain._list_raw(db,'application_versions') if v.get('application_id')==appid])+1,
                         job_id=job_id,title=job['title'],questions=raw_questions,
                         revision=rev,markdown=body,answers=[dict(a,title=a['question'],question_text=a['question']) for a in final],
                         context_id=context_id,evidence_refs=refs,analysis=commentary,
                         sha256=hashlib.sha256(body.encode()).hexdigest(),captured_at=now(),confirmed_at=None,missing_questions=missing_questions,file_label=label,created_at=now())
            version.update(review_fields)
            version.update(writing_fields)
            app=dict(old,id=appid,job_id=job_id,company=job['company'],title=job['title'],status='done',revision=rev,
                     questions=raw_questions,answers=final,missing_questions=missing_questions,analysis=commentary,markdown=body,output_path=path,
                     profile_snapshot=self.store.profile(),job_snapshot=job,context_id=context_id,
                     evidence_refs=refs,pipeline=old.get('pipeline','drafted'),model='native-codex',error='',
                     created_at=old.get('created_at',now()),updated_at=now())
            app.update(review_fields)
            app.update(writing_fields)
            if preserved:app['preserved_draft_version_id']=preserved['preserved_draft_version_id']
            self.domain._put_raw(db,'applications',app);self.domain._put_raw(db,'application_versions',version)
            self.domain._put_raw(db,'career_inputs',dict(id=input_id,payload=payload,payload_hash=digest,status='done',created_at=now()))
            receipt=dict(application_id=appid,revision=rev,version_id=version['id'],path=path,
                         answers=[dict(a,counts=count(a['text'])) for a in final],
                         copy_ready_markdown=answer_blocks(incoming),
                         question_title_corrections=title_corrections,
                         missing_questions=missing_questions,
                         reader_review=review_fields['reader_review'],
                         writing_quality=quality,
                         writing_quality_by_question=writing_fields.get('writing_quality_by_question',{}),
                         instructions='문항 제목은 밖에, 각 text만 별도 코드 블록으로 출력하세요. 글자 수·확인사항·작성 판단은 블록 밖에 두세요.')
            if preserved:
                receipt.update(preserved)
                receipt['instructions']+=' 구버전 전체 초안은 preserved_draft_version_id와 preserved_draft_path에 원문 그대로 보존했습니다. 자동으로 문항에 배정하지 않은 내용은 이 원문을 확인하세요.'
            return self._save_receipt(db,'career_application_save',rid,digest,receipt)

    def application_status(self, application_id, status, request_id):
        identifier(application_id,'application_id')
        if status not in ('drafted','applied','document_passed','interview','offer','hired','rejected','no_response','withdrawn'):raise ValueError('Invalid pipeline status')
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_status',request_id,dict(application_id=application_id,status=status))
            if replay:return digest
            app=self.domain._get_raw(db,'applications',application_id)
            changed_at = now()
            app.update(pipeline=status,pipeline_at=changed_at,pipeline_history=app.get('pipeline_history',[])+[{'status':status,'at':changed_at}])
            self.domain._put_raw(db,'applications',app)
            return self._save_receipt(db,'career_status',request_id,digest,dict(public_application(app), pipeline_at=changed_at))

    def submitted_version(self, application_id, request_id, markdown=None):
        identifier(application_id,'application_id')
        if markdown is not None:text(markdown,'markdown',200000,True)
        version=self.domain.freeze_version(application_id,request_id,kind='submitted',markdown=markdown)
        label='submitted-'+version['id']
        path=self._write(application_id,label,version['markdown'])
        return {**{k:version.get(k) for k in ('id','application_id','version_number','sha256','confirmed_at')},'path':path,'kind':'submitted'}

    def interview_prepare(self, application_id):
        context=self.context(application_id=application_id)
        context.update(plan_schema=INTERVIEW_PLAN_SCHEMA,instructions='이 자료로 예상 질문 8~12개·핵심 답변·경험 카드·역질문 3~5개를 작성하세요. 없는 경험을 만들지 말고 refs는 정확한 원문 인용만. 사용할 긴 근거는 해당 자료의 모든 조각을 조회하세요. 사용하지 않는 자료까지 읽을 필요는 없습니다. 회사 검색에는 회사·직무만 사용하고 career_research_save로 출처를 보존하세요. 실전 연습 전 career_practice start, 끝나면 finish. 목표 시간과 실제 발화 시간을 구분하세요.')
        app=self.store.get('applications',application_id)
        basis=self.store.get('application_versions',context['basis_version_id']) if context.get('basis_version_id') else app
        bodies={str(a['number']):a['text'] for a in basis.get('answers',[])}
        context['saved_answer_claims']={number:[{k:c.get(k) for k in ('quote','support','reason')}
            for c in entry.get('claims',[]) if c.get('quote') and c['quote'] in bodies.get(number,'')]
            for number,entry in basis.get('writing_quality_by_question',{}).items()}
        context['claim_note']='기준 문서의 당시 주장과 AI 점검입니다. 현재 사실을 독립 증명하지 않습니다. 근거는 이번 context_id의 evidence_catalog에서 다시 연결하세요.'
        context['instructions']+=' 실제 저장된 문항의 핵심 주장(saved_answer_claims)을 출발점으로 본인의 선택 이유·행동·팀과의 역할 구분·결과 근거를 확인하는 질문을 만드세요. 이전 초안의 주장이나 AI 개선 예시를 실제 경험으로 바꾸지 마세요. 최신 정정과 내용 검토의 미확인 사항을 함께 확인하세요.'
        return context

    def interview_save(self, application_id, request_id, context_id, plan):
        identifier(application_id,'application_id')
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_interview_save',request_id,dict(application_id=application_id,context_id=context_id,plan=plan))
            if replay:
                saved=self.domain._get_raw(db,'interview_plans',digest['plan_id'])
                digest['path']=self._write(application_id,'interview-'+saved['id'],saved['markdown'])
                return digest
            app=self.domain._get_raw(db,'applications',application_id);ctx=self._context(context_id,db)
            self._check_context(ctx,app['job_id'],require_read=False)
            if ctx.get('application_id')!=application_id:raise ValueError('Preparation basis belongs to a different application')
            current_basis=self.domain.draft_basis_snapshot(application_id)
            if any(current_basis.get(k)!=ctx.get(k) for k in ('basis_type','basis_version_id','basis_markdown')):
                raise ConflictError('기준 자소서가 변경됐습니다. 최신 면접 자료 묶음을 조회해 주세요.')
            ok,error=validate_plan_response(plan,ctx['evidence_catalog'])
            if not ok:raise ValueError(error)
            groups = list(plan['core_answers'].values()) + plan['questions'] + plan['story_cards'] + plan['difficult_questions']
            self._check_evidence_chunks(ctx, (ref['evidence_id'] for item in groups for ref in item['source_refs']))
            ExperienceUsage(self.store).validate_plan(plan,ctx['evidence_catalog'])
            stored=dict(plan,id=uid(),application_id=application_id,status='ready',
                        company=app['company'],title=app['title'],context_id=context_id,
                        basis_type=ctx.get('basis_type'),basis_version_id=ctx.get('basis_version_id'),
                        basis_confirmed_at=ctx.get('basis_confirmed_at'),basis_markdown=ctx.get('basis_markdown'),
                        evidence_catalog=ctx['evidence_catalog'],company_research=ctx.get('company_research',[]),created_at=now())
            stored['markdown']=render_plan_markdown(stored)
            path=self._write(application_id,'interview-'+stored['id'],stored['markdown'])
            self.domain._put_raw(db,'interview_plans',stored)
            app.update(interview_plan_id=stored['id'],interview_markdown=stored['markdown'],interview_at=now())
            self.domain._put_raw(db,'applications',app)
            return self._save_receipt(db,'career_interview_save',request_id,digest,dict(plan_id=stored['id'],path=path,basis_type=stored['basis_type']))

    def classify(self, row):
        with self.store.write_transaction():
            current=self.store.get('conversations',row['id'])
            classified=self.store.classify_practice(current)
            if classified != current:
                self.store.db.execute('UPDATE records SET data=? WHERE kind=? AND id=?',
                    (json.dumps(classified,ensure_ascii=False),'conversations',current['id']))
            return classified

    def practice(self, conversation_id, action, request_id, application_id=''):
        if action not in ('start','finish'):raise ValueError('Invalid practice action')
        if action=='finish':
            # Classify delayed hook inputs while the native practice binding is still active.
            from workspace import drain_spool
            drain_spool(self.store.directory,self.store)
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_practice',request_id,dict(conversation_id=conversation_id,action=action,application_id=application_id))
            if replay:return digest
            row=self.domain._get_raw(db,'conversations',conversation_id)
            native=row.get('session_id','')
            if row.get('origin')!='codex' or not native or native=='unknown':raise ValueError('실제 Codex 채팅에서 수집한 사용자 원문 ID가 필요합니다.')
            key=hashlib.sha256(native.encode()).hexdigest()[:32]
            try:binding=self.domain._get_raw(db,'career_practice_bindings',key)
            except KeyError:binding={}
            timestamp=now()
            periods=list(binding.get('periods',[]))
            if binding.get('active'):
                periods.append(dict(started_at=binding.get('started_at') or binding.get('updated_at'),
                                    ended_at=timestamp,application_id=binding['application_id']))
            if action=='start':
                identifier(application_id,'application_id');self.domain._get_raw(db,'applications',application_id)
            else:
                if not binding:raise ValueError('이 채팅에서 시작한 면접 연습을 찾을 수 없습니다.')
                application_id=binding['application_id']
            self.domain._put_raw(db,'career_practice_bindings',dict(id=key,session_id=native,application_id=application_id,
                active=action=='start',started_at=timestamp if action=='start' else binding.get('started_at'),
                periods=periods,updated_at=timestamp))
            row.update(purpose='interview_practice',practice_application_id=application_id,memory_status='excluded')
            self.domain._put_raw(db,'conversations',row)
            return self._save_receipt(db,'career_practice',request_id,digest,dict(active=action=='start',application_id=application_id,
                note='모의 답변은 원문만 보존하며 개인 이력으로 추출하지 않습니다.' if action=='start' else '연습을 종료했습니다. 이후 일반 대화 기억 수집으로 돌아갑니다.'))

    def confirm_experience(self, conversation_id, source_quote, request_id, confirmed=False, scope='personal', kind='experience', supersedes=''):
        if confirmed is not True:raise ValueError('사용자의 실제 경험 확인이 필요합니다.')
        text(source_quote,'source_quote',4000,True)
        if scope not in ('personal','shared') or kind not in ('fact','experience','goal','preference','context'):raise ValueError('Invalid memory kind or scope')
        payload=dict(conversation_id=conversation_id,source_quote=source_quote,confirmed=confirmed,scope=scope,kind=kind,supersedes=supersedes)
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_confirm_experience',request_id,payload)
            if replay:return digest
            row=self.domain._get_raw(db,'conversations',conversation_id)
            if row.get('purpose')!='interview_practice' or source_quote not in row['message']:raise ValueError('연습의 실제 사용자 원문에서만 인용할 수 있습니다. AI 예시는 등록하지 않습니다.')
            sourceid=hashlib.sha256(('confirmed:'+request_id).encode()).hexdigest()[:32]
            try:
                prior=self.domain._get_raw(db,'conversations',sourceid)
                if prior.get('confirmation_payload_hash')!=digest:raise ConflictError('같은 확인 요청 ID에 다른 내용을 사용할 수 없습니다.')
            except KeyError:self.domain._put_raw(db,'conversations',dict(id=sourceid,origin='interview_confirmation',purpose='confirmed_experience',message=source_quote,
                linked_source_id=conversation_id,confirmation_payload_hash=digest,status='done',memory_status='pending',created_at=now(),text=''))
        # Existing validator handles exact quotes, privacy clamp, duplicates and corrections.
        duplicate=''  # apply_extraction performs canonical duplicate detection atomically.
        candidates=[dict(source_quote=source_quote,kind=kind,scope=scope,subject='self',supersedes=supersedes,duplicate_of=duplicate)]
        ids=self.store.apply_extraction(sourceid,candidates)
        with self.domain.transaction() as db:
            replay,digest=self._begin(db,'career_confirm_experience',request_id,payload)
            if replay:return digest
            return self._save_receipt(db,'career_confirm_experience',request_id,digest,dict(memory_ids=ids,source_id=sourceid))
