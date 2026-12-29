"""Current writing eligibility, shared by context, keyword and save paths.

This projects accessible originals; it never changes originals or frozen versions.
An excluded experience denies its claims even if another group links them. Mixed
documents expose only exact, currently permitted claim quotations, never a raw
document with a warning attached. Unknown boundaries fail closed for that source.
"""
import copy
import re

from experience_catalog import ExperienceCatalog

OMITTED = '\n\n[작성 제외 내용 생략]\n\n'
EXCERPT = '\n\n[허용된 원문 근거 발췌 경계]\n\n'
NOTE = ('작성에서 제외한 경험의 진술·인용·라벨은 근거로 사용할 수 없습니다. '
        '일부 자료는 허용된 원문 인용만 발췌했습니다. 생략 표시나 발췌 경계를 인용하지 마세요. '
        '과거 작성·제출본은 당시 기록이며 현재 활용 허가를 뜻하지 않습니다.')


def catalog_all(catalog, include_personal=False, query='', include_unused=False):
    return catalog.context_all(include_personal=include_personal, query=query,
                               include_unused=include_unused)


def catalog_for_claims(catalog, claim_ids, document_ids=(), include_personal=False,
                       include_unused=False):
    return catalog.context_for_claims(claim_ids, document_ids=document_ids,
                                     include_personal=include_personal, include_unused=include_unused)


def _ranges(body, phrases):
    ranges = []
    for phrase in phrases:
        parts = phrase.split()
        if parts:
            ranges.extend((m.start(), m.end()) for m in re.finditer(
                r'\s+'.join(re.escape(p) for p in parts), body, re.I))
    return sorted(set(ranges))


