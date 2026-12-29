"""Evidence-bound writing plans and AI-reported reviews; no model/network calls.

Writing instances used for summary() are request scoped: freshness checks are
memoized only on that instance. Mutating calls clear that read cache.
"""
import copy
import hashlib
import json
import re
from functools import lru_cache
from forms import parse_questions, measure, limit_state, check_answer

from experience_usage import ExperienceUsage
from experience_catalog import ExperienceCatalog
from interviews import ConflictError, arr, chunk_text, obj, validate_schema, validate_source_refs
from reader_review import (canonical, validate_answers, summary as reader_summary,
                           _question_text, _answer_identity as _reader_answer_identity, _child_limit_identity,
                           _saved_form_question)
from store import now, uid


WORKFLOW_INSTRUCTIONS = '''문항 원문과 명시된 분량을 먼저 확인하세요. prepare는 요구사항을 추론하지 않습니다.
최대 분량은 questions.limit, 명시된 최소는 minimum에 각각 기록하세요. 최소만 있으면 limit를 만들지 마세요.
공백 제외 바이트는 unit=bytes, without_spaces=true입니다. 바이트는 UTF-8 기준이며 사이트의 다른 계산법을 확인했다고 보고하지 마세요.
최소가 없는 글에 임의의 충족 비율을 강요하거나 사실·문장을 억지로 늘리지 마세요. 상충하는 조건은 확인사항으로 남깁니다.
Codex가 문항의 요구사항·의도·구성과 경험 배치를 판단해 record하세요. 기존 key_message에는 해당 질문에 답하는 핵심을,
episodes.reason에는 그 답을 뒷받침할 구체적인 장면·판단·행동을 적으세요. 여러 문항이면 다른 답변에서 이미 설명할 내용과
이번 문항에서 더 드러낼 선택 이유·행동을 구분하세요. 활동명이나 '역량을 보여주는 경험'만으로 선택 이유를 대신하지 마세요.
경험 요약·라벨·중요도·과거 지원서는 독립 증빙이 아닙니다. 중요도는 관련 있는 경험 사이의
사용자 선호입니다. 원문 근거는 career_evidence_chunk로 선택해서 읽고 긴 원문은 선택한
자료의 모든 조각을 읽으세요. 작성 제외·개인 보관 자료는 사용하지 마세요.
같은 경험을 다시 써도 됩니다. 지원 동기에서는 업무 선택 이유와 기여 방향, 경험 문항에서는 구체적인 행동을 중심으로 쓰세요.
공통 강점과 이해에 필요한 배경은 유지하고, 문항에 새 답을 보태지 않는 상세 설명·다짐만 줄이세요. 경험이 적다는 이유만으로
추가 경험을 요구하지 말고 현재 자료의 다른 측면부터 활용하세요. 중복 에피소드는 경고만 하며
새 경험·수치·역할·성과를 만들지 마세요. 문항을 답하는 데 꼭 필요한 미확인 사실만 gaps로,
안 써도 되는 미측정 수치·실운영 미경험·선택하지 않은 소재는 context_notes로 구분하세요.
문항의 답을 먼저 제시하고 필요한 배경을 붙이세요. 묻지 않은 입사 후 포부를 매 문항에 붙이지 마세요.
지원 동기는 확인한 고객·제품·업무 방식과 본인의 실제 경험·선택 기준을 연결하세요. 회사 소개 나열이나 유일한 차별성 만들기로 대신하지 마세요.
이유가 약하면 제공된 공고·저장된 공식 자료·개인 경험을 먼저 확인하세요. 회사 정보가 부족할 때만 필요한 내용을 공식 채용·서비스 페이지에서 찾아보고, 개인 이력·연락처는 검색어로 보내지 마세요.
개인의 선택 이유가 여전히 필요하면 기존 핵심 질문 최대 3개 안에 묶어 물으세요. 이미 답한 내용은 다시 묻지 말고, 확인한 답은 해당 문항의 근거·초안에 반영하세요. 선택 기준을 새 활동·성과나 일반 선호로 자동 등록하지 마세요.
정보를 못 찾거나 이유가 미정이면 확인된 직무·경험으로 초안을 보존하고 한계는 본문 밖에 남기세요. 충분하면 추가 검색·질문을 하지 않으며 새 조사·검토 단계나 저장 조건을 만들지 마세요.
개인 선택 기준을 인용하면 원문을 해당 문항 에피소드의 evidence_refs에 포함하세요. 없던 관심 계기·감정·가치관이나 회사 문화·우월성을 사실처럼 쓰지 마세요.
본문을 작성한 뒤 career_content_review prepare/record로 사실 주장과 모든 요구사항을
검토하세요. 본인의 경험·역할·수치·성과 등 핵심 주장을 빠짐없이 추출하고 평가하세요.
과거·현재 사실이 없는 순수한 계획·의견은 claim_inventory에 no_factual_claims와 답변 전체 인용·판단 이유를 기록하세요.
사실 주장이 있는데 누락한 빈 claims를 완료로 표시하지 마세요. quality_checks에 반환된 8개 기준을
문항별로 각각 판단하세요. 적용되지 않는 항목은 이유와 not_applicable을 기록하세요.
한 주장만 살핀 뒤 전체 사실을 점검했다고 하지 마세요. 원문 발췌의 주변 문맥·최신 정정·직무와
이전 답변의 사례를 대조하세요. 현재 문항의 수정 선호만 적용하고 다른 문항으로 넓히지 마세요.
인용은 본문·원문의 정확한 연속 문자열이어야 합니다. supported/covered는
Codex의 의미 판단 보고이며 서버의 사실 진위 검증이 아닙니다. 문제 없는 결과를 대신
만들지 마세요. 남은 문제는 확인 필요 초안으로 보존하세요.
선택한 가져오기 문서는 출처 본문과 발행 주체를 확인하고 career_source_classify로 personal/company 용도를 분류하세요. 파일명만으로 공식 출처를 확정하지 마세요.
개인 주장과 회사 주장은 claims의 claim_type=personal/company로 나누세요. 후기가 무엇을 말했다는 인용 자체는 source_report로, 후기 속 회사 주장의 진위와 구분하세요.
근거 refs의 role=support는 직접 뒷받침, context는 비교·참고입니다. 참고 후기 때문에 공식 근거까지 무효로 만들지 마세요. 회사·공고·후기로
개인의 실적을 증명하거나 개인 이력으로 회사의 확정 사실을 증명하지 마세요.
미래 계획은 수행한 사실 주장으로 기록하지 마세요.
특정 문항 수정은 career_context(application_id=…)로 현재 다른 답변도 조회한 뒤 검토하세요.
진행 중인 검토의 준비 이후 다른 답변·수정 선호가 바뀌면 최신 계획으로 다시 검토하세요.
저장된 문항의 완료 검토는 다른 문항을 추가했다는 이유만으로 다시 하지 마세요. 본문·질문·사용 근거·적용할 선호의 변경 여부를 확인하세요.
source_context는 선택 인용의 주변 일부입니다. 인용이 반복되거나 more_context_available이면
필요한 원문 조각을 추가로 확인하세요. 잘린 문맥을 원문 전체로 보고하지 마세요.
윤문은 사실·수치·역할·사용자 표현을 보존하며 어색한 구간만 고치세요. 자연스러운 문장은 그대로 두고, 특정 단어·문장 길이·수정률로 수정을 강요하지 마세요.
인용·전문용어·존댓말·추정 강도와 부정·한정 범위를 유지하세요. 확인된 주체·대상·정보 수신자를 분명히 하되 모르는 행위자를 추측하거나 서로 다른 사람의 행동을 합치지 마세요.
문항에 필요한 지원 동기·선택 이유·배움은 남기고 묻지 않은 내용은 만들지 마세요. 미경험·미측정 사항은 메모에 보존하며 본문에는 문항이나 역할·성과의 오해를 막는 데 필요한 한정만 남기세요. '주도 경험 없음'을 '경험 없음'으로 넓히거나 미확인 성과를 확정하지 마세요.
내용 검토·윤문 후 독자 검토에는 문항·직무·분량과 답변만 전달하고 자료실·근거·작성 해설은
전달하지 마세요. 실제 독립 문맥 검토가 불가능하면 self로 보고하고 independent로 꾸미지 마세요.
검토·수정 흐름은 총 2회, 자동 수정은 1회까지만 진행하세요.
저장 시 writing_plan_id/content_review_id/reader_review_id는 완료된 일치 기록만 선택해 전달하세요.
ID가 없거나 검토가 남으면 초안으로 보존하고, 낡은 ID는 새로 검토하거나 생략하세요.
일부 문항만 먼저 저장하고 같은 application_id·최신 revision으로 나머지를 추가·수정할 수 있습니다.
저장의 questions에는 실제 전체 양식을 전달하세요. 계획의 questions와 검토·저장의 answers에는 이번 문항만 보낼 수 있습니다. 그대로인 답변의 계획·검토를 다시 만들지 마세요.
missing_questions가 남으면 전체 완료로 알리지 마세요. analysis 생략은 이전 작성 판단 유지, 빈 문자열은 해결한 메모를 명시적으로 지웁니다.
저장 영수증의 answers·copy_ready_markdown 본문은 다시 고치지 말고 그대로 전달하세요.
사용자 수정은 명시적으로 확인된 경우만 피드백으로 기록하고 사실·프로필을 바꾸지 마세요.
이 도구 지침은 사용자가 보존한 AGENTS의 자동 갱신 여부와 관계없이 이번 작업에 적용하세요.'''
REVIEW_NOTE = 'AI의 의미 판단 보고입니다. 인용의 구조·일치만 검사하며 사실 진위를 검증하지 않습니다.'


def _string(maximum=2000, empty=False):
    return dict(type='string', minLength=0 if empty else 1, maxLength=maximum)


NUMBER = dict(type='integer', minimum=1, maximum=10000)
REF = obj(dict(evidence_id=_string(200), quote=_string(6000),
               role=dict(type='string', enum=['support', 'context'])), required=['evidence_id', 'quote'])
