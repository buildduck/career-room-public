"""Small, explicit career search criteria and conservative eligibility checks.

Projects, school years and business registration age are never employment years.
Only a labelled total or an explicit entry-level statement can prefill experience;
ambiguous/conflicting records remain unknown until the user confirms them.
"""
import hashlib
import json
import re

from interviews import ConflictError, Interviews
from store import now

KEY = 'career_discovery_preferences'
LABELS = {'match': '기본 조건 일치', 'check': '조건 확인 필요', 'mismatch': '조건이 다른 공고'}
PROFILE_FIELDS = frozenset(('name', 'role', 'location', 'preferences', 'resume',
                            'status', 'dealbreakers', 'culture', 'energizing', 'draining'))
CRITERIA_FIELDS = frozenset(('career_level', 'experience_months', 'role', 'location'))


def _validated_criteria(revision, career_level, experience_months, role, location):
    """The legacy save and sparse common editor share the same criteria limits."""
    if type(revision) is not int or career_level not in ('unknown','entry','experienced'):
        raise ValueError('추천 조건과 버전을 확인해 주세요.')
    if experience_months is not None and (type(experience_months) is not int or not 0 <= experience_months <= 600):
        raise ValueError('실제 직무 경력은 0~600개월 또는 미확인으로 입력해 주세요.')
    if career_level == 'entry':
        if experience_months not in (None,0): raise ValueError('신입과 경력 기간이 달라요. 실제 직무 경력을 확인해 주세요.')
        experience_months = 0
    if career_level == 'unknown' and experience_months is not None:
        raise ValueError('경력 기간을 입력했다면 신입 또는 경력을 선택해 주세요. 입력을 임의로 버리지 않아요.')
    if career_level == 'experienced' and experience_months == 0:
        raise ValueError('경력 기간이 0개월이면 신입 또는 미확인을 선택해 주세요.')
    for field in (role,location):
        if not isinstance(field,str) or len(field) > 200 or re.search(r'[\x00-\x1f]',field):
            raise ValueError('희망 직무·지역은 각각 200자 이내 한 줄로 입력해 주세요.')
    return dict(revision=revision,career_level=career_level,experience_months=experience_months,
                role=role.strip(),location=location.strip())


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def signature(store):
    """Include current criteria and accessible catalog preferences in stale checks."""
    try: saved = store.get('settings', KEY)
    except KeyError: saved = {}
    profile = store.profile()
    with store.lock:
        docs = store.db.execute("""SELECT kind,id,json_extract(data,'$.updated_at'),
            json_extract(data,'$.status'),json_extract(data,'$.scope'),
            length(json_extract(data,'$.text')),length(json_extract(data,'$.content'))
            FROM records WHERE kind IN ('career_documents','memories') ORDER BY kind,id""").fetchall()
    from experience_catalog import ExperienceCatalog
    return _hash([saved, profile.get('revision',0), docs,
                  ExperienceCatalog(store).signature(include_personal=False)])


def _explicit_career(text):
    """Accept totals, not isolated '3 years' or per-project timelines."""
    values = set()
    for line in str(text or '').splitlines():
        if re.search(r'가상|예시|샘플|희망|필요|필수|우대|지원\s*자격|요구', line):
            continue
        if re.fullmatch(r'\s*(?:경력\s*[:：]\s*)?(?:신입|직무\s*경력\s*없음|정규\s*직무\s*경력\s*없음)\s*[.!]?\s*', line):
            values.add(0)
        m = re.search(r'(?:총\s*(?:직무\s*|실무\s*|재직\s*)?경력|(?:직무|실무|재직)\s*경력\s*합계)\s*[:：]?\s*(?:(\d{1,2})\s*년)?\s*(?:(\d{1,2})\s*(?:개월|달))?', line)
        if m and any(m.groups()):
            months = int(m[1] or 0)*12 + int(m[2] or 0)
            if months <= 600: values.add(months)
    return values