class ExperienceUsage:
    def __init__(self, store, include_personal=False):
        self.store = store
        self.include_personal = include_personal
        self.catalog = ExperienceCatalog(store)
        context = catalog_all(self.catalog, include_personal=include_personal, include_unused=True)
        self.excluded = {e['id'] for e in context['items'] if e.get('use_for_applications') is False}
        self.denied = {mid for e in context['items'] if e['id'] in self.excluded
                       for mid in e.get('claim_ids', [])}
        scopes = ('shared', 'personal') if include_personal else ('shared',)
        # Retain the deny decision when a linked source is stale, or before a
        # correction has been relinked by migration. These records only deny;
        # historical/source-stale text can never grant access to an original.
        self.excluded.update(e['id'] for e in store.list('representative_experiences')
                             if e.get('scope') in scopes and e.get('status') in ('active', 'pending')
                             and e.get('use_for_applications') is False)
        self.denied.update(link['claim_id'] for link in store.list('experience_links')
                           if link.get('status') == 'active' and link.get('experience_id') in self.excluded)
        history = {m['id']: m for m in store.list('memories') if m.get('scope') in scopes}
        # Corrections are a chain, not permission to re-enable an excluded item.
        frontier = list(self.denied)
        while frontier:
            claim = history.get(frontier.pop(), {})
            for related in (claim.get('superseded_by'), claim.get('supersedes')):
                if related in history and related not in self.denied:
                    self.denied.add(related); frontier.append(related)
        self.current = {m['id']: m for m in store.active_memories(not include_personal)
                        if m.get('scope') in scopes}
        self.phrases, self.denied_documents = set(), set()
        for mid in self.denied:
            claim = history.get(mid, {})
            self.phrases.update(t for t in (claim.get('content'), claim.get('source_quote'))
                                if isinstance(t, str) and t.strip())
            if claim.get('source_document_id'):
                self.denied_documents.add(claim['source_document_id'])
            for evidence in claim.get('evidence', []):
                if evidence.get('document_id'):
                    self.denied_documents.add(evidence['document_id'])
                quote = evidence.get('quote') or evidence.get('source_quote')
                if isinstance(quote, str) and quote.strip(): self.phrases.add(quote)
        self.memories = [m for mid, m in self.current.items() if mid not in self.denied
                         and not self.contains_excluded(m.get('content', ''))]
        self.allowed = {m['id']: m for m in self.memories}

    def contains_excluded(self, body):
        return bool(isinstance(body, str) and _ranges(body, self.phrases))

    def safe_text(self, body):
        """Redact known excluded spans in duplicate/profile/history channels."""
        if not isinstance(body, str): return body
        ranges = _ranges(body, self.phrases)
        if not ranges: return body
        parts, end = [], 0
        for start, stop in ranges:
            if start > end: parts.append(body[end:start])
            end = max(end, stop)
        if end < len(body): parts.append(body[end:])
        return OMITTED.join(p for p in parts if p.strip())

    def profile(self, profile):
        return {k: self.safe_text(v) if isinstance(v, str) else v for k, v in profile.items()}

    @staticmethod
    def _quotes(claim, document_id):
        if claim.get('source_document_id') == document_id and claim.get('source_quote'):
            yield claim['source_quote']
        for evidence in claim.get('evidence', []):
            if evidence.get('document_id') == document_id:
                quote = evidence.get('quote') or evidence.get('source_quote')
                if isinstance(quote, str) and quote: yield quote

    def document(self, row):
        scopes = ('shared', 'personal') if self.include_personal else ('shared',)
        if row.get('scope') not in scopes or row.get('status') != 'active': return None
        body = row.get('text') or ''
        affected = row['id'] in self.denied_documents or self.contains_excluded(body)
        if not affected: return dict(row)
        denied_ranges = _ranges(body, self.phrases)
        spans = {}
        for claim in self.memories:
            for quote in self._quotes(claim, row['id']):
                # Exact original offsets, also covering repeated quotations.
                for match in re.finditer(re.escape(quote), body):
                    start, end = match.span()
                    if any(start < stop and begin < end for begin, stop in denied_ranges): continue
                    spans.setdefault((start, end), set()).add(claim['id'])
        if not spans: return None
        allowed = [dict(start=a, end=b, text=body[a:b], claim_ids=sorted(ids))
                   for (a, b), ids in sorted(spans.items())]
        return dict(row, text=EXCERPT.join(s['text'] for s in allowed),
                    usage_restricted=True, usage_allowed_spans=allowed, usage_note=NOTE)

    def _context(self, result):
        items = []
        for original in result['items']:
            if original['id'] in self.excluded: continue
            item = copy.deepcopy(original)
            ids = [mid for mid in item.get('claim_ids', []) if mid in self.allowed]
            if not ids: continue
            if ids != item.get('claim_ids', []):
                item['title'] = '작성 허용된 일부 경험'
                item['summary'] = ' '.join(self.allowed[mid]['content'] for mid in ids)
                item['aliases'] = []
                item['facets'] = {}
            item['claim_ids'] = ids
            item['claim_count'] = len(ids)
            docs = {self.allowed[mid].get('source_document_id') for mid in ids}
            docs.update(e.get('document_id') for mid in ids for e in self.allowed[mid].get('evidence', []))
            item['document_ids'] = sorted(d for d in docs if d)
            item['document_count'] = len(item['document_ids'])
            for field in ('title', 'summary'):
                if isinstance(item.get(field), str): item[field] = self.safe_text(item[field])
            item['labels'] = [l for l in item.get('labels', [])
                              if l.get('claim_ids') and set(l['claim_ids']) <= set(ids)
                              and not self.contains_excluded(l.get('term', '') + ' ' + l.get('reason', ''))]
            items.append(item)
        return dict(result, items=items, total=len(items), usage_note=NOTE)

    def context_all(self, query=''):
        return self._context(catalog_all(self.catalog, include_personal=self.include_personal, query=query))

    def context_for_claims(self, claim_ids, document_ids=()):
        return self._context(catalog_for_claims(self.catalog, claim_ids, document_ids,
                                               include_personal=self.include_personal))

    def filter_evidence(self, catalog):
        result = {}
        for eid, original in catalog.items():
            if original.get('memory_id') in self.denied: continue
            if original.get('experience_id') in self.excluded: continue
            if self.denied.intersection(original.get('claim_ids', [])): continue
            ev = dict(original)
            if ev.get('source_type') not in ('job', 'web_research'):
                ev['text'] = self.safe_text(ev.get('text', ''))
                if ev['text'] != original.get('text', ''): ev['usage_note'] = NOTE
            if ev.get('text', '').strip(): result[eid] = ev
        return result

    def validate_reference(self, source_id, quote):
        kind, _, sid = source_id.partition(':')
        if kind == 'memory':
            allowed = self.allowed.get(sid)
            if not allowed or quote not in allowed.get('content', ''):
                raise ValueError('작성에서 제외했거나 현재 허용되지 않은 경험 근거입니다.')
        elif kind == 'document':
            try: doc = self.document(self.store.get('career_documents', sid))
            except KeyError: doc = None
            if not doc or quote not in doc.get('text', ''):
                raise ValueError('작성 제외 내용 또는 현재 허용되지 않은 원문 근거입니다.')
            if doc.get('usage_restricted') and not any(quote in span['text'] for span in doc['usage_allowed_spans']):
                raise ValueError('혼합 원문은 허용된 인용 범위 안에서만 근거로 사용할 수 있습니다.')
        elif self.contains_excluded(quote) or any(quote.strip() and quote.strip() in p for p in self.phrases):
            raise ValueError('작성에서 제외한 경험의 인용은 근거로 사용할 수 없습니다.')

    def validate_refs(self, refs, catalog):
        for ref in refs:
            evidence = catalog[ref['evidence_id']]
            if evidence.get('fact_usage') is False or evidence.get('source_type') == 'experience_catalog_index':
                raise ValueError('경험 관계 색인은 탐색용 메타데이터이며 사실 근거로 사용할 수 없습니다.')
            if (evidence.get('memory_id') in self.denied
                    or evidence.get('experience_id') in self.excluded
                    or self.denied.intersection(evidence.get('claim_ids', []))):
                raise ValueError('작성에서 제외한 대표경험은 근거로 사용할 수 없습니다.')
            self.validate_reference(evidence.get('source_locator', ''), ref['quote'])

    def validate_plan(self, plan, catalog):
        if isinstance(plan, dict):
            if 'source_refs' in plan: self.validate_refs(plan['source_refs'], catalog)
            for key, value in plan.items():
                if key != 'source_refs': self.validate_plan(value, catalog)
        elif isinstance(plan, list):
            for value in plan: self.validate_plan(value, catalog)
        elif isinstance(plan, str): self.validate_body(plan)

    def validate_body(self, body):
        if self.contains_excluded(body):
            raise ValueError('작성에서 제외한 경험의 내용이 포함돼 있습니다. 활용 설정을 먼저 확인해 주세요.')

    def claim_ids_for_reference(self, source_id, quote):
        kind, _, sid = source_id.partition(':')
        if kind == 'memory': return {sid} if sid in self.allowed else set()
        if kind != 'document': return set()
        return {m['id'] for m in self.memories for q in self._quotes(m, sid) if quote in q}

    def claim_ids_for_source(self, source_id, text):
        kind, _, sid = source_id.partition(':')
        if kind == 'memory': return {sid} if sid in self.allowed else set()
        if kind != 'document': return set()
        try: doc = self.document(self.store.get('career_documents', sid))
        except KeyError: return set()
        if not doc or not text: return set()
        body = doc.get('text', '')
        portions = [(m.start(), m.end()) for m in re.finditer(re.escape(text), body)]
        return {claim['id'] for claim in self.memories for q in self._quotes(claim, sid)
                for match in re.finditer(re.escape(q), body)
                if any(match.start() < end and start < match.end() for start, end in portions)}
