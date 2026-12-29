"""Real source-app HTTP + Chromium journey with synthetic AI/public-page inputs.

CAREER_JOURNEY_BROWSER=1 NODE_PATH=<Playwright node_modules> python -m unittest \
    discover -s tests -p test_career_journey_browser.py -v

Uses installed Chrome by default; CAREER_JOURNEY_CHANNEL=chromium uses Playwright's
bundled Chromium. No Codex login, global config, user database or public network.
This tests source-app OS/browser compatibility, not frozen EXE or actual AI quality.
"""
import copy
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from materials import Materials
from server import CareerApp, LocalServer

BODY = ('합성 도서관 예약 서비스에서 반복 문의를 분류하고 이용 안내 문서를 작성했습니다.\n'
        '동료와 중복 예약을 점검하고 처리 순서를 바꿨습니다. 성과 수치는 측정하지 않았습니다.\n')
TERMS = ['업무 절차 개선', '문서 작성', '고객 상담', '서비스 운영', '요구사항 정리', '협업',
         '문제 해결', '품질 관리', '고객 경험', '시장 조사', '교육', '콘텐츠',
         '프로젝트 관리', '운영 기록', '문의 분류', '자료 검토']
TRANSIENT = '합성 공개 검색 일시 오류입니다. 다시 시도해 주세요.'


class SyntheticInputs:
    """Only the existing bridge and public posting reader are substituted."""
    def __init__(self):
        self.lock = threading.Lock()
        self.contexts = []
        self.keyword_calls = 0
        self.search_runs = 0
        self.page_reads = []

    def bridge(self, data_dir):
        owner = self

        class Bridge:
            run = None

            def connect(self, **kwargs):
                return {'connected': True}

            def close(self):
                pass

            def experience_grouping(self, chunk, model='', **kwargs):
                return {'groups':[dict(experience_id='',title='합성 서비스 안내 개선',
                    claim_ids=[c['id'] for c in chunk['claims']],labels=[],
                    facets={k:'' for k in ('project','organization','period_start','period_end','role')},uncertainty='')]}

            def keyword_suggestions(self, sources, model, **kwargs):
                with owner.lock:
                    owner.keyword_calls += 1
                source = sources[0]
                return {'candidates': [dict(term=term, category='skill',
                    reason='합성 자료에 적힌 문의 분류와 안내 순서 변경 행동을 참고한 제안입니다.',
                    evidence=[dict(source_id=source['source_id'], quote=source['text'][:100])])
                    for term in TERMS]}

            def discover_jobs(self, context, model, opened):
                with owner.lock:
                    if self.run is None:
                        owner.search_runs += 1
                        self.run = owner.search_runs
                    owner.contexts.append(dict(run=self.run, context=copy.deepcopy(context)))
                # Second user search fails once; fourth returns zero in both rounds.
                if self.run == 2:
                    raise RuntimeError(TRANSIENT)
                if self.run == 4:
                    return dict(jobs=[], notes=['합성 공개 공고에서 현재 조건에 맞는 공고를 확인하지 못했습니다.'])
                jobs = owner.jobs(context)
                opened.extend(job['url'] for job in jobs)
                return dict(jobs=jobs, notes=['합성 개별 공고 본문과 경력·근무 지역을 대조했습니다.'])

        return Bridge()

    @staticmethod
    def jobs(context):
        result = []
        # Deliberately return mismatches first; production assessment must reorder.
        for slug, company, career, location in [
            ('experienced', '합성 경력필수 회사', '경력 3년 이상 필수', '서울'),
            ('other-region', '합성 부산 회사', '신입 지원 가능', '부산'),
            ('entry-seoul', '합성 신입서울 회사', '신입 지원 가능', '서울'),
        ]:
            excerpt = f'서비스 운영 담당자를 모집합니다. {career}. 실제 근무지: {location}. 이용 안내 문서와 문의 분류 업무를 담당합니다.'
            result.append(dict(company=company, title='서비스 운영 담당', location=location,
                url=f'https://careers.example.org/jobs/{slug}', deadline='', excerpt=excerpt,
                availability='unknown', reason='저장한 관심 키워드와 이용 안내 업무가 연결됩니다.',
                matched_terms=[context['keywords'][0]['term']], cautions=['합성 공고이며 실제 채용이 아닙니다.'],
                requirements=dict(
                    career=dict(track='experienced' if slug == 'experienced' else 'entry',
                                min_months=36 if slug == 'experienced' else 0, quote=career),
                    role=dict(fit='match', quote='서비스 운영 담당자를 모집합니다.'),
                    location=dict(fit='mismatch' if location == '부산' else 'match', quote=f'실제 근무지: {location}.'))))
        return result

    def check_page(self, job):
        with self.lock:
            self.page_reads.append(job['url'])
        return dict(status='readable', url=job['url'], text=job['excerpt'])


