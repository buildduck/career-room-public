"""Job source adapters. Never fetch user-provided URLs or follow redirects.
Docs: https://docs.greenhouse.io/job-board.html
      https://github.com/lever/postings-api
      https://oapi.saramin.co.kr/guide/job-search (access-key required)
      https://openapi.wanted.jobs/ (client id/secret required; verify fields after issuance)
"""
import html
import json
import re
import time
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, parse_qs, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler, HTTPSHandler

MAX_FEED = 8 * 1024 * 1024
SARAMIN_API = 'https://oapi.saramin.co.kr/job-search'
WANTED_API = 'https://openapi.wanted.jobs/v1/jobs'
KEY_KINDS = ('saramin', 'wanted')
KST = timezone(timedelta(hours=9))


def safe_url(value, optional=True):
    if not value and optional:
        return ''
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError('URL must be a string of at most 2048 characters')
    p = urlsplit(value)
    if p.scheme not in ('https', 'http') or not p.hostname or p.username or p.password:
        raise ValueError('Use an http(s) URL without credentials')
    if any(ord(c) < 33 for c in value):
        raise ValueError('Invalid URL')
    return value


def board_api(kind, url):
    p = urlsplit(safe_url(url, False))
    if p.scheme != 'https' or p.port not in (None, 443):
        raise ValueError('Board URL must use HTTPS on the standard port')
    parts = p.path.strip('/').split('/')
    if kind == 'greenhouse' and p.hostname in ('boards.greenhouse.io', 'job-boards.greenhouse.io'):
        slug = parse_qs(p.query).get('for', [''])[0] if parts[0] == 'embed' else parts[0]
        host, prefix, query = 'boards-api.greenhouse.io', '/v1/boards/', '/jobs?content=true'
    elif kind == 'lever' and p.hostname in ('jobs.lever.co', 'jobs.eu.lever.co'):
        slug = parts[0]
        host = 'api.eu.lever.co' if p.hostname == 'jobs.eu.lever.co' else 'api.lever.co'
        prefix, query = '/v0/postings/', '?mode=json'
    else:
        raise ValueError('Use a supported Greenhouse or Lever public board URL')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', slug):
        raise ValueError('Invalid board identifier')
    return 'https://' + host + prefix + slug + query


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Board API redirect refused')


def plain(value):
    return re.sub(r'<[^>]*>', ' ', html.unescape(str(value or '')))[:100000]


def get_json(url, headers=None):
    """Fixed-host HTTPS GET. Error text never includes the URL, which may carry an API key."""
    context = ssl.create_default_context()
    # python.org macOS builds can have no installed CA bundle. Use OS CAs, never disable verification.
    if ssl.get_default_verify_paths().cafile is None and Path('/etc/ssl/cert.pem').is_file():
        context.load_verify_locations('/etc/ssl/cert.pem')
    opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=context))
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'CareerLocal/1.0', **(headers or {})})
    try:
        with opener.open(request, timeout=20) as response:
            chunks, size, until = [], 0, time.monotonic() + 30
            while True:
                block = response.read(65536)
                if not block:
                    break
                size += len(block)
                if size > MAX_FEED or time.monotonic() > until:
                    raise ValueError('Board response exceeds size or time limit')
                chunks.append(block)
    except HTTPError as exc:
        raise ValueError(f'채용 API 요청 실패 (HTTP {exc.code}). 키와 권한을 확인해 주세요.') from None
    except URLError as exc:
        raise ValueError('채용 API에 연결하지 못했습니다: ' + str(exc.reason)[:200]) from None
    return json.loads(b''.join(chunks))


def fetch_jobs(source, credentials=None):
    if source['kind'] == 'saramin':
        return fetch_saramin(source, credentials or {})
    if source['kind'] == 'wanted':
        return fetch_wanted(source, credentials or {})
    url = board_api(source['kind'], source['url'])
    payload = get_json(url)
    rows = payload.get('jobs') if source['kind'] == 'greenhouse' and isinstance(payload, dict) else payload
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError('Invalid or oversized board response')
    jobs = []
    for row in rows:
        if not isinstance(row, dict) or not row.get('id'):
            raise ValueError('Invalid job in board response')
        greenhouse = source['kind'] == 'greenhouse'
        description = row.get('content', '') if greenhouse else row.get('descriptionPlain', row.get('description', ''))
        if not greenhouse:
            description += '\n' + '\n'.join(plain(x.get('text')) + '\n' + plain(x.get('content')) for x in row.get('lists', []))
            description += '\n' + plain(row.get('additionalPlain', row.get('additional', '')))
        jobs.append({'external_id': str(row['id']), 'title': plain(row.get('title' if greenhouse else 'text'))[:500],
                     'company': source['name'], 'location': plain((row.get('location') or {}).get('name') if greenhouse else (row.get('categories') or {}).get('location'))[:500],
                     'description': plain(description), 'url': safe_url(row.get('absolute_url' if greenhouse else 'hostedUrl', '')),
                     'deadline': '', 'source_id': source['id'], 'active': True})
    return jobs


