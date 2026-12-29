"""Bounded contradiction checks, not a semantic entailment or truth classifier.

Only the selected quotation is evidence. Ambiguous ownership or unsupported
quantities/recognized predicates fail closed and can use the existing repair.
Unrecognized predicates and all real-world truth still require source review.
"""
from decimal import Decimal
import re
import unicodedata

GROUNDING_NOTE = '자동 검사는 수치·단위·주요 역할·부정 표현의 일부만 다룹니다. 요약의 모든 의미나 실제 사실을 검증한 것은 아니며 원문 확인이 필요합니다.'

# Units denote quantities, not just interchangeable digit strings. Conversion is
# restricted to exact scales; e.g. a team size cannot support a percentage.
_UNIT_GROUPS = (
    ('people', 1, ('명', '인', 'people', 'persons')),
    ('percent', 1, ('%', '퍼센트', 'percent')),
    ('percentage_point', 1, ('%p', '퍼센트포인트', 'percentage points')),
    ('count', 1, ('개',)), ('cases', 1, ('건',)), ('times', 1, ('회',)),
    ('factor', 1, ('배',)), ('points', 1, ('점',)),
    ('rank', 1, ('위',)), ('calendar_month', 1, ('월',)),
    ('seconds', 1, ('초', 'seconds', 'second', 'sec')),
    ('seconds', 60, ('분', 'minutes', 'minute', 'min')),
    ('seconds', 3600, ('시간', 'hours', 'hour')),
    ('months', 1, ('개월', '달',)), ('months', 12, ('년', 'years', 'year')),
    ('days', 1, ('일', 'days', 'day')), ('days', 7, ('주', 'weeks', 'week')),
    ('krw', 1, ('원', 'krw')), ('krw', 10000, ('만원',)),
    ('usd', 1, ('달러', 'usd')), ('meters', 1, ('m', '미터')),
    ('meters', 1000, ('km', '킬로미터')), ('grams', 1, ('g', '그램')),
    ('grams', 1000, ('kg', '킬로그램')),
    ('liters', 1, ('리터', 'liters', 'liter', 'l')),
    ('liters', '0.001', ('밀리리터', 'ml')),
)
_UNITS = {alias: (kind, Decimal(scale)) for kind, scale, aliases in _UNIT_GROUPS for alias in aliases}
_UNIT_PATTERN = '|'.join(re.escape(u)+(r'(?![a-z])' if u[-1].isascii() and u[-1].isalpha() else '')
                         for u in sorted(_UNITS, key=len, reverse=True))
_NUMBER = re.compile(r'(?<![\dA-Za-z])(?P<value>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)'
                     r'\s*(?P<unit>'+_UNIT_PATTERN+r'|[가-힣a-z]+)?', re.I)