@unittest.skipUnless(os.environ.get('CAREER_JOURNEY_BROWSER') == '1', 'opt-in real HTTP + Chromium journey')
class CareerJourneyBrowserTests(unittest.TestCase):
    def test_keyword_priorities_criteria_ranking_retry_and_restart(self):
        self.assertIsNotNone(shutil.which('node'), 'Opt-in journey requires Node and Playwright')
        inputs = SyntheticInputs()
        with tempfile.TemporaryDirectory(prefix='커리어룸 여정 ') as temporary:
            temp = Path(temporary)
            data_dir = temp / '한글 공백 폴더' / '앱 데이터'
            codex_dir = temp / '격리된 Codex'
            codex_dir.mkdir()
            report_dir = Path(os.environ.get('CAREER_JOURNEY_REPORT_DIR', str(temp / '검사 결과'))).resolve()
            report_dir.mkdir(parents=True, exist_ok=True)
            report = dict(status='failed', platform=platform.platform(), source_application=True,
                frozen_executable=False, real_ai=False, public_network=False,
                credentials_required=False, data_path_has_hangul_and_spaces=True,
                patched_surfaces=['codex_bridge.CodexBridge', 'job_pages.check_candidate'], phases=[])
            app = httpd = thread = None

            def start():
                nonlocal app, httpd, thread
                app = CareerApp(data_dir)
                httpd = LocalServer(0, app)
                thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
                thread.start()
                return f'http://127.0.0.1:{httpd.server_address[1]}'

            def stop():
                nonlocal app, httpd, thread
                if httpd:
                    httpd.shutdown()
                    httpd.server_close()
                    thread.join(timeout=10)
                    self.assertFalse(thread.is_alive(), 'HTTP server did not stop')
                    httpd = None
                if app:
                    app.close()
                    app = None

            def browser(phase, base_url, document_id):
                env = dict(os.environ, CAREER_JOURNEY_BASE_URL=base_url, CAREER_JOURNEY_PHASE=phase,
                    CAREER_JOURNEY_REPORT_DIR=str(report_dir),
                    CAREER_JOURNEY_FIXTURE=json.dumps(dict(terms=TERMS, body=BODY, document_id=document_id), ensure_ascii=False))
                run = subprocess.run(['node', str(ROOT / 'tests/career_journey_browser.cjs')], cwd=ROOT,
                    env=env, encoding='utf-8', errors='replace', capture_output=True, timeout=150)
                self.assertEqual(run.returncode, 0, f'{phase}:\n{run.stdout}\n{run.stderr}')
                result = json.loads((report_dir / f'{phase}-browser.json').read_text(encoding='utf-8'))
                self.assertEqual(result['status'], 'passed')
                report['phases'].append(result)

            try:
                # Production readers see only this empty temporary CODEX_HOME.
                with patch.dict(os.environ, {'CODEX_HOME': str(codex_dir)}), \
                     patch('codex_bridge.CodexBridge', side_effect=inputs.bridge), \
                     patch('job_pages.check_candidate', side_effect=inputs.check_page):
                    try:
                        url = start()
                        # Seed one original through the real material importer; no pipeline/autostart is faked.
                        imported = Materials(app.store).import_text(dict(text=BODY, title='합성 경험 원문',
                            scope='shared', request_id='합성 원문 등록'))
                        document_id = imported['document_ids'][0]
                        browser('journey', url, document_id)
                        before = app.state()
                        self.assertEqual(app.store.get('career_documents', document_id)['text'], BODY)
                        self.assertEqual(inputs.keyword_calls, 1)
                        self.assertEqual(inputs.search_runs, 5)
                        self.assertEqual(len(inputs.page_reads), 9)
                        for item in inputs.contexts:
                            context = item['context']
                            self.assertEqual(context['criteria'], dict(career_level='entry', experience_months=0,
                                role='서비스 운영', location='서울'))
                            self.assertNotIn('고객 상담', json.dumps(context, ensure_ascii=False))
                            self.assertNotIn(BODY, json.dumps(context, ensure_ascii=False))
                            if item['run'] > 1:
                                self.assertNotIn('자료 검토', json.dumps(context, ensure_ascii=False))
                                self.assertIn(dict(term='문서 작성', priority='high'), context['keywords'])
                        calls = (inputs.keyword_calls, inputs.search_runs, len(inputs.contexts))
                        stop()
                        url = start()
                        browser('restart', url, document_id)
                        after = app.state()
                        self.assertEqual(before['keyword_preferences'], after['keyword_preferences'])
                        self.assertEqual(before['discovery_preferences'], after['discovery_preferences'])
                        self.assertEqual(before['jobs'], after['jobs'])
                        self.assertEqual(app.store.get('career_documents', document_id)['text'], BODY)
                        self.assertEqual(calls, (inputs.keyword_calls, inputs.search_runs, len(inputs.contexts)))
                        report.update(status='passed', keyword_candidates=len(TERMS), keyword_calls=inputs.keyword_calls,
                            search_runs=inputs.search_runs, search_contexts=inputs.contexts, public_page_fixture_reads=len(inputs.page_reads),
                            restarted_same_data_directory=True)
                    finally:
                        stop()
            except BaseException as exc:
                report['error'] = str(exc)[-12000:]
                raise
            finally:
                (report_dir / 'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