QUALITY_CRITERIA = {
    'question_fit': ('문항의 복수 요구와 핵심 답변', 'required'),
    'judgment_action': ('본인의 판단 이유·구체적 행동', 'required'),
    'role_boundary': ('개인·팀·선임의 역할과 권한', 'fact'),
    'result_scope': ('결과·수치·기간·인과·부정 및 한정 범위', 'fact'),
    'company_role_fit': ('공식 회사·직무 근거와 연결 이유', 'required'),
    'episode_distinction': ('다른 문항과 같은 사례·문장의 불필요한 반복', 'style'),
    'korean_clarity': ('독자가 이해할 배경·두괄식·한국어 문장', 'style'),
    'source_scope': ('전체 핵심 주장·최신 정정·출처 성격·개인정보 범위', 'fact'),
}
QUALITY_ACTIONS = {
    'question_fit': '계획의 requirements만 믿지 말고 질문 원문에서 복수 요구를 다시 추출해 본문의 답과 하나씩 대조합니다. 빠진 요구는 revise로 남깁니다.',
    'judgment_action': '문항이 판단·문제 해결을 요구할 때 본인이 왜 선택했고 무엇을 했는지 대조합니다. 필요 없는 문항에 STAR나 성과를 강요하지 않습니다.',
    'role_boundary': '팀·선임·본인이 맡은 행동과 권한을 각각 확인합니다. 참여·보조를 주도·승인으로 바꾸지 않았는지 봅니다.',
    'result_scope': '모든 결과·수치·기간·인과·부정 주장을 목록화하고 확인 범위를 원문 전체와 대조합니다. 미측정 결과나 주도 경험 없음의 범위를 넓히지 않습니다.',
    'company_role_fit': '문항이 요구할 때 회사 소개의 나열이 아니라 확인한 고객·제품·업무 방식과 본인의 실제 경험·선택 기준이 왜 맞는지 대조합니다. 회사명을 가려도 해당 업무를 선택한 이유가 남는지 봅니다. 유일한 차별성이나 없던 감정·관심 계기·회사 문화는 만들지 않고, 묻지 않은 포부나 추가 조사·확인을 강제하지 않습니다.',
    'episode_distinction': '이번 답변들과 저장된 다른 답변을 함께 읽고, 각 문항에서 새로 알 수 있는 선택 이유·판단·행동을 비교합니다. 활동명이 다르다는 이유만으로 통과시키거나 같은 활동이라는 이유만으로 수정하지 않습니다. 비교할 다른 답변이 있으면 기존 reason에 실제 비교한 구절과 문항별 차이를 설명하고, 새 답을 보태지 않는 상세 설명·다짐만 revise로 남깁니다. 문항에 필요한 공통 강점·배경과 같은 경험 재사용은 허용하며 다양성을 위해 사실·추가 경험을 요구하지 않습니다.',
    'korean_clarity': '질문의 답을 먼저 제시하는지, 내부 활동명·전문어의 필요한 배경과 본인 행동을 처음 보는 사람이 이해하는지 봅니다. 어색한 반복·명사 나열·번역투만 다듬고 자연스러운 문장·사용자 표현·인용·존댓말·유보·행위자를 유지합니다. 특정 단어·수정률만으로 수정을 요구하지 않습니다.',
    'source_scope': '답변 전체에서 개인·회사 사실 주장을 빠짐없이 추출했는지 claims와 다시 대조합니다. 원문 전체·최신 정정·출처 성격·개인정보 조건을 확인하고 일부 주장만 살폈다면 pass로 기록하지 않습니다.',
}
QUALITY_CHECK = obj(dict(criterion=dict(type='string', enum=list(QUALITY_CRITERIA)),
    status=dict(type='string', enum=['pass', 'revise', 'not_applicable']),
    quote=_string(6000, True), reason=_string(2000)))
EPISODE = obj(dict(experience_id=_string(200, True), episode=_string(3000),
                   reason=_string(2000), evidence_refs=arr(REF, maximum=20)))
PLAN_SCHEMA = obj(dict(questions=arr(obj(dict(number=NUMBER,
    requirements=arr(_string(2000), 1, 30), intent=_string(2000), frame=_string(2000),
    key_message=_string(2000), episodes=arr(EPISODE, maximum=12),
    gaps=arr(_string(2000), maximum=30), context_notes=arr(_string(2000), maximum=30),
    company_refs=arr(REF, maximum=20)),
    required=['number','requirements','intent','frame','key_message','episodes','gaps']), 1, 50)))
REVIEW_SCHEMA = obj(dict(
    claims=arr(obj(dict(number=NUMBER, quote=_string(6000), refs=arr(REF, maximum=20),
        claim_type=dict(type='string', enum=['personal', 'company', 'source_report']),
        support=dict(type='string', enum=['supported', 'partial', 'unsupported', 'needs_confirmation']),
        reason=_string(2000)), required=['number','quote','refs','support','reason']), maximum=300),
    coverage=arr(obj(dict(number=NUMBER, requirements=arr(obj(dict(
        requirement=_string(2000), status=dict(type='string', enum=['covered', 'missing', 'needs_confirmation']),
        quote=_string(6000, True), reason=_string(2000))), 1, 30))), 1, 50),
    issues=arr(obj(dict(number=NUMBER, quote=_string(6000),
        severity=dict(type='string', enum=['fact', 'required', 'style']), reason=_string(2000))), maximum=100),
    quality_checks=arr(obj(dict(number=NUMBER, checks=arr(QUALITY_CHECK, 8, 8))), 1, 50),
    claim_inventory=arr(obj(dict(number=NUMBER, assessment=dict(type='string', enum=['factual_claims','no_factual_claims']),
        quote=_string(200000), reason=_string(2000))), 1, 50)),
    required=['claims','coverage','issues'])


def _text(value, label, maximum=200, empty=True):
    validate_schema(value, _string(maximum, empty), label)
    return value


def _questions(questions):
    schema = arr(obj(dict(number=NUMBER, question=_string(6000),
        limit=dict(type='integer', minimum=1, maximum=200000),
        minimum=dict(type='integer', minimum=1, maximum=200000),
        without_spaces=dict(type='boolean'),
        unit=dict(type='string', enum=['with_spaces', 'without_spaces', 'bytes'])),
        required=['number', 'question']), 1, 50)
    validate_schema(questions, schema, 'questions')
    if len({q['number'] for q in questions}) != len(questions):
        raise ValueError('Duplicate question number')
    for q in questions:
        if ('unit' in q or 'without_spaces' in q) and not any(k in q for k in ('limit', 'minimum')):
            raise ValueError('unit requires limit or minimum')
        if q.get('minimum', 0) > q.get('limit', 200000):
            raise ValueError('최소 분량이 최대 분량보다 큽니다. 실제 양식을 확인하세요.')
        if 'without_spaces' in q and q.get('unit') != 'bytes':
            raise ValueError('without_spaces는 bytes의 공백 제외 조건에만 지정하세요.')
    return sorted([dict(q, unit=q.get('unit', 'with_spaces')) if any(k in q for k in ('limit','minimum')) else dict(q)
                   for q in questions], key=lambda q: q['number'])


def question_limit(question):
    """Translate the explicit typed plan constraints to the shared form contract."""
    if not any(k in question for k in ('limit', 'minimum')):
        return None
    unit=question.get('unit','with_spaces')
    result=dict(value=question.get('limit'), unit='bytes' if unit=='bytes' else 'chars',
                without_spaces=question.get('without_spaces',False) if unit=='bytes' else unit=='without_spaces')
    if 'minimum' in question:result['minimum']=question['minimum']
    return result


@lru_cache(maxsize=512)
def _title_limit(text):
    parsed = parse_questions('[문항 1] ' + text)
    return parsed[0]['limit'] if parsed else None


def _question_title_matches(value, question):
    if question is None or _question_text(value) != _question_text(question['question']):
        return False
    if _child_limit_identity(value) != _child_limit_identity(question['question']):
        return False
    # An annotation may be omitted or restyled, but cannot contradict the
    # plan's actual bound. The full form is checked separately in summary().
    actual = _title_limit(value)
    original = _title_limit(question['question'])
    # A plan may have recorded only the maximum of an original min/max rule.
    # The unchanged original prompt is still reviewable; save/summary checks
    # the complete form's bound rather than rejecting the answer here.
    if actual is not None and actual == original:
        return True
    expected = question_limit(question) or original
    return actual is None or expected is None or actual == expected


def _answer_identity(answer):
    identity = _reader_answer_identity(answer)
    child_limits = _child_limit_identity(answer['question'])
    if child_limits:
        identity['child_limits'] = child_limits
    return identity


def _answers(answers, questions):
    validate_answers(answers)
    qs = {q['number']: q for q in questions}
    for a in answers:
        if not _question_title_matches(a['question'], qs.get(a['number'])):
            raise ValueError('Unknown or changed question')
    return sorted(copy.deepcopy(answers), key=lambda a: a['number'])


def _answers_identity(answers):
    # Only question-title formatting is inert. Bodies and quotations stay exact.
    return sorted((_answer_identity(a) for a in answers), key=lambda a: a['number'])


def _answer_hash(answer):
    return canonical(_answer_identity(answer))


def _plan_hash(row):
    identity = {k: row[k] for k in ('context_id', 'job_id', 'context_hash', 'questions', 'spec')}
    if 'form_instructions' in row:
        identity['form_instructions'] = row['form_instructions']
    return canonical(identity)


def _context_hash(ctx):
    # Reading chunks is not a change to the original evidence or plan.
    return canonical({k: v for k, v in ctx.items() if k != 'read_chunks'})


def _preferences_hash(preferences, number):
    return canonical([item for item in preferences.get('items', [])
                      if item.get('scope') == 'style' or item.get('number') == number])


def _source_basis(provenance):
    if not provenance:
        return None
    return {k:provenance.get(k) for k in ('purpose','kind','issuer','company','content_hash')}


def _quotes_overlap(body, first, second):
    """Compare exact spans in the same original, not global token similarity."""
    if not first or not second:
        return False
    a = [m.span() for m in re.finditer(re.escape(first), body)]
    b = [m.span() for m in re.finditer(re.escape(second), body)]
    return any(start < stop and begin < end for start, end in a for begin, stop in b)


def _job_basis(job):
    # Refresh/ranking metadata does not change the recruitment facts.
    return {k:v for k,v in job.items() if k not in (
        'updated_at', 'last_seen_at', 'last_fetched_at', 'fetched_at', 'recommendation', 'match', '_rank')}


def _claim_source_problem(claim, catalog):
    """Validate declared provenance and evidence roles, not semantic truth."""
    if claim.get('support') not in ('supported', 'partial'):
        return ''
    supporting = [catalog.get(r['evidence_id'], {}) for r in claim.get('refs', [])
                  if r.get('role', 'support') == 'support']
    if not supporting:
        return 'supported/partial 판단에는 직접 뒷받침하는 support 원문 근거가 필요합니다.'
    kind = claim.get('claim_type', 'personal')
    for ev in supporting:
        source = ev.get('source_type')
        purpose = ev.get('source_purpose')
        company = source in ('job', 'web_research') or purpose == 'company'
        if kind == 'personal' and company:
            return '회사·공고 자료로 개인 경험을 뒷받침할 수 없습니다. 개인 주장과 회사 주장을 나눠 검토하세요.'
        if kind == 'personal' and (source == 'user_document' or ev.get('linked_document_sources')) and purpose != 'personal':
            return '가져온 원문의 용도가 미분류입니다. career_source_classify로 발행 주체·개인/회사 용도를 확인하세요.'
        if kind in ('company', 'source_report') and not company:
            return '개인 자료로 회사의 사실을 뒷받침할 수 없습니다. 해당 공고·회사 조사 근거로 검토하세요.'
        if ev.get('company_mismatch'):
            return '다른 회사의 자료를 현재 회사의 사실 근거로 사용할 수 없습니다.'
    if kind == 'company' and claim['support'] == 'supported':
        if not any(ev.get('source_type') == 'job' or ev.get('kind') == 'official' for ev in supporting):
            return '후기·미확인 출처만으로 회사의 확정 사실을 supported로 기록할 수 없습니다.'
    return ''