_COUNTS = {'한': '1', '두': '2', '세': '3', '네': '4', '다섯': '5', '여섯': '6', '일곱': '7', '여덟': '8', '아홉': '9', '열': '10'}
_DIGITS = dict(zip('영공일이삼사오육칠팔구', (0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9)))
_SCALES = {'십': 10, '백': 100, '천': 1000, '만': 10000, '억': 100000000}
_SINO_NUMBER = re.compile(r'(?<![가-힣])([영공일이삼사오육칠팔구십백천만억]+)(?=\s*(?:'+_UNIT_PATTERN+r'))')
_BOUNDARY = re.compile(r'[!?;\n。]+|\.(?!\d)|,(?!\d)|(?:않았|못했|했|하였|였|었|았|않|하)(?:고|으며|지만|으나)\s*|(?:이며|이고)\s*')
_SELF = re.compile(r'저는|제가|저의|나는|내가|나의|본인(?=은|이|의|\s)|개인(?=은|이|의|\s|성과|실적|기여|역할|행동|수치|이용자|사용자)|직접|단독|\b(?:i|my|myself)\b')
_OTHER = re.compile(r'(?:다른\s*(?:팀원|사람|구성원)|팀원|동료|타인|담당자)(?:들)?\s*(?:이|가|은|는|의|에게)|\b(?:another|other)\s+(?:member|teammate|person)\b')
_TEAM = re.compile(r'팀\s*전체|전체\s*팀|(?:우리|저희|팀|조직|부서|회사)\s*(?:는|은|이|가|으로)|팀(?:의)?\s*(?:성과|실적|매출|이용자|사용자|오류율)|\b(?:we|our\s+team|the\s+team)\b')
_NEGATION = re.compile(r'않|못(?:했|하|한|함|해)|아니|아닌|아닐|아닙|아님|없|안\s*(?:했|하|한|맡|담당)|미측정|미달|\b(?:not|never|no|without|didn[’\x27]t)\b')
_UNCERTAIN = re.compile(r'예정|계획|목표|희망|추정|예상|불확실|확인\s*필요|알\s*수\s*없|미측정|\b(?:planned|target|unknown|unverified)\b')
_UNMEASURED = re.compile(r'(?:측정|정량화|확인|검증).{0,16}(?:않|못|없)|미측정|\b(?:not\s+measured|unmeasured|unverified)\b')
_ACTIONS = {
    'development': r'개발|구현|구축|코딩|프로그래밍|\b(?:develop\w*|implement\w*|coded|coding)\b',
    'writing': r'작성|집필|문서화|저술|(?:문서|안내서|가이드).{0,5}(?:만들|제작)|\b(?:wrote|written|writing|documented)\b',
    'checking': r'테스트|검증|검토|점검|재현|\b(?:test\w*|review\w*|reproduc\w*)\b',
    'leadership': r'주도|총괄|이끌|리드|책임자|\b(?:led|lead\w*|manag\w*)\b',
    'design': r'설계|디자인|\bdesign\w*\b',
    'analysis': r'분석|분류|\b(?:analy[sz]\w*|classif\w*)\b',
    'teaching': r'강의|교육|가르|\b(?:taught|teach\w*|train\w*)\b',
    'presentation': r'발표|발제|\bpresent(?:ed|ing)\b',
    'measurement': r'측정|계측|정량화|\b(?:measur\w*|quantif\w*)\b',
    'decrease': r'감소|줄였|줄이|줄여|줄었|낮췄|낮추|절감|단축|\b(?:reduc\w*|decreas\w*)\b',
    'increase': r'증가|늘렸|늘었|늘리|높였|높이|높아|향상|상승|개선|\b(?:improv\w*|increas\w*)\b',
    'achievement': r'달성|수상|선발|합격|성공|\b(?:achiev\w*|won|succeed\w*)\b',
}
_ACTION = re.compile('|'.join('(?P<'+name+'>'+pattern+')' for name, pattern in _ACTIONS.items()))
_OUTCOMES = {'decrease', 'increase', 'achievement'}
_METRICS = {name: re.compile(pattern) for name, pattern in {
    'error': r'오류율|불량률|실패율|error\s+rate',
    'accuracy': r'정확도|정확률|accuracy', 'success': r'성공률|success\s+rate',
    'users': r'이용자|사용자|users?', 'customers': r'고객|customers?',
    'revenue': r'매출|revenue', 'profit': r'이익|수익|profit',
    'cost': r'비용|원가|cost', 'time': r'시간|소요|time',
}.items()}


def _sino_value(match):
    total = group = number = 0
    for char in match[1]:
        if char in _DIGITS: number = number*10+_DIGITS[char]
        elif _SCALES[char] < 10000:
            group += (number or 1)*_SCALES[char]; number = 0
        else:
            total += (group+number or 1)*_SCALES[char]; group = number = 0
    return str(total+group+number)


def _normalize(text):
    text = unicodedata.normalize('NFKC', text).casefold()
    text = re.sub(r'절반|(?<![가-힣])반(?=으로|이하|수준)', '50%', text)
    text = _SINO_NUMBER.sub(_sino_value, text)
    return re.sub(r'(?<![가-힣])('+ '|'.join(_COUNTS) +r')\s*(?=명|인|개|건|회|시간|달|개월|년|배)',
                  lambda m: _COUNTS[m[1]], text)