class CareerFit:
    def __init__(self, store):
        self.store = store
        self.domain = Interviews(store)

    def get(self):
        try: row = self.store.get('settings', KEY)
        except KeyError: row = {}
        profile = self.store.profile()
        has_career = 'career_level' in row or 'experience_months' in row
        result = dict(revision=row.get('revision',0), confirmed=bool(row), career_level=row.get('career_level','unknown'),
            experience_months=row.get('experience_months'), role=row.get('role', profile.get('role','')),
            location=row.get('location', profile.get('location','')), career_source='직접 확인' if has_career else '미확인')
        for field in ('role','location'):
            if row and field in row.get('profile_basis',{}) and profile.get(field,'') != row['profile_basis'][field]:
                result[field] = profile.get(field,'')
        # Explicit saved unknown is meaningful. Do not override a user's choice.
        if not has_career:
            values = _explicit_career(profile.get('status','')) | _explicit_career(profile.get('resume',''))
            if not values:
                from career_keywords import CareerKeywords
                sources, _ = CareerKeywords(self.store)._sources()
                for sid, _, body in sources:
                    if not sid.startswith('profile:'): values.update(_explicit_career(body))
            if len(values) == 1:
                months = values.pop()
                result.update(career_level='entry' if months == 0 else 'experienced',
                    experience_months=months, career_source='자료에 명시된 총경력 · 필요하면 정정하세요')
            elif len(values) > 1:
                result['career_source'] = '자료의 경력 진술이 달라 직접 확인이 필요해요'
        result['missing'] = [label for label, missing in (
            ('실제 직무 경력', result['career_level']=='unknown' or result['experience_months'] is None),
            ('희망 직무', not result['role'].strip()), ('희망 지역', not result['location'].strip())) if missing]
        result['signature'] = signature(self.store)
        return result

    def save(self, request_id, revision, career_level, experience_months, role, location):
        payload = _validated_criteria(revision,career_level,experience_months,role,location)
        with self.store.write_transaction() as db:
            replay,digest = self.domain._check_idempotent(db,'career_discovery_preferences',request_id,payload)
            if replay: return digest
            try: current = self.store.get('settings',KEY)
            except KeyError: current = {}
            if current.get('revision',0) != revision:
                raise ConflictError('추천 조건이 다른 화면에서 바뀌었어요. 저장본을 불러와 주세요.')
            profile = self.store.profile()
            row = dict(payload,id=KEY,revision=revision+1,updated_at=now(),
                profile_basis={k:profile.get(k,'') for k in ('role','location')})
            self.domain._put_raw(db,'settings',row)
            result = self.get()
            self.domain._record_mutation(db,'career_discovery_preferences',request_id,digest,result)
            return result

    def save_common(self, request_id, profile_revision, revision, changes):
        """Explicit field edits, one receipt and one owning SQLite transaction.

        Never synchronize untouched discrepancies or rewrite source documents.
        The receipt retains both previous ledgers, including an absent settings
        row, so an inspector can reconstruct the precise pre-edit state.
        """
        if any(type(v) is not int or v < 0 for v in (profile_revision, revision)):
            raise ValueError('기본 정보와 추천 조건의 버전을 확인해 주세요.')
        if not isinstance(changes,dict) or set(changes) - (PROFILE_FIELDS | CRITERIA_FIELDS):
            raise ValueError('수정할 기본 정보·추천 조건 항목을 확인해 주세요.')
        request_id = self.domain._validate_request_id(request_id)
        # Hash the exact request (not a normalized substitute) for lost-response retries.
        payload = dict(profile_revision=profile_revision,revision=revision,changes=changes)
        with self.store.write_transaction() as db:
            replay,digest = self.domain._check_idempotent(db,'career_profile_common',request_id,payload)
            if replay: return digest
            profile = self.store.profile()
            try: current = self.store.get('settings',KEY)
            except KeyError: current = None
            row = current or {}
            if profile.get('revision',0) != profile_revision or row.get('revision',0) != revision:
                raise ConflictError('기본 정보나 추천 조건이 다른 화면에서 바뀌었어요. 입력을 보존한 채 저장본을 확인해 주세요.',
                    current_state=dict(profile=profile,preferences=self.get()))
            profile_changes = {}
            for key in PROFILE_FIELDS & changes.keys():
                value = changes[key]
                limit = 200000 if key == 'resume' else 10000
                if not isinstance(value,str) or len(value) > limit:
                    raise ValueError(f'{key}: expected text, at most {limit} characters')
                # Resume whitespace and line endings are part of the original.
                profile_changes[key] = value if key == 'resume' else value.strip()
            criteria_changes = {}
            if CRITERIA_FIELDS & changes.keys():
                career_edit = bool({'career_level','experience_months'} & changes.keys())
                # The editor displays effective values, which may still be
                # derived from a resume when no explicit career pair is saved.
                basis = self.get() if career_edit else row
                level = changes.get('career_level',basis.get('career_level','unknown'))
                months = changes.get('experience_months',basis.get('experience_months'))
                if 'career_level' in changes and 'experience_months' not in changes:
                    if level == 'unknown': months = None
                    elif level == 'entry': months = 0
                validated = _validated_criteria(revision,
                    level,months,
                    changes.get('role',''),changes.get('location',''))
                criteria_changes = {k:validated[k] for k in CRITERIA_FIELDS & changes.keys()}
                # Editing either career field explicitly confirms a consistent
                # pair; unrelated preference edits keep derived provenance.
                if career_edit:
                    criteria_changes.update(career_level=validated['career_level'],
                                            experience_months=validated['experience_months'])
                for key in ('role','location'):
                    if key in changes: profile_changes[key] = validated[key]
            before = dict(profile=profile,preferences=current)
            # Do not manufacture profile versions for settings-only or empty edits.
            if profile_changes:
                profile = self.store.save_profile(profile_changes)
            if criteria_changes:
                updated = dict(row,**criteria_changes,id=KEY,revision=revision+1,updated_at=now())
                basis = dict(row.get('profile_basis',{}))
                for key in ('role','location'):
                    if key in changes: basis[key] = profile.get(key,'')
                if basis or 'profile_basis' in row: updated['profile_basis'] = basis
                self.domain._put_raw(db,'settings',updated)
            result = dict(profile=profile,preferences=self.get(),saved=True)
            self.domain._record_mutation(db,'career_profile_common',request_id,digest,result)
            # Kept in the existing local mutation, not exposed in the HTTP receipt.
            mutation = self.domain._get_raw(db,'interview_mutations',request_id)
            self.domain._put_raw(db,'interview_mutations',dict(mutation,before=before))
            return result


