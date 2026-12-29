"""Disposable CareerRoom import/inspection demo: synthetic samples, no AI or personal files."""
from pathlib import Path
import argparse
import hashlib
from datetime import date, timedelta
import re
import tempfile
import threading
from urllib.parse import urlsplit
from uuid import uuid4

from store import Store, now
from server import CareerApp, Handler, LocalServer, NativeCodex
from career import Career
from forms import parse_questions
from importers import PREVIEW_TEXT_LIMIT
from career_discovery import CareerDiscovery
from career_keywords import CareerKeywords
from career_fit import CareerFit, empty_requirements
from unittest.mock import patch

DEMO_FOLDER = '가상 샘플 폴더'
DEMO_IMPORT_FILES = {
    '포트폴리오/예약서비스.md': '[가상 샘플 원문] 예약 서비스의 예약 API와 중복 예약 테스트를 담당했습니다. 실제 이력이 아닙니다.',
    '증빙/교육기록.md': '[가상 샘플 원문] SQL 분석 교육 기록 예시입니다. 실제 발급 증빙이 아닙니다.',
}

# Every scenario has a fresh temporary store. Only "jobs" enables sample discovery.
SCENARIOS = {
    'default': ('가상 데모', '미리 작성한 가상 자료를 살펴보세요.', '#home'),
    'onboarding': ('처음 시작하기', '비어 있는 공간에서 가상 샘플 자료를 골라 저장해 보세요.', '#home'),
    'materials': ('내 자료 살펴보기', '가상 경험과 원문, 내 정보를 확인하고 수정해 보세요.', '#profile?tab=keywords'),
    'jobs': ('공고 추천 체험', '조건을 저장하고 미리 만든 가상 공고를 확인해 보세요.', '#jobs'),
    'applications': ('지원서 살펴보기', '가상 지원서와 제출본, 면접 준비 자료를 확인해 보세요.', '#applications'),
}
_SAMPLE_SEARCH_LOCK = threading.Lock()


def sample_document(store, path, content, scope='shared', status='active', supersedes=''):
    return store.create('career_documents', text=content, scope=scope, status=status,
                        doc_type='reference', kind='reference', source_type='synthetic_demo',
                        source={'folder': DEMO_FOLDER, 'path': path},
                        sha256=hashlib.sha256(content.encode('utf-8')).hexdigest(),
                        supersedes=supersedes, limitations='미리 작성한 가상 원문입니다. 실제 이력·증빙이 아닙니다.')