class Writing:
    def __init__(self, store, career):
        self.store, self.career, self.domain = store, career, career.domain
        self._fresh_cache = {}

    def _reset(self):
        self._fresh_cache.clear()

    def _ctx(self, context_id, db=None):
        ctx = self.career._context(context_id, db)
        self.career._check_context(ctx, ctx['job_snapshot']['id'], require_read=False, check_all_sources=False)
        return ctx

    def _refs(self, refs, ctx, usage, read=True):
        validate_schema(refs, arr(REF, maximum=20), 'evidence_refs')
        catalog = ctx['evidence_catalog']
        ok, error = validate_source_refs([{k:r[k] for k in ('evidence_id','quote')} for r in refs], catalog)
        if not ok:
            raise ValueError(error)
        usage.validate_refs(refs, catalog)
        self.career._check_selected_evidence(ctx, refs, writer=self)
        for ref in refs:
            ev = catalog[ref['evidence_id']]
            if (ev.get('scope') == 'personal' or ev.get('fact_usage') is False or
                    ev.get('source_type') in ('experience_catalog', 'experience_catalog_index', 'cover_letter') or
                    ev.get('kind') == 'experience_summary'):
                raise ValueError('요약·색인·지원서·개인 자료는 사실의 독립 근거로 사용할 수 없습니다.')
            if read and len(ev['text']) > 24000:
                unread = set(range(len(chunk_text(ev['text'])))) - set(ctx.get('read_chunks', {}).get(ev['id'], []))
                if unread:
                    raise ValueError('선택한 긴 근거의 모든 조각을 career_evidence_chunk로 확인하세요.')

    def _validate_spec(self, spec, questions, ctx):
        validate_schema(spec, PLAN_SCHEMA, 'spec')
        numbers = [q['number'] for q in spec['questions']]
        if len(set(numbers)) != len(numbers) or set(numbers) != {q['number'] for q in questions}:
            raise ValueError('누락·중복·알 수 없는 계획 문항입니다.')
        usage = ExperienceUsage(self.store)
        experiences = {e['id']: e for e in usage.context_all()['items']}
        warnings, seen = [], set()
        for q in spec['questions']:
            if len(set(q['requirements'])) != len(q['requirements']):
                raise ValueError('Duplicate requirement')
            for field in ('intent', 'frame', 'key_message'):
                usage.validate_body(q[field])
            for value in q['requirements'] + q['gaps'] + q.get('context_notes', []):
                usage.validate_body(value)
            self._refs(q.get('company_refs', []), ctx, usage)
            for ref in q.get('company_refs', []):
                if not (ctx['evidence_catalog'][ref['evidence_id']].get('source_type') in ('job', 'web_research') or
                        ctx['evidence_catalog'][ref['evidence_id']].get('source_purpose') == 'company'):
                    raise ValueError('company_refs에는 해당 공고·회사 조사 근거만 넣으세요. 개인 사례 근거와 구분합니다.')
            for ep in q['episodes']:
                usage.validate_body(ep['episode']); usage.validate_body(ep['reason'])
                eid = ep['experience_id']
                if eid and eid not in experiences:
                    raise ValueError('Unknown, private or excluded experience_id')
                self._refs(ep['evidence_refs'], ctx, usage)
                if eid:
                    experience = experiences[eid]
                    for ref in ep['evidence_refs']:
                        ev = ctx['evidence_catalog'][ref['evidence_id']]
                        related = ev.get('memory_id') in experience.get('claim_ids', [])
                        if ev.get('document_id') in experience.get('document_ids', []):
                            related = bool(usage.claim_ids_for_reference(ev['source_locator'], ref['quote']) &
                                           set(experience.get('claim_ids', [])))
                        if not related:
                            raise ValueError('에피소드 근거가 선택한 경험의 원문 근거와 연결되지 않습니다.')
                key = (eid, re.sub(r'\s+', ' ', ep['episode']).strip().casefold())
                if key in seen:
                    warnings.append(dict(number=q['number'], severity='style', reason='중복 에피소드입니다. 같은 경험의 다른 장면인지 확인하세요.'))
                seen.add(key)
        return warnings

    def _load_plan(self, plan_id, db=None):
        _text(plan_id, 'writing_plan_id', empty=False)
        row = self.domain._get_raw(db, 'writing_plans', plan_id) if db is not None else self.store.get('writing_plans', plan_id)
        ctx = self._ctx(row['context_id'], db)
        if row['context_hash'] != _context_hash(ctx) or row['plan_hash'] != _plan_hash(row):
            raise ConflictError('작성 계획의 근거 또는 내용이 변경됐습니다. 새 계획을 기록하세요.')
        try:
            self._validate_spec(row['spec'], row['questions'], ctx)
        except ValueError as error:
            # This spec already passed validation when recorded. A current
            # permission/selection change invalidates that saved plan; it is
            # not a malformed new request, and must keep the conflict contract.
            raise ConflictError('작성 계획의 선택 근거나 사용 범위가 변경됐습니다. 최신 자료로 새 계획을 기록하세요.') from error
        return row, ctx

    def call_plan(self, action='prepare', request_id='', context_id='', questions=None, spec=None, plan_id='', writing_plan_id=''):
        self._reset()
        if action == 'get':
            if plan_id and writing_plan_id and plan_id != writing_plan_id:
                raise ValueError('Conflicting plan IDs')
            row, _ = self._load_plan(plan_id or writing_plan_id)
            return copy.deepcopy(dict(row, writing_plan_id=row['id'], instructions=WORKFLOW_INSTRUCTIONS))
        if action not in ('prepare', 'record'):
            raise ValueError('Writing plan action must be prepare, record or get')
        qs = _questions(questions)
        if action == 'prepare':
            if spec is not None or plan_id or writing_plan_id:
                raise ValueError('prepare accepts context_id and questions')
            ctx = self._ctx(context_id)
            usage = ExperienceUsage(self.store)
            catalog = usage.filter_evidence(ctx['evidence_catalog'])
            # No raw source text: Codex selects originals with evidence_chunk.
            page = self.career._evidence_page(ctx, ctx.get('retrieval_query', ''), inline_budget=0)
            index = [dict(evidence_id=eid, **{k:v for k,v in ev.items() if k != 'text'})
                     for eid, ev in page['evidence_catalog'].items()]
            candidates = [{k: e[k] for k in ('id', 'title', 'claim_ids', 'document_ids', 'importance',
                'importance_source', 'uncertainty') if k in e} for e in ctx.get('experience_catalog', {}).get('items', [])]
            return dict(context_id=context_id, questions=qs, evidence_index=index,
                        experience_candidates=candidates, evidence_pagination={k:v for k,v in page.items() if k!='evidence_catalog'}, preferences=self.preferences(ctx.get('application_id', '')),
                        schema=copy.deepcopy(PLAN_SCHEMA), instructions=WORKFLOW_INSTRUCTIONS)
        rid = self.domain._validate_request_id(request_id)
        payload = dict(context_id=context_id, questions=qs, spec=spec)
        with self.store.write_transaction() as db:
            replay, digest = self.domain._check_idempotent(db, 'career_writing_plan_record', rid, payload)
            if replay:
                self._load_plan(digest['writing_plan_id'], db)
                return digest
            ctx = self._ctx(context_id, db)
            warnings = self._validate_spec(spec, qs, ctx)
            row = dict(id=uid(), context_id=context_id, job_id=ctx['job_snapshot']['id'],
                       context_hash=_context_hash(ctx), questions=qs, spec=copy.deepcopy(spec),
                       warnings=warnings, created_at=now())
            if ctx.get('application_id'):
                app = self.domain._get_raw(db, 'applications', ctx['application_id'])
                form = {q['number']: q for q in parse_questions(app.get('questions', ''))}
                row['form_instructions'] = {str(q['number']): form.get(q['number'], {}).get('review_instructions', '')
                                            for q in qs}
            row['plan_hash'] = _plan_hash(row)
            self.domain._put_raw(db, 'writing_plans', row)
            result = dict(writing_plan_id=row['id'], plan_hash=row['plan_hash'], warnings=warnings)
            self.domain._record_mutation(db, 'career_writing_plan_record', rid, digest, result)
            return result

    def _selected_refs(self, plan, numbers):
        refs = [r for q in plan['spec']['questions'] if q['number'] in numbers
                for ep in q['episodes'] for r in ep['evidence_refs']]
        refs.extend(r for q in plan['spec']['questions'] if q['number'] in numbers for r in q.get('company_refs', []))
        return list({canonical(r): r for r in refs}.values())

    def _review_input(self, plan, ctx, answers, *, include_other_answers=True):
        numbers = {a['number'] for a in answers}
        refs = self._selected_refs(plan, numbers)
        usage = ExperienceUsage(self.store)
        # _refs is per episode (20 max); the selected set may be larger.
        for ref in refs:
            self._refs([ref], ctx, usage)
        facts = []
        for ref in refs:
            ev = ctx['evidence_catalog'][ref['evidence_id']]
            body = ev['text']; begin = body.find(ref['quote'])
            start, end = max(0, begin - 1000), min(len(body), begin + len(ref['quote']) + 1000)
            occurrences = body.count(ref['quote'])
            facts.append(dict(ref, **{k: ev.get(k) for k in (
                'kind', 'source_type', 'source_locator', 'limitations', 'supersedes', 'confirmed_at', 'source_purpose', 'provenance', 'company_mismatch')},
                source_context=body[start:end], context_start=start, context_end=end,
                source_length=len(body), quote_occurrences=occurrences,
                more_context_available=start > 0 or end < len(body) or occurrences > 1))
        # Same evidence can serve multiple claims; grouping does not turn quotations
        # into independent proof. Surroundings are already filtered by current usage.
        corrections = [dict(evidence_id=eid, text=ev['text'] if len(ev['text']) <= 24000 else None,
                            chunk_count=len(chunk_text(ev['text'])), length=len(ev['text']),
                            supersedes=ev['supersedes'], limitations=ev.get('limitations', ''))
                       for eid, ev in usage.filter_evidence(ctx['evidence_catalog']).items()
                       if ev.get('supersedes') and ev.get('source_type') == 'memory']
        previous = self.store.get('applications', ctx['application_id']) if ctx.get('application_id') and include_other_answers else {}
        other_answers = [copy.deepcopy(a) for a in previous.get('answers', []) if a['number'] not in numbers]
        for answer in other_answers:
            try:
                for field in ('question', 'text'):
                    usage.validate_body(answer.get(field, ''))
            except ValueError as error:
                raise ValueError(f"비교할 기존 문항 {answer['number']}에 작성에서 제외한 내용이 남아 있습니다. 해당 문항을 확인하세요. 과거 기록은 그대로 보존합니다.") from error
        materials = []
        for eid in dict.fromkeys(r['evidence_id'] for r in refs):
            ev = ctx['evidence_catalog'][eid]
            materials.append(dict(evidence_id=eid, text=ev['text'] if len(ev['text']) <= 24000 else None,
                                  length=len(ev['text']), chunk_count=len(chunk_text(ev['text'])),
                                  source_type=ev.get('source_type'), kind=ev.get('kind'),
                                  source_locator=ev.get('source_locator'), limitations=ev.get('limitations'),
                                  source_purpose=ev.get('source_purpose'), provenance=ev.get('provenance'),
                                  company_mismatch=ev.get('company_mismatch')))
        return dict(facts=facts, source_materials=materials,
                    plan=[copy.deepcopy(q) for q in plan['spec']['questions'] if q['number'] in numbers],
                    answers=copy.deepcopy(answers), questions=[dict(q, instructions=plan['form_instructions'][str(q['number'])])
                        if plan.get('form_instructions', {}).get(str(q['number'])) else copy.deepcopy(q)
                        for q in plan['questions'] if q['number'] in numbers],
                    job={k:ctx['job_snapshot'].get(k,'') for k in ('company','title','description','url')},
                    latest_corrections=corrections, other_answers=other_answers,
                    preferences=self.preferences(ctx.get('application_id', ''), numbers, usage=usage),
                    quality_criteria={k:dict(label=v[0],severity=v[1],action=QUALITY_ACTIONS[k]) for k,v in QUALITY_CRITERIA.items()},
                    note='다른 문항은 중복·일관성 비교용이며 사실의 증빙이 아닙니다. 회사 자료로 개인 경험을 증명하지 마세요.')

    def _question_review_input(self, packet, plan, number):
        """Project a prepared packet without broadening its comparison exemption."""
        refs = self._selected_refs(plan, {number})
        ref_keys = {(r['evidence_id'], r['quote'], r.get('role', 'support')) for r in refs}
        evidence_ids = {r['evidence_id'] for r in refs}
        result = dict(packet)
        for field in ('plan', 'answers', 'questions'):
            result[field] = [q for q in packet[field] if q['number'] == number]
        result['facts'] = [r for r in packet['facts']
                           if (r['evidence_id'], r['quote'], r.get('role', 'support')) in ref_keys]
        result['source_materials'] = [r for r in packet['source_materials'] if r['evidence_id'] in evidence_ids]
        result['preferences'] = dict(packet['preferences'], items=[r for r in packet['preferences']['items']
            if r.get('scope') == 'style' or r.get('number') == number])
        return result

    def _check_review_input(self, row, plan, ctx, number=None):
        """Bind a judgment to the exact packet that was actually prepared.

        The source context is already checked by _load_plan. Comparisons and
        confirmed writing preferences can change without changing that context.
        Do not silently replace them between prepare, record and attachment.
        A later confirmation already incorporated into this saved answer does
        not require reviewing the same wording again.
        Legacy completed records remain readable; old pending reviews need a
        fresh preparation because their original input cannot be established.
        """
        expected = row.get('review_input_hash')
        if expected is None and row.get('status') == 'done':
            return
        # A saved per-question judgment is historical. New answers still enter
        # the next comparison packet, but do not reopen a saved exact judgment.
        saved = row.get('status') == 'done' and self._saved_review_binding(row, number)
        packet = self._prepared_review_input(row) if number is not None and row.get('status') == 'done' else None
        core_hash = row.get('review_input_core_hash') if saved else None
        if core_hash is None and saved:
            prepared_packet = self._prepared_review_input(row)
            if prepared_packet is not None:
                core_hash = canonical({k:v for k,v in prepared_packet.items() if k != 'other_answers'})
        current = self._review_input(plan, ctx, row['answers'], include_other_answers=not saved)
        if packet is not None:
            packet = self._question_review_input(packet, plan, number)
            current = self._question_review_input(current, plan, number)
            expected = canonical(packet)
            core_hash = canonical({k:v for k,v in packet.items() if k != 'other_answers'}) if saved else None
        def matches():
            return (core_hash == canonical({k:v for k,v in current.items() if k != 'other_answers'})
                    if core_hash is not None else expected is not None and expected == canonical(current))
        if matches():
            return
        binding = self._review_preferences_binding(row) if expected is not None and row.get('status') == 'done' else None
        if binding is not None:
            current['preferences'] = self._bound_preferences(row, binding, current['preferences'], ctx.get('application_id', ''),
                                                            number if packet is not None else None)
            if matches():
                return
        comparison_changed = (packet is not None and not saved and
            canonical({k:v for k,v in packet.items() if k != 'other_answers'}) ==
            canonical({k:v for k,v in current.items() if k != 'other_answers'}))
        raise ConflictError('검토 준비 이후 다른 문항이나 수정 선호가 바뀌었거나 검토 입력을 확인할 수 없습니다. career_context(application_id=…)로 최신 답변을 조회하고 새 작성 계획으로 다시 검토하세요.',
                            current_state=dict(review_id=row['id'], review_input_changed=True,
                                               review_comparison_changed=comparison_changed))

    def call_review(self, action='prepare', request_id='', writing_plan_id='', answers=None,
                    review=None, parent_review_id='', review_id='', content_review_id=''):
        self._reset()
        if review_id and content_review_id and review_id != content_review_id:
            raise ValueError('Conflicting review IDs')
        selected_id = review_id or content_review_id
        if action not in ('prepare', 'record'):
            raise ValueError('Content review action must be prepare or record')
        # Optional prepare request IDs are deterministic and still domain-idempotent.
        if action == 'prepare':
            if review is not None or selected_id:
                raise ValueError('prepare accepts plan, answers and optional parent')
            payload = dict(writing_plan_id=writing_plan_id, answers=answers, parent_review_id=parent_review_id)
            rid = self.domain._validate_request_id(request_id or 'writing-review-prepare-' + canonical(payload))
        else:
            rid = self.domain._validate_request_id(request_id)
            payload = dict(writing_plan_id=writing_plan_id, answers=answers, review=review,
                           parent_review_id=parent_review_id, review_id=selected_id)
        operation = 'career_content_review_' + action
        with self.store.write_transaction() as db:
            replay, digest = self.domain._check_idempotent(db, operation, rid, payload)
            if replay:
                # Idempotence never restores access to revoked source material.
                plan, ctx = self._load_plan(writing_plan_id, db)
                row = self.domain._get_raw(db, 'writing_content_reviews', digest['review_id'])
                if row.get('status') != 'done':
                    self._check_review_input(row, plan, ctx)
                    return digest
                quality = copy.deepcopy(digest.get('writing_quality_by_question')) or self._review_quality(row, plan)
                comparison_errors = []
                for answer in row['answers']:
                    number = answer['number']; entry = quality[str(number)]
                    try:
                        self._check_review_input(row, plan, ctx, number)
                    except ConflictError as error:
                        # An unsaved member cannot borrow a saved sibling's
                        # historical comparison. Disclose it in a mixed replay;
                        # changed preferences and revoked sources remain strict.
                        if not error.current_state.get('review_comparison_changed'):
                            raise
                        comparison_errors.append(error)
                        entry.update(status='stale', review_input_changed=True)
                    latest = self._latest_review(row['id'], number, answer, db)
                    if latest:
                        entry.update(status='stale', latest_review_id=latest['id'], latest_round=latest['round'],
                                     latest_status=self._review_quality(latest, plan)[str(number)]['status'])
                if len(comparison_errors) == len(row['answers']):
                    raise comparison_errors[0]
                # The stored receipt and reviews remain immutable. Only this
                # response projects the current per-question reuse state.
                digest.update(status=self._overall(quality.values()), writing_quality_by_question=quality)
                if any(q['status'] == 'stale' for q in quality.values()):
                    digest['note'] = REVIEW_NOTE + ' 원래 완료 검토의 재시도 응답입니다. 문항별 현재 상태와 후속 검토 ID를 확인하세요.'
                return digest
            plan, ctx = self._load_plan(writing_plan_id, db)
            normalized = _answers(answers, plan['questions'])
            for a in normalized:
                ExperienceUsage(self.store).validate_body(a['text'])
            reviewer_input = self._review_input(plan, ctx, normalized)
            if action == 'prepare':
                parent = self.domain._get_raw(db, 'writing_content_reviews', parent_review_id) if parent_review_id else None
                if not parent:
                    numbers = {a['number'] for a in normalized}
                    roots = [r for r in self.domain._list_raw(db, 'writing_content_reviews')
                             if r.get('writing_plan_id') == writing_plan_id and
                             numbers.intersection(a['number'] for a in r.get('answers', []))]
                    if roots:
                        latest = max(roots, key=lambda r:(r.get('round', 0), r.get('created_at', '')))
                        raise ConflictError('이 계획·문항의 검토가 이미 있습니다. 같은 요청을 재시도하거나 기존 검토를 이어가세요. 별도 사용자 작업은 새 계획으로 시작하세요.',
                                            current_state=dict(review_id=latest['id'],status=latest['status'],round=latest['round']))
                if parent:
                    if (parent['status'] != 'done' or parent['round'] >= 2 or
                            parent['writing_plan_id'] != writing_plan_id or parent['plan_hash'] != plan['plan_hash']):
                        raise ValueError('같은 계획의 완료된 검토에 한해 최대 2회 검토할 수 있습니다.')
                    previous = {a['number']: dict(question=a['question']) for a in parent['answers']}
                    if any(not _question_title_matches(a['question'], previous.get(a['number'])) for a in normalized):
                        raise ValueError('재검토는 부모 검토의 문항 중 선택하고 문항 원문을 유지하세요.')
                    if parent.get('next_review_id'):
                        raise ConflictError('이 부모의 후속 검토가 이미 준비됐습니다.')
                row = dict(id=uid(), writing_plan_id=writing_plan_id, plan_hash=plan['plan_hash'],
                    context_id=plan['context_id'], job_id=plan['job_id'], answers=normalized,
                    answers_hash=canonical(normalized), parent_review_id=parent_review_id,
                    round=parent['round'] + 1 if parent else 1, status='prepared', created_at=now(),
                    review_input_hash=canonical(reviewer_input),
                    review_input_core_hash=canonical({k:v for k,v in reviewer_input.items() if k != 'other_answers'}),
                    review_preference_ids=[item['id'] for item in reviewer_input['preferences']['items']],
                    review_preferences_hashes={str(a['number']): _preferences_hash(reviewer_input['preferences'], a['number'])
                                               for a in normalized})
                row['root_review_id'] = parent['root_review_id'] if parent else row['id']
                self.domain._put_raw(db, 'writing_content_reviews', row)
                if parent:
                    parent['next_review_id'] = row['id']
                    self.domain._put_raw(db, 'writing_content_reviews', parent)
                result = dict(review_id=row['id'], content_review_id=row['id'], round=row['round'], max_rounds=2,
                    reviewer_input=reviewer_input, schema=copy.deepcopy(REVIEW_SCHEMA), instructions=WORKFLOW_INSTRUCTIONS,
                    note=REVIEW_NOTE)
            else:
                if selected_id:
                    row = self.domain._get_raw(db, 'writing_content_reviews', selected_id)
                else:
                    matches = [r for r in self.domain._list_raw(db, 'writing_content_reviews')
                        if r['status'] == 'prepared' and r['writing_plan_id'] == writing_plan_id and
                        _answers_identity(r['answers']) == _answers_identity(normalized) and r['parent_review_id'] == parent_review_id]
                    if len(matches) != 1:
                        raise ValueError('일치하는 준비 기록의 review_id가 필요합니다. prepare를 먼저 호출하세요.')
                    row = matches[0]
                if row['status'] != 'prepared':
                    raise ConflictError('완료된 검토의 본문과 판단은 변경할 수 없습니다.')
                if (row['writing_plan_id'] != writing_plan_id or row['plan_hash'] != plan['plan_hash'] or
                        _answers_identity(row['answers']) != _answers_identity(normalized) or row['parent_review_id'] != parent_review_id or
                        row['answers_hash'] != canonical(row['answers'])):
                    raise ConflictError('검토 준비 후 본문·계획·부모가 변경됐습니다.')
                self._check_review_input(row, plan, ctx)
                self._validate_review(review, plan, ctx, normalized)
                row.update(status='done', review=copy.deepcopy(review), reviewed_at=now())
                row['review_hash'] = canonical(review)
                self.domain._put_raw(db, 'writing_content_reviews', row)
                quality = self._review_quality(row, plan)
                result = dict(content_review_id=row['id'], review_id=row['id'], round=row['round'], max_rounds=2,
                              status=self._overall(quality.values()), writing_quality_by_question=quality, note=REVIEW_NOTE)
            self.domain._record_mutation(db, operation, rid, digest, result)
            return result

    def _validate_review(self, review, plan, ctx, answers):
        validate_schema(review, REVIEW_SCHEMA, 'review')
        bodies = {a['number']: a['text'] for a in answers}
        specs = {q['number']: q for q in plan['spec']['questions']}
        usage = ExperienceUsage(self.store)
        source_catalog = self._source_catalog(ctx)
        for item in review['claims'] + review['issues']:
            if item['number'] not in bodies or item['quote'] not in bodies[item['number']]:
                raise ValueError('검토 인용은 해당 답변의 정확한 원문이어야 합니다.')
            usage.validate_body(item['reason'])
        for claim in review['claims']:
            selected = self._selected_refs(plan, {claim['number']})
            for ref in claim['refs']:
                self._refs([ref], ctx, usage)
                if not any(r['evidence_id'] == ref['evidence_id'] and ref['quote'] in r['quote'] for r in selected):
                    raise ValueError('검토 근거는 이 문항에 선택한 원문 인용 범위여야 합니다.')
            problem = _claim_source_problem(claim, source_catalog)
            if problem:
                raise ValueError(problem)
            if claim['support'] in ('supported', 'partial') and not claim['refs']:
                raise ValueError('supported/partial 판단에는 원문 근거가 필요합니다.')
        if 'claim_inventory' in review:
            inventories = review['claim_inventory']
            if len(inventories) != len(bodies) or {i['number'] for i in inventories} != set(bodies):
                raise ValueError('모든 검토 문항의 사실 주장 유무를 확인하세요.')
            for inventory in inventories:
                if inventory['quote'] != bodies[inventory['number']]:
                    raise ValueError('주장 목록 점검에는 답변 전체를 정확히 인용하세요.')
                has_claims = any(c['number'] == inventory['number'] for c in review['claims'])
                if has_claims != (inventory['assessment'] == 'factual_claims'):
                    raise ValueError('사실 주장 유무와 claims 목록이 일치하지 않습니다.')
                usage.validate_body(inventory['reason'])
        numbers = [q['number'] for q in review['coverage']]
        if len(set(numbers)) != len(numbers) or set(numbers) != set(bodies):
            raise ValueError('검토 대상 모든 문항의 요구사항을 평가하세요.')
        for q in review['coverage']:
            expected = specs[q['number']]['requirements']
            actual = [r['requirement'] for r in q['requirements']]
            if len(set(actual)) != len(actual) or set(actual) != set(expected):
                raise ValueError('각 요구사항은 정확히 한 번 평가해야 합니다.')
            for r in q['requirements']:
                if r['quote'] and r['quote'] not in bodies[q['number']]:
                    raise ValueError('요구사항 인용이 답변 원문과 일치하지 않습니다.')
                if r['status'] == 'covered' and not r['quote'].strip():
                    raise ValueError('covered 판단에는 본문 인용이 필요합니다.')
                usage.validate_body(r['reason'])
        if 'quality_checks' in review:
            checks = review['quality_checks']
            if len(checks) != len(bodies) or {c['number'] for c in checks} != set(bodies):
                raise ValueError('검토 대상 모든 문항의 품질 기준을 평가하세요.')
            for q in checks:
                criteria = [c['criterion'] for c in q['checks']]
                if len(set(criteria)) != 8 or set(criteria) != set(QUALITY_CRITERIA):
                    raise ValueError('8개 품질 기준은 각각 한 번 평가해야 합니다.')
                for check in q['checks']:
                    if check['quote'] and check['quote'] not in bodies[q['number']]:
                        raise ValueError('품질 점검 인용은 해당 답변의 정확한 본문이어야 합니다.')
                    if check['status'] == 'pass' and not check['quote'].strip():
                        raise ValueError('pass 판단에는 본문 인용이 필요합니다.')
                    if check['criterion'] in ('question_fit', 'korean_clarity', 'source_scope') and check['status'] == 'not_applicable':
                        raise ValueError('문항 충족·독자 이해·전체 주장 점검은 생략할 수 없습니다.')
                    usage.validate_body(check['reason'])

    def _review_quality(self, row, plan):
        result = {}
        specs = {q['number']: q for q in plan['spec']['questions']}
        questions = {q['number']: q for q in plan['questions']}
        for answer in row['answers']:
            number = answer['number']; spec = specs[number]; question = questions[number]
            claims = [{k: copy.deepcopy(c[k]) for k in ('quote', 'refs', 'support', 'reason', 'claim_type') if k in c}
                      for c in row['review']['claims'] if c['number'] == number]
            coverage = next(c['requirements'] for c in row['review']['coverage'] if c['number'] == number)
            issues = [copy.deepcopy(i) for i in row['review']['issues'] if i['number'] == number]
            checks = next((copy.deepcopy(q['checks']) for q in row['review'].get('quality_checks', []) if q['number'] == number), [])
            for check in checks:
                if check['status'] == 'revise':
                    label, severity = QUALITY_CRITERIA[check['criterion']]
                    issues.append(dict(number=number,quote=check['quote'],severity=severity,
                                       reason=label+' · '+check['reason']))
            issues.extend(copy.deepcopy(w) for w in plan.get('warnings', []) if w['number'] == number)
            for c in claims:
                if c['support'] != 'supported':
                    issues.append(dict(number=number, quote=c['quote'], severity='fact', reason=c['reason']))
            for c in coverage:
                if c['status'] != 'covered':
                    issues.append(dict(number=number, quote=c['quote'], severity='required', reason=c['reason']))
            limit=question_limit(question)
            _,used=measure(answer['text'],limit)
            length_status=limit_state(used,limit)
            if length_status in ('over','below_min','ambiguous'):
                issues.append(dict(number=number,quote='',severity='required',
                    reason={'over':'분량 제한 초과','below_min':'명시된 최소 분량 미달','ambiguous':'분량 조건 확인 필요'}[length_status],
                    limit=question.get('limit'),minimum=question.get('minimum'),unit=question.get('unit','with_spaces'),
                    without_spaces=limit.get('without_spaces',False),used=used))
            inventory = next((i for i in row['review'].get('claim_inventory', []) if i['number'] == number), None)
            audited = bool(claims or (inventory and inventory['assessment'] == 'no_factual_claims'))
            hard = any(i['severity'] in ('fact', 'required') for i in issues) or bool(spec['gaps'])
            result[str(number)] = dict(status='needs_confirmation' if hard else 'ready' if audited and checks else 'unreviewed',
                writing_plan_id=plan['id'], plan_hash=plan['plan_hash'], context_id=plan['context_id'], job_id=plan['job_id'],
                content_review_id=row['id'], rounds=row['round'], answer_hash=_answer_hash(answer),
                question_fingerprint=self._question_fingerprint(plan, number),
                claims=claims, episodes=copy.deepcopy(spec['episodes']), gaps=copy.deepcopy(spec['gaps']),
                issues=issues, coverage=copy.deepcopy(coverage), quality_checks=checks,
                review_contract_version=3, claim_inventory=copy.deepcopy(inventory), context_notes=copy.deepcopy(spec.get('context_notes', [])))
            if str(number) in plan.get('form_instructions', {}):
                result[str(number)]['form_instructions'] = plan['form_instructions'][str(number)]
        return result

    @staticmethod
    def _overall(entries):
        statuses = {q['status'] for q in entries}
        for status in ('stale', 'needs_confirmation', 'unreviewed'):
            if status in statuses:
                return status
        return 'ready' if statuses else 'unreviewed'

    def _current_basis(self):
        key = ('current_basis',)
        if key not in self._fresh_cache:
            usage = ExperienceUsage(self.store)
            history = {m['id']: m for m in self.store.list('memories')}
            corrections, legacy = {}, {}
            for memory in history.values():
                if not (memory.get('supersedes') or memory.get('superseded_by')):
                    continue
                documents = {memory.get('source_document_id')}
                documents.update(e.get('document_id') for e in memory.get('evidence', []))
                for did in documents - {None, ''}:
                    corrections.setdefault(did, []).append(memory)
                if not any(documents) and memory.get('content'):
                    digest = hashlib.sha256(memory['content'].encode()).hexdigest()
                    legacy.setdefault(digest, []).append(memory)
            self._fresh_cache[key] = dict(usage=usage, profile=usage.profile(self.store.profile()),
                documents={r['id']:r for r in self.store.list('career_documents')},
                experiences={e['id']:e for e in usage.context_all()['items']},
                memory_history=history, document_corrections=corrections, legacy_corrections=legacy)
        return self._fresh_cache[key]

    def _fresh_document_corrections(self, ctx, ev, quote, basis):
        """Check correction chains added after review, without invalidating new summaries.

        A corrected claim can be extracted/linked after the original review. Its
        current head must have been visible to that review, even when its root
        was absent from the old snapshot. Compare only overlapping quotations
        of this source version; unrelated claims and earlier file versions do
        not invalidate the answer. No stored source or review is changed.
        """
        did = ev.get('document_id')
        # Linked claims hash and quote the full original, even when the review
        # could only see an allowed excerpt. Keep those source-version checks
        # and overlap offsets in the original's coordinate space.
        body = basis['documents'].get(did, {}).get('text', ev['text'])
        digest = hashlib.sha256(body.encode()).hexdigest()
        candidates = basis['document_corrections'].get(did, []) + basis['legacy_corrections'].get(digest, [])
        snapshot_key = ('memory_snapshot', ctx['id'])
        if snapshot_key not in self._fresh_cache:
            self._fresh_cache[snapshot_key] = {m['id']: m for m in ctx.get('memories_snapshot', [])}
        snapshot = self._fresh_cache[snapshot_key]
        for memory in candidates:
            links = list(memory.get('evidence', []))
            if memory.get('source_document_id'):
                links.append(dict(document_id=memory['source_document_id'], quote=memory.get('source_quote', ''),
                    sha256=memory.get('source_sha256'), text_sha256=memory.get('source_text_sha256')))
            quotes = [link.get('quote') or link.get('source_quote') for link in links
                      if link.get('document_id') == did
                      and (not link.get('sha256') or link['sha256'] == ev.get('sha256'))
                      and (not link.get('text_sha256') or link['text_sha256'] == digest)]
            if not links and memory.get('content') == body:
                quotes.append(body)
            if not any(_quotes_overlap(body, quote, q) for q in quotes):
                continue
            head, visited = memory, set()
            while head.get('superseded_by'):
                if head['id'] in visited:
                    return False
                visited.add(head['id'])
                head = basis['memory_history'].get(head['superseded_by'])
                if head is None:
                    return False
            current, reviewed = basis['usage'].allowed.get(head['id']), snapshot.get(head['id'])
            if not current or not reviewed or current.get('content') != reviewed.get('content'):
                return False
        return True

    def _fresh_question(self, plan, number):
        """Only dependencies used by this question can invalidate its judgment.

        Full-source comparison intentionally includes context beyond the quote.
        Added unrelated originals, labels and importance are selection changes,
        not changes to the truth of already reviewed prose.
        """
        key = ('fresh_question', plan['id'], number)
        if key in self._fresh_cache:
            return self._fresh_cache[key]
        fresh = True
        try:
            ctx = self._fresh_cache[('context', plan['context_id'])]
            basis = self._current_basis(); usage = basis['usage']
            spec = next(q for q in plan['spec']['questions'] if q['number'] == number)
            for ep in spec['episodes']:
                if ep['experience_id'] and ep['experience_id'] not in basis['experiences']:
                    fresh = False
            usage.validate_plan(spec, ctx['evidence_catalog'])
            for ref in self._selected_refs(plan, {number}):
                ev = ctx['evidence_catalog'][ref['evidence_id']]
                usage.validate_refs([ref], ctx['evidence_catalog'])
                source = ev.get('source_type')
                if source == 'memory':
                    current = usage.allowed.get(ev.get('memory_id'), {})
                    fresh &= (current.get('content') or current.get('source_quote')) == ev['text']
                    if 'linked_document_sources' in ev:
                        fresh &= self.career._memory_sources(current, basis['documents'], usage, ctx['company']) == ev['linked_document_sources']
                elif source == 'user_document':
                    original = basis['documents'].get(ev.get('document_id'), {})
                    current = usage.document(original)
                    if not current:
                        fresh = False
                    else:
                        fresh &= current.get('text') == ev['text']
                        fresh &= current.get('sha256', '') == ev.get('sha256', '')
                        fresh &= current.get('source', {}) == ev.get('source', {})
                        fresh &= current.get('source_type', 'user_document') == ev.get('origin_type', 'user_document')
                        fresh &= _source_basis(current.get('writing_source')) == _source_basis(ev.get('provenance'))
                        declaration = current.get('writing_source')
                        if declaration:
                            # The declaration covers the complete original;
                            # eligibility and its basis quote cover only the
                            # currently allowed projection above and below.
                            fresh &= declaration.get('content_hash') == hashlib.sha256(original.get('text','').encode()).hexdigest()
                            fresh &= bool(declaration.get('basis_quote', '').strip()) and declaration.get('basis_quote', '') in current.get('text', '')
                    # A personal correction linked to the selected original
                    # invalidates that claim, even if the file itself is frozen.
                    for memory in ctx.get('memories_snapshot', []):
                        quotes = list(usage._quotes(memory, ev.get('document_id')))
                        # Legacy imports sometimes duplicated the full original
                        # into memory before document links were available.
                        if memory.get('content') == ev['text']:
                            quotes.append(memory['content'])
                        if any(_quotes_overlap(ev['text'], ref['quote'], q) for q in quotes):
                            previous = usage.allowed.get(memory['id'])
                            fresh &= bool(previous and previous.get('content') == memory.get('content'))
                    fresh &= self._fresh_document_corrections(ctx, ev, ref['quote'], basis)
                elif source in ('profile', 'resume'):
                    field = ev.get('source_locator', '').partition(':')[2]
                    fresh &= usage.safe_text(basis['profile'].get(field, '')) == ev['text']
        except (KeyError, StopIteration, ValueError, ConflictError):
            fresh = False
        self._fresh_cache[key] = bool(fresh)
        return bool(fresh)

    def _question_fingerprint(self, plan, number):
        key = ('question', plan['id'], number)
        if key not in self._fresh_cache:
            ctx = self.store.get('career_contexts', plan['context_id'])
            question = next((q for q in plan['questions'] if q['number'] == number), None)
            spec = next((q for q in plan['spec']['questions'] if q['number'] == number), None)
            if question is None or spec is None:
                return None
            spec = copy.deepcopy(spec)
            # Compare writing decisions, not explanatory whitespace. Preserve
            # exact originals and quotations, and never rewrite the saved plan.
            def prose(value):
                return re.sub(r'\s+', ' ', value).strip()
            for field in ('intent', 'frame', 'key_message'):
                spec[field] = prose(spec[field])
            for field in ('requirements', 'gaps', 'context_notes'):
                spec[field] = [prose(value) for value in spec.get(field, [])]
            for episode in spec['episodes']:
                for field in ('episode', 'reason'):
                    episode[field] = prose(episode[field])
            source_catalog = self._source_catalog(ctx)
            containers = [dict(evidence_refs=spec.get('company_refs', []))] + spec['episodes']
            for ep in containers:
                refs = []
                for ref in ep['evidence_refs']:
                    ev = source_catalog[ref['evidence_id']]
                    # IDs/timestamps are generated anew by career_context. The
                    # original's body, locator, source hashes and restrictions
                    # are the stable comparison, alongside the selected quote.
                    stable = {k: v for k, v in ev.items() if k not in (
                        'id', 'created_at', 'source_evidence_ids')}
                    if 'provenance' in stable:
                        stable['provenance'] = _source_basis(stable['provenance'])
                    refs.append(dict(quote=ref['quote'], source_hash=canonical(stable)))
                ep['evidence_refs'] = sorted(refs, key=canonical)
            if 'company_refs' in spec:
                spec['company_refs'] = containers[0]['evidence_refs']
            title = question['question']
            question = dict(question, question=_question_text(title))
            child_limits = _child_limit_identity(title)
            if child_limits:
                question['child_limits'] = child_limits
            title_limit = _title_limit(title)
            if title_limit is not None and question_limit(question) is None:
                question['title_limit'] = title_limit
            self._fresh_cache[key] = canonical(dict(question=question, spec=spec, job_signature=canonical(_job_basis(ctx['job_snapshot']))))
        return self._fresh_cache[key]

    def _fresh_plan(self, plan_id):
        if plan_id not in self._fresh_cache:
            try:
                plan = self.store.get('writing_plans', plan_id)
                cid = plan['context_id']; key = ('context', cid)
                ctx = self.career._context(cid)
                self._fresh_cache[key] = ctx
                basis = self._current_basis()
                job_key = ('job', plan['job_id'])
                if job_key not in self._fresh_cache:
                    self._fresh_cache[job_key] = canonical(_job_basis(self.store.get('jobs', plan['job_id'])))
                # Role and writing constraints shape every answer. Unrelated
                # profile metadata (e.g. display name) does not invalidate it.
                fields = ('role', 'preferences', 'status', 'dealbreakers')
                fresh = all(ctx['profile_snapshot'].get(k, '') == basis['profile'].get(k, '') for k in fields)
                fresh &= canonical(_job_basis(ctx['job_snapshot'])) == self._fresh_cache[job_key]
                fresh &= plan.get('context_hash') == _context_hash(ctx) and plan.get('plan_hash') == _plan_hash(plan)
                self._fresh_cache[plan_id] = plan if fresh else None
            except (KeyError, ValueError, ConflictError):
                self._fresh_cache[plan_id] = None
        return self._fresh_cache[plan_id]

    def _recover_entry(self, entry, number, answer):
        """Recover a prior global-invalidation projection from immutable records.

        No original, saved version or review is rewritten. Access is checked
        before reconstruction so a revoked source cannot be reopened this way.
        """
        if entry.get('status') != 'stale' or not entry.get('content_review_id') or answer is None:
            return entry
        try:
            plan = self._fresh_plan(entry.get('writing_plan_id', ''))
            if not plan or not self._fresh_question(plan, number):
                return entry
            row = self.store.get('writing_content_reviews', entry['content_review_id'])
            if (row.get('status') != 'done' or row.get('plan_hash') != plan['plan_hash'] or
                    entry.get('plan_hash') != plan['plan_hash'] or row.get('writing_plan_id') != plan['id'] or
                    row.get('review_hash') != canonical(row.get('review')) or
                    row.get('answers_hash') != canonical(row.get('answers')) or
                    _answer_identity(answer) not in _answers_identity(row['answers']) or
                    not self._answer_hash_matches(entry, answer)):
                return entry
            recovered = self._review_quality(row, plan)[str(number)]
            instructions = self._bound_form_instructions(entry, number, plan)
            if instructions is not None:
                recovered['form_instructions'] = instructions
            usage = self._current_basis()['usage']
            usage.validate_body(answer['text'])
            usage.validate_plan(recovered, self._fresh_cache[('context', plan['context_id'])]['evidence_catalog'])
            return recovered
        except (KeyError, ValueError, ConflictError, StopIteration):
            return entry

    def _saved_review_binding(self, row, number=None):
        """Only an actually saved exact answer can reuse its historical comparison.

        A completed but not yet attached review still needs its prepare-time
        comparison until the first save. Never turn that race into approval.
        """
        selected = [a for a in row['answers'] if number is None or a['number'] == number]
        if not selected:
            raise ValueError('Unknown review question')
        key = ('saved_review_binding', row['id'], number)
        if key not in self._fresh_cache:
            first = selected[0]
            path = '$.writing_quality_by_question."' + str(first['number']) + '".content_review_id'
            with self.store.lock:
                candidates = self.store.db.execute("""SELECT json_extract(data,'$.writing_quality_by_question'),
                    json_extract(data,'$.answers') FROM records WHERE kind IN (?,?)
                    AND json_extract(data,'$.job_id')=? AND json_extract(data,?)=?""",
                    ('applications', 'application_versions', row['job_id'], path, row['id'])).fetchall()
            matched = False
            for coverage, answers in candidates:
                coverage, answers = json.loads(coverage or '{}'), json.loads(answers or '[]')
                stored = {a.get('number'):dict(number=a.get('number'), question=a.get('question') or a.get('question_text') or a.get('title',''),
                                               text=a.get('text','')) for a in answers}
                if all(stored.get(a['number']) is not None and
                       _answer_identity(stored[a['number']]) == _answer_identity(a) and
                       coverage.get(str(a['number']),{}).get('content_review_id') == row['id'] and
                       coverage[str(a['number'])].get('answer_hash') in (canonical(a), _answer_hash(a)) and
                       coverage[str(a['number'])].get('plan_hash') == row['plan_hash'] for a in selected):
                    matched = True
                    break
            self._fresh_cache[key] = matched
        return self._fresh_cache[key]

    def _prepared_review_input(self, row):
        """Recover a verified legacy packet without rewriting its review."""
        key = ('prepared_review_input', row['id'])
        if key not in self._fresh_cache:
            packet = None
            with self.store.lock:
                receipt = self.store.db.execute("""SELECT id FROM records WHERE kind=?
                    AND json_extract(data,'$.operation')=?
                    AND json_extract(data,'$.receipt.review_id')=? LIMIT 1""",
                    ('interview_mutations', 'career_content_review_prepare', row['id'])).fetchone()
            if receipt:
                candidate = self.store.get('interview_mutations', receipt[0])['receipt'].get('reviewer_input')
                if candidate is not None and canonical(candidate) == row.get('review_input_hash'):
                    packet = candidate
            self._fresh_cache[key] = packet
        return self._fresh_cache[key]

    def _review_preferences_binding(self, row):
        """Read the prepared preference binding once, without rewriting history."""
        key = ('review_preferences_binding', row['id'])
        if key not in self._fresh_cache:
            binding = None
            if 'review_preference_ids' in row and 'review_preferences_hashes' in row:
                binding = dict(ids=set(row['review_preference_ids']), hashes=row['review_preferences_hashes'])
            elif row.get('review_input_hash') is not None:
                # Older reviews kept the exact packet only in their prepare
                # receipt. Locate that receipt without loading every mutation's
                # (potentially long) source context into this summary request.
                packet = self._prepared_review_input(row)
                if packet is not None:
                    binding = dict(ids={item['id'] for item in packet['preferences']['items']},
                        hashes={str(a['number']): _preferences_hash(packet['preferences'], a['number'])
                                for a in row['answers']})
            self._fresh_cache[key] = binding
        return self._fresh_cache[key]

    @staticmethod
    def _bound_preferences(row, binding, preferences, application_id, number=None):
        """Project later confirmations onto the saved answers they can change.

        A confirmation from this application can annotate an already reviewed
        replacement; its global scope also applies where the before passage
        remains. Future preparations still receive every applicable preference.
        Pending reviews, previously read preferences and feedback originating in
        another application retain their exact binding, including revocations.
        """
        answers = {a['number']: a['text'] for a in row['answers']}
        numbers = list(answers) if number is None else [number]
        def incorporated(item):
            before, after = item.get('before', ''), item.get('after', '')
            if (row.get('status') != 'done' or item.get('id') in binding['ids'] or
                    item.get('application_id') != application_id or
                    not (before and after and before != after)):
                return False
            targets = numbers if item.get('scope') == 'style' else [n for n in numbers if n == item.get('number')]
            return all(before not in answers.get(n, '').replace(after, '') and
                       (after in answers.get(n, '') or (item.get('scope') == 'style' and n != item.get('number')))
                       for n in targets)
        return dict(preferences, items=[item for item in preferences['items'] if not incorporated(item)])

    def _fresh_review_preferences(self, review_id, plan, number, application_id=''):
        """Compare only the still-applicable input for this saved question."""
        key = ('review_preferences', review_id, number, application_id)
        if key not in self._fresh_cache:
            try:
                row_key = ('content_review', review_id)
                if row_key not in self._fresh_cache:
                    self._fresh_cache[row_key] = self.store.get('writing_content_reviews', review_id)
                row = self._fresh_cache[row_key]
                ctx = self._fresh_cache[('context', plan['context_id'])]
                binding = self._review_preferences_binding(row)
                if binding is None:
                    # Legacy unbound completions remain readable. For bound
                    # rows missing their receipt, check the full packet once
                    # per review rather than reconstructing it per question.
                    checked = ('review_input_checked', review_id)
                    if checked not in self._fresh_cache:
                        try:
                            self._check_review_input(row, plan, ctx)
                            self._fresh_cache[checked] = True
                        except (KeyError, ValueError, ConflictError):
                            self._fresh_cache[checked] = False
                    self._fresh_cache[key] = self._fresh_cache[checked]
                    return self._fresh_cache[key]
                preferences_key = ('writing_preferences', application_id or ctx.get('application_id', ''))
                if preferences_key not in self._fresh_cache:
                    self._fresh_cache[preferences_key] = self.preferences(preferences_key[1], usage=self._current_basis()['usage'])
                bound_key = ('bound_preferences', review_id, preferences_key[1], number)
                if bound_key not in self._fresh_cache:
                    self._fresh_cache[bound_key] = self._bound_preferences(row, binding, self._fresh_cache[preferences_key], preferences_key[1], number)
                self._fresh_cache[key] = binding['hashes'].get(str(number)) == _preferences_hash(self._fresh_cache[bound_key], number)
            except (KeyError, ValueError, ConflictError):
                self._fresh_cache[key] = False
        return self._fresh_cache[key]

    def _answer_hash_matches(self, entry, answer):
        digest = entry.get('answer_hash')
        if digest in (_answer_hash(answer), canonical(answer)):
            return True
        # A legacy hash cannot be normalized. Verify its original immutable
        # review before comparing title identities, without rewriting that row.
        review_id = entry.get('content_review_id')
        key = ('content_review', review_id)
        if key not in self._fresh_cache:
            try:
                self._fresh_cache[key] = self.store.get('writing_content_reviews', review_id)
            except KeyError:
                self._fresh_cache[key] = None
        row = self._fresh_cache[key]
        if (not row or row.get('status') != 'done' or row.get('id') != review_id or
                any(row.get(k) != entry.get(k) for k in ('writing_plan_id', 'plan_hash', 'context_id', 'job_id')) or
                row.get('answers_hash') != canonical(row.get('answers')) or
                row.get('review_hash') != canonical(row.get('review'))):
            return False
        original = next((a for a in row['answers'] if a['number'] == answer['number']), None)
        return (original is not None and digest == canonical(original) and
                _answer_identity(original) == _answer_identity(answer))

    def _bound_form_instructions(self, entry, number, plan=None):
        if 'form_instructions' in entry:
            return entry['form_instructions']
        if plan and str(number) in plan.get('form_instructions', {}):
            return plan['form_instructions'][str(number)]
        key = ('form_instructions', entry.get('content_review_id'), number)
        if key not in self._fresh_cache:
            instructions = None
            if entry.get('content_review_id'):
                try:
                    row = self.store.get('writing_content_reviews', entry['content_review_id'])
                    question = _saved_form_question(self.store, row, number, 'writing_quality_by_question', self._fresh_cache)
                    if question is not None:
                        instructions = question.get('review_instructions', '')
                except KeyError:
                    pass
            self._fresh_cache[key] = instructions
        return self._fresh_cache[key]

    def summary(self, app):
        """Read-only compact status; never return stored claims/source quotations.

        Use one new Writing instance for each state/list request. Detailed entries
        remain in writing_quality_by_question on the application/version.
        """
        coverage = app.get('writing_quality_by_question') or {}
        active_plan = self._fresh_plan(app.get('writing_plan_id', '')) if coverage else None
        questions = []
        form = {q['number']:q for q in parse_questions(app.get('questions', ''))}
        for raw in app.get('answers') or []:
            question_plan = active_plan
            number = raw.get('number'); old = coverage.get(str(number), {})
            answer = dict(number=number, question=raw.get('question') or raw.get('question_text') or raw.get('title', ''), text=raw.get('text', ''))
            old = self._recover_entry(old, number, answer)
            status = old.get('status', 'unreviewed')
            try:
                usage = self._current_basis()['usage']
                usage.validate_body(answer['text'])
                usage.validate_plan(old, {})
            except ValueError:
                status = 'stale'
            if status == 'ready' and (old.get('review_contract_version', 0) < 2 or len(old.get('quality_checks', [])) != 8):
                status = 'unreviewed'
            if old and old.get('content_review_id'):
                plan = self._fresh_plan(old.get('writing_plan_id', ''))
                planned_question = next((q for q in plan['questions'] if q['number'] == number), None) if plan else None
                # A later plan can cover just the appended/edited questions.
                # For unchanged questions absent from it, retain their own
                # evidence-bound plan rather than inventing a global reset.
                if active_plan and not any(q['number'] == number for q in active_plan['questions']):
                    question_plan = plan
                if (not plan or old.get('plan_hash') != plan['plan_hash'] or
                        not active_plan or not self._fresh_question(plan, number) or not self._fresh_question(question_plan, number) or
                        self._question_fingerprint(plan, number) != self._question_fingerprint(question_plan, number) or
                        app.get('job_id') != plan['job_id'] or
                        not _question_title_matches(answer['question'], planned_question) or
                        not self._answer_hash_matches(old, answer)):
                    status = 'stale'
                elif number in form and _question_text(raw.get('question') or raw.get('question_text') or raw.get('title', '')) not in {
                        _question_text(form[number]['text']),
                        _question_text(form[number].get('prompt_text') or form[number]['text'])}:
                    status = 'stale'
                elif (number in form and self._bound_form_instructions(old, number, plan) is not None and
                        self._bound_form_instructions(old, number, plan) != form[number].get('review_instructions', '')):
                    status = 'stale'
                # Legacy plans can omit length annotations from their title.
                # Compare child rules only when the plan actually carries
                # them, and parse the prompt without shared numbered guides.
                # All current form rules are still checked below.
                elif (number in form and _child_limit_identity(planned_question['question']) is not None and
                        _child_limit_identity(form[number].get('prompt_text') or form[number]['text']) !=
                        _child_limit_identity(planned_question['question'])):
                    status = 'stale'
                elif self._newer_review(old['content_review_id'], number, answer):
                    status = 'stale'
                elif not self._fresh_review_preferences(old['content_review_id'], plan, number,
                        app.get('application_id') or app.get('id', '')):
                    status = 'stale'
            if status != 'stale' and number in form and (form[number].get('limit') or form[number].get('sub_limits')):
                limit=form[number]['limit']
                if check_answer(answer['text'],form[number])['state'] in ('over','below_min','ambiguous'):
                    status='needs_confirmation'
                elif question_plan:
                    planned=next((q for q in question_plan['questions'] if q['number']==number),{})
                    if question_limit(planned) is not None and question_limit(planned)!=limit:status='stale'
            source_issues = self._source_issues(old) if status != 'stale' and old.get('content_review_id') else []
            if source_issues:
                status = 'needs_confirmation'
            questions.append(dict(number=number, status=status, content_review_id=old.get('content_review_id'),
                                  rounds=old.get('rounds', 0), issue_count=len(old.get('issues', [])) +
                                  sum(issue not in old.get('issues', []) for issue in source_issues),
                                  gap_count=len(old.get('gaps', []))))
        answered = {a.get('number') for a in app.get('answers') or []}
        missing_questions = [dict(number=number, question_text=form[number]['text'], missing=True)
                             for number in sorted(set(form) - answered)]
        answered_status=self._overall(questions); status=answered_status
        reader=reader_summary(app, store=self.store, form_cache=self._fresh_cache)
        if missing_questions and status == 'ready':
            status = 'unreviewed'
        return dict(status=status, writing_plan_id=app.get('writing_plan_id') or '',
                    answered_status=answered_status,
                    questions=questions, missing_questions=missing_questions, max_rounds=2, note=REVIEW_NOTE,
                    reader_status=reader['status'], ready_to_use=status == 'ready' and reader['status'] == 'reviewed')

    def _source_catalog(self, ctx):
        # Legacy contexts predate inherited document provenance on memories.
        # Resolve current linked sources as well, so a summary cannot launder
        # a company original into a personal achievement.
        key = ('source_catalog', ctx['id'])
        if key in self._fresh_cache:
            return self._fresh_cache[key]
        catalog = dict(ctx['evidence_catalog'])
        basis = self._current_basis()
        for eid, ev in list(catalog.items()):
            if ev.get('source_type') == 'memory':
                ev = catalog[eid] = dict(ev)
                memory = basis['usage'].allowed.get(ev.get('memory_id'), {})
                self.career._inherit_memory_sources(ev, memory, basis['documents'], basis['usage'], ctx['company'])
        self._fresh_cache[key] = catalog
        return catalog

    def _source_issues(self, entry):
        plan = self._fresh_plan(entry.get('writing_plan_id', ''))
        ctx = self._fresh_cache.get(('context', plan['context_id'])) if plan else None
        if not ctx:
            return []
        catalog = self._source_catalog(ctx)
        return [dict(quote=c['quote'], severity='fact', reason=problem)
                for c in entry.get('claims', [])
                if (problem := _claim_source_problem(c, catalog))]

    def _latest_review(self, review_id, number, answer, db=None):
        """A completed same-body descendant supersedes its ancestor's judgment."""
        visited, latest = set(), None
        while review_id and review_id not in visited:
            visited.add(review_id)
            key = ('content_review', review_id)
            if key not in self._fresh_cache:
                try:
                    self._fresh_cache[key] = self.domain._get_raw(db, 'writing_content_reviews', review_id) if db is not None else self.store.get('writing_content_reviews', review_id)
                except KeyError:
                    break
            row = self._fresh_cache[key]
            if row is None:
                break
            if len(visited) > 1 and row.get('status') == 'done' and _answer_identity(answer) in _answers_identity(row.get('answers', [])):
                latest = row
            review_id = row.get('next_review_id')
        return latest

    def _newer_review(self, review_id, number, answer, db=None):
        return self._latest_review(review_id, number, answer, db) is not None

    def details(self, app, summary=None):
        """Current disclosures never reopen revoked historical source quotations."""
        summary = self.summary(app) if summary is None else summary
        statuses = {str(q['number']):q['status'] for q in summary['questions']}
        entries = copy.deepcopy(app.get('writing_quality_by_question') or {})
        answers = {str(a.get('number')):dict(number=a['number'], question=a.get('question') or a.get('question_text') or a.get('title', ''), text=a.get('text','')) for a in app.get('answers', [])}
        for number, entry in list(entries.items()):
            entry = copy.deepcopy(self._recover_entry(entry, int(number), answers.get(number)))
            entries[number] = entry
            entry['status'] = statuses.get(number, 'stale')
            if entry['status'] == 'stale':
                entry.update(claims=[], episodes=[], gaps=[], issues=[], quality_checks=[],context_notes=[],coverage=[],claim_inventory=None)
            else:
                for issue in self._source_issues(entry):
                    if issue not in entry.get('issues', []):
                        entry.setdefault('issues', []).append(issue)
        return entries

    def attach(self, db, old, final, incoming, job, writing_plan_id='', content_review_id='', context_id='', questions=None):
        self._reset()
        validate_answers(final); validate_answers(incoming)
        final_by_number = {a['number']: a for a in final}
        if any(a['number'] not in final_by_number or
               _answer_identity(a) != _answer_identity(final_by_number[a['number']]) for a in incoming):
            raise ValueError('incoming answers must match the final stored bodies')
        plan_id = writing_plan_id or old.get('writing_plan_id', '')
        explicit_review = self.domain._get_raw(db, 'writing_content_reviews', content_review_id) if content_review_id else None
        if explicit_review:
            if writing_plan_id and writing_plan_id != explicit_review['writing_plan_id']:
                raise ValueError('Review and plan do not match')
            plan_id = explicit_review['writing_plan_id']
        plan = None
        if writing_plan_id or explicit_review:
            plan, ctx = self._load_plan(plan_id, db)
            if plan['job_id'] != job['id'] or (context_id and context_id != plan['context_id']):
                raise ConflictError('다른 공고·컨텍스트의 작성 계획입니다.')
            _answers(incoming, plan['questions'])
            # Only unchanged bodies with equivalent titles may be inherited outside this plan.
            # Newly supplied/changed/unknown questions must belong to the plan.
            previous = {a['number']: a for a in old.get('answers', [])}
            if any(a['number'] not in previous or _answer_identity(a) != _answer_identity(previous[a['number']])
                   for a in final if a['number'] not in {q['number'] for q in plan['questions']}):
                raise ValueError('Unknown or changed question')
        coverage = {key:copy.deepcopy(self._recover_entry(entry, int(key), final_by_number.get(int(key))))
                    for key,entry in (old.get('writing_quality_by_question') or {}).items()}
        by_number = {a['number']: a for a in final}
        if explicit_review:
            row = explicit_review
            if (old.get('id') and ctx.get('application_id') and ctx['application_id'] != old['id']):
                raise ConflictError('다른 지원서의 비교 문맥에서 검토한 결과입니다. 현재 지원서 ID로 최신 문맥을 조회하세요.')
            if (old.get('id') and len(row['answers']) < len(final) and ctx.get('application_id') != old['id']):
                raise ConflictError('특정 문항 수정은 career_context(application_id=…)로 다른 답변을 함께 확인한 뒤 검토하세요.')
            if not {a['number'] for a in incoming} <= {a['number'] for a in row['answers']}:
                raise ValueError('이번에 저장할 모든 문항을 내용 검토해야 합니다.')
            selected_numbers = {a['number'] for a in incoming}
            selected = [a for a in row['answers'] if a['number'] in selected_numbers]
            if (row['status'] != 'done' or row['plan_hash'] != plan['plan_hash'] or
                    row['context_id'] != plan['context_id'] or row['job_id'] != job['id'] or
                    row.get('review_hash') != canonical(row.get('review')) or
                    row['answers_hash'] != canonical(row['answers'])):
                raise ConflictError('완료된 최신 검토 기록이 필요합니다.')
            if any(a['number'] not in by_number or _answer_identity(a) != _answer_identity(by_number[a['number']])
                   for a in selected):
                raise ConflictError('검토 후 본문이 변경됐습니다. 새로 검토하거나 ID를 생략해 초안으로 저장하세요.')
            if any(self._newer_review(row['id'], a['number'], a, db) for a in selected):
                raise ConflictError('같은 본문의 더 최근 내용 검토가 있습니다. 최신 검토를 사용하거나 미검토 초안으로 저장하세요.')
            for number in selected_numbers:
                self._check_review_input(row, plan, ctx, number)
            self._validate_review(row['review'], plan, ctx, row['answers'])
            reviewed_quality = self._review_quality(row, plan)
            form = {q['number']: q for q in parse_questions(questions if questions is not None else old.get('questions', ''))}
            for number in selected_numbers:
                entry = reviewed_quality[str(number)]
                bound = self._bound_form_instructions(entry, number, plan)
                if bound is not None:
                    entry['form_instructions'] = bound
                elif number in form:
                    entry['form_instructions'] = form[number].get('review_instructions', '')
            coverage.update({str(number): reviewed_quality[str(number)] for number in selected_numbers})
        shell = dict(old, answers=final, job_id=job['id'], writing_plan_id=plan_id,
                     questions=old.get('questions', '') if questions is None else questions,
                     writing_quality_by_question=coverage)
        summary = self.summary(shell)
        statuses = {str(q['number']): q['status'] for q in summary['questions']}
        for key in list(coverage):
            if key not in statuses:
                del coverage[key]
            elif statuses[key] == 'stale':
                # Keep historical details in immutable reviews/versions, not an
                # application view whose original may now be private/revoked.
                entry = coverage[key]
                coverage[key] = {k: entry[k] for k in ('writing_plan_id', 'plan_hash', 'context_id', 'job_id',
                    'content_review_id', 'rounds', 'answer_hash', 'form_instructions') if k in entry}
                coverage[key].update(status='stale', claims=[], episodes=[], gaps=[], issues=[],quality_checks=[],context_notes=[],coverage=[])
        for a in final:
            coverage.setdefault(str(a['number']), dict(status='unreviewed', claims=[], episodes=[], gaps=[], issues=[]))
        return dict(writing_plan_id=plan_id, writing_quality_by_question=coverage, writing_quality=summary)

    def preferences(self, application_id='', numbers=None, *, usage=None):
        _text(application_id, 'application_id')
        usage = usage if usage is not None else ExperienceUsage(self.store)
        items = [r for r in self.store.list('writing_feedback') if r.get('active') and
                 (r.get('scope') == 'style' or (application_id and r.get('application_id') == application_id and
                                              (numbers is None or r.get('number') in numbers)))]
        return dict(items=[{k: copy.deepcopy(r[k]) for k in ('id', 'application_id', 'number', 'scope',
                    'reason', 'before', 'after', 'created_at') if k in r}
                   for r in items if not any(usage.contains_excluded(r.get(k, '')) for k in ('reason', 'before', 'after'))],
                    note='명시적으로 확인한 문체 피드백입니다. question 범위는 해당 지원서에만 적용하며 사실·프로필을 정정하지 않습니다.')

    def call_feedback(self, action='list', request_id='', application_id='', number=None, scope='question',
                      reason='', before='', after='', confirmed=False, feedback_id=''):
        self._reset()
        if action == 'list':
            result = self.preferences(application_id)
            if number is not None:
                validate_schema(number, NUMBER, 'number')
                result['items'] = [r for r in result['items'] if r['scope'] == 'style' or r['number'] == number]
            return result
        if action not in ('record', 'undo'):
            raise ValueError('Feedback action must be list, record or undo')
        if action == 'record' and confirmed is not True:
            raise ValueError('사용자의 명시적인 confirmed=true가 필요합니다.')
        rid = self.domain._validate_request_id(request_id)
        _text(application_id, 'application_id'); _text(feedback_id, 'feedback_id')
        for label, value, maximum in (('reason', reason, 2000), ('before', before, 6000), ('after', after, 6000)):
            _text(value, label, maximum)
        if scope not in ('question', 'style'):
            raise ValueError('scope must be question or style')
        if number is not None:
            validate_schema(number, NUMBER, 'number')
        payload = dict(application_id=application_id, number=number, scope=scope, reason=reason,
                       before=before, after=after, confirmed=confirmed, feedback_id=feedback_id)
        operation = 'career_writing_feedback_' + action
        with self.store.write_transaction() as db:
            replay, digest = self.domain._check_idempotent(db, operation, rid, payload)
            if replay:
                return digest
            if action == 'undo':
                row = self.domain._get_raw(db, 'writing_feedback', feedback_id)
                if application_id and application_id != row['application_id']:
                    raise ValueError('Feedback belongs to another application')
                if not row['active']:
                    raise ConflictError('이미 취소한 피드백입니다.')
                row.update(active=False, undone_at=now(), undo_request_id=rid)
                row['events'].append(dict(action='undo', request_id=rid, at=row['undone_at']))
            else:
                _text(application_id, 'application_id', empty=False)
                for key, value, maximum in (('reason', reason, 2000), ('before', before, 6000), ('after', after, 6000)):
                    _text(value, key, maximum, empty=False)
                    ExperienceUsage(self.store).validate_body(value)
                if before == after:
                    raise ValueError('Feedback requires a changed passage')
                if scope == 'question' and number is None:
                    raise ValueError('Question feedback requires number')
                app = self.domain._get_raw(db, 'applications', application_id)
                versions = [v for v in self.domain._list_raw(db, 'application_versions') if v.get('application_id') == application_id]
                matches = []
                for a in app.get('answers') or []:
                    n = a.get('number')
                    if number is not None and n != number:
                        continue
                    if after not in a.get('text', ''):
                        continue
                    previous = [v for v in versions if any(b.get('number') == n and before in b.get('text', '') for b in v.get('answers') or [])]
                    if previous:
                        matches.append((n, previous[0]['id']))
                    elif before in a.get('text', ''):
                        matches.append((n, ''))
                if len(matches) != 1:
                    raise ValueError('before/after는 같은 지원서·문항의 저장된 이전/현재 본문과 일치해야 합니다.')
                timestamp = now()
                row = dict(id=uid(), application_id=application_id, number=matches[0][0], scope=scope,
                    reason=reason, before=before, after=after, confirmed=True, active=True,
                    before_version_id=matches[0][1], after_revision=app.get('revision'),
                    created_at=timestamp, events=[dict(action='record', request_id=rid, at=timestamp)])
            self.domain._put_raw(db, 'writing_feedback', row)
            result = dict(feedback_id=row['id'], active=row['active'], scope=row['scope'],
                          application_id=row['application_id'], number=row['number'])
            self.domain._record_mutation(db, operation, rid, digest, result)
            return result
