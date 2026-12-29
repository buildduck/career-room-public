import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forms import check_answers, count, days_until, parse_questions
from server import CareerApp
from career import Career
from workspace import capture


class FormsTest(unittest.TestCase):
    def test_limits_and_counts(self):
        questions = parse_questions('1. 지원동기 (공백 포함 500자 이내)\n2. 직무 경험을 쓰세요 (최대 1,000자, 공백 제외)\n3) 입사 후 포부\n[문항 4] 강점 (800 bytes)')
        self.assertEqual([q['number'] for q in questions], [1, 2, 3, 4])
        self.assertEqual(questions[0]['limit'], {'value': 500, 'unit': 'chars', 'without_spaces': False})
        self.assertTrue(questions[1]['limit']['without_spaces'])
        self.assertIsNone(questions[2]['limit'])
        self.assertEqual(questions[3]['limit']['unit'], 'bytes')
        self.assertEqual(count('가 나'), {'with_spaces': 3, 'without_spaces': 2, 'bytes_utf8': 7})
        minimum=parse_questions('최소 300자 이상 작성')[0]['limit']
        self.assertEqual(minimum,{'value':None,'unit':'chars','without_spaces':False,'minimum':300})
        self.assertEqual(check_answers('## 문항 1. 본인 역할\n짧은 답변',parse_questions('최소 300자 이상 작성'))[0]['state'],'below_min')

    def test_check_uses_the_right_counting_rule(self):
        questions = parse_questions('1. 동기 (공백 제외 100자 이내)')
        answer = ('가 ' * 110).strip()  # 110 non-space, 219 with spaces
        rows = check_answers('## 문항 1. 동기\n' + answer, questions)
        self.assertEqual((rows[0]['used'], rows[0]['state']), (110, 'over'))
        self.assertEqual(days_until('2026-10-05', datetime(2026, 9, 28).date()), 7)