def _name(value):
    return plain(value.get('name') if isinstance(value, dict) else value).strip()


def _date(timestamp):
    try:
        return datetime.fromtimestamp(int(timestamp), KST).strftime('%Y-%m-%d')
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


def fetch_saramin(source, credentials):
    key = str(credentials.get('saramin_key') or '').strip()
    if not key:
        raise ValueError('사람인 API 키가 필요합니다. 연결 설정에서 키를 저장해 주세요.')
    params = {'access-key': key, 'count': '100', 'sort': 'pd'}
    if source.get('query'):
        params['keywords'] = source['query']
    payload = get_json(SARAMIN_API + '?' + urlencode(params))
    if not isinstance(payload, dict) or not isinstance(payload.get('jobs'), dict):
        message = payload.get('message') if isinstance(payload, dict) else ''
        raise ValueError('사람인 응답 오류' + (': ' + plain(message)[:200] if message else ''))
    rows = payload['jobs'].get('job') or []
    rows = [rows] if isinstance(rows, dict) else rows
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError('Invalid or oversized board response')
    jobs = []
    for row in rows:
        if not isinstance(row, dict) or not row.get('id'):
            continue
        position = row.get('position') or {}
        details = [('키워드', plain(row.get('keyword'))), ('근무형태', _name(position.get('job-type'))),
                   ('경력', _name(position.get('experience-level'))), ('학력', _name(position.get('required-education-level'))),
                   ('업종', _name(position.get('industry'))), ('연봉', _name(row.get('salary'))), ('마감 형식', _name(row.get('close-type')))]
        description = '\n'.join(f'{label}: {value}' for label, value in details if value)
        company = ((row.get('company') or {}).get('detail') or {})
        try:
            url = safe_url(str(row.get('url') or ''))
        except ValueError:
            url = ''
        jobs.append({'external_id': str(row['id']), 'title': plain(position.get('title'))[:500],
                     'company': _name(company)[:500] or source['name'], 'location': _name(position.get('location'))[:500],
                     'description': description + '\n(사람인 API 요약 정보입니다. 상세 요건은 원본 공고에서 확인하세요.)',
                     'url': url, 'deadline': _date(row.get('expiration-timestamp')), 'source_id': source['id'], 'active': True})
    return jobs


def fetch_wanted(source, credentials):
    client_id = str(credentials.get('wanted_client_id') or '').strip()
    secret = str(credentials.get('wanted_client_secret') or '').strip()
    if not client_id or not secret:
        raise ValueError('원티드 client ID와 secret이 필요합니다. 연결 설정에서 저장해 주세요.')
    payload = get_json(WANTED_API + '?' + urlencode({'limit': '100', 'offset': '0'}),
                       {'wanted-client-id': client_id, 'wanted-client-secret': secret})
    rows = payload.get('data') if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError('원티드 응답 오류')
    terms = [t.casefold() for t in re.findall(r'[\w+#.-]+', source.get('query') or '') if len(t) >= 2]
    jobs = []
    for row in rows:
        if not isinstance(row, dict) or not row.get('id'):
            continue
        detail = row.get('detail') if isinstance(row.get('detail'), dict) else {}
        address = row.get('address') if isinstance(row.get('address'), dict) else {}
        sections = [('소개', 'intro'), ('주요업무', 'main_tasks'), ('자격요건', 'requirements'), ('우대사항', 'preferred_points'), ('혜택', 'benefits')]
        description = '\n'.join(f'{label}: {plain(detail.get(key) or row.get(key))}' for label, key in sections if detail.get(key) or row.get(key))
        title = plain(row.get('name') or row.get('position'))[:500]
        company = _name(row.get('company'))[:500] or source['name']
        location = plain(address.get('location') or address.get('full_location'))[:500]
        haystack = ' '.join((title, company, location, description)).casefold()
        if terms and not any(term in haystack for term in terms):
            continue
        try:
            url = safe_url(str(row.get('url') or f"https://www.wanted.co.kr/wd/{row['id']}"))
        except ValueError:
            url = ''
        jobs.append({'external_id': str(row['id']), 'title': title, 'company': company, 'location': location,
                     'description': description or '(원티드 목록 정보에는 상세 설명이 없습니다. 원본 공고에서 확인하세요.)',
                     'url': url, 'deadline': plain(row.get('due_time') or '')[:10], 'source_id': source['id'], 'active': True})
    return jobs


