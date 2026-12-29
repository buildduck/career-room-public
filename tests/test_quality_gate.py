from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import CareerApp, DuplicateJob, canonical_url, job_key
from career import Career
from forms import count
from workspace import capture


class Bridge:
    def __init__(self):
        self.memory_id = None
    def status(self):
        return {'connected': True, 'models': []}
    def connect(self):
        return self.status()
    def close(self):
        pass
    def parse_job(self, text, url='', model=''):
        return {'title': '마케터', 'company': '(주)예시', 'location': '서울', 'deadline': '', 'description': text, 'is_job_posting': True}
    def evaluate_jobs(self, profile, jobs, model=''):
        out = []
        for j in jobs:
            fail = '경력 3년' in j['description']
            out.append({'job_id': j['job_id'], 'fit': 'low' if fail else 'high', 'gate': 'fail' if fail else 'pass',
                        'gate_quote': '경력 3년 이상 필수' if fail else '', 'gate_reason': '신입 이력', 'reasons': [], 'gaps': [], 'unverified': [],
                        'scores': {'skills': 90, 'experience': 80, 'culture': 70, 'career': 60}})
        return {'evaluations': out}
    def generate(self, profile, job, questions, model):
        self.last_job = job
        return ('# 기업 조사\n예시는 열정 있는 회사입니다.\n# 문항별 자소서\n## 문항 1. 동기\n저는 열정으로 캠페인을 기획했습니다. 팔로워를 늘렸습니다.\n'
                '# 제출 전 확인사항\n- 확인')
    def review_draft(self, profile, job, questions, draft, model=''):
        return {'edits': [{'find': '저는 열정으로 캠페인을 기획했습니다.', 'replace': '동아리에서 SNS 캠페인 3건을 기획했습니다.', 'reason': '상투어'},
                          {'find': '예시는 열정 있는 회사입니다.', 'replace': '바뀌면 안 됨', 'reason': '조사 섹션'},
                          {'find': '없는 문장', 'replace': 'x', 'reason': '불일치'}],
                'stretches': [{'quote': '팔로워를 늘렸습니다.', 'why': '수치 근거 없음', 'suggestion': '팔로워 증가에 기여했습니다.'}, {'quote': '초안에 없는 인용', 'why': '', 'suggestion': ''}],
                'checklist': [{'id': 'facts', 'status': 'pass', 'note': ''}, {'id': 'cliches', 'status': 'pass', 'note': ''}, {'id': 'names', 'status': 'check', 'note': '회사명 확인'}]}
    def fit_answer(self, *args, **kwargs):
        raise AssertionError('no limits in this test')
    def cross_check(self, profile, memories, model=''):
        return {'conflicts': [{'topic': '졸업 시기', 'option_a': '2026년 2월 졸업', 'source_a': '이력서', 'option_b': '2027년 2월 졸업 예정',
                               'source_b': '기억 ' + memories[0]['id'], 'note': ''},
                              {'topic': '같은 값', 'option_a': 'A', 'source_a': '이력서', 'option_b': 'A', 'source_b': '기본 정보', 'note': ''}]}


class QualityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.app = CareerApp(self.temp.name, Bridge()); self.addCleanup(self.app.close)

    def wait(self, task_id):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            row = self.app.store.get('tasks', task_id)
            if row['status'] in ('done', 'error'):
                return row
            time.sleep(.01)
        self.fail('timeout')

    def test_keys_and_duplicates(self):
        self.assertEqual(job_key('(주)예시','[신입] 마케터'),job_key('예시 주식회사','마케터'))
        self.assertEqual(canonical_url('https://www.saramin.co.kr/view?rec_idx=1&utm_source=x'),canonical_url('https://saramin.co.kr/view/?rec_idx=1'))
        self.app.post('/api/jobs',{'title':'[신입] 마케터','company':'(주)예시','description':'d'})
        with self.assertRaises(DuplicateJob):self.app.post('/api/jobs',{'title':'마케터','company':'예시 주식회사','description':'d'})
        self.assertEqual(self.app.post('/api/jobs',{'title':'마케터','company':'예시','description':'d','allow_duplicate':True})[0],201)
        text='예시컴퍼니 마케터 채용 공고 본문입니다. 주요업무와 자격요건이 길게 적혀 있습니다. '*3
        raw_url='https://www.jobkorea.co.kr/Recruit/GI_Read/9?utm_source=a'
        code,result=self.app.post('/api/jobs',{'raw':text,'url':raw_url})
        self.assertEqual((code,result['code']),(410,'CODEX_ONLY'))
        api=Career(self.app.store)
        # Canonicalize the source identifier explicitly before a native save; retain the original source quote.
        original=capture(self.app.store,text+'\n'+raw_url,'native-job','posting')
        fields=dict(company='예시컴퍼니',title='마케터',description=text,url='https://'+canonical_url(raw_url))
        first=api.call('career_job_save',dict(request_id='posting-first',fields=fields))
        second=api.call('career_job_save',dict(request_id='posting-second',fields=dict(fields,url='https://'+canonical_url('https://jobkorea.co.kr/Recruit/GI_Read/9'))))
        self.assertEqual(first['job_id'],second['job_id'])
        self.assertEqual(self.app.store.get('jobs',first['job_id'])['description'],text)
        self.assertEqual(len(self.app.store.list('jobs')),3)
        self.assertEqual(self.app.store.get('conversations',original['id'])['message'],text+'\n'+raw_url)
        self.assertEqual(api.call('career_job_save',dict(request_id='posting-second',fields=fields))['job_id'],first['job_id'])

    def test_gate_scores_and_ordering(self):
        self.app.post('/api/profile', {'resume': '신입', 'status': '2027년 2월 졸업 예정', 'dealbreakers': '교대근무'})
        self.assertEqual(self.app.store.profile()['dealbreakers'], '교대근무')
        self.app.post('/api/jobs', {'title': 'A', 'company': 'X', 'description': '경력 3년 이상 필수'})
        self.app.post('/api/jobs', {'title': 'B', 'company': 'Y', 'description': '신입 가능'})
        self.app.evaluate_jobs()
        jobs = self.app.state()['jobs']
        self.assertEqual([j['title'] for j in jobs], ['B', 'A'])
        self.assertEqual((jobs[1]['ai']['gate'], jobs[1]['ai']['gate_quote']), ('fail', '경력 3년 이상 필수'))
        self.assertEqual(jobs[0]['ai']['overall'], round(90 * .3 + 80 * .25 + 70 * .15 + 60 * .3))

    def test_review_only_edits_answers_and_overrides_cliches(self):
        self.app.post('/api/profile',{'resume':'동아리 SNS 캠페인 3건'})
        _,job=self.app.post('/api/jobs',{'title':'마케터','company':'예시','description':'SNS'})
        self.assertEqual(self.app.post('/api/applications',{'job_id':job['id'],'questions':'1. 동기'})[0],410)
        api=Career(self.app.store)
        context=api.call('career_context',dict(job_id=job['id'],query='SNS 경험의 상투어와 수치 근거 검토'))
        source=dict(type='unverified',title='합성 회사 조사',url='https://example.com/company',date='2026-10-11',excerpt='예시는 열정 있는 회사입니다.')
        api.call('career_research_save',dict(context_id=context['context_id'],request_id='company-research',sources=[source]))
        raw='저는 열정으로 캠페인을 기획했습니다. 팔로워를 늘렸습니다.'
        analysis='# 기업 조사\n예시는 열정 있는 회사입니다.\n# 제출 전 확인사항\n- 확인'
        first=api.call('career_application_save',dict(job_id=job['id'],request_id='original-answer',context_id=context['context_id'],
            answers=[dict(number=1,question='동기',text=raw)],analysis=analysis))
        initial=self.app.store.get('applications',first['application_id'])
        self.assertEqual(initial['answers'][0]['text'],raw)
        self.assertNotIn('review',initial)  # Native saving never silently invokes a reviewer.
        # Preserve the existing exact-edit guard and deterministic cliché checks through its retained internal core.
        self.app.review(initial['id'])
        reviewed=self.app.store.get('applications',initial['id']);review=reviewed['review']
        self.assertEqual(len(review['applied']),1);self.assertEqual(len(review['skipped']),2)
        self.assertEqual([s['quote'] for s in review['stretches']],['팔로워를 늘렸습니다.'])
        self.assertEqual(review['checklist']['cliches']['status'],'pass')
        self.assertEqual(review['checklist']['names']['status'],'check')
        self.assertIn('예시는 열정 있는 회사입니다.',reviewed['markdown'])
        # The native agent explicitly submits the chosen text and separate judgement as a new revision.
        selected='동아리에서 SNS 캠페인 3건을 기획했습니다. 팔로워 증가에 기여했습니다.'
        judgement=analysis+'\n작성 판단: 상투어를 구체적 행동으로 수정했고, 팔로워 증가 수치는 미확인입니다.'
        updated=api.call('career_application_save',dict(job_id=job['id'],application_id=initial['id'],revision=initial['revision'],
            request_id='explicit-review-revision',answers=[dict(number=1,question='동기',text=selected)],analysis=judgement))
        saved=self.app.store.get('applications',initial['id'])
        self.assertEqual(saved['answers'][0]['text'],selected)
        self.assertEqual(saved['analysis'],judgement)
        self.assertEqual(updated['answers'][0]['counts'],count(selected))
        self.assertNotIn('작성 판단',saved['answers'][0]['text'])
        self.assertEqual(Path(first['path']).read_text(encoding='utf-8'),initial['markdown'])
        stored_context=self.app.store.get('career_contexts',context['context_id'])
        self.assertEqual(stored_context['company_research'],[source])
        self.assertEqual(self.app.store.list('memories'),[])
        # A cliché remaining inside an answer still overrides the proposed pass verdict.
        self.app.store.update('applications',initial['id'],markdown=saved['markdown'].replace('팔로워 증가에 기여했습니다.','최선을 다하겠습니다.'))
        self.app.review(initial['id'])
        self.assertEqual(self.app.store.get('applications',initial['id'])['review']['checklist']['cliches']['status'],'fail')

    def test_emphasis_is_passed_for_judgement_and_kept(self):
        self.app.post('/api/profile',{'resume':'동아리 SNS 운영'})
        _,job=self.app.post('/api/jobs',{'title':'마케터','company':'예시','description':'신입'})
        emphasis='릴스 기획 경험 강조'
        self.assertEqual(self.app.post('/api/applications',{'job_id':job['id'],'questions':'1. 동기','emphasis':emphasis})[0],410)
        instruction=capture(self.app.store,emphasis,'native-emphasis','instruction')
        api=Career(self.app.store)
        context=api.call('career_context',dict(job_id=job['id'],query=emphasis))
        judgement='작성 판단: '+emphasis+'. 이력의 SNS 운영만 확인됐으므로 실제 릴스 기획 경험은 확인 필요.'
        text='동아리 SNS 운영 경험을 바탕으로 지원했습니다.'
        a=api.call('career_application_save',dict(job_id=job['id'],context_id=context['context_id'],request_id='emphasized-draft',
            answers=[dict(number=1,question='동기',text=text)],analysis=judgement))
        saved=self.app.store.get('applications',a['application_id'])
        self.assertEqual(saved['analysis'],judgement)
        self.assertEqual(saved['answers'][0]['text'],text)
        self.assertNotIn(emphasis,saved['answers'][0]['text'])
        self.assertEqual(self.app.store.get('conversations',instruction['id'])['message'],emphasis)
        self.assertNotIn('emphasis',self.app.store.get('jobs',job['id']))
        self.assertEqual(self.app.store.list('memories'),[])  # A requested emphasis is not a confirmed experience.
        b=api.call('career_application_save',dict(job_id=job['id'],request_id='plain-draft',answers=[dict(number=1,question='동기',text='다른 지원서 본문')]))
        plain=self.app.store.get('applications',b['application_id'])
        self.assertEqual(plain['analysis'],'')
        self.assertNotIn(emphasis,plain['markdown'])
        self.assertFalse(hasattr(self.app.bridge,'last_job'))

    def test_every_answer_ending_with_promise_fails_ending_check(self):
        self.app.post('/api/profile', {'resume': '동아리'})
        _, job = self.app.post('/api/jobs', {'title': '마케터', 'company': '예시', 'description': '신입'})
        md = ('# 문항별 자소서\n## 문항 1. 동기\n릴스를 만들었습니다. 입사 후 첫 3개월에는 지표를 정리하겠습니다.\n'
              '## 문항 2. 경험\n도달률을 분석했습니다. 입사 후에는 이 방법을 적용하겠습니다.\n')
        application = self.app.store.create('applications', job_id=job['id'], title='마케터', company='예시', profile_snapshot={},
                                            job_snapshot=job, questions='1. 동기\n2. 경험', model='', status='done', markdown=md, error='')
        self.app.review(application['id'])
        check = self.app.store.get('applications', application['id'])['review']['checklist']['ending']
        self.assertEqual(check['status'], 'fail')
        self.assertIn('1, 2', check['note'])

    def test_cross_check_resolution_supersedes_memory(self):
        _, memory = self.app.post('/api/memories', {'kind': 'fact', 'content': '2027년 2월 졸업 예정', 'scope': 'shared'})
        self.app.post('/api/profile', {'resume': '2026년 2월 졸업'})
        self.app.run_cross_check()
        conflicts = self.app.with_readiness(self.app.state())['cross_check']['conflicts']
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]['memory_ids'], [memory['id']])
        self.app.resolve_conflict({'id': conflicts[0]['id'], 'choice': 'a'})
        old = self.app.store.get('memories', memory['id'])
        self.assertEqual(old['status'], 'superseded')
        new = self.app.store.get('memories', old['superseded_by'])
        self.assertIn('2026년 2월 졸업', new['content'])
        with self.assertRaises(ValueError):
            self.app.resolve_conflict({'id': conflicts[0]['id'], 'choice': 'a'})


if __name__ == '__main__':
    unittest.main()