def seed(directory, scenario='default'):
    if scenario not in SCENARIOS:
        raise ValueError('Unknown demo scenario')
    directory = Path(directory)
    if directory.exists():
        raise ValueError('Demo data must use a new directory; existing data is never reused.')
    store = Store(directory)
    try:
        if scenario == 'onboarding':
            return
        if store.list('profile'):
            return
        profile = store.save_profile(dict(name='지원자 A · 가상 테스트 인물', role='신입 백엔드 개발자', location='서울',
            preferences='신입 또는 경력 1년 이하. Python·SQL 업무, 피드백을 주는 팀, 서울 또는 하이브리드 근무 희망.',
            resume='[모든 내용은 기능 테스트용 가상 자료입니다.]\n지원자 A: 2026년 컴퓨터공학과 졸업 예정. Python, FastAPI, PostgreSQL, Git 사용.\n'
            '2025.03~06 학교 팀 프로젝트: 도서관 좌석 예약 서비스. 4인 팀에서 예약 API와 중복 예약 방지를 담당. 팀 전체가 웹 서비스를 완성했고 본인은 트랜잭션 테스트와 오류 로그를 작성. 실제 사용자 12명의 시험 사용 의견을 정리.\n'
            '2025.07~08 가상 교육 수료: SQL 분석 프로젝트. 공개 합성 주문 데이터로 지표 정의와 결측값 처리.\n'
            'AWS 운영·대규모 트래픽 실무 경험은 없음. 팀 리더가 아니며 프로젝트 매출은 없음.'))
        for content, kind, scope in [
            ('예약 서비스 4인 팀에서 본인은 API·중복 예약 방지·트랜잭션 테스트를 담당했다. 팀 전체 성과와 구분한다.', 'experience', 'shared'),
            ('신입 백엔드 개발 직무를 우선 지원하고 Python과 SQL을 활용하고 싶다.', 'goal', 'shared'),
            ('수치를 과장하지 않고 본인이 실제 한 행동을 구체적으로 쓰는 자기소개서를 선호한다.', 'preference', 'shared'),
            ('면접에서 긴장하는 편이라 짧은 핵심어로 연습하고 싶다. 가상 테스트용 선호다.', 'preference', 'personal')]:
            store.save_memory(dict(content='[가상] '+content, kind=kind, scope=scope, subject='self', source_quote=content))
        sample_document(store, '이력서/지원자A.md', '[가상 원문] 신입 백엔드 개발자를 희망하는 지원자 A의 샘플 이력서입니다.')
        previous = sample_document(store, '경험/예약서비스.md', '[가상 이전 원문] 예약 서비스 팀 프로젝트에 참여했습니다.', status='superseded')
        corrected = sample_document(store, '경험/예약서비스.md', '[가상 정정 원문] 4인 팀의 예약 API와 트랜잭션 테스트를 담당했습니다.', supersedes=previous['id'])
        sample_document(store, '개인/연습선호.md', '[가상 개인 원문] 짧은 핵심어로 연습하는 것을 선호합니다.', scope='personal')
        if scenario == 'materials':
            quote = corrected['text']
            store.save_memory(dict(content=quote, kind='experience', scope='shared', source='가상 원문',
                origin='document', source_document_id=corrected['id'], source_sha256=corrected['sha256'],
                source_text_sha256=corrected['sha256'], source_quote=quote,
                evidence=[dict(document_id=corrected['id'], sha256=corrected['sha256'],
                               text_sha256=corrected['sha256'], quote=quote)]))
        memories = store.active_memories(True)
        sig = f"{len(memories)}:{max(m['updated_at'] for m in memories)}"
        store.put('settings', dict(id='current', auto_sync_minutes=0, auto_evaluate=False))
        definitions = [
            ('가상 라이트랩', '신입 Python 백엔드 개발자', 'high', 'pass', 'Python REST API, SQL, Git. 신입 가능. 팀 코드 리뷰와 멘토링. 서울 하이브리드.', ['Python API와 SQL 프로젝트가 직무와 연결됩니다.'], ['운영 장애 대응 경험은 추가 확인이 필요합니다.']),
            ('가상 모아데이터', '주니어 데이터 엔지니어', 'medium', 'check', 'Python, SQL, ETL 기초. 신입 지원 가능. 데이터 파이프라인 경험 우대. 서울.', ['SQL 지표 정의와 결측값 처리 경험을 활용할 수 있습니다.'], ['ETL 운영 경험은 없습니다.']),
            ('가상 클라우드웍스', '백엔드 개발자 · 경력 3년 이상', 'low', 'fail', '상용 서비스 개발 경력 3년 이상 필수. AWS 운영, Kubernetes 필수.', ['백엔드 분야는 목표와 같습니다.'], ['경력 3년 필수 조건을 충족하지 않습니다.']),
            ('가상 그린노트', '서비스 개발 인턴', 'high', 'pass', '재학생·졸업 예정자 가능. Python·SQL 기초, 협업 경험. 3개월 인턴. 서울.', ['졸업 예정자와 팀 프로젝트 경험이 조건에 맞습니다.'], ['인턴 기간과 학사 일정은 확인이 필요합니다.']),
            ('가상 픽셀스튜디오', '프론트엔드 신입 개발자', 'medium', 'check', 'React, TypeScript, UI 구현. 신입 가능. 팀 프로젝트 경험 우대.', ['팀 협업 경험은 활용할 수 있습니다.'], ['React 경험이 없고 희망 직무와 다릅니다.']),
            ('가상 세이프시스템', '신입 서버 개발자', 'high', 'pass', 'Python, 데이터 정합성, 테스트 자동화. 신입 가능. 서울. 코드 리뷰 운영.', ['중복 예약 방지와 테스트 경험을 설명하기 좋습니다.'], ['배포 경험은 확인이 필요합니다.'])]
        if scenario == 'jobs':
            definitions = []  # First-run recommendation starts with no saved jobs.
        jobs=[]
        for i,(company,title,fit,gate,description,reasons,gaps) in enumerate(definitions):
            job=store.create('jobs', title=title,company=company,location='서울',url='',description='[가상 테스트 공고 · 실제 채용 아님]\n'+description,
                deadline=str(date.today()+timedelta(days=7+i*4)),active=True,source='manual',
                ai=dict(fit=fit,gate=gate,reasons=['[샘플 평가] '+r for r in reasons],gaps=gaps,
                    gate_quote='경력 3년 이상 필수' if gate=='fail' else '',gate_reason='필수 경력 미충족' if gate=='fail' else '샘플 자격 검토',
                    unverified=['실제 기업·공고가 아닌 테스트 데이터입니다.'],profile_revision=profile['revision'],memory_signature=sig,evaluated_at=now()))
            jobs.append(job)
        questions='[문항 1] 지원 동기와 직무 선택 이유를 작성해 주세요. (500자 이내)\n[문항 2] 협업 중 문제를 해결한 경험을 작성해 주세요. (700자 이내)'
        application_jobs = [jobs[0], jobs[1], jobs[3], jobs[5]] if jobs else []
        for i,(pipeline,job) in enumerate(zip(['drafted','applied','document_passed','interview'], application_jobs)):
            markdown=f'# [가상 샘플] {job["company"]} 지원서\n\n## 문항 1\n예약 서비스 프로젝트에서 API와 데이터 정합성을 다루며 백엔드 업무를 선택했습니다. {job["company"]}의 Python·SQL 업무와 팀 피드백 환경에서 프로젝트 경험을 이어가고 싶습니다. 운영 경험은 아직 없지만 오류 로그를 읽고 테스트로 원인을 확인하는 방식으로 배워 왔습니다.\n\n## 문항 2\n4인 팀의 좌석 예약 서비스에서 동시에 들어온 요청이 같은 좌석을 예약하는 문제가 있었습니다. 저는 예약 API를 담당했고, 트랜잭션 처리와 중복 요청 테스트를 작성했습니다. 팀원과 재현 조건을 공유한 뒤 오류 로그와 테스트 결과를 비교했습니다. 팀 전체가 서비스를 완성했으며, 제 역할은 API 수정과 데이터 정합성 확인이었습니다. 이 경험으로 구현이 끝났다는 판단보다 재현 가능한 검증을 남기는 일이 중요하다는 점을 배웠습니다.\n\n# 작성 판단\n이 문서는 기능 테스트용 샘플이며 실제 지원이나 성과를 의미하지 않습니다.'
            if scenario == 'applications' and pipeline == 'drafted':
                markdown = markdown.split('\n\n## 문항 2', 1)[0]
            fields=dict(job_id=job['id'],title=job['title'],company=job['company'],profile_snapshot=profile,job_snapshot=job,
                profile_revision=profile['revision'],questions=questions,emphasis='',model='',status='done',markdown=markdown,error='',
                pipeline=pipeline,pipeline_at=now(),pipeline_history=[])
            if i>=2:
                fields.update(interview_markdown='# [가상] 면접 준비 샘플\n\n## 자기소개 핵심어\nPython API · 중복 예약 방지 · 재현 가능한 테스트\n\n## 예상 질문\n1. 중복 예약의 원인을 어떻게 확인했나요?\n2. 팀 전체 성과와 본인의 역할은 무엇인가요?\n3. 운영 경험이 없는데 어떻게 보완할 계획인가요?\n\n## 역질문\n신입 개발자의 코드 리뷰와 피드백 과정은 어떻게 운영하나요?',interview_at=now(),interview_notes='실무 면접 · 테스트용')
            store.create('applications',**fields)
        store.create('conversations',message='[가상] 지원 동기에서 내 역할과 팀의 성과를 나눠 쓰고 싶어.',
            response='[미리 작성한 샘플 답변] 본인이 담당한 API·트랜잭션 테스트를 먼저 설명하고, 서비스 완성은 팀 전체 성과로 구분하면 좋아요.',
            status='done',memory_status='done',memory_ids=[],origin='demo')
        api=Career(store)
        for application in store.list('applications'):
            parsed,_=api.domain._parse_and_build_answers(parse_questions(application['questions']),application['markdown'],'draft')
            answers=[dict(number=a['number'],question=a['question_text'],text=a['text']) for a in parsed]
            if scenario == 'applications' and application['pipeline'] == 'drafted':
                answers = answers[:1]
            api.application_save('demo-'+application['id'],application['job_id'],answers,application_id=application['id'],revision=0,analysis='미리 작성한 가상 테스트 자료이며 실제 AI 실행·지원·성과가 아닙니다.')
            if scenario == 'applications' and application['pipeline'] == 'applied':
                api.submitted_version(application['id'], 'demo-submitted-'+application['id'])
        store.create('sources',name='가상 수동 공고 모음',kind='manual',query='',url='',status='idle')
        if scenario == 'jobs':
            CareerKeywords(store).save(0, [dict(term='Python', priority='high'),
                dict(term='SQL', priority='high'), dict(term='Git', priority='normal')], 'demo-keywords')
    finally:
        store.close()