def match_job(profile, job, keyword_preferences=None):
    """Literal keyword evidence only; absence is unconfirmed, not disqualification."""
    items = (keyword_preferences or {}).get('items', [])
    keyword_key = tuple((item['term'], item['priority']) for item in items)
    key = (profile.get('role', ''), profile.get('location', ''), profile.get('preferences', ''), profile.get('resume', ''),
           job.get('title', ''), job.get('company', ''), job.get('location', ''), job.get('description', ''), keyword_key)
    cached = _MATCH_CACHE.get(key)
    if cached is not None:
        return dict(cached)
    result = _match_job(profile, job)
    if items:
        from career_keywords import canonical, normalized, term_present
        excluded = {normalized(canonical(item['term'])) for item in items if item['priority'] == 'excluded'}
        allowed = lambda term: normalized(canonical(term)) not in excluded
        result['matched_keywords'] = [t for t in result['matched_keywords'] if allowed(t)]
        result['resume_keywords'] = [t for t in result['resume_keywords'] if allowed(t)]
        result['missing_keywords'] = [t for t in result['missing_keywords'] if allowed(t)]
        haystack = ' '.join(str(job.get(f, '')) for f in ('title', 'company', 'location', 'description'))
        selected = [item for item in items if item['priority'] != 'excluded' and term_present(item['term'], haystack)]
        result['interest_keywords'] = [dict(item) for item in selected]
        result['reasons'] = (['공고에서 키워드 확인: ' + t for t in result['matched_keywords']]
                             + ['이력과 공고 공통 키워드: ' + t for t in result['resume_keywords']]
                             + [('우선 관심 키워드: ' if item['priority'] == 'high' else '관심 키워드: ') + item['term'] for item in selected])
        result['missing'] = ['공고에서 확인되지 않은 키워드: ' + t for t in result['missing_keywords']]
        # Count a concept once; user-prioritized matches weigh three, normal
        # matches one. Exclusion removes a term, never the whole job.
        weights = {normalized(canonical(t)): 1 for t in result['matched_keywords'] + result['resume_keywords']}
        for item in selected:
            weights[normalized(canonical(item['term']))] = 3 if item['priority'] == 'high' else 1
        result['_rank'] = sum(weights.values())
        result['method'] += ' 저장한 관심 키워드는 우선 3·보통 1의 가중치로 반영하며 제외는 공고 삭제 조건이 아닙니다.'
    if len(_MATCH_CACHE) > 5000:
        _MATCH_CACHE.clear()
    _MATCH_CACHE[key] = result
    return dict(result)


_MATCH_CACHE = {}


def _match_job(profile, job):
    fields = ('role', 'location', 'preferences')
    terms = sorted(set(t.casefold() for f in fields for t in re.findall(r'[\w+#.-]+', profile.get(f, '')) if len(t) >= 2))[:80]
    haystack = ' '.join(str(job.get(f, '')) for f in ('title', 'company', 'location', 'description')).casefold()
    def present(term, text):
        return bool(re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', text))
    found = [t for t in terms if present(t, haystack)]
    # Closed, conservative vocabulary. Literal occurrence is evidence of text, not verified proficiency.
    skills = ('python', 'sql', 'excel', 'javascript', 'typescript', 'java', 'c++', 'c#',
              'react', 'node.js', 'unity', 'figma', 'photoshop', 'git', 'docker', 'aws',
              'linux', 'tableau', 'power bi', 'pandas', 'pytorch', 'tensorflow',
              '마케팅', '디자인', '영상편집', '데이터분석', '회계', '영업', '고객상담')
    resume = profile.get('resume', '').casefold()
    overlap = [t for t in skills if present(t, resume) and present(t, haystack)]
    return {'matched_keywords': found, 'resume_keywords': overlap,
            'missing_keywords': [t for t in terms if t not in found],
            'reasons': ['공고에서 키워드 확인: ' + t for t in found] + ['이력과 공고 공통 키워드: ' + t for t in overlap],
            'missing': ['공고에서 확인되지 않은 키워드: ' + t for t in terms if t not in found],
            '_rank': len(set(found + overlap)),
            'method': '직무·지역·선호 단어 및 이력에 명시된 제한된 기술 키워드를 공고와 대조합니다. 공통 키워드 수로 정렬하며 역량·자격·합격 가능성을 판단하지 않습니다.'}