class Bridge:
    def __init__(self):
        self.fit_calls = 0
    def status(self):
        return {'connected': True, 'models': []}
    def connect(self):
        return self.status()
    def close(self):
        pass
    def generate(self, profile, job, questions, model):
        return '# 조사\n\n## 문항 1. 지원동기\n' + '가나다라마. ' * 120 + '\n\n## 문항 2. 경험\n짧은 경험 답변\n\n## 제출 전 확인사항\n- 확인'
    def fit_answer(self, profile, job, question, answer, target, unit, model=''):
        self.fit_calls += 1
        return {'answer': '가나다라마. ' * (target // 7), 'cut_first': '가나다라마.'}
    def interview_prep(self, profile, job, submitted, notes, model=''):
        assert '문항 1' in submitted
        return '## 예상 질문 10개\n1. 왜 지원했나요?\n' + notes
    def answer(self, profile, memories, history, message, model):
        return {'answer': '제목: 지원 진행 상황 문의\n안녕하세요 [담당자님]', 'memories': []}


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.bridge = Bridge(); self.app = CareerApp(self.temp.name, self.bridge); self.addCleanup(self.app.close)
        self.app.post('/api/profile', {'resume': '마케팅 인턴 경험'})
        _, self.job = self.app.post('/api/jobs', {'title': '마케터', 'company': '예시', 'description': '캠페인', 'deadline': (datetime.now().date() + timedelta(days=3)).isoformat()})

    def wait(self, task_id):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            row = self.app.store.get('tasks', task_id)
            if row['status'] in ('done', 'error'):
                return row
            time.sleep(.01)
        self.fail('timeout')

    def draft(self):
        questions='1. 지원동기 (공백 포함 300자 이내)\n2. 경험'
        code,result=self.app.post('/api/applications',{'job_id':self.job['id'],'questions':questions})
        self.assertEqual((code,result['code']),(410,'CODEX_ONLY'))
        context=Career(self.app.store).call('career_context',dict(job_id=self.job['id'],query='지원 동기와 경험'))
        receipt=Career(self.app.store).call('career_application_save',dict(request_id='initial-draft',job_id=self.job['id'],
            context_id=context['context_id'],questions=questions,
            answers=[dict(number=1,question='지원동기',text=('가나다라마. '*120).strip()),
                     dict(number=2,question='경험',text='짧은 경험 답변')],
            analysis='분량 판단: 문항 1은 공백 포함 300자 이내로 Codex에서 문맥을 유지해 수정할 필요가 있습니다.'))
        self.initial_receipt=receipt
        return receipt['application_id']

    def test_native_length_revision_preserves_original_and_reports_exact_counts(self):
        application_id=self.draft();api=Career(self.app.store)
        original=self.app.store.get('applications',application_id)
        original_text=('가나다라마. '*120).strip()
        self.assertEqual(original['answers'][0]['text'],original_text)
        self.assertEqual(self.initial_receipt['answers'][0]['counts'],
            {'with_spaces':len(original_text),'without_spaces':len(original_text.replace(' ','')),'bytes_utf8':len(original_text.encode('utf-8'))})
        row=next(a for a in self.app.state()['applications'] if a['id']==application_id)
        self.assertEqual(row['answer_checks'][0]['state'],'over')
        self.assertGreater(row['answer_checks'][0]['used'],300)
        self.assertEqual(self.bridge.fit_calls,0)
        self.assertNotIn('fitted',original)
        self.assertEqual(self.app.post(f'/api/applications/{application_id}/fit',{})[0],410)
        instruction='문항 1을 공백 포함 300자 이내로 문맥을 유지해 다듬고, 문항 2와 원문은 보존해 주세요.'
        source=capture(self.app.store,instruction,'native-length','revision-request')
        # Synthetic output of native drafting: the server receives the complete revised text, never slices it.
        revised_text=('가나다라마. '*40).strip()
        receipt=api.call('career_application_save',dict(request_id='length-revision',job_id=self.job['id'],
            application_id=application_id,revision=original['revision'],
            answers=[dict(number=1,question='지원동기',text=revised_text)],analysis='Codex 분량 수정 판단: 반복을 줄이고 원문의 의미를 유지했습니다.'))
        saved=self.app.store.get('applications',application_id)
        self.assertEqual(saved['answers'][0]['text'],revised_text)
        self.assertEqual(saved['answers'][1]['text'],original['answers'][1]['text'])
        self.assertEqual(receipt['answers'][0]['counts'],{'with_spaces':279,'without_spaces':240,'bytes_utf8':679})
        row=next(a for a in self.app.state()['applications'] if a['id']==application_id)
        checks={c['number']:c for c in row['answer_checks']}
        self.assertEqual((checks[1]['used'],checks[1]['state']),(279,'ok'))
        self.assertEqual(checks[2]['state'],'no_limit')
        self.assertEqual(Path(self.initial_receipt['path']).read_text(encoding='utf-8'),original['markdown'])
        initial_version=self.app.store.get('application_versions',self.initial_receipt['version_id'])
        self.assertEqual(initial_version['answers'][0]['text'],original_text)
        self.assertEqual(self.app.store.get('conversations',source['id'])['message'],instruction)
        self.assertEqual(self.bridge.fit_calls,0)
        self.assertNotIn('Codex 분량 수정 판단',saved['answers'][0]['text'])

    def test_pipeline_deadline_followup_and_interview(self):
        application_id=self.draft();api=Career(self.app.store)
        view=lambda:next(a for a in self.app.state()['applications'] if a['id']==application_id)['pipeline_view']
        self.assertEqual((view()['status'],view()['urgent']),('drafted',True))
        api.call('career_application_status',dict(application_id=application_id,status='applied',request_id='applied'))
        submitted=api.call('career_submitted_version',dict(application_id=application_id,request_id='submitted'))
        frozen=self.app.store.get('application_versions',submitted['id'])['markdown']
        self.assertFalse(view()['urgent'])
        old=(datetime.now(timezone.utc)-timedelta(days=12)).isoformat()
        self.app.store.update('applications',application_id,pipeline_at=old)
        self.assertTrue(view()['follow_up_due'])
        self.assertEqual(self.app.post(f'/api/applications/{application_id}/followup',{})[0],410)
        context=api.call('career_context',dict(application_id=application_id,query='지원 후 12일째, 담당자에게 진행 상황 문의 초안을 준비해주세요.'))
        followup='제목: 지원 진행 상황 문의\n안녕하세요 [담당자님]'
        app=self.app.store.get('applications',application_id)
        api.call('career_application_save',dict(job_id=self.job['id'],application_id=application_id,revision=app['revision'],
            request_id='followup-draft',context_id=context['context_id'],answers=app['answers'],analysis='문의 초안 · 아직 전송하지 않음\n'+followup))
        self.assertIn(followup,self.app.store.get('applications',application_id)['analysis'])
        self.assertTrue(view()['follow_up_due'])  # A draft is not a sent message or a confirmed reply.
        self.assertEqual(self.app.post(f'/api/applications/{application_id}/interview',{'notes':'1차 실무 면접, 3:1'})[0],410)
        prepared=api.call('career_interview_prepare',dict(application_id=application_id))
        self.assertEqual(prepared['basis_type'],'submitted')
        eid,evidence=next((eid,e) for eid,e in prepared['evidence_catalog'].items() if e.get('text'))
        refs=[dict(evidence_id=eid,quote=evidence['text'])]
        plan=dict(short_brief='합성 계획 · 1차 실무 면접, 3:1',
            core_answers={k:dict(target_30s='합성 30초 답변',target_60s='합성 60초 답변',target_90s='합성 90초 답변',
                keywords=['경험'],source_refs=refs) for k in ('self_intro','motivation','experience')},
            questions=[dict(question=f'합성 예상 질문 {i+1}',reason='직무 역량 검토',competencies=['캠페인'],
                source_refs=refs,followups=['본인 역할은 무엇인가요?']) for i in range(10)],
            story_cards=[],difficult_questions=[],reverse_questions=['팀 업무는?','협업 방식은?','성과 기준은?'],needs_confirmation=['실제 면접 구성 재확인'])
        receipt=api.call('career_interview_save',dict(application_id=application_id,context_id=prepared['context_id'],
            request_id='native-interview',plan=plan))
        saved=self.app.store.get('applications',application_id)
        self.assertIn('3:1',saved['interview_markdown'])
        self.assertTrue(Path(receipt['path']).is_file())
        self.assertEqual([h['status'] for h in saved['pipeline_history']],['applied'])
        self.assertEqual(self.app.store.get('application_versions',submitted['id'])['markdown'],frozen)
        with self.assertRaises(ValueError):api.call('career_application_status',dict(application_id=application_id,status='unknown',request_id='bad-status'))
        api.call('career_application_status',dict(application_id=application_id,status='rejected',request_id='rejected'))
        self.assertTrue(view()['final'])


class RealDraftShapeTest(unittest.TestCase):
    def test_level_one_sections_after_answers_are_not_counted(self):
        from forms import replace_answer
        md = ('# 기업·직무 조사\n내용\n# 문항별 자소서\n## 문항 1. 동기\n' + '가' * 100 + '\n## 문항 2. 경험\n' + '나' * 80
              + '\n# 사용한 이력 근거\n' + '다' * 500 + '\n# 제출 전 확인사항\n- 확인')
        rows = check_answers(md, parse_questions('1. 동기 (공백 포함 300자 이내)\n2. 경험 (공백 포함 100자 이내)'))
        self.assertEqual([(r['number'], r['used']) for r in rows], [(1, 100), (2, 80)])
        replaced = replace_answer(md, 2, '새 답변')
        self.assertIn('# 사용한 이력 근거', replaced)
        self.assertIn('다' * 500, replaced)
        self.assertNotIn('나' * 80, replaced)


if __name__ == '__main__':
    unittest.main()