class DemoApp(CareerApp):
    scenario = 'default'  # Also supports legacy callers that construct via __new__.

    def __init__(self, *args, scenario='default', **kwargs):
        if scenario not in SCENARIOS:
            raise ValueError('Unknown demo scenario')
        self.scenario = scenario
        super().__init__(*args, **kwargs)

    @staticmethod
    def folder_picker():
        # Handler owns this special route; never open a native personal-folder picker.
        return DEMO_FOLDER

    @staticmethod
    def materials_picker(kind):
        # Synthetic identifiers only. Never fall through to a native OS dialog.
        return [DEMO_FOLDER] if kind == 'folders' else ['demo://materials/' + name for name in DEMO_IMPORT_FILES]

    def state(self):
        result = super().state()
        result['demo'] = {'synthetic': True, 'ephemeral': True, 'ai_executed': False,
                          'prewritten_outputs': True, 'import_folder': DEMO_FOLDER,
                          'import_mode': 'synthetic_samples', 'scenario': self.scenario,
                          'title': SCENARIOS[self.scenario][0], 'description': SCENARIOS[self.scenario][1],
                          'first_route': SCENARIOS[self.scenario][2],
                          'recommendation_samples': self.scenario == 'jobs'}
        for job in result['jobs']:
            if job.get('source_kind') == 'synthetic_demo':
                job['url'] = ''
        result['workspace'] = {
            'path': '가상 데모 · 실제 프로젝트 연결은 기본 모드에서 설정합니다',
            'connection': 'demo', 'confirmed': False, 'platform': '가상 데모',
            'note': '실제 Codex 연결과 개인 파일 가져오기는 실행하지 않습니다. 샘플 원문 저장은 임시 저장소에서 동작합니다.'}
        return result

    def post(self, path, data):
        if (self.scenario != 'default' and path == '/api/jobs'
                and ('raw' in data or data.get('url'))):
            return 403, {'code':'DEMO_ONLY', 'error':'가상 데모에서는 실제 공고 본문이나 링크를 가져오지 않아요.'}
        if path == '/api/career-discovery':
            if self.scenario == 'jobs' and data.get('action') in ('save_preferences', 'save_common'):
                # Bypass CareerApp's automatic search resumption, but keep domain validation.
                return 200, CareerDiscovery(self.store).call(**data)
            if self.scenario == 'jobs' and data.get('action') == 'start':
                if set(data) != {'action', 'request_id', 'keyword_revision'}:
                    raise ValueError('공고 체험 요청 형식을 확인해 주세요.')
                return 200, self.sample_recommendations(data['request_id'], data['keyword_revision'])
            if data.get('action') not in ('get', 'status', 'preferences'):
                return 403, {'code':'DEMO_ONLY','error':'가상 데모에서는 보관한 공고와 추천 조건만 확인할 수 있어요. 실제 검색은 실행하지 않아요.'}
            return super().post(path, data)
        if path == '/api/experience-catalog':
            if data.get('action') not in ('list', 'detail', 'update'):
                return 403, {'code':'DEMO_ONLY','error':'가상 데모에서는 경험 목록·원문 확인과 중요도 수정만 체험할 수 있어요.'}
            return super().post(path, data)
        if path == '/api/career-keywords':
            if data.get('action') not in ('get', 'save'):
                return 403, {'code':'DEMO_ONLY','error':'가상 데모에서는 AI 분석을 실행하지 않습니다. 샘플 키워드를 확인하고 우선순위를 바꿔 보세요.'}
            # Read/write only the disposable sample store, never call an AI bridge.
            if self.scenario == 'jobs' and data.get('action') == 'save':
                return 200, CareerKeywords(self.store).call(**data)
            return super().post(path, data)
        if path == '/api/career-experiences':
            if data != {'action':'status'}:
                return 403, {'code':'DEMO_ONLY','error':'가상 데모에서는 AI 정리를 실행하지 않습니다.'}
            from career_experiences import CareerExperiences
            return 200, dict(CareerExperiences(self.store).status(),read_only=True,
                note='가상 데모에서는 AI 정리를 실행하지 않아요. 실제 앱에서 자료를 등록하면 자동으로 정리돼요.')
        if path == '/api/pick-folder':
            return 200, {'folder': DEMO_FOLDER, 'synthetic': True}
        if path == '/api/pick-materials':
            return 200, dict(self.pick_materials(data.get('kind')), synthetic=True)
        if path == '/api/import/scan':
            aggregate = 'folders' in data or 'files' in data
            names = list(DEMO_IMPORT_FILES)
            if aggregate:
                folders, selected = data.get('folders', []), data.get('files', [])
                identifiers = {'demo://materials/' + name: name for name in DEMO_IMPORT_FILES}
                allowed = ('folder' not in data and isinstance(folders, list) and isinstance(selected, list)
                           and folders in ([], [DEMO_FOLDER]) and 1 <= len(folders) + len(selected) <= 40
                           and all(isinstance(p, str) and p in identifiers for p in selected))
                if allowed and not folders:
                    names = list(dict.fromkeys(identifiers[p] for p in selected))
            else:
                allowed = data.get('folder') == DEMO_FOLDER
            if not allowed:
                return 403, {'code': 'DEMO_ONLY', 'error': '샘플 폴더만 확인할 수 있습니다. ‘샘플 폴더 고르기’를 사용하세요.'}
            known = {row.get('sha256') for row in self.store.list('career_documents')}
            files = [{'path': name, 'name': name, 'folder': DEMO_FOLDER,
                      'status': 'duplicate' if hashlib.sha256(DEMO_IMPORT_FILES[name].encode('utf-8')).hexdigest() in known else 'ready',
                      'reason': '미리 작성한 가상 원문 · 실제 파일 읽기 없음'} for name in names]
            scan_id = uuid4().hex
            roots = [{'kind': 'folder', 'path': DEMO_FOLDER, 'name': DEMO_FOLDER}]
            self.save_import_state(folder=DEMO_FOLDER, files=files, status='scanned', error='', scan_id=scan_id, roots=roots)
            return 200, {'scan_id': scan_id, 'roots': roots, 'files': files,
                         'ready': sum(f['status'] == 'ready' for f in files), 'v04': '', 'synthetic': True}
        if path == '/api/import/preview':
            state = self.import_state()
            name = data.get('path')
            if (set(data) != {'scan_id', 'path'} or not isinstance(data.get('scan_id'), str)
                    or not data['scan_id'] or data['scan_id'] != state.get('scan_id')
                    or state.get('folder') != DEMO_FOLDER or not isinstance(name, str)
                    or name not in DEMO_IMPORT_FILES or not any(
                        f.get('path') == name and f.get('status') in ('ready', 'duplicate')
                        for f in state.get('files', []))):
                return 403, {'code': 'DEMO_ONLY', 'error': '확인한 샘플 파일만 미리 볼 수 있어요.'}
            body = DEMO_IMPORT_FILES[name]
            return 200, {'text': body[:PREVIEW_TEXT_LIMIT], 'truncated': len(body) > PREVIEW_TEXT_LIMIT,
                         'limit': PREVIEW_TEXT_LIMIT, 'synthetic': True}
        if path == '/api/import/documents':
            paths, scope = data.get('paths'), data.get('scope')
            if (self.import_state().get('folder') != DEMO_FOLDER or scope not in ('shared', 'personal')
                    or (data.get('scan_id') is not None and data['scan_id'] != self.import_state().get('scan_id'))
                    or not isinstance(paths, list) or not paths or len(paths) > len(DEMO_IMPORT_FILES)
                    or any(not isinstance(p, str) or p not in DEMO_IMPORT_FILES
                           or p not in {f['path'] for f in self.import_state().get('files', [])} for p in paths)):
                return 403, {'code': 'DEMO_ONLY', 'error': '확인한 샘플 파일과 사용 범위만 선택하세요. 개인 파일은 읽지 않습니다.'}
            saved, already = 0, 0
            for name in dict.fromkeys(paths):
                body = DEMO_IMPORT_FILES[name]
                digest = hashlib.sha256(body.encode('utf-8')).hexdigest()
                if any(row.get('sha256') == digest for row in self.store.list('career_documents')):
                    already += 1
                else:
                    sample_document(self.store, name, body, scope=scope)
                    saved += 1
            self.save_import_state(files=[dict(item, status='duplicate', reason='이미 원문으로 저장한 자료예요.')
                if item['path'] in paths else item for item in self.import_state().get('files', [])], read=saved, error='')
            self.workspace.export(self.store)
            return 200, {'saved': saved, 'already': already, 'synthetic': True,
                         'note': '미리 작성한 가상 원문을 임시 저장소에 저장했습니다. 실제 개인 파일은 읽지 않았습니다.'}
        if path == '/api/workspace/open':
            return 200, {'opened': False, 'path': '',
                         'message': '가상 데모에서는 Codex를 열지 않습니다. 처음 사용 안내에서 연결 과정을 확인하세요.'}
        if not allowed_post(path):
            return 403, {'code': 'DEMO_ONLY', 'error': '가상 데모에서는 개인 파일·백업 가져오기, 외부 연결과 AI 작업을 실행하지 않습니다.'}
        return super().post(path, data)

    def sample_recommendations(self, request_id, keyword_revision):
        """Use production validation and persistence with a strictly local page stub."""
        if not CareerFit(self.store).get()['confirmed']:
            raise ValueError('가상 추천 조건을 먼저 확인하고 저장해 주세요.')
        discovery = CareerDiscovery(self.store)
        initial, _ = discovery.begin(request_id, keyword_revision, native=True, attach=False)
        if initial['status'] == 'ready':
            return initial
        terms = [item['term'] for item in initial['keywords']]
        fixtures = []
        for index, (company, title) in enumerate((('가상 다온소프트', '신입 백엔드 개발자'),
                ('가상 모아데이터', '데이터 플랫폼 인턴'), ('가상 온유랩', '주니어 서버 개발자'))):
            term = terms[index % len(terms)]
            fixtures.append(dict(company=company, title=title, location='서울',
                url=f'https://example.org/careerroom-sample/{index}', deadline='', availability='unknown',
                excerpt=f'[가상 공고] {term} 관련 업무와 협업을 연습하는 가상의 채용 공고입니다. 실제 모집이 아닙니다.',
                reason=f'선택한 {term} 키워드와 연결한 가상 공고예요.', matched_terms=[term],
                cautions=['미리 만든 샘플이며 실제 채용 공고가 아니에요.'], requirements=empty_requirements()))
        # The domain validates and records the fixture, while this stub prevents any network access.
        with _SAMPLE_SEARCH_LOCK:
            with patch('job_pages.check_candidate', side_effect=lambda job: dict(status='readable', text=job['excerpt'])):
                result = discovery.record(initial['discovery_id'], fixtures,
                    ['웹 검색 없이 미리 만든 가상 공고를 보여드려요.'], [])
        for job_id in result['job_ids']:
            job = self.store.get('jobs', job_id)
            recommendation = dict(job['recommendation'], verification='synthetic_demo',
                method='synthetic_demo', codex_open_observed=False, checked_at='')
            self.store.put('jobs', dict(job, source_kind='synthetic_demo', recommendation=recommendation,
                description_note='미리 작성한 가상 공고입니다. 실제 공고를 확인하지 않았어요.'))
        return result

    def import_file(self, *_):
        raise ValueError('File import is disabled in the disposable demo.')

    def restore_backup(self, *_):
        raise ValueError('Backup import is disabled in the disposable demo.')


