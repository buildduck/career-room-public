"""Real local HTTP reads against newly created synthetic stores only.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_ux_read_apis.py -v
Fixture writes use the existing native writing/save flow; GETs are not mocked.
"""
import copy
import hashlib
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from career import Career
from experience_catalog import ExperienceCatalog
from server import CareerApp, LocalServer
from update_guard import isolated_self_test
from writing import Writing


class SyntheticBridge:
    def status(self):
        return {'connected': False}

    def close(self):
        pass


class UXReadAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-ux-read-http-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.enterContext(isolated_self_test(self.root))
        self.enterContext(patch('server.fetch_jobs', return_value=[]))
        static = self.root / 'static'
        static.mkdir()
        (static / 'index.html').write_text('<h1>Synthetic read API test</h1>', encoding='utf-8')
        self.app = CareerApp(self.root / 'data', SyntheticBridge(), static)
        self.addCleanup(self.app.close)
        self.store = self.app.store
        self.career = Career(self.store)
        self.server = LocalServer(0, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.port = self.server.server_address[1]
        self.sequence = 0

    def close_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request_id(self):
        self.sequence += 1
        return f'ux-read-fixture-{self.sequence}'

    def request(self, method, path, data=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            connection.request(method, path,
                body=json.dumps(data, ensure_ascii=False).encode('utf-8') if data is not None else None,
                headers={'Content-Type': 'application/json', 'X-Career-Token': self.app.token})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def job(self):
        return self.store.create('jobs', company='합성기업', title='운영 담당', description='안내 문서와 문의 분류')

    def draft(self, job=None, body='처음 보존한 답변\r\n두 번째 줄  <원문 그대로>'):
        job = job or self.job()
        return self.career.application_save(request_id=self.request_id(), job_id=job['id'],
            questions='[문항 1] 직접 한 일', answers=[dict(number=1, question='직접 한 일', text=body)])

    def reviewed(self):
        """A small, valid two-question writing/review/save journey, without AI calls."""
        job = self.job()
        quotes = ['안내 문서를 작성했다.', '문의 유형을 분류했다.']
        document_text = f'합성 활동 기록의 배경.\n{quotes[0]}\nUNCITED-ORIGINAL-TAIL'
        document = self.store.create('career_documents', title='합성 활동 원문', text=document_text,
            sha256=hashlib.sha256(document_text.encode('utf-8')).hexdigest(), scope='shared', status='active')
        # "personal" here describes whose claim it is, not private storage scope.
        self.career.source_classify(self.request_id(), document['id'], 'personal', 'user_claim',
            '합성 지원자', quotes[0], '본인의 행동을 기록한 합성 자료다.')
        memories = [self.store.save_memory(dict(kind='experience', scope='shared', content=quote)) for quote in quotes]
        private = self.store.create('career_documents', title='별도 개인 보관 원문',
            text='PRIVATE-ORIGINAL-MUST-NOT-LEAK', scope='personal', status='active')
        private_memory = self.store.save_memory(dict(kind='experience', scope='personal', content='PRIVATE-MEMORY-MUST-NOT-LEAK'))
        context = self.career.context(job_id=job['id'])
        refs = [dict(evidence_id=next(eid for eid, ev in context['evidence_catalog'].items()
                    if ev.get('document_id') == document['id']), quote=quotes[0]),
                dict(evidence_id=next(eid for eid, ev in context['evidence_catalog'].items()
                    if ev.get('memory_id') == memories[1]['id']), quote=quotes[1])]
        questions = [dict(number=1, question='직접 한 일'), dict(number=2, question='다른 행동')]
        answers = [dict(question, text=quote) for question, quote in zip(questions, quotes)]
        spec = dict(questions=[dict(number=q['number'], requirements=['본인 행동'], intent='본인 행동 확인',
            frame='행동과 근거', key_message='기록에 있는 직접 행동', episodes=[dict(
                experience_id=(next(e['id'] for e in context['experience_catalog']['items'] if memory['id'] in e['claim_ids'])
                               if q['number'] == 2 else ''),
                episode=quote, reason='문항이 묻는 본인 행동이다.', evidence_refs=[ref])], gaps=[])
            for q, memory, quote, ref in zip(questions, memories, quotes, refs)])
        writer = Writing(self.store, self.career)
        plan = writer.call_plan(action='record', request_id=self.request_id(), context_id=context['context_id'],
            questions=questions, spec=spec)['writing_plan_id']
        prepared = writer.call_review(action='prepare', request_id=self.request_id(), writing_plan_id=plan, answers=answers)
        checks = (
            ('question_fit', 'pass', '문항이 묻는 본인 행동을 적었다.'),
            ('judgment_action', 'pass', '작성 또는 분류라는 구체적인 행동이 있다.'),
            ('role_boundary', 'pass', '본인에게 연결된 행동만 사용했다.'),
            ('result_scope', 'pass', '원문에 없는 수치나 결과를 보태지 않았다.'),
            ('company_role_fit', 'not_applicable', '이 문항은 회사 지원동기를 묻지 않는다.'),
            ('episode_distinction', 'pass', '문서 작성과 문의 분류를 구분했다.'),
            ('korean_clarity', 'pass', '짧은 문장으로 본인 행동을 설명했다.'),
            ('source_scope', 'pass', '공유로 허용된 원문만 선택했다.'),
        )
        report = dict(claims=[dict(number=a['number'], quote=a['text'], refs=[ref], support='supported',
                reason='선택한 원문 인용과 일치하는 합성 진술이다.') for a, ref in zip(answers, refs)],
            coverage=[dict(number=a['number'], requirements=[dict(requirement='본인 행동', status='covered',
                quote=a['text'], reason='직접 행동이 답변에 있다.')]) for a in answers], issues=[],
            quality_checks=[dict(number=a['number'], checks=[dict(criterion=criterion, status=status,
                quote=a['text'] if status == 'pass' else '', reason=reason) for criterion, status, reason in checks]) for a in answers])
        review = writer.call_review(action='record', request_id=self.request_id(), review_id=prepared['review_id'],
            writing_plan_id=plan, answers=answers, review=report)['content_review_id']
        receipt = self.career.application_save(request_id=self.request_id(), job_id=job['id'], answers=answers,
            questions='[문항 1] 직접 한 일\n[문항 2] 다른 행동', context_id=context['context_id'],
            writing_plan_id=plan, content_review_id=review)
        return dict(receipt, job=job, document=document, memories=memories, refs=refs, context=context,
                    private_document=private, private_memory=private_memory)

    def versions_path(self, aid, vid=None):
        return f'/api/applications/{aid}/versions' + (f'/{vid}' if vid else '')

    def evidence_path(self, fixture, index=0, question=None, aid=None, eid=None):
        return f"/api/applications/{aid or fixture['application_id']}/evidence/{eid or fixture['refs'][index]['evidence_id']}?" + urlencode(
            {'question': index + 1 if question is None else question})

    def assert_blocked(self, path, *secrets):
        code, body = self.request('GET', path)
        self.assertIn(code, (400, 403, 404, 409), (path, code, body))
        self.assertIsInstance(body.get('error'), str)
        for secret in secrets:
            self.assertNotIn(secret, json.dumps(body, ensure_ascii=False))
        return code

    def test_version_list_is_metadata_only_and_scoped_to_application(self):
        first = self.draft()
        aid = first['application_id']
        submitted = self.career.submitted_version(aid, self.request_id())
        other = self.draft(body='OTHER-APPLICATION-FULL-TEXT')
        code, result = self.request('GET', self.versions_path(aid))
        self.assertEqual(code, 200)
        self.assertEqual({v['id'] for v in result['versions']}, {first['version_id'], submitted['id']})
        self.assertNotIn(other['version_id'], {v['id'] for v in result['versions']})
        for version in result['versions']:
            self.assertIn(version['kind'], ('draft', 'submitted'))
            self.assertIsInstance(version['version_number'], int)
            self.assertFalse({'markdown', 'answers', 'text', 'evidence_refs', 'writing_quality_by_question'} & version.keys())
        encoded = json.dumps(result, ensure_ascii=False)
        self.assertNotIn('처음 보존한 답변', encoded)
        self.assertNotIn('OTHER-APPLICATION-FULL-TEXT', encoded)

    def test_selected_versions_return_exact_historical_body_and_answers(self):
        first = self.draft()
        aid = first['application_id']
        submitted = self.career.submitted_version(aid, self.request_id())
        originals = [copy.deepcopy(self.store.get('application_versions', vid)) for vid in (first['version_id'], submitted['id'])]
        self.career.application_save(request_id=self.request_id(), job_id=self.store.get('applications', aid)['job_id'],
            application_id=aid, revision=first['revision'], answers=[dict(number=1, question='직접 한 일', text='현재 수정된 다른 답변')])
        for original in originals:
            with self.subTest(kind=original['kind']):
                code, body = self.request('GET', self.versions_path(aid, original['id']))
                self.assertEqual(code, 200)
                self.assertEqual(body['id'], original['id'])
                self.assertEqual(body['application_id'], aid)
                self.assertEqual(body['markdown'], original['markdown'])
                self.assertEqual(body['answers'], original['answers'])
                self.assertIn('처음 보존한 답변\r\n두 번째 줄  <원문 그대로>', body['markdown'])
                self.assertNotIn('현재 수정된 다른 답변', body['markdown'])

    def test_version_from_another_application_is_not_readable(self):
        first, other = self.draft(), self.draft(body='OTHER-APPLICATION-PRIVATE-BODY')
        self.assertEqual(self.assert_blocked(self.versions_path(first['application_id'], other['version_id']),
            'OTHER-APPLICATION-PRIVATE-BODY'), 404)

    def test_hidden_application_blocks_version_list_and_selected_version(self):
        saved = self.draft()
        self.assertEqual(self.request('POST', f"/api/applications/{saved['application_id']}/hide", {})[0], 200)
        for path in (self.versions_path(saved['application_id']), self.versions_path(saved['application_id'], saved['version_id'])):
            with self.subTest(path=path):
                self.assertEqual(self.assert_blocked(path, '처음 보존한 답변'), 404)

    def test_missing_application_or_version_returns_not_found(self):
        saved = self.draft()
        missing = 'f' * 32
        for path in (self.versions_path(missing), self.versions_path(missing, saved['version_id']),
                     self.versions_path(saved['application_id'], missing)):
            with self.subTest(path=path):
                self.assertEqual(self.assert_blocked(path, '처음 보존한 답변'), 404)

    def test_bound_document_and_memory_evidence_return_only_selected_quotes(self):
        f = self.reviewed()
        for index, source_type, identifier in ((0, 'user_document', 'document_id'), (1, 'memory', 'memory_id')):
            with self.subTest(source=source_type):
                code, body = self.request('GET', self.evidence_path(f, index))
                self.assertEqual(code, 200, body)
                self.assertEqual(body['evidence_id'], f['refs'][index]['evidence_id'])
                self.assertEqual(body['quotes'], [f['refs'][index]['quote']])
                self.assertEqual(body['source_type'], source_type)
                self.assertEqual(body[identifier], f['document']['id'] if index == 0 else f['memories'][1]['id'])
                encoded = json.dumps(body, ensure_ascii=False)
                for unselected in ('UNCITED-ORIGINAL-TAIL', 'PRIVATE-ORIGINAL-MUST-NOT-LEAK', 'PRIVATE-MEMORY-MUST-NOT-LEAK'):
                    self.assertNotIn(unselected, encoded)

    def test_evidence_must_belong_to_the_requested_question_and_application(self):
        f = self.reviewed()
        other = self.draft()
        for path in (self.evidence_path(f, question=2), self.evidence_path(f, question=99),
                     self.evidence_path(f, question=''), self.evidence_path(f, eid='missing-evidence'),
                     self.evidence_path(f, aid=other['application_id']), self.evidence_path(f, aid='f' * 32)):
            with self.subTest(path=path):
                self.assertEqual(self.assert_blocked(path, f['refs'][0]['quote']), 404)

    def test_hidden_application_blocks_evidence(self):
        f = self.reviewed()
        self.assertEqual(self.request('GET', self.evidence_path(f))[0], 200)
        self.assertEqual(self.request('POST', f"/api/applications/{f['application_id']}/hide", {})[0], 200)
        self.assertEqual(self.assert_blocked(self.evidence_path(f), f['refs'][0]['quote']), 404)

    def test_current_document_permission_and_status_are_rechecked(self):
        for change in ({'scope': 'personal'}, {'status': 'archived'}):
            with self.subTest(change=change):
                f = self.reviewed()
                self.assertEqual(self.request('GET', self.evidence_path(f))[0], 200)
                self.store.update('career_documents', f['document']['id'], **change)
                self.assert_blocked(self.evidence_path(f), f['refs'][0]['quote'], 'UNCITED-ORIGINAL-TAIL')

    def test_current_memory_permission_and_content_are_rechecked(self):
        for change in ({'scope': 'personal'}, {'status': 'archived'}, {'content': '문의 유형을 분류했다. 이후 정정한 맥락'}):
            with self.subTest(change=change):
                f = self.reviewed()
                self.assertEqual(self.request('GET', self.evidence_path(f, 1))[0], 200)
                self.store.update('memories', f['memories'][1]['id'], **change)
                self.assert_blocked(self.evidence_path(f, 1), f['refs'][1]['quote'])

    def test_full_document_change_is_rechecked_even_if_selected_quote_is_unchanged(self):
        f = self.reviewed()
        self.assertEqual(self.request('GET', self.evidence_path(f))[0], 200)
        changed = f['document']['text'].replace('UNCITED-ORIGINAL-TAIL', 'CHANGED-UNCITED-TAIL')
        self.assertIn(f['refs'][0]['quote'], changed)
        self.store.update('career_documents', f['document']['id'], text=changed)
        self.assert_blocked(self.evidence_path(f), f['refs'][0]['quote'])

    def test_personal_originals_never_become_accessible_by_guessing_their_ids(self):
        f = self.reviewed()
        self.assertFalse(any(ev.get('document_id') == f['private_document']['id'] or
            ev.get('memory_id') == f['private_memory']['id'] for ev in f['context']['evidence_catalog'].values()))
        for identifier in (f['private_document']['id'], f['private_memory']['id']):
            self.assertEqual(self.assert_blocked(self.evidence_path(f, eid=identifier),
                'PRIVATE-ORIGINAL-MUST-NOT-LEAK', 'PRIVATE-MEMORY-MUST-NOT-LEAK'), 404)

    def test_application_use_revocation_blocks_previously_allowed_evidence(self):
        f = self.reviewed()
        self.assertEqual(self.request('GET', self.evidence_path(f, 1))[0], 200)
        catalog = ExperienceCatalog(self.store)
        item = next(row for row in catalog.list()['items'] if f['memories'][1]['id'] in catalog.detail(row['id'])['item']['claim_ids'])
        catalog.mutate('update', catalog.list()['revision'], self.request_id(), id=item['id'], changes={'use_for_applications': False})
        self.assert_blocked(self.evidence_path(f, 1), f['refs'][1]['quote'])

    def test_unrelated_additions_and_importance_changes_do_not_revoke_selected_evidence(self):
        f = self.reviewed()
        self.store.save_memory(dict(kind='experience', scope='shared', content='관계없는 별도 활동을 기록했다.'))
        self.store.create('career_documents', text='선택하지 않은 다른 원문', scope='shared', status='active')
        catalog = ExperienceCatalog(self.store)
        catalog.migrate()
        item = next(row for row in catalog.list()['items'] if f['memories'][1]['id'] in catalog.detail(row['id'])['item']['claim_ids'])
        catalog.mutate('update', catalog.list()['revision'], self.request_id(), id=item['id'], changes={'importance': 5})
        for index in (0, 1):
            code, body = self.request('GET', self.evidence_path(f, index))
            self.assertEqual(code, 200, body)
            self.assertEqual(body['quotes'], [f['refs'][index]['quote']])

    def test_reads_leave_application_and_frozen_versions_and_output_files_unchanged(self):
        f = self.reviewed()
        submitted = self.career.submitted_version(f['application_id'], self.request_id())
        before = self.store.snapshot(('applications', 'application_versions'))
        paths = [Path(f['path']), Path(submitted['path'])]
        files = {path: path.read_bytes() for path in paths}
        for _ in range(2):
            for path in (self.versions_path(f['application_id']), self.versions_path(f['application_id'], f['version_id']),
                         self.versions_path(f['application_id'], submitted['id']), self.evidence_path(f), self.evidence_path(f, 1)):
                self.assertEqual(self.request('GET', path)[0], 200, path)
            self.assert_blocked(self.evidence_path(f, question=99))
        self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertEqual({path: path.read_bytes() for path in paths}, files)
        # Even a newly revoked original cannot rewrite historical drafts/submissions during a read.
        self.store.update('career_documents', f['document']['id'], scope='personal')
        self.assert_blocked(self.evidence_path(f), f['refs'][0]['quote'])
        self.assertEqual(self.store.snapshot(tuple(before)), before)
        self.assertEqual({path: path.read_bytes() for path in paths}, files)


if __name__ == '__main__':
    unittest.main()
