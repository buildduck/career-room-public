"""Career Room interview domain: cover letter versions, interview plans, practice sessions,
atomic turns, requests queue, and SQLite runtime ownership.
"""
from contextlib import contextmanager
import copy
import hashlib
import ipaddress
import json
import time
import unicodedata
from urllib.parse import urlparse

from forms import answer_sections, parse_questions
from store import now, uid


class InterviewError(Exception):
    """Base error for interview domain."""
    pass


class ConflictError(InterviewError):
    """Raised on request_id collision, revision conflict, or question/phase mismatch."""
    def __init__(self, message, request_id='', current_state=None, **kwargs):
        super().__init__(message)
        self.request_id = request_id
        self.current_state = current_state
        self.extra = kwargs


# Schemas are also validated locally: outputSchema alone is not a trust boundary.
def obj(properties, required=None):
    return {'type': 'object', 'additionalProperties': False,
            'required': list(properties) if required is None else required, 'properties': properties}


def arr(items, minimum=0, maximum=None):
    value = {'type': 'array', 'items': items, 'minItems': minimum}
    if maximum is not None:
        value['maxItems'] = maximum
    return value


TEXT = {'type': 'string', 'minLength': 1}
_REF_SCHEMA = obj({'evidence_id': TEXT, 'quote': TEXT})
COMPANY_RESEARCH_SCHEMA = obj({'sources': arr(obj({
    'type': {'type': 'string', 'enum': ['official', 'anecdote', 'unverified']},
    'title': TEXT, 'url': TEXT, 'date': {'type': 'string'},
    'excerpt': {'type': 'string', 'minLength': 1, 'maxLength': 4000}
}), maximum=10)})
CHUNK_ANALYSIS_SCHEMA = obj({
    'summary': {'type': 'string', 'minLength': 1, 'maxLength': 1200},
    'competencies': arr(TEXT, maximum=12), 'experiences': arr(TEXT, maximum=12),
    'source_quotes': arr({'type': 'string', 'minLength': 1, 'maxLength': 1200}, 1, 5),
    'suggested_questions': arr(obj({'question': TEXT, 'intent': TEXT, 'quote': TEXT}), maximum=5)
})
_CORE_ANSWER_ITEM = obj({
    'target_30s': TEXT, 'target_60s': TEXT, 'target_90s': TEXT,
    'keywords': arr(TEXT, 1, 12), 'source_refs': arr(_REF_SCHEMA)
})
INTERVIEW_PLAN_SCHEMA = obj({
    'short_brief': TEXT,
    'core_answers': obj({k: _CORE_ANSWER_ITEM for k in ('self_intro', 'motivation', 'experience')}),
    'questions': arr(obj({'question': TEXT, 'reason': TEXT,
                          'competencies': arr(TEXT), 'source_refs': arr(_REF_SCHEMA),
                          'followups': arr(TEXT)}), 8, 12),
    'story_cards': arr(obj({**{k: TEXT for k in ('situation', 'role', 'action', 'choice_reason', 'result', 'learning')},
                            'source_refs': arr(_REF_SCHEMA)})),
    'difficult_questions': arr(obj({'question': TEXT, 'reason': TEXT,
                                    'suggested_direction': TEXT, 'source_refs': arr(_REF_SCHEMA)})),
    'reverse_questions': arr(TEXT, 3, 5), 'needs_confirmation': arr(TEXT)
})


def validate_schema(value, schema, path='response'):
    """Small strict validator for the JSON Schema subset used by this product."""
    typ = schema.get('type')
    valid = {'object': isinstance(value, dict), 'array': isinstance(value, list),
             'string': isinstance(value, str), 'integer': type(value) is int,
             'boolean': type(value) is bool, 'number': type(value) in (int, float),
             'null': value is None}
    types = typ if isinstance(typ, list) else [typ]
    if typ and not any(valid.get(t, False) for t in types):
        raise ValueError(f'{path}: expected {typ}')
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError(f'{path}: invalid enum value')
    if isinstance(value, dict):
        for key in schema.get('required', []):
            if key not in value:
                raise ValueError(f'{path}.{key}: required')
        props = schema.get('properties', {})
        if schema.get('additionalProperties') is False and set(value) - set(props):
            raise ValueError(f'{path}: unexpected fields')
        for key, child in props.items():
            if key in value:
                validate_schema(value[key], child, f'{path}.{key}')
    elif isinstance(value, list):
        lo, hi = schema.get('minItems', 0), schema.get('maxItems')
        if len(value) < lo or (hi is not None and len(value) > hi):
            raise ValueError(f'{path} count must be between {lo} and {hi}')
        for i, child in enumerate(value):
            validate_schema(child, schema.get('items', {}), f'{path}[{i}]')
    elif isinstance(value, str):
        if schema.get('minLength', 0) and not value.strip():
            raise ValueError(f'{path}: non-empty string required')
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', float('inf')):
            raise ValueError(f'{path}: invalid string length')
    elif type(value) in (int, float):
        if value < schema.get('minimum', -float('inf')) or value > schema.get('maximum', float('inf')):
            raise ValueError(f'{path}: out of range')


def is_safe_url(url):
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or '').lower().rstrip('.')
        if parsed.scheme not in ('http', 'https') or parsed.username or parsed.password or not host:
            return False
        if host == 'localhost' or host.endswith(('.local', '.internal', '.localhost')):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return '.' in host and not host.isdigit()
    except ValueError:
        return False