def allowed_post(path):
    if path in ('/api/career-discovery', '/api/experience-catalog', '/api/career-keywords', '/api/career-experiences', '/api/workspace/open', '/api/profile', '/api/memories', '/api/jobs', '/api/materials/read', '/api/materials/map',
                '/api/pick-folder', '/api/pick-materials', '/api/import/scan', '/api/import/documents', '/api/import/preview'):
        return True
    return bool(re.fullmatch(r'/api/(?:memories/[a-f0-9]{32}/(?:hide|restore)|jobs/[a-f0-9]{32}/(?:hide|restore)|applications/[a-f0-9]{32}/(?:status|hide|restore|submitted-version))', path))


class DemoHandler(Handler):
    def do_POST(self):
        # Handler has special binary/import routes outside app.post; guard those too.
        if not self.checked(True):
            return
        if not allowed_post(urlsplit(self.path).path):
            return self.reply(403, {'code': 'DEMO_ONLY',
                                   'error': '가상 데모에서는 외부 자료 가져오기와 AI·외부 연결을 실행하지 않습니다.'})
        super().do_POST()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8770)
    parser.add_argument('--scenario', choices=tuple(SCENARIOS), default='default', help='격리된 가상 데모 시나리오')
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error('port must be between 0 and 65535')
    with tempfile.TemporaryDirectory(prefix='career-room-demo-') as temp:
        data = Path(temp) / 'data'
        seed(data, args.scenario)
        app = DemoApp(data, NativeCodex(), scenario=args.scenario)
        server = None
        try:
            server = LocalServer(args.port, app)
            server.RequestHandlerClass = DemoHandler
            print(f'CAREERROOM DEMO http://127.0.0.1:{server.server_address[1]}/{SCENARIOS[args.scenario][2]}', flush=True)
            print('선택형 웹 GUI의 샘플 가져오기·자료 확인 데모입니다. 지원서·면접·평가는 미리 작성했습니다. 개인 파일·AI 생성은 실행하지 않습니다.', flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if server:
                server.server_close()
            app.close()


if __name__ == '__main__':
    main()
