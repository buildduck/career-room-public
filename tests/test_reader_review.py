"""Reader-only contract, bounded review, exact body and durable-save integration."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career import Career
from importers import export_backup, read_backup
from interviews import ConflictError
from reader_review import summary
from store import Store
from workspace import Workspace, call_tool, command


class ReaderReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root)
        self.api = Career(self.store)
        self.store.save_profile(dict(name='PRIVATE-NAME-CANARY', resume='4인 팀 좌석 예약 서비스. 예약 API 수정, 테스트 재현.'))
        self.store.save_memory(dict(content='PRIVATE-MEMORY-CANARY', kind='context', scope='personal'))
        self.job = self.store.create('jobs', company='가상 회사', title='백엔드 신입',
                                     description='JOB-SOURCE-CANARY: 서버 개발')
        self.answers = [dict(number=1, question='지원 동기', text='  Atlas에서 API를 담당했습니다.\n\n서버 업무를 배우고 싶습니다.  \n'),
                        dict(number=2, question='문제 해결', text='팀 좌석 예약 서비스에서 **중복 요청 테스트**를 작성했습니다.')]
        self.questions = '[문항 1] 지원 동기 (500자 이내)\n[문항 2] 문제 해결 (1,000바이트 이내)'

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def prepare(self, rid='prepare', answers=None, **kw):
        return self.api.reader_review(action='prepare', request_id=rid, job_id=self.job['id'],
                                      answers=copy.deepcopy(self.answers if answers is None else answers),
                                      questions=self.questions, **kw)

    def record(self, review, rid='record', mode='self', issues=None):
        return self.api.reader_review(action='record', request_id=rid, review_id=review['review_id'],
                                      mode=mode, issues=[] if issues is None else issues)

    def save(self, rid='save', answers=None, **kw):
        return self.api.application_save(rid, self.job['id'], copy.deepcopy(self.answers if answers is None else answers),
                                         questions=self.questions, **kw)

    def issue(self):
        return dict(number=1, quote='Atlas', category='unexplained_project',
                    reason='어떤 서비스인지 알 수 없습니다.', suggestion='확인된 프로젝트 목적을 짧게 설명하세요.')

    def test_reviewer_input_is_answer_role_question_limit_only(self):
        with patch.object(self.store, 'profile', side_effect=AssertionError('No applicant sources')):
            result = self.prepare()
        self.assertEqual(set(result['reviewer_input']), {'role', 'answers'})
        self.assertEqual(set(result['reviewer_input']['answers'][0]), {'number', 'question', 'limit', 'text'})
        encoded = json.dumps(result, ensure_ascii=False)
        for canary in ('PRIVATE-NAME-CANARY', 'PRIVATE-MEMORY-CANARY', 'JOB-SOURCE-CANARY'):
            self.assertNotIn(canary, encoded)
        self.assertEqual(result['reviewer_input']['answers'][0]['text'], self.answers[0]['text'])
        self.assertEqual(result['reviewer_input']['answers'][0]['question'], '지원 동기 (500자 이내)')
        self.assertEqual(result['reviewer_input']['answers'][1]['limit']['unit'], 'bytes')
        partial = self.prepare('partial', [self.answers[1]])
        self.assertEqual(partial['reviewer_input']['answers'][0]['limit']['value'], 1000)

    def test_idempotency_and_conflicting_payloads(self):
        first = self.prepare()
        self.assertEqual(dict(first, replay=True), self.prepare())
        changed = copy.deepcopy(self.answers); changed[0]['text'] = '다른 본문'
        with self.assertRaises(ConflictError):
            self.prepare(answers=changed)
        recorded = self.record(first)
        self.assertEqual(dict(recorded, replay=True), self.record(first))
        with self.assertRaises(ConflictError):
            self.record(first, mode='independent')
        with self.assertRaises(ConflictError):
            self.record(first, rid='record-again')

    def test_issue_requires_exact_quote_and_valid_question(self):
        p = self.prepare()
        for issue in (dict(self.issue(), quote='없는 인용'), dict(self.issue(), number=3),
                      dict(self.issue(), number=True), dict(self.issue(), category='hiring_probability')):
            with self.assertRaises(ValueError):
                self.record(p, rid='bad', issues=[issue])
        self.assertEqual(self.store.get('application_reader_reviews', p['review_id'])['status'], 'prepared')
        self.assertEqual(self.record(p, issues=[self.issue()])['status'], 'needs_confirmation')
        self.assertEqual(self.store.profile()['resume'], '4인 팀 좌석 예약 서비스. 예약 API 수정, 테스트 재현.')
        self.assertEqual(len(self.store.list('memories')), 1)

    def test_mode_must_be_explicit_not_inferred(self):
        p = self.prepare()
        with self.assertRaises(ValueError):
            self.api.reader_review(action='record', request_id='r', review_id=p['review_id'], issues=[])
        self.assertEqual(self.record(p)['mode'], 'self')

    def test_request_id_whitespace_normalized_before_recording(self):
        p = self.prepare('  normalized-prepare  ')
        self.assertEqual(self.prepare('normalized-prepare')['review_id'], p['review_id'])
        result = self.record(p, rid='  normalized-result  ')
        self.assertEqual(dict(result, replay=True), self.record(p, rid='normalized-result'))
        self.assertEqual(len(self.store.list('application_reader_reviews')), 1)

    def test_max_two_reviews_one_child_and_one_rewrite(self):
        first = self.prepare()
        with self.assertRaises(ValueError):
            self.prepare('early', parent_review_id=first['review_id'])
        self.record(first, issues=[self.issue()])
        revised = copy.deepcopy(self.answers)
        revised[0]['text'] = '4인 팀의 도서관 좌석 예약 서비스에서 예약 API를 담당했습니다.'
        second = self.prepare('second', revised, parent_review_id=first['review_id'])
        self.assertEqual(second['round'], 2)
        self.assertEqual(self.store.get('application_reader_reviews', second['review_id'])['revisions'], 1)
        with self.assertRaises(ConflictError):
            self.prepare('branch', revised, parent_review_id=first['review_id'])
        self.record(second, rid='second-result')
        with self.assertRaises(ValueError):
            self.prepare('third', revised, parent_review_id=second['review_id'])

    def test_concurrent_children_only_one_succeeds(self):
        p = self.prepare(); self.record(p)
        other = Store(self.root, recover=False); barrier = threading.Barrier(2); results = []
        def run(store, rid):
            barrier.wait()
            try:
                Career(store).reader_review(action='prepare', request_id=rid, job_id=self.job['id'],
                    answers=self.answers, questions=self.questions, parent_review_id=p['review_id'])
                results.append('ok')
            except ConflictError:
                results.append('conflict')
        ts = [threading.Thread(target=run, args=(s, r)) for s, r in ((self.store, 'a'), (other, 'b'))]
        for t in ts: t.start()
        for t in ts: t.join()
        other.close()
        self.assertCountEqual(results, ['ok', 'conflict'])

    def test_review_attached_exact_copy_and_submitted_snapshot(self):
        p = self.prepare(); self.record(p, mode='independent')
        result = self.save(reader_review_id=p['review_id'], analysis='본문 밖 작성 판단')
        self.assertEqual(result['reader_review']['status'], 'reviewed')
        self.assertEqual(result['reader_review']['mode'], 'independent')
        self.assertIn('AI의 이해 가능성', result['reader_review']['note'])
        self.assertEqual([a['text'] for a in result['answers']], [a['text'] for a in self.answers])
        for answer in self.answers:
            self.assertIn('text\n' + answer['text'] + '\n', result['copy_ready_markdown'])
        self.assertNotIn('독자 관점 검토', result['copy_ready_markdown'])
        app = self.store.get('applications', result['application_id'])
        self.assertEqual(Path(result['path']).read_text(encoding='utf-8'), app['markdown'])
        self.assertIn('# 독자 관점 검토', app['markdown'])
        submitted = self.api.submitted_version(app['id'], 'submitted')
        v = self.store.get('application_versions', submitted['id'])
        self.assertEqual([a['text'] for a in v['answers']], [a['text'] for a in self.answers])
        self.assertEqual(v['reader_review']['status'], 'reviewed')
        external = self.api.submitted_version(app['id'], 'external', '## 문항 1\n외부 수정 본문\n\n## 문항 2\n다른 본문')
        self.assertNotIn('reader_review', self.store.get('application_versions', external['id']))

    def test_changed_answer_invalid_review_rejected_or_draft_marked_stale(self):
        p = self.prepare(); self.record(p)
        first = self.save(reader_review_id=p['review_id'])
        changed = copy.deepcopy(self.answers); changed[0]['text'] = '다른 초안'
        with self.assertRaises(ValueError):
            self.save('bad-save', changed, application_id=first['application_id'], revision=1, reader_review_id=p['review_id'])
        self.assertEqual(self.store.get('applications', first['application_id'])['revision'], 1)
        self.assertTrue(any(i['status'] == 'pending' for i in self.store.list('career_inputs')))
        result = self.save('draft', changed, application_id=first['application_id'], revision=1)
        self.assertEqual(result['reader_review']['status'], 'stale')
        self.assertEqual(result['reader_review']['questions'][1]['status'], 'reviewed')
        self.assertEqual(Path(first['path']).read_text(encoding='utf-8'), self.store.get('application_versions', first['version_id'])['markdown'])

    def test_partial_new_review_preserves_other_answer_and_coverage(self):
        p = self.prepare(); self.record(p, mode='independent')
        first = self.save(reader_review_id=p['review_id'])
        modified = dict(self.answers[0], text='도서관 좌석 예약 서비스를 개발하며 예약 API를 맡았습니다.')
        new = self.prepare('new', [modified]); self.record(new, rid='new-result')
        result = self.save('partial-save', [modified], application_id=first['application_id'], revision=1, reader_review_id=new['review_id'])
        self.assertEqual(result['answers'][1]['text'], self.answers[1]['text'])
        qs = result['reader_review']['questions']
        self.assertEqual(qs[1]['review_id'], p['review_id'])
        self.assertEqual(qs[1]['mode'], 'independent')
        self.assertEqual(result['reader_review']['mode'], 'self')
        self.assertNotIn(self.answers[1]['text'], result['copy_ready_markdown'])

    def test_unresolved_saved_as_confirmation_without_fake_fix(self):
        p = self.prepare(); self.record(p, issues=[self.issue()])
        result = self.save(reader_review_id=p['review_id'])
        self.assertEqual(result['reader_review']['status'], 'needs_confirmation')
        self.assertEqual(result['answers'][0]['text'], self.answers[0]['text'])
        self.assertEqual(result['reader_review']['issues'][0]['quote'], 'Atlas')

    def test_unfinished_wrong_company_role_or_limit_rejected(self):
        p = self.prepare()
        with self.assertRaises(ValueError): self.save('unfinished', reader_review_id=p['review_id'])
        self.record(p)
        other = self.store.create('jobs', company='다른 회사', title=self.job['title'])
        with self.assertRaises(ValueError):
            self.api.application_save('other', other['id'], self.answers, questions=self.questions, reader_review_id=p['review_id'])
        with self.assertRaises(ValueError):
            self.api.application_save('limit', self.job['id'], self.answers, questions=self.questions.replace('500자', '600자'), reader_review_id=p['review_id'])
        self.store.update('jobs', self.job['id'], title='변경 직무')
        with self.assertRaises(ValueError): self.save('role', reader_review_id=p['review_id'])

    def test_full_question_change_invalidates_review_even_if_title_and_limit_same(self):
        p = self.prepare(); self.record(p)
        first = self.save(reader_review_id=p['review_id'])
        updated = self.questions.replace('지원 동기 (500', '회사와 직무 선택 이유를 비교하세요 (500')
        with self.assertRaises(ValueError):
            self.api.application_save('changed-question', self.job['id'], self.answers,
                application_id=first['application_id'], revision=1, questions=updated, reader_review_id=p['review_id'])
        result = self.api.application_save('question-draft', self.job['id'], self.answers,
                application_id=first['application_id'], revision=1, questions=updated)
        self.assertEqual(result['reader_review']['status'], 'stale')

    def test_no_ai_call_and_web_closed_stdio_tool(self):
        with patch('codex_bridge.CodexBridge', side_effect=AssertionError('No model process')):
            self.prepare()
        ws = Workspace(self.root); ws.ensure()
        messages = [
            dict(jsonrpc='2.0', id=1, method='tools/list'),
            dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name='career_reader_review',
                 arguments=dict(action='prepare', request_id='stdio-prepare', job_id=self.job['id'], answers=self.answers, questions=self.questions)))]
        proc = subprocess.run(command(self.root, '--mcp'), input=''.join(json.dumps(x, ensure_ascii=False)+'\n' for x in messages),
                              text=True, encoding='utf-8', capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertIn('career_reader_review', [t['name'] for t in rows[0]['result']['tools']])
        self.assertFalse(rows[1]['result'].get('isError'), rows[1])
        self.assertEqual(len(self.store.list('application_reader_reviews')), 2)

    def test_backup_contains_reviews_and_old_records_unreviewed(self):
        p = self.prepare(); self.record(p)
        saved = self.save(reader_review_id=p['review_id'])
        raw, _ = export_backup(self.store, '0.11.1'); _, rows = read_backup(raw)
        self.assertEqual(rows['application_reader_reviews'][0]['id'], p['review_id'])
        self.assertEqual(rows['applications'][0]['reader_review']['status'], 'reviewed')
        legacy = dict(title='옛 직무', answers=[dict(number=1, question_text='질문', text='옛 답변')])
        self.assertEqual(summary(legacy)['status'], 'unreviewed')
        self.assertEqual(summary(dict(answers=[dict(number=None, title='전체 초안', text='원문')]))['status'], 'unreviewed')
        self.assertEqual(summary(dict(markdown='옛 문서'))['status'], 'unreviewed')
        self.assertEqual(self.store.get('applications', saved['application_id'])['answers'], self.answers)

    def test_owned_rules_upgrade_but_user_changes_preserved(self):
        ws = Workspace(self.root)
        with patch('workspace.RULES', '기존 설치의 작업 규칙'):
            ws.ensure()
        path = ws.path / '지원서_작업규칙.md'
        ws.ensure()
        self.assertIn('career_reader_review', path.read_text(encoding='utf-8'))
        path.write_text('사용자가 수정한 규칙과 선호', encoding='utf-8')
        ws.ensure()
        self.assertEqual(path.read_text(encoding='utf-8'), '사용자가 수정한 규칙과 선호')

    def test_file_failure_preserves_originals_and_retry_does_not_repeat_review(self):
        p = self.prepare(); self.record(p)
        with patch.object(self.api, '_write', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.save(reader_review_id=p['review_id'])
        self.assertEqual(self.store.list('applications'), [])
        self.assertEqual(self.store.list('career_inputs')[0]['payload']['answers'], self.answers)
        self.assertEqual(self.store.get('application_reader_reviews', p['review_id'])['status'], 'done')
        saved = self.save(reader_review_id=p['review_id'])
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(len(self.store.list('application_reader_reviews')), 1)
        self.assertTrue(self.save(reader_review_id=p['review_id'])['replay'])


if __name__ == '__main__':
    unittest.main()