def empty_requirements():
    return dict(career=dict(track='unknown',min_months=None,quote=''),
                role=dict(fit='unknown',quote=''),location=dict(fit='unknown',quote=''))


def public_criteria(criteria):
    """Only coarse desired regions and necessary professional criteria leave here."""
    aliases={'seoul':'서울','busan':'부산','incheon':'인천','remote':'원격','재택':'원격','anywhere':'전국',
             '성남':'경기','판교':'경기','수원':'경기','용인':'경기','고양':'경기','수도권':'서울, 경기, 인천',
             '충청남도':'충남','충청북도':'충북','전라남도':'전남','전라북도':'전북',
             '경상남도':'경남','경상북도':'경북','전북특별자치도':'전북','강원특별자치도':'강원'}
    regions = re.findall(r'충청남도|충청북도|전라남도|전라북도|경상남도|경상북도|전북특별자치도|강원특별자치도|서울|경기|인천|부산|대구|대전|광주|울산|세종|강원|충북|충남|충청|전북|전남|전라|경북|경남|경상|제주|전국|원격|재택|remote|anywhere|seoul|busan|incheon|성남|판교|수원|용인|고양|수도권',criteria.get('location',''),re.I)
    regions=[aliases.get(region.lower(),region) for region in regions]
    role = criteria.get('role','')[:200]
    role = re.sub(r'[\w.+-]+@[\w.-]+|(?:\+?82[- ]?)?0\d[\d -]{7,}|https?://\S+','',role).strip()
    return dict(career_level=criteria.get('career_level','unknown'),experience_months=criteria.get('experience_months'),
        role=role,location=', '.join(dict.fromkeys(regions)))