def chunk_text(text, budget=24000):
    """Partition verbatim text, preferring paragraph boundaries without losing whitespace."""
    chunks = []
    offset = 0
    while offset < len(text):
        end = min(offset + budget, len(text))
        if end < len(text):
            boundary = text.rfind('\n\n', offset + budget // 2, end)
            if boundary >= 0:
                end = boundary + 2
        chunks.append(text[offset:end])
        offset = end
    return chunks


def build_evidence_catalog(plan, company_sources=None):
    """Server IDs and complete originals. Submitted prose is a claim, not proof."""
    catalog = {}
    basis = plan.get('basis_version_id') or plan.get('id', '')

    def add(prefix, text, kind, source_type, locator, **extra):
        if not isinstance(text, str) or not text.strip():
            return
        digest = hashlib.sha256((basis + ':' + locator + ':' + text).encode()).hexdigest()[:12]
        eid = f'ev_{prefix}_{digest}'
        catalog[eid] = dict(id=eid, text=text, kind=kind, source_type=source_type,
                            source_locator=locator, created_at=plan.get('created_at', now()), **extra)

    for i, answer in enumerate(plan.get('basis_answers') or []):
        number = answer.get('number')
        add(f'ans_{number}_{i}', answer.get('text', ''),
            'submitted_claim' if plan.get('basis_type') == 'submitted' else 'draft_claim',
            'cover_letter', f'answer:{number}:{i}', question_number=number,
            limitations='지원서에 쓴 주장입니다. 독립 증빙으로 취급하지 않습니다.')
    profile = plan.get('profile_snapshot') or {}
    for field in ('resume', 'role', 'preferences'):
        add('resume' if field == 'resume' else f'profile_{field}', profile.get(field, ''),
            'user_claim', 'resume' if field == 'resume' else 'profile', f'profile:{field}',
            limitations='사용자 프로필의 확인된 범위에서만 사용합니다.')
    for mem in plan.get('memories_snapshot') or []:
        add(f"mem_{mem.get('id', '')}", mem.get('content') or mem.get('source_quote') or '',
            'user_claim', 'memory', f"memory:{mem.get('id', '')}",
            supersedes=mem.get('supersedes', ''), memory_id=mem.get('id', ''),
            confirmed_at=mem.get('updated_at') or mem.get('created_at', ''),
            limitations='생성 당시 유효한 공유 기억입니다. 정정 연결 자체는 충돌 판정이 아닙니다.')
    job = plan.get('job_snapshot') or {}
    add('job', job.get('description', ''), 'job_posting', 'job', f"job:{job.get('id', '')}",
        limitations='해당 회사 채용공고 원문입니다.')
    for i, source in enumerate(company_sources or []):
        add(f'web_{i}', source['excerpt'], source['type'], 'web_research', source['url'],
            title=source['title'], url=source['url'], date=source['date'],
            limitations='모델이 검색해 반환한 출처입니다. 서버가 페이지 내용의 진위를 확인한 것은 아닙니다.')
    return catalog


def validate_source_refs(refs, catalog, item_name=''):
    try:
        validate_schema(refs, arr(_REF_SCHEMA), item_name or 'source_refs')
        for i, ref in enumerate(refs):
            eid = ref['evidence_id']
            if eid not in catalog:
                raise ValueError(f'{item_name} ref[{i}]: unknown evidence_id {eid}')
            if ref['quote'] not in catalog[eid]['text']:
                raise ValueError(f'{item_name} ref[{i}]: quote is not an exact substring')
    except ValueError as exc:
        return False, str(exc)
    return True, None


def validate_plan_response(data, catalog):
    try:
        validate_schema(data, INTERVIEW_PLAN_SCHEMA)
        groups = list(data['core_answers'].values()) + data['questions'] + data['story_cards'] + data['difficult_questions']
        for i, item in enumerate(groups):
            ok, error = validate_source_refs(item['source_refs'], catalog, f'item[{i}]')
            if not ok:
                raise ValueError(error)
    except ValueError as exc:
        return False, str(exc)
    return True, None


def render_plan_markdown(plan):
    """Render a structured interview plan into Markdown compatible with legacy summary views."""
    if not plan or not isinstance(plan, dict):
        return ""

    if 'questions' not in plan and 'markdown' in plan:
        return plan['markdown']

    lines = []
    company = plan.get('company', '')
    title = plan.get('title', '')
    lines.append(f"# 면접 준비 요약: {company} - {title}".strip())
    lines.append("")

    brief = plan.get('short_brief', '')
    if brief:
        lines.append(f"### 전략 브리핑\n{brief}\n")

    co_research = plan.get('company_research') or []
    if co_research:
        lines.append("## 회사·직무 핵심 (출처 포함)")
        for src in co_research:
            stype = src.get('type', 'unverified')
            type_label = {'official': '공식 정보', 'anecdote': '후기/전언', 'unverified': '미확인'}.get(stype, stype)
            title_str = src.get('title', '웹 출처')
            date_str = f" ({src['date']})" if src.get('date') else ""
            url_str = f" [{src['url']}]" if src.get('url') else ""
            lines.append(f"- **[{type_label}] {title_str}**{date_str}{url_str}")
            if src.get('excerpt'):
                lines.append(f"  > {src['excerpt']}")
        lines.append("")

    core = plan.get('core_answers') or {}
    if core:
        lines.append("## 핵심 답변 (30초 / 60초 / 90초)")
        labels = {
            'self_intro': '자기소개',
            'motivation': '지원동기',
            'experience': '핵심 직무 경험'
        }
        for k, label in labels.items():
            item = core.get(k)
            if item and isinstance(item, dict):
                lines.append(f"### {label}")
                kws = item.get('keywords') or []
                if kws:
                    lines.append(f"- **키워드**: {', '.join(kws)}")
                t30 = item.get('target_30s') or item.get('30s', '')
                t60 = item.get('target_60s') or item.get('60s', '')
                t90 = item.get('target_90s') or item.get('90s', '')
                if t30:
                    lines.append(f"- **30초 답변**: {t30}")
                if t60:
                    lines.append(f"- **60초 답변**: {t60}")
                if t90:
                    lines.append(f"- **90초 답변**: {t90}")
                lines.append("")

    questions = plan.get('questions') or []
    if questions:
        lines.append(f"## 예상 질문 ({len(questions)}개)")
        for idx, q in enumerate(questions):
            num = q.get('number', idx + 1)
            q_text = q.get('question', '')
            lines.append(f"### 문항 {num}. {q_text}")
            if q.get('reason'):
                lines.append(f"- **질문 의도**: {q['reason']}")
            comps = q.get('competencies') or []
            if comps:
                lines.append(f"- **핵심 역량**: {', '.join(comps)}")
            refs = q.get('source_refs') or []
            if refs:
                ref_strs = [f'"{r.get("quote", "")}" ({r.get("evidence_id", "")})' for r in refs if r.get('quote')]
                if ref_strs:
                    lines.append(f"- **근거**: {'; '.join(ref_strs)}")
            followups = q.get('followups') or []
            if followups:
                lines.append("- **예상 꼬리 질문**:")
                for fu in followups:
                    lines.append(f"  - {fu}")
            lines.append("")

    cards = plan.get('story_cards') or plan.get('experience_cards') or []
    if cards:
        lines.append("## 내 경험 STAR 답변")
        for idx, c in enumerate(cards):
            sit = c.get('situation', f"경험 {idx+1}")
            role = c.get('role') or c.get('my_role', '')
            act = c.get('action', '')
            why = c.get('choice_reason', '')
            res = c.get('result', '')
            learn = c.get('learning', '')
            lines.append(f"### 경험 {idx+1}. {sit}")
            if role:
                lines.append(f"- **본인 역할**: {role}")
            if act:
                lines.append(f"- **행동**: {act}")
            if why:
                lines.append(f"- **선택 이유**: {why}")
            if res:
                lines.append(f"- **결과**: {res}")
            if learn:
                lines.append(f"- **배움**: {learn}")
            refs = c.get('source_refs') or c.get('refs') or []
            if refs:
                ref_strs = [f'"{r.get("quote", "")}" ({r.get("evidence_id", "")})' for r in refs if r.get('quote')]
                if ref_strs:
                    lines.append(f"- **근거**: {'; '.join(ref_strs)}")
            lines.append("")

    diffs = plan.get('difficult_questions') or []
    if diffs:
        lines.append("## 까다로운 질문 대비")
        for idx, dq in enumerate(diffs):
            lines.append(f"### {idx+1}. {dq.get('question', '')}")
            if dq.get('reason'):
                lines.append(f"- **취약점/질문 배경**: {dq['reason']}")
            if dq.get('suggested_direction'):
                lines.append(f"- **답변 방향**: {dq['suggested_direction']}")
            lines.append("")

    reverse = plan.get('reverse_questions') or []
    if reverse:
        lines.append("## 면접관에게 할 질문 (역질문)")
        for idx, rq in enumerate(reverse):
            q_str = rq.get('question') if isinstance(rq, dict) else str(rq)
            lines.append(f"{idx+1}. {q_str}")
        lines.append("")

    needs = plan.get('needs_confirmation') or []
    if needs:
        lines.append("## 지원서 일관성 및 당일 확인 필요 사항")
        for n in needs:
            lines.append(f"- [ ] {n}")
        lines.append("")

    return "\n".join(lines).strip()


class Interviews:
    def __init__(self, store):
        self.store = store
        with self.store.lock:
            self.store.db.execute('PRAGMA journal_mode=WAL')
            self.store.db.execute('PRAGMA busy_timeout = 5000')

    @contextmanager
    def transaction(self):
        """Immediate transactional execution avoiding intermediate Store commits."""
        with self.store.lock:
            self.store.db.execute('BEGIN IMMEDIATE')
            try:
                yield self.store.db
                self.store.db.commit()
            except Exception:
                self.store.db.rollback()
                raise

    def _get_raw(self, cursor, kind, identifier):
        row = cursor.execute('SELECT data FROM records WHERE kind=? AND id=?', (kind, identifier)).fetchone()
        if not row:
            raise KeyError(identifier)
        return json.loads(row[0])

    def _put_raw(self, cursor, kind, data):
        cursor.execute(
            'INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
            (kind, data['id'], json.dumps(data, ensure_ascii=False))
        )
        return data

    def _list_raw(self, cursor, kind):
        rows = cursor.execute('SELECT data FROM records WHERE kind=? ORDER BY rowid DESC', (kind,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def _get_profile_raw(self, cursor):
        row = cursor.execute("SELECT data FROM records WHERE kind='profile' AND id='current'").fetchone()
        if row:
            return json.loads(row[0])
        return dict(name='', role='', location='', preferences='', resume='', revision=0)

    def _active_memories_raw(self, cursor, shared_only=True):
        rows = cursor.execute("SELECT data FROM records WHERE kind='memories'").fetchall()
        memories = [json.loads(r[0]) for r in rows]
        usable = {m['id'] for m in self.store.active_memories(shared_only)}
        return [m for m in memories if m['id'] in usable]

    def _canonical_hash(self, payload):
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    def _validate_request_id(self, request_id):
        if not isinstance(request_id, str) or not (1 <= len(request_id.strip()) <= 200):
            raise ValueError('request_id: expected string of 1 to 200 characters')
        return request_id.strip()

    def _check_idempotent(self, cursor, operation, request_id, payload, current_state=None):
        clean_request_id = self._validate_request_id(request_id)
        payload_hash = self._canonical_hash(payload)
        row = cursor.execute('SELECT data FROM records WHERE kind=? AND id=?', ('interview_mutations', clean_request_id)).fetchone()
        if row:
            existing = json.loads(row[0])
            if existing.get('operation') == operation and existing.get('payload_hash') == payload_hash:
                receipt = dict(existing.get('receipt', {}))
                receipt['replay'] = True
                return True, receipt
            raise ConflictError(
                f"Request ID conflict: '{clean_request_id}' was already used with a different operation or payload.",
                request_id=clean_request_id,
                current_state=current_state,
                existing_operation=existing.get('operation'),
                operation=operation
            )
        return False, payload_hash

    def _record_mutation(self, cursor, operation, request_id, payload_hash, receipt):
        record = {
            'id': request_id,
            'operation': operation,
            'payload_hash': payload_hash,
            'receipt': receipt,
            'created_at': now()
        }
        self._put_raw(cursor, 'interview_mutations', record)

    def _parse_and_build_answers(self, questions, raw_markdown, kind):
        """Parse sections into unified answer list with 'text' key. Entire body preserved if no headings."""
        sections = answer_sections(raw_markdown)
        if not sections:
            answers = [{
                'number': 1 if len(questions) == 1 else None,
                'title': '전체 제출본' if kind == 'submitted' else '전체 초안',
                'question_text': questions[0]['text'] if len(questions) == 1 else '',
                'text': raw_markdown,
                'is_full_document': True
            }]
            missing_questions = [
                {'number': q['number'], 'question_text': q['text'], 'missing': True}
                for q in questions
            ] if len(questions) > 1 else []
        else:
            by_number = {q['number']: q['text'] for q in questions}
            answers = []
            found_numbers = set()
            for s in sections:
                num = s['number']
                found_numbers.add(num)
                answers.append({
                    'number': num,
                    'title': s.get('title', f'문항 {num}'),
                    'question_text': by_number.get(num, ''),
                    'text': s['body']
                })
            missing_questions = [
                {'number': q['number'], 'question_text': q['text'], 'missing': True}
                for q in questions if q['number'] not in found_numbers
            ]
        return answers, missing_questions

    # -------------------------------------------------------------------------
    # Application versions & Draft Basis Snapshot
    # -------------------------------------------------------------------------

    def freeze_version(self, application_id, request_id, kind='submitted', markdown=None):
        """Freeze cover letter version into immutable application_versions. kind must be submitted|draft."""
        if kind not in ('submitted', 'draft'):
            raise ValueError("kind must be 'submitted' or 'draft'")
        self._validate_request_id(request_id)

        payload = {
            'application_id': application_id,
            'kind': kind,
            'markdown': markdown
        }
        with self.transaction() as db:
            is_replay, receipt_or_hash = self._check_idempotent(db, 'freeze_version', request_id, payload)
            if is_replay:
                return receipt_or_hash

            app = self._get_raw(db, 'applications', application_id)
            if app.get('status') != 'done':
                raise ValueError('초안이 완성된 지원서만 버전을 확정할 수 있습니다.')

            raw_markdown = app.get('markdown', '') if markdown is None else markdown
            if not isinstance(raw_markdown, str) or not raw_markdown.strip():
                raise ValueError('제출본 본문이 비어 있습니다.')

            questions = parse_questions(app.get('questions', ''))
            answers, missing_questions = self._parse_and_build_answers(questions, raw_markdown, kind)
            # Native structured bodies are authoritative: parsing Markdown would strip
            # whitespace/formatting and break the reviewed exact-text contract.
            native_answers = app.get('answers') or []
            if markdown is None and native_answers and all(
                    type(a.get('number')) is int and 'question' in a and 'text' in a
                    for a in native_answers):
                answers = [dict(copy.deepcopy(a), title=a['question'], question_text=a['question'])
                           for a in native_answers]
                missing_questions = [dict(number=q['number'], question_text=q['text'], missing=True)
                                     for q in questions if q['number'] not in {a['number'] for a in answers}]

            existing_versions = [
                v for v in self._list_raw(db, 'application_versions')
                if v.get('application_id') == application_id
            ]
            version_number = len(existing_versions) + 1
            version_id = uid()
            timestamp = now()
            sha256 = hashlib.sha256(raw_markdown.encode('utf-8')).hexdigest()

            version = {
                'id': version_id,
                'application_id': application_id,
                'version_number': version_number,
                'kind': kind,
                'confirmed_at': timestamp if kind == 'submitted' else None,
                'captured_at': timestamp,
                'sha256': sha256,
                'markdown': raw_markdown,
                'answers': answers,
                'missing_questions': missing_questions,
                'created_at': timestamp,
                'updated_at': timestamp
            }
            if markdown is None and app.get('reader_review_by_question'):
                # Local import avoids the shared domain module's circular dependency.
                from reader_review import summary
                version.update(reader_review=summary(app),
                               reader_review_id=app.get('reader_review_id'),
                               reader_review_by_question=copy.deepcopy(app['reader_review_by_question']))
            if markdown is None and app.get('writing_quality_by_question'):
                # Preserve the audit that belongs to these exact submitted bodies.
                # External submissions never inherit a draft's content review.
                for key in ('writing_plan_id','writing_quality_by_question','writing_quality','context_id'):
                    if key in app:
                        version[key]=copy.deepcopy(app[key])
            self._put_raw(db, 'application_versions', version)

            if kind == 'submitted':
                app['latest_submitted_version_id'] = version_id
                app['updated_at'] = timestamp
                self._put_raw(db, 'applications', app)

            self._record_mutation(db, 'freeze_version', request_id, receipt_or_hash, version)
            return version

    def draft_basis_snapshot(self, application_id):
        """Read-only helper to inspect current basis state for an application."""
        with self.store.lock:
            app = self.store.get('applications', application_id)
            if app.get('status') != 'done':
                raise ValueError('초안이 완성된 지원서만 면접 준비 기준으로 사용할 수 있습니다.')

            versions = [
                v for v in self.store.list('application_versions')
                if v.get('application_id') == application_id and v.get('kind') == 'submitted'
            ]
            versions.sort(key=lambda v: (v.get('version_number', 0), v.get('confirmed_at', '')), reverse=True)
            latest_submitted = versions[0] if versions else None

            if latest_submitted:
                basis_type = 'submitted'
                basis_version_id = latest_submitted['id']
                basis_confirmed_at = latest_submitted['confirmed_at']
                basis_captured_at = latest_submitted.get('captured_at', latest_submitted['confirmed_at'])
                basis_markdown = latest_submitted['markdown']
                basis_answers = latest_submitted.get('answers', [])
                missing_questions = latest_submitted.get('missing_questions', [])
            else:
                basis_type = 'draft'
                basis_version_id = None
                basis_confirmed_at = None
                basis_captured_at = app.get('edited_at') or app.get('updated_at') or app.get('created_at')
                basis_markdown = app.get('markdown', '')
                questions = parse_questions(app.get('questions', ''))
                basis_answers, missing_questions = self._parse_and_build_answers(questions, basis_markdown, 'draft')

            profile = self.store.profile()
            job = app.get('job_snapshot') or self.store.get('jobs', app['job_id'])
            memories = self.store.active_memories(shared_only=True)
            profile_revision = profile.get('revision', 0)
            memory_sig = f"{len(memories)}:{max((m.get('updated_at', '') for m in memories), default='')}"
            source_sig = f"profile:{profile_revision}|memory:{memory_sig}|basis:{basis_type}:{basis_version_id or basis_captured_at}"

            return {
                'application_id': application_id,
                'basis_type': basis_type,
                'basis_version_id': basis_version_id,
                'basis_confirmed_at': basis_confirmed_at,
                'basis_captured_at': basis_captured_at,
                'basis_markdown': basis_markdown,
                'basis_answers': basis_answers,
                'missing_questions': missing_questions,
                'profile_snapshot': profile,
                'job_snapshot': job,
                'memories_snapshot': memories,
                'profile_revision': profile_revision,
                'memory_signature': memory_sig,
                'source_signature': source_sig
            }

    # -------------------------------------------------------------------------
    # Preparation & Plans
    # -------------------------------------------------------------------------

    def prepare(self, application_id, request_id, stage='unknown', scheduled_at='', notes='', model=''):
        """Enqueue interview preparation plan and AI request, reading and freezing basis within same transaction."""
        self._validate_request_id(request_id)
        if stage not in ('unknown', 'practical', 'executive', 'other'):
            raise ValueError("stage: expected one of ('unknown', 'practical', 'executive', 'other')")
        if not isinstance(model, str) or len(model) > 200:
            raise ValueError('model: expected string of at most 200 characters')
        if not isinstance(notes, str) or len(notes) > 5000:
            raise ValueError('notes: expected string of at most 5000 characters')
        if not isinstance(scheduled_at, str) or len(scheduled_at) > 100:
            raise ValueError('scheduled_at: expected string of at most 100 characters')

        payload = {
            'application_id': application_id,
            'stage': stage,
            'scheduled_at': scheduled_at,
            'notes': notes,
            'model': model
        }

        with self.transaction() as db:
            is_replay, receipt_or_hash = self._check_idempotent(db, 'prepare', request_id, payload)
            if is_replay:
                return receipt_or_hash

            app = self._get_raw(db, 'applications', application_id)
            if app.get('status') != 'done':
                raise ValueError('초안이 완성된 지원서만 면접을 준비할 수 있습니다.')

            versions = [
                v for v in self._list_raw(db, 'application_versions')
                if v.get('application_id') == application_id and v.get('kind') == 'submitted'
            ]
            versions.sort(key=lambda v: (v.get('version_number', 0), v.get('confirmed_at', '')), reverse=True)
            latest_submitted = versions[0] if versions else None

            timestamp = now()
            if latest_submitted:
                basis_type = 'submitted'
                basis_version_id = latest_submitted['id']
                basis_confirmed_at = latest_submitted['confirmed_at']
                basis_captured_at = latest_submitted.get('captured_at', latest_submitted['confirmed_at'])
                basis_markdown = latest_submitted['markdown']
                basis_answers = latest_submitted.get('answers', [])
                missing_questions = latest_submitted.get('missing_questions', [])
            else:
                basis_type = 'draft'
                basis_confirmed_at = None
                basis_captured_at = timestamp
                basis_markdown = app.get('markdown', '')
                questions = parse_questions(app.get('questions', ''))
                basis_answers, missing_questions = self._parse_and_build_answers(questions, basis_markdown, 'draft')

                all_versions = [
                    v for v in self._list_raw(db, 'application_versions')
                    if v.get('application_id') == application_id
                ]
                draft_version_id = uid()
                draft_version = {
                    'id': draft_version_id,
                    'application_id': application_id,
                    'version_number': len(all_versions) + 1,
                    'kind': 'draft',
                    'confirmed_at': None,
                    'captured_at': basis_captured_at,
                    'sha256': hashlib.sha256(basis_markdown.encode('utf-8')).hexdigest(),
                    'markdown': basis_markdown,
                    'answers': basis_answers,
                    'missing_questions': missing_questions,
                    'created_at': timestamp,
                    'updated_at': timestamp
                }
                self._put_raw(db, 'application_versions', draft_version)
                basis_version_id = draft_version_id

            profile = self._get_profile_raw(db)
            job = app.get('job_snapshot') or self._get_raw(db, 'jobs', app['job_id'])
            memories = self._active_memories_raw(db, shared_only=True)
            profile_revision = profile.get('revision', 0)
            memory_sig = f"{len(memories)}:{max((m.get('updated_at', '') for m in memories), default='')}"
            source_sig = f"profile:{profile_revision}|memory:{memory_sig}|basis:{basis_type}:{basis_version_id}"

            plan_id = uid()
            plan = {
                'id': plan_id,
                'application_id': application_id,
                'status': 'queued',  # queued -> generating -> ready / error
                'stage': stage,
                'scheduled_at': scheduled_at,
                'notes': notes,
                'model': model,
                'basis_type': basis_type,
                'basis_version_id': basis_version_id,
                'basis_confirmed_at': basis_confirmed_at,
                'basis_captured_at': basis_captured_at,
                'basis_markdown': basis_markdown,
                'basis_answers': basis_answers,
                'missing_questions': missing_questions,
                'profile_snapshot': profile,
                'job_snapshot': job,
                'memories_snapshot': memories,
                'profile_revision': profile_revision,
                'memory_signature': memory_sig,
                'source_signature': source_sig,
                'company': job.get('company', ''),
                'title': job.get('title', ''),
                'questions': [],
                'experience_cards': [],
                'error': '',
                'created_at': timestamp,
                'updated_at': timestamp
            }
            self._put_raw(db, 'interview_plans', plan)

            request_id_internal = uid()
            request_record = {
                'id': request_id_internal,
                'request_id': request_id,
                'kind': 'prepare',
                'target_id': plan_id,
                'session_id': None,
                'application_id': application_id,
                'status': 'queued',  # queued -> running -> done / error / canceled
                'attempt': 0,
                'attempt_nonce': '',
                'claimed_by': None,
                'claimed_at': None,
                'result': None,
                'error': '',
                'created_at': timestamp,
                'updated_at': timestamp
            }
            self._put_raw(db, 'interview_requests', request_record)

            app['latest_interview_plan_id'] = plan_id
            app['updated_at'] = timestamp
            self._put_raw(db, 'applications', app)

            receipt = {'plan': plan, 'request': request_record}
            self._record_mutation(db, 'prepare', request_id, receipt_or_hash, receipt)
            return receipt

    def get_plan(self, plan_id):
        """Retrieve interview plan, decorating with basis_kind, confirmed_at, and stale status."""
        with self.store.lock:
            plan = self.store.get('interview_plans', plan_id)
            res = dict(plan)
            res['basis_kind'] = plan.get('basis_type', 'draft')
            res['confirmed_at'] = plan.get('basis_confirmed_at')

            is_stale = False
            app_id = plan.get('application_id')
            if app_id:
                try:
                    app = self.store.get('applications', app_id)
                    current_profile = self.store.profile()
                    if current_profile.get('revision', 0) != plan.get('profile_revision', 0):
                        is_stale = True

                    memories = self.store.active_memories(shared_only=True)
                    current_mem_sig = f"{len(memories)}:{max((m.get('updated_at', '') for m in memories), default='')}"
                    if current_mem_sig != plan.get('memory_signature', ''):
                        is_stale = True

                    if plan.get('basis_type') == 'draft':
                        current_md = app.get('markdown', '')
                        if current_md != plan.get('basis_markdown', ''):
                            is_stale = True

                    versions = [
                        v for v in self.store.list('application_versions')
                        if v.get('application_id') == app_id and v.get('kind') == 'submitted'
                    ]
                    versions.sort(key=lambda v: (v.get('version_number', 0), v.get('confirmed_at', '')), reverse=True)
                    latest_sub = versions[0] if versions else None
                    latest_sub_id = latest_sub['id'] if latest_sub else None

                    if plan.get('basis_type') == 'submitted':
                        if plan.get('basis_version_id') != latest_sub_id:
                            is_stale = True
                    else:
                        if latest_sub_id is not None:
                            is_stale = True
                except KeyError:
                    pass

            res['stale'] = is_stale
            return res

    def get_evidence(self, plan_id, evidence_id):
        """Lookup evidence item by id from plan's evidence catalog."""
        plan = self.get_plan(plan_id)
        catalog = plan.get('evidence_catalog') or {}
        if isinstance(catalog, dict):
            return catalog.get(evidence_id)
        elif isinstance(catalog, list):
            for item in catalog:
                if item.get('id') == evidence_id:
                    return item
        return None

    # -------------------------------------------------------------------------
    # Sessions & Questions
    # -------------------------------------------------------------------------

    def start(self, plan_id, request_id, mode='practice', question_ids=None):
        """Start active interview practice or real mode session from ready plan."""
        if mode not in ('practice', 'real'):
            raise ValueError("mode must be 'practice' or 'real'")
        self._validate_request_id(request_id)

        payload = {
            'plan_id': plan_id,
            'mode': mode,
            'question_ids': question_ids
        }
        with self.transaction() as db:
            is_replay, receipt_or_hash = self._check_idempotent(db, 'start', request_id, payload)
            if is_replay:
                return receipt_or_hash

            plan = self._get_raw(db, 'interview_plans', plan_id)
            if plan.get('status') != 'ready':
                raise ValueError('준비가 완료된(ready) 면접 자료만 세션을 시작할 수 있습니다.')

            all_questions = plan.get('questions', [])
            if not all_questions:
                raise ValueError('면접 질문을 찾을 수 없습니다.')

            valid_qids = [q['id'] for q in all_questions if 'id' in q]
            valid_set = set(valid_qids)

            if question_ids is not None:
                if not isinstance(question_ids, list) or isinstance(question_ids, (str, bytes)):
                    raise ValueError('question_ids: expected list of question IDs')
                if not (1 <= len(question_ids) <= 5):
                    raise ValueError('question_ids: must contain between 1 and 5 question IDs')
                if len(set(question_ids)) != len(question_ids):
                    raise ValueError('question_ids: must contain unique question IDs')
                for qid in question_ids:
                    if not isinstance(qid, str) or qid not in valid_set:
                        raise ValueError(f"question_ids: invalid or unknown question_id '{qid}'")
                selected_ids = list(question_ids)
            else:
                selected_ids = valid_qids[:min(5, len(valid_qids))]

            if not selected_ids:
                raise ValueError('선택된 유효한 면접 질문이 없습니다.')

            session_id = uid()
            timestamp = now()
            session = {
                'id': session_id,
                'plan_id': plan_id,
                'application_id': plan['application_id'],
                'mode': mode,
                'status': 'active',  # active / paused / completed / abandoned
                'phase': 'question',  # question / processing / feedback / finished
                'question_ids': selected_ids,
                'current_index': 0,
                'current_question_id': selected_ids[0],
                'revision': 1,
                'drafts': {},
                'last_turn_id': None,
                'created_at': timestamp,
                'updated_at': timestamp
            }
            self._put_raw(db, 'interview_sessions', session)
            self._record_mutation(db, 'start', request_id, receipt_or_hash, session)
            return session

    def get_session(self, session_id):
        """Retrieve session and turns, querying only selected session turns via json_extract."""
        with self.store.lock:
            session = self.store.get('interview_sessions', session_id)
            rows = self.store.db.execute(
                "SELECT data FROM records WHERE kind='interview_turns' AND json_extract(data, '$.session_id')=? ORDER BY rowid ASC",
                (session_id,)
            ).fetchall()
            turns = [json.loads(r[0]) for r in rows]

            is_real_uncompleted = (session.get('mode') == 'real' and session.get('status') != 'completed')
            sanitized_turns = []
            for turn in turns:
                t_copy = dict(turn)
                if is_real_uncompleted:
                    t_copy.pop('evaluation', None)
                    t_copy.pop('feedback', None)
                    t_copy.pop('criteria', None)
                    t_copy.pop('examples', None)
                    t_copy['evaluation_status'] = 'hidden_until_completion'
                sanitized_turns.append(t_copy)

            out = dict(session)
            out['turns'] = sanitized_turns
            return out

    def list_for_application(self, application_id):
        """Summarize interview records for application excluding large texts and turns."""
        with self.store.lock:
            raw_plans = [p for p in self.store.list('interview_plans') if p.get('application_id') == application_id]
            plans = []
            for p in raw_plans:
                plans.append({
                    'id': p.get('id'),
                    'application_id': p.get('application_id'),
                    'status': p.get('status'),
                    'stage': p.get('stage'),
                    'scheduled_at': p.get('scheduled_at'),
                    'notes': p.get('notes'),
                    'company': p.get('company'),
                    'title': p.get('title'),
                    'basis_type': p.get('basis_type'),
                    'basis_version_id': p.get('basis_version_id'),
                    'question_count': len(p.get('questions', [])),
                    'created_at': p.get('created_at'),
                    'updated_at': p.get('updated_at')
                })

            raw_sessions = [s for s in self.store.list('interview_sessions') if s.get('application_id') == application_id]
            sessions = []
            for s in raw_sessions:
                sessions.append({
                    'id': s.get('id'),
                    'plan_id': s.get('plan_id'),
                    'application_id': s.get('application_id'),
                    'mode': s.get('mode'),
                    'status': s.get('status'),
                    'phase': s.get('phase'),
                    'current_index': s.get('current_index'),
                    'revision': s.get('revision'),
                    'question_count': len(s.get('question_ids', [])),
                    'created_at': s.get('created_at'),
                    'updated_at': s.get('updated_at')
                })

            raw_versions = [v for v in self.store.list('application_versions') if v.get('application_id') == application_id]
            versions = []
            for v in raw_versions:
                versions.append({
                    'id': v.get('id'),
                    'application_id': v.get('application_id'),
                    'version_number': v.get('version_number'),
                    'kind': v.get('kind'),
                    'confirmed_at': v.get('confirmed_at'),
                    'captured_at': v.get('captured_at'),
                    'sha256': v.get('sha256'),
                    'answer_count': len(v.get('answers', [])),
                    'missing_count': len(v.get('missing_questions', []))
                })

            return {
                'plans': plans,
                'sessions': sessions,
                'versions': versions
            }

    # -------------------------------------------------------------------------
    # Drafts & Answer Submissions
    # -------------------------------------------------------------------------

    def save_draft(self, session_id, request_id, question_id, revision, text):
        """Save unsubmitted draft for current question, guarded by revision and phase."""
        self._validate_request_id(request_id)
        if type(revision) is not int or isinstance(revision, bool):
            raise ValueError('revision: expected integer, not boolean')
        if not isinstance(text, str) or len(text) > 12000:
            raise ValueError('text: draft text must be string of at most 12000 characters')

        payload = {
            'session_id': session_id,
            'question_id': question_id,
            'revision': revision,
            'text': text
        }
        with self.transaction() as db:
            session = self._get_raw(db, 'interview_sessions', session_id)
            is_replay, receipt_or_hash = self._check_idempotent(db, 'save_draft', request_id, payload, current_state=session)
            if is_replay:
                return receipt_or_hash

            if session.get('status') not in ('active', 'paused'):
                raise ValueError('진행 중이 아닌 세션에는 초안을 저장할 수 없습니다.')
            if session.get('current_question_id') != question_id:
                raise ConflictError(
                    f"Question mismatch during draft save: current question is '{session.get('current_question_id')}', got '{question_id}'",
                    request_id=request_id,
                    current_state=session
                )
            if session.get('revision') != revision:
                raise ConflictError(
                    f"Revision conflict during draft save: current revision is {session.get('revision')}, got {revision}",
                    request_id=request_id,
                    current_state=session
                )

            drafts = dict(session.get('drafts') or {})
            timestamp = now()
            drafts[question_id] = {
                'text': text,
                'saved_at': timestamp,
                'revision': revision
            }
            session['drafts'] = drafts
            session['updated_at'] = timestamp
            self._put_raw(db, 'interview_sessions', session)

            receipt = {
                'saved': True,
                'session_id': session_id,
                'question_id': question_id,
                'revision': revision,
                'updated_at': timestamp
            }
            self._record_mutation(db, 'save_draft', request_id, receipt_or_hash, receipt)
            return receipt

    def submit_answer(self, session_id, request_id, question_id, revision, text, origin='web', source_id=''):
        """Atomically persist raw answer turn, enqueue evaluation request, and advance session revision."""
        self._validate_request_id(request_id)
        if type(revision) is not int or isinstance(revision, bool):
            raise ValueError('revision: expected integer, not boolean')
        if not isinstance(text, str) or not text.strip() or len(text) > 12000:
            raise ValueError('text: answer text must be nonempty string of at most 12000 characters')

        payload = {
            'session_id': session_id,
            'question_id': question_id,
            'revision': revision,
            'text': text,
            'origin': origin,
            'source_id': source_id
        }
        with self.transaction() as db:
            session = self._get_raw(db, 'interview_sessions', session_id)
            is_replay, receipt_or_hash = self._check_idempotent(db, 'submit_answer', request_id, payload, current_state=session)
            if is_replay:
                return receipt_or_hash

            if session.get('status') != 'active':
                raise ValueError('활성 상태의 세션에만 답변을 제출할 수 있습니다.')
            if session.get('phase') != 'question':
                raise ConflictError(
                    f"Cannot submit answer: session phase is '{session.get('phase')}', expected 'question'",
                    request_id=request_id,
                    current_state=session
                )
            if session.get('current_question_id') != question_id:
                raise ConflictError(
                    f"Question mismatch: current question is '{session.get('current_question_id')}', got '{question_id}'",
                    request_id=request_id,
                    current_state=session
                )
            if session.get('revision') != revision:
                raise ConflictError(
                    f"Revision conflict: current revision is {session.get('revision')}, got {revision}",
                    request_id=request_id,
                    current_state=session
                )

            # Enforce at most 1 outstanding evaluation request per session
            outstanding = db.execute(
                "SELECT id FROM records WHERE kind='interview_requests' AND json_extract(data, '$.session_id')=? AND json_extract(data, '$.status') IN ('queued', 'running')",
                (session_id,)
            ).fetchall()
            if outstanding:
                raise ConflictError(
                    'An evaluation request is already in progress for this session',
                    request_id=request_id,
                    current_state=session
                )

            timestamp = now()
            turn_id = uid()
            turn = {
                'id': turn_id,
                'session_id': session_id,
                'plan_id': session['plan_id'],
                'application_id': session['application_id'],
                'question_id': question_id,
                'user_text': text,
                'origin': origin,
                'source_id': str(source_id or ''),
                'evaluation': None,
                'evaluation_status': 'queued',
                'created_at': timestamp,
                'updated_at': timestamp
            }
            self._put_raw(db, 'interview_turns', turn)

            request_id_internal = uid()
            request_record = {
                'id': request_id_internal,
                'request_id': request_id,
                'kind': 'evaluate',
                'target_id': turn_id,
                'session_id': session_id,
                'application_id': session['application_id'],
                'status': 'queued',
                'attempt': 0,
                'attempt_nonce': '',
                'claimed_by': None,
                'claimed_at': None,
                'result': None,
                'error': '',
                'created_at': timestamp,
                'updated_at': timestamp
            }
            self._put_raw(db, 'interview_requests', request_record)

            session['phase'] = 'processing'
            session['revision'] = session['revision'] + 1
            if 'drafts' in session and question_id in session['drafts']:
                session['drafts'].pop(question_id, None)
            session['last_turn_id'] = turn_id
            session['updated_at'] = timestamp
            self._put_raw(db, 'interview_sessions', session)

            receipt = {
                'turn': turn,
                'request': request_record,
                'session': session,
                'revision': session['revision']
            }
            self._record_mutation(db, 'submit_answer', request_id, receipt_or_hash, receipt)
            return receipt

    # -------------------------------------------------------------------------
    # Runtime Lease, Requests Claim & Recovery
    # -------------------------------------------------------------------------

    def claim_runtime(self, owner_id, ttl=20.0):
        """Claim exclusive worker lease on interview_runtime with 20s TTL."""
        if not owner_id:
            raise ValueError('owner_id required')
        now_ts = time.time()
        with self.transaction() as db:
            row = db.execute("SELECT data FROM records WHERE kind='interview_runtime' AND id='current'").fetchone()
            if not row:
                runtime_data = {
                    'id': 'current',
                    'owner_id': owner_id,
                    'lease_expires_at': now_ts + ttl,
                    'last_heartbeat_at': now(),
                    'status': 'active'
                }
                self._put_raw(db, 'interview_runtime', runtime_data)
                return True

            data = json.loads(row[0])
            is_expired = now_ts >= float(data.get('lease_expires_at', 0))
            is_released = data.get('status') == 'released'
            is_owner = data.get('owner_id') == owner_id

            if is_released or is_expired or is_owner:
                data.update({
                    'owner_id': owner_id,
                    'lease_expires_at': now_ts + ttl,
                    'last_heartbeat_at': now(),
                    'status': 'active'
                })
                self._put_raw(db, 'interview_runtime', data)
                return True
            return False

    def heartbeat_runtime(self, owner_id, ttl=20.0):
        """Renew active lease heartbeat. Expired lease is not renewed."""
        now_ts = time.time()
        with self.transaction() as db:
            row = db.execute("SELECT data FROM records WHERE kind='interview_runtime' AND id='current'").fetchone()
            if not row:
                return False
            data = json.loads(row[0])
            if data.get('owner_id') != owner_id or data.get('status') != 'active':
                return False
            if now_ts >= float(data.get('lease_expires_at', 0)):
                return False
            data.update({
                'lease_expires_at': now_ts + ttl,
                'last_heartbeat_at': now()
            })
            self._put_raw(db, 'interview_runtime', data)
            return True

    def release_runtime(self, owner_id):
        """Release worker lease explicitly."""
        with self.transaction() as db:
            row = db.execute("SELECT data FROM records WHERE kind='interview_runtime' AND id='current'").fetchone()
            if not row:
                return False
            data = json.loads(row[0])
            if data.get('owner_id') == owner_id:
                data.update({
                    'status': 'released',
                    'lease_expires_at': 0,
                    'updated_at': now()
                })
                self._put_raw(db, 'interview_runtime', data)
                return True
            return False

    def claim_request(self, owner_id):
        """Claim next queued request only if owner matches active unexpired runtime lease."""
        now_ts = time.time()
        with self.transaction() as db:
            row = db.execute("SELECT data FROM records WHERE kind='interview_runtime' AND id='current'").fetchone()
            if not row:
                return None
            runtime_data = json.loads(row[0])
            if runtime_data.get('status') != 'active' or now_ts >= float(runtime_data.get('lease_expires_at', 0)):
                return None
            if runtime_data.get('owner_id') != owner_id:
                return None

            rows = db.execute(
                "SELECT data FROM records WHERE kind='interview_requests' AND json_extract(data, '$.status')='queued'"
            ).fetchall()
            if not rows:
                return None

            queued = [json.loads(r[0]) for r in rows]
            queued.sort(key=lambda r: (0 if r.get('kind') == 'evaluate' else 1, r.get('created_at', '')))
            target = queued[0]

            attempt_nonce = uid()
            timestamp = now()
            target.update({
                'status': 'running',
                'claimed_by': owner_id,
                'attempt': target.get('attempt', 0) + 1,
                'attempt_nonce': attempt_nonce,
                'claimed_at': timestamp,
                'updated_at': timestamp
            })
            self._put_raw(db, 'interview_requests', target)
            return target

    def finish_request(self, request_id_internal, attempt_nonce, result=None):
        """Compare-and-swap finish requiring matching attempt nonce and updating target status atomically."""
        with self.transaction() as db:
            req = self._get_raw(db, 'interview_requests', request_id_internal)
            if req.get('status') != 'running' or req.get('attempt_nonce') != attempt_nonce:
                return False

            timestamp = now()
            req.update({
                'status': 'done',
                'result': result or {},
                'updated_at': timestamp
            })
            self._put_raw(db, 'interview_requests', req)

            if req.get('kind') == 'evaluate':
                turn_id = req.get('target_id')
                try:
                    turn = self._get_raw(db, 'interview_turns', turn_id)
                    turn['evaluation_status'] = 'done'
                    if result and isinstance(result, dict):
                        turn['evaluation'] = result.get('evaluation')
                        turn['feedback'] = result.get('feedback')
                        turn['criteria'] = result.get('criteria')
                        turn['examples'] = result.get('examples')
                    turn['updated_at'] = timestamp
                    self._put_raw(db, 'interview_turns', turn)
                except KeyError:
                    pass

                session_id = req.get('session_id')
                if session_id:
                    try:
                        session = self._get_raw(db, 'interview_sessions', session_id)
                        session['phase'] = 'feedback'
                        session['updated_at'] = timestamp
                        self._put_raw(db, 'interview_sessions', session)
                    except KeyError:
                        pass
            elif req.get('kind') == 'prepare':
                plan_id = req.get('target_id')
                try:
                    plan = self._get_raw(db, 'interview_plans', plan_id)
                    plan['status'] = 'ready'
                    if result and isinstance(result, dict):
                        for k in ('short_brief', 'core_answers', 'questions', 'story_cards',
                                  'experience_cards', 'difficult_questions', 'reverse_questions',
                                  'needs_confirmation', 'evidence_catalog', 'company_research',
                                  'chunk_receipts', 'missing_questions'):
                            if k in result:
                                plan[k] = result[k]
                    plan['markdown'] = render_plan_markdown(plan)
                    plan['updated_at'] = timestamp
                    self._put_raw(db, 'interview_plans', plan)
                    app = self._get_raw(db, 'applications', plan['application_id'])
                    app.update(interview_markdown=plan['markdown'], interview_plan_id=plan['id'],
                               interview_summary={'id': plan['id'], 'status': 'ready', 'basis_type': plan['basis_type']})
                    self._put_raw(db, 'applications', app)
                except KeyError:
                    pass
            return True

    def fail_request(self, request_id_internal, attempt_nonce, error=''):
        """Compare-and-swap fail requiring matching attempt nonce and updating target status atomically."""
        with self.transaction() as db:
            req = self._get_raw(db, 'interview_requests', request_id_internal)
            if req.get('status') != 'running' or req.get('attempt_nonce') != attempt_nonce:
                return False

            timestamp = now()
            error_str = str(error.get('error') if isinstance(error, dict) else error or '')
            req.update({
                'status': 'error',
                'error': error_str,
                'updated_at': timestamp
            })
            if isinstance(error, dict):
                req['raw_error'] = error
            self._put_raw(db, 'interview_requests', req)

            if req.get('kind') == 'evaluate':
                turn_id = req.get('target_id')
                try:
                    turn = self._get_raw(db, 'interview_turns', turn_id)
                    turn['evaluation_status'] = 'error'
                    turn['evaluation_error'] = error_str
                    turn['updated_at'] = timestamp
                    self._put_raw(db, 'interview_turns', turn)
                except KeyError:
                    pass

                session_id = req.get('session_id')
                if session_id:
                    try:
                        session = self._get_raw(db, 'interview_sessions', session_id)
                        session['phase'] = 'question'
                        session['updated_at'] = timestamp
                        self._put_raw(db, 'interview_sessions', session)
                    except KeyError:
                        pass
            elif req.get('kind') == 'prepare':
                plan_id = req.get('target_id')
                try:
                    plan = self._get_raw(db, 'interview_plans', plan_id)
                    plan['status'] = 'error'
                    plan['error'] = error_str
                    if isinstance(error, dict):
                        plan['raw_error'] = error
                    plan['updated_at'] = timestamp
                    self._put_raw(db, 'interview_plans', plan)
                except KeyError:
                    pass
            return True

    def recover_expired(self, owner_id=None):
        """Recover running requests only if runtime lease is expired/released. Live owner is never recovered."""
        now_ts = time.time()
        with self.transaction() as db:
            row = db.execute("SELECT data FROM records WHERE kind='interview_runtime' AND id='current'").fetchone()
            if row:
                runtime_data = json.loads(row[0])
                is_active = (runtime_data.get('status') == 'active')
                is_alive = is_active and (now_ts < float(runtime_data.get('lease_expires_at', 0)))
                if is_alive:
                    return []

            rows = db.execute(
                "SELECT data FROM records WHERE kind='interview_requests' AND json_extract(data, '$.status')='running'"
            ).fetchall()
            requests = [json.loads(r[0]) for r in rows]
            recovered = []
            timestamp = now()
            for req in requests:
                if owner_id is not None and req.get('claimed_by') != owner_id:
                    continue

                req.update({
                    'status': 'error',
                    'error': 'Interrupted; manual retry required',
                    'attempt_nonce': '',
                    'updated_at': timestamp
                })
                self._put_raw(db, 'interview_requests', req)
                recovered.append(req['id'])

                if req.get('kind') == 'evaluate':
                    turn_id = req.get('target_id')
                    try:
                        turn = self._get_raw(db, 'interview_turns', turn_id)
                        turn['evaluation_status'] = 'error'
                        turn['evaluation_error'] = 'Interrupted; manual retry required'
                        turn['updated_at'] = timestamp
                        self._put_raw(db, 'interview_turns', turn)
                    except KeyError:
                        pass

                    session_id = req.get('session_id')
                    if session_id:
                        try:
                            session = self._get_raw(db, 'interview_sessions', session_id)
                            if session.get('phase') == 'processing':
                                session['phase'] = 'question'
                                session['updated_at'] = timestamp
                                self._put_raw(db, 'interview_sessions', session)
                        except KeyError:
                            pass
                elif req.get('kind') == 'prepare':
                    plan_id = req.get('target_id')
                    try:
                        plan = self._get_raw(db, 'interview_plans', plan_id)
                        if plan.get('status') in ('queued', 'generating'):
                            plan['status'] = 'error'
                            plan['error'] = 'Interrupted; manual retry required'
                            plan['updated_at'] = timestamp
                            self._put_raw(db, 'interview_plans', plan)
                    except KeyError:
                        pass
            return recovered

    def _generation_progress(self, request_id, nonce, **fields):
        """CAS all progress and raw responses; obsolete executions cannot write."""
        with self.transaction() as db:
            req = self._get_raw(db, 'interview_requests', request_id)
            if req.get('status') != 'running' or req.get('attempt_nonce') != nonce:
                raise ConflictError('Obsolete interview execution; result discarded')
            plan = self._get_raw(db, 'interview_plans', req['target_id'])
            plan.update(fields)
            plan['updated_at'] = now()
            self._put_raw(db, 'interview_plans', plan)
            return plan

    def generate_preparation(self, request_record, bridge_call):
        """Analyze every source chunk, then generate from exact selected excerpts."""
        req = self.store.get('interview_requests', request_record) if isinstance(request_record, str) else request_record
        req_id, nonce = req['id'], req.get('attempt_nonce', '')
        plan = self._generation_progress(req_id, nonce, status='generating', error='',
                                         raw_responses=[], chunk_receipts=[])
        model = req.get('model') or plan.get('model', '')
        raw_responses, receipts = [], []

        def progress(**fields):
            return self._generation_progress(req_id, nonce, raw_responses=raw_responses,
                                             chunk_receipts=receipts, **fields)

        def structured(stage, context, schema, validator=None):
            hint = ''
            for attempt in range(2):
                progress()  # Check current execution before spending a model call.
                if hasattr(bridge_call, 'interview_structured'):
                    raw = bridge_call.interview_structured(stage, context, model=model, schema=schema, repair_hint=hint)
                else:
                    raw = bridge_call('interview_structured', stage, context, model, schema, hint)
                raw_responses.append(dict(stage=stage, attempt=attempt + 1, raw=raw,
                                          evidence_id=context.get('evidence_id'), chunk_index=context.get('chunk_index')))
                progress()  # Persist initial AND repaired response, before parsing.
                try:
                    data = json.loads(raw)
                    validate_schema(data, schema)
                    if validator:
                        validator(data)
                    return data
                except (ValueError, TypeError) as exc:
                    hint = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else 'Invalid JSON response'
                    if attempt:
                        raise ValueError(f'Interview preparation failed validation ({stage}): {hint}') from exc

        try:
            def company_valid(data):
                if any(not is_safe_url(src['url']) for src in data['sources']):
                    raise ValueError('Company research contains a non-public or unsafe URL')
            co = structured('company_research', {'company': plan.get('company', ''), 'title': plan.get('title', '')},
                            COMPANY_RESEARCH_SCHEMA, company_valid)
            sources = co['sources']
            catalog = build_evidence_catalog(plan, sources)
            analyses, selected = [], []
            for evidence in catalog.values():
                if evidence['source_type'] == 'web_research':
                    selected.append({**{k: evidence.get(k) for k in ('id', 'kind', 'source_type', 'source_locator')},
                                     'text': evidence['text']})
                    continue
                for i, chunk in enumerate(chunk_text(evidence['text'])):
                    receipts.append(dict(evidence_id=evidence['id'], source_type=evidence['source_type'],
                                         question_number=evidence.get('question_number'), chunk_index=i,
                                         checksum=hashlib.sha256(chunk.encode()).hexdigest(), length=len(chunk), status='pending'))
            progress(evidence_catalog=catalog, company_research=sources)
            for receipt in receipts:
                evidence = catalog[receipt['evidence_id']]
                chunk = chunk_text(evidence['text'])[receipt['chunk_index']]
                context = dict(evidence_id=evidence['id'], source=evidence['source_locator'],
                               source_kind=evidence['kind'], question_number=evidence.get('question_number'),
                               chunk_index=receipt['chunk_index'], chunk_text=chunk)
                def chunk_valid(data):
                    quotes = data['source_quotes'] + [q['quote'] for q in data['suggested_questions']]
                    if any(q not in chunk for q in quotes):
                        raise ValueError('Chunk quote is not an exact substring')
                try:
                    analysis = structured('chunk_analysis', context, CHUNK_ANALYSIS_SCHEMA, chunk_valid)
                except Exception:
                    receipt['status'] = 'error'
                    progress()
                    raise
                receipt['status'] = 'analyzed'
                receipt['analysis'] = analysis
                analyses.append(dict(evidence_id=evidence['id'], question_number=evidence.get('question_number'),
                                     chunk_index=receipt['chunk_index'], **analysis))
                quotes = list(dict.fromkeys(analysis['source_quotes'] + [q['quote'] for q in analysis['suggested_questions']]))
                selected.append(dict(id=evidence['id'], kind=evidence['kind'], source_type=evidence['source_type'],
                                     question_number=evidence.get('question_number'), text='\n'.join(quotes)))
                progress()
            corrections = [dict(evidence_id=e['id'], supersedes=e.get('supersedes', ''),
                                confirmed_at=e.get('confirmed_at', ''), note='정정 관계와 시점. 원문 비교 전 충돌로 단정하지 않음.')
                           for e in catalog.values() if e['source_type'] == 'memory']
            missing = self.store.get('application_versions', plan['basis_version_id']).get('missing_questions', [])
            context = dict(company=plan.get('company', ''), title=plan.get('title', ''),
                           basis_type=plan.get('basis_type'), basis_version_id=plan.get('basis_version_id'),
                           stage=plan.get('stage'), notes=plan.get('notes', ''),
                           company_research=sources, analyses=analyses, evidence_catalog_index=selected,
                           correction_metadata=corrections, missing_questions=missing)
            def plan_valid(data):
                ok, error = validate_plan_response(data, catalog)
                if not ok:
                    raise ValueError(error)
            parsed = structured('prepare_plan', context, INTERVIEW_PLAN_SCHEMA, plan_valid)
            for key, prefix in (('questions', 'q'), ('story_cards', 'card'), ('difficult_questions', 'diff')):
                for i, item in enumerate(parsed[key]):
                    item['id'] = f'{prefix}_{i+1}_{uid()[:8]}'
                    if key == 'questions':
                        item['number'] = i + 1
            result = dict(**parsed, company=plan.get('company', ''), title=plan.get('title', ''),
                          basis_version_id=plan['basis_version_id'], basis_type=plan['basis_type'],
                          experience_cards=parsed['story_cards'], evidence_catalog=catalog,
                          company_research=sources, chunk_receipts=receipts, missing_questions=missing)
            if not self.finish_request(req_id, nonce, result):
                raise ConflictError('Obsolete interview execution; result discarded')
            return result
        except Exception as exc:
            self.fail_request(req_id, nonce, error=dict(error=str(exc), raw_responses=raw_responses,
                              raw_response=raw_responses[-1]['raw'] if raw_responses else ''))
            raise