def _clauses(text):
    start = 0
    for match in _BOUNDARY.finditer(text):
        yield text[start:match.end()]
        start = match.end()
    if text[start:]: yield text[start:]


def _actor(text):
    if _OTHER.search(text): return 'other'
    if _SELF.search(text): return 'self'
    if _TEAM.search(text): return 'team'
    return 'self'  # Korean autobiographical statements usually omit the subject.


def _events(text):
    events = []
    for clause in _clauses(text):
        matches = list(_ACTION.finditer(clause))
        for index, match in enumerate(matches):
            left = matches[index-1].end() if index else 0
            right = matches[index+1].start() if index+1 < len(matches) else len(clause)
            phrase = clause[left:right]
            # A project name containing e.g. '개발 프로젝트' is not a role claim.
            if re.match(r'\s*(?:프로젝트|사업|활동|과제|분야|환경)', clause[match.end():right]): continue
            suffix = clause[match.end():right]
            prefix = clause[left:match.start()]
            negative = bool(_NEGATION.search(suffix) or re.search(r'\b(?:not|never|no|didn[’\x27]t)\b.{0,15}$|(?:안|못)\s*$', prefix))
            uncertain = bool(_UNCERTAIN.search(phrase) or (match.lastgroup in _OUTCOMES and _UNMEASURED.search(clause)))
            events.append((match.lastgroup, _actor(phrase), 'uncertain' if uncertain else 'negative' if negative else 'positive'))
    return events


def _quantities(text):
    quantities = []
    for clause in _clauses(text):
        for match in _NUMBER.finditer(clause):
            raw_unit = (match['unit'] or '').casefold()
            unit, scale = _UNITS.get(raw_unit, ('literal:'+raw_unit if raw_unit else 'number', Decimal(1)))
            value = Decimal(match['value'].replace(',', '')) * scale
            metrics = [(abs(m.start()-match.start()), name) for name, pattern in _METRICS.items() for m in pattern.finditer(clause)]
            metric = min(metrics)[1] if metrics else ''
            team_size = unit == 'people' and bool(re.match(r'\s*(?:팀|조|그룹)', clause[match.end():]))
            quantities.append((value, unit, metric, _actor(clause), team_size, clause))
    return quantities


def validate_grounding(content, quote):
    """Reject known contradictions/unsupported risk markers; never certify truth."""
    summary, source = _normalize(content), _normalize(quote)
    if summary.strip() == source.strip(): return
    source_quantities = _quantities(source)
    for value, unit, metric, actor, team_size, clause in _quantities(summary):
        supporting = [q for q in source_quantities if q[0] == value and q[1] == unit and (not metric or q[2] == metric)]
        if not supporting:
            raise ValueError('요약의 수치·단위·지표가 인용에 없거나 다릅니다. 원문에 있는 값만 사용하세요.')
        if not (_NEGATION.search(clause) or _UNCERTAIN.search(clause)):
            supporting = [q for q in supporting if not (_UNCERTAIN.search(q[5]) or _UNMEASURED.search(q[5]))]
            if not supporting: raise ValueError('목표·미측정 수치를 실제 성과로 저장할 수 없습니다.')
        if not team_size and (metric or _SELF.search(clause)) and all(q[3] != actor for q in supporting):
            raise ValueError('팀·타인의 수치를 본인 성과로 바꿀 수 없습니다.')
    source_events = _events(source)
    for kind, actor, polarity in _events(summary):
        matching = [(a, p) for k, a, p in source_events if k == kind]
        if polarity == 'negative' and actor == 'self' and ('other', 'positive') in matching:
            continue  # Explicitly assigning the work to somebody else supports this denial.
        if (actor, polarity) not in matching or (polarity == 'positive' and (actor, 'negative') in matching):
            raise ValueError('요약의 역할·행동·성과 또는 부정 표현이 인용과 다르거나 근거가 불명확합니다. 본인/팀/타인의 역할과 미측정 여부를 유지하세요.')