REQUIREMENTS_SCHEMA = {'type':'object','additionalProperties':False,
    'required':['career','role','location'],'properties':{
        'career':{'type':'object','additionalProperties':False,'required':['track','min_months','quote'],
            'properties':{'track':{'type':'string','enum':['entry','entry_or_experienced','experienced','any','unknown']},
                'min_months':{'type':['integer','null'],'minimum':0,'maximum':600},'quote':{'type':'string','maxLength':1500}}},
        **{k:{'type':'object','additionalProperties':False,'required':['fit','quote'],
            'properties':{'fit':{'type':'string','enum':['match','mismatch','unknown']},'quote':{'type':'string','maxLength':1500}}}
           for k in ('role','location')}}}


def assess(criteria, requirements, page_text):
    """Recompute from verified quotes; missing proof cannot become a positive fit."""
    from job_pages import text_key
    body = text_key(page_text)
    reasons,unknowns,failures = [],[],[]
    career = requirements['career']; quote = career['quote'].strip()
    proven = bool(quote) and text_key(quote) in body
    months = criteria.get('experience_months')
    track = career['track']; minimum = career['min_months']
    if not proven:
        unknowns.append('필수 경력을 원문 인용으로 확인하지 못했어요.')
    else:
        entry = bool(re.search(r'신입|no (?:prior )?experience|required experience\s*:\s*none',quote,re.I))
        unrestricted = bool(re.search(
            r'경력(?:\s*(?:구분|사항))?\s*[:：/]?\s*(?:무관|제한\s*없(?:음)?)(?![가-힣])'
            r'(?!\s*(?:아님|아니|불가|제외))',quote))
        range_pattern=r'(\d{1,2})\s*(?:~|–|-|부터)\s*\d{1,2}\s*년'
        ranges = re.findall(range_pattern,quote)
        upper = re.findall(r'\d{1,2}\s*(?:~|–|-)\s*(\d{1,2})\s*년',quote)
        without_ranges=re.sub(range_pattern,'',quote)
        compound_pattern = (r'(?<![\d.,])(\d+(?:[.,]\d+)?)\s*년\s*(\d+(?:[.,]\d+)?)\s*개월\s*'
                            r'(?:이상|경력|의\s*(?:경력|경험)|\+)')
        compounds = re.findall(compound_pattern,without_ranges)
        # Consume the whole duration so its month tail is not a separate
        # minimum. Fractional components remain unconfirmed, never truncated.
        without_ranges = re.sub(compound_pattern,'',without_ranges)
        ambiguous_compound = any(not (a.isdecimal() and b.isdecimal()) for a,b in compounds)
        years = re.findall(r'(\d{1,2})\s*년\s*(?:이상|경력|의\s*(?:경력|경험)|\+)|(?:at least|minimum(?: of)?)\s*(\d{1,2})\s*(?:years?|년)',without_ranges,re.I)
        parsed = [int(v)*12 for v in ranges] + [int(a or b)*12 for a,b in years]
        parsed += [int(a)*12+int(b) for a,b in compounds if a.isdecimal() and b.isdecimal()]
        month_values = [int(v) for v in re.findall(r'(\d{1,3})\s*개월\s*이상',without_ranges)]
        parsed += month_values
        parsed += [int(v)*12 for v in re.findall(r'(\d{1,2})\s*\+\s*years?',quote,re.I)]
        # A model-supplied number without numerical support is not evidence.
        minimum = max(parsed) if parsed else None
        preferred_only = bool(re.search(r'우대|선호|preferred|nice to have',quote,re.I)) and not re.search(r'필수|지원\s*자격|must|required',quote,re.I)
        # An unrestricted label cannot override a numerical requirement.
        entry = (entry or (unrestricted and ((not parsed and not compounds) or preferred_only))) and not re.search(r'신입\s*(?:불가|제외|지원\s*불가|지원할\s*수\s*없)',quote)
        if track == 'entry' and criteria.get('career_level') == 'experienced':
            failures.append('신입 전형이며 현재 경력자 조건과 달라요.')
        elif entry and track in ('entry','entry_or_experienced','any'):
            reasons.append('공고에서 신입 지원 또는 경력 무관을 확인했어요.')
        elif preferred_only:
            unknowns.append('경력 우대와 필수 조건을 구분해 확인해야 해요.')
        elif ambiguous_compound:
            unknowns.append('연·월 경력 조건의 의미가 불명확해 직접 확인해야 해요.')
        elif months is not None and upper and months > min(int(v)*12 for v in upper):
            failures.append('저장한 직무 경력이 공고에 명시된 경력 범위를 넘어요.')
        elif len(set(parsed)) > 1 and re.search(r'또는|\bor\b',quote,re.I):
            unknowns.append('학력·전형에 따라 달라지는 경력 조건을 확인해야 해요.')
        elif minimum is not None and minimum > 0:
            if months is None:
                unknowns.append(f'필수 경력 {minimum//12}년 {minimum%12}개월과 실제 경력을 대조해야 해요.')
            elif months < minimum:
                failures.append(f'필수 경력 {minimum//12}년 {minimum%12}개월보다 현재 {months//12}년 {months%12}개월이 짧아요.')
            else: reasons.append('저장한 직무 경력이 공고의 최소 경력을 충족해요.')
        else:
            unknowns.append('경력 조건의 의미가 불명확해 직접 확인해야 해요.')
    for field,label in (('role','희망 직무'),('location','희망 지역')):
        if not criteria.get(field):
            unknowns.append(f'{label}이 지정되지 않았어요.'); continue
        check = requirements[field]; q = check['quote'].strip()
        if not q or text_key(q) not in body or check['fit']=='unknown':
            unknowns.append(f'{label}과 공고 조건을 확인해야 해요.')
        elif check['fit']=='mismatch': failures.append(f'{label}과 공고가 달라요: {criteria[field]}')
        elif field=='location':
            wanted = set(public_criteria(dict(location=criteria[field]))['location'].lower().split(', ')) - {''}
            offered = set(public_criteria(dict(location=q))['location'].lower().split(', ')) - {''}
            if not wanted or not offered:
                unknowns.append('실제 근무 지역을 직접 확인해야 해요.')
            elif not wanted.intersection(offered) and '전국' not in wanted:
                failures.append(f'희망 지역과 실제 근무 지역이 달라요: {criteria[field]}')
            elif wanted.intersection({'원격','재택','remote','anywhere'}) and not re.search(r'완전\s*(?:원격|재택)|100\s*%\s*(?:원격|재택|remote)|fully\s*remote|full[- ]remote',q,re.I):
                unknowns.append('완전 원격 근무 가능 여부를 확인해야 해요. 하이브리드와 구분해요.')
            else: reasons.append('희망 지역과 실제 근무 지역이 맞아요.')
        else: reasons.append('희망 직무와 공고의 담당 업무가 맞아요.')
    status = 'mismatch' if failures else 'check' if unknowns else 'match'
    return dict(status=status,label=LABELS[status],reasons=failures+reasons,unknowns=unknowns)


def decorate(recommendation, keyword_revision, criteria_signature):
    if not recommendation: return recommendation
    return dict(recommendation,stale=recommendation.get('keyword_revision')!=keyword_revision
        or recommendation.get('criteria_signature')!=criteria_signature)


def recommendation_rank(rec):
    if not rec or rec.get('stale'): return -1
    return {'match':2,'check':1,'mismatch':0}.get((rec.get('eligibility') or {}).get('status'),-1)
