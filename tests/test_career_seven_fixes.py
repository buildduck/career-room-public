"""Progressive native writing with synthetic sources/reviewer reports only.

No real model, server or user data is used. Reports exercise storage contracts,
not the actual quality of an AI author's Korean prose.
"""
import copy
import hashlib
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

import test_writing_flow as flow_fixtures
from backups import export_backup, restore_data
from career import Career
from experience_catalog import ExperienceCatalog
from forms import check_answer, parse_questions, strip_length_annotations
from interviews import ConflictError
from store import Store
from writing import Writing


class CareerSevenFixesTests(unittest.TestCase):
    def fixture(self):
        f = flow_fixtures.WritingFlowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        return f

    def reviewed(self, f):
        ctx, plan, eid = f.plan()
        saved = f.save('seven-initial', ctx, plan, f.review(plan, eid, f.answers),
                       reader_review_id=f.reader(f.answers))
        return saved

    def test_unrelated_additions_display_name_and_importance_keep_reviews_and_save(self):
        for change in ('document', 'memory', 'name', 'importance'):
            with self.subTest(change=change):
                f = self.fixture()
                first = self.reviewed(f)
                submitted = f.api.submitted_version(first['application_id'], 'seven-submit')
                frozen = copy.deepcopy(f.store.get('application_versions', submitted['id']))
                original = Path(first['path']).read_bytes()
                ctx, plan, eid = f.plan('seven-edit-plan', first['application_id'])
                answers = [dict(f.answers[0], text=f.answers[0]['text'].replace('맡았습니다.', '담당했습니다.'))]
                review = f.review(plan, eid, answers, 'seven-edit-review')
                reader = f.reader(answers, 'seven-edit-reader')
                if change == 'document':
                    f.store.create('career_documents', title='별도 봉사 기록', text='이번 답변과 무관한 신규 기록입니다.', scope='shared', status='active')
                elif change == 'memory':
                    f.store.save_memory(dict(content='별도 봉사 안내문을 읽었습니다.', kind='fact', scope='shared'))
                elif change == 'name':
                    f.store.save_profile(dict(name='직접 바꾼 표시 이름'))
                else:
                    catalog = ExperienceCatalog(f.store)
                    item = catalog.list()['items'][0]
                    catalog.mutate('update', catalog.list()['revision'], 'seven-user-priority',
                                   id=item['id'], changes={'importance': 4})
                source_state = f.store.snapshot(('career_documents', 'memories', 'representative_experiences', 'experience_links', 'experience_labels'))
                profile = copy.deepcopy(f.store.profile())
                setting = copy.deepcopy(f.store.get('settings', 'user-custom-style'))
                self.assertTrue(Writing(f.store, f.api).summary(f.store.get('applications', first['application_id']))['ready_to_use'])
                args = dict(application_id=first['application_id'], revision=first['revision'], reader_review_id=reader)
                saved = f.save('seven-edit', ctx, plan, review, answers, **args)
                self.assertTrue(saved['writing_quality']['ready_to_use'])
                self.assertEqual(saved['answers'][1]['text'], f.answers[1]['text'])
                self.assertEqual(f.store.snapshot(tuple(source_state)), source_state)
                self.assertEqual(f.store.profile(), profile)
                self.assertEqual(f.store.get('settings', 'user-custom-style'), setting)
                self.assertEqual(f.store.get('application_versions', submitted['id']), frozen)
                self.assertEqual(Path(first['path']).read_bytes(), original)
                self.assertTrue(f.save('seven-edit', ctx, plan, review, answers, **args)['replay'])

    def test_selected_original_corrections_scope_and_writing_role_still_reject(self):
        for change in ('source_text', 'source_scope', 'memory_correction', 'role'):
            with self.subTest(change=change):
                f = self.fixture()
                ctx, plan, eid = f.plan()
                review = f.review(plan, eid, f.answers)
                if change == 'source_text':
                    f.store.update('career_documents', f.document['id'], text=f.source + ' 실제 원문의 추가 정정입니다.')
                elif change == 'source_scope':
                    f.store.update('career_documents', f.document['id'], scope='personal')
                elif change == 'memory_correction':
                    memory = next(m for m in f.store.active_memories(True) if m['content'] == f.source)
                    f.store.save_memory(dict(content='예약 저장 순서를 수정하지 않고 재현만 했습니다.', kind='experience', scope='shared', supersedes=memory['id']))
                else:
                    f.store.save_profile(dict(role='새로 지정한 다른 직무'))
                rid = 'seven-source-change-' + change
                with self.assertRaises((ConflictError, ValueError)):
                    f.save(rid, ctx, plan, review)
                self.assertEqual(f.store.list('applications'), [])
                pending = f.store.get('career_inputs', hashlib.sha256(rid.encode()).hexdigest()[:32])
                self.assertEqual(pending['payload']['answers'], f.answers)
                self.assertEqual(pending['status'], 'pending')

    def normal_three_questions(self, f):
        q3 = dict(number=3, question='프로젝트에서 확인한 한계를 설명하세요.', limit=400, unit='with_spaces')
        f.questions.append(q3)
        f.answers.append(dict(number=3, question=q3['question'], text='실제 출시와 성능 수치는 확인하지 않았습니다.'))
        f.raw = '자기소개서\n' + '\n'.join(f"{q['number']}. {q['question']} ({q['limit']}자 이내)" for q in f.questions)

    def test_scoped_child_limits_match_native_save_summary_and_plain_draft_stays_saveable(self):
        for total in (True, False):
            for kind in ('compliant', 'child_overflow', 'unstructured'):
                with self.subTest(total=total, kind=kind):
                    f = self.fixture()
                    f.raw = ('자기소개서\n1. 협업 경험' + (' (1000자 이내)' if total else '') +
                             '\n  1) 당시 상황 (200자 이내)\n  2) 본인 행동 (500자 이내)\n'
                             '2. 협업과 결과를 설명하세요. (500자 이내)')
                    parsed = parse_questions(f.raw)[0]
                    question = strip_length_annotations(parsed['text'])
                    f.questions[0] = dict(number=1, question=question, **(dict(limit=1000, unit='with_spaces') if total else {}))
                    body = {'compliant': '상황: 4인 팀으로 공간 예약 서비스를 개발했습니다.\n행동: 중복 요청을 재현하고 예약 저장 순서를 수정했습니다.',
                            'child_overflow': '1) ' + '가' * 201 + '\n2) 합성 행동',
                            'unstructured': '중복 요청을 재현하고 예약 저장 순서를 수정했습니다.'}[kind]
                    f.answers[0] = dict(number=1, question=question, text=body)
                    ctx, plan, eid = f.plan()
                    review = f.review(plan, eid, f.answers)
                    saved = f.save('seven-child-' + kind, ctx, plan, review, reader_review_id=f.reader(f.answers))
                    expected = 'ready' if kind == 'compliant' else 'needs_confirmation'
                    self.assertEqual(saved['writing_quality']['questions'][0]['status'], expected)
                    self.assertEqual(Writing(f.store, f.api).summary(f.store.get('applications', saved['application_id']))['questions'][0]['status'], expected)
                    self.assertEqual(saved['answers'][0]['text'], body)
                    self.assertIn(body, Path(saved['path']).read_text(encoding='utf-8'))
                    self.assertEqual(saved['writing_quality']['ready_to_use'], kind == 'compliant')
                    checked = check_answer(body, parsed)
                    self.assertEqual(checked['state'], {'compliant': 'ok', 'child_overflow': 'over', 'unstructured': 'ambiguous'}[kind])
                    if kind != 'compliant':
                        issues = f.store.get('applications', saved['application_id'])['writing_quality_by_question']['1']['issues']
                        self.assertTrue(any(issue.get('sub_limits') == checked['sub_limits'] for issue in issues))

    def test_normal_form_save_first_then_add_edit_and_restore_one_application(self):
        f = self.fixture()
        self.normal_three_questions(f)
        preserved = f.store.snapshot(('career_documents', 'memories', 'representative_experiences', 'experience_links', 'experience_labels'))
        profile = copy.deepcopy(f.store.profile())
        setting = copy.deepcopy(f.store.get('settings', 'user-custom-style'))
        versions = []
        saved = None
        for number in (1, 2, 3):
            ctx, plan, eid = f.plan('seven-progress-plan-' + str(number), saved['application_id'] if saved else '')
            incoming = [f.answers[number - 1]]
            review = f.review(plan, eid, incoming, 'seven-progress-review-' + str(number))
            reader = f.reader(incoming, 'seven-progress-reader-' + str(number))
            extra = dict(application_id=saved['application_id'], revision=saved['revision']) if saved else {}
            saved = f.save('seven-progress-save-' + str(number), ctx, plan, review, incoming, reader_review_id=reader, **extra)
            versions.append((saved['version_id'], Path(saved['path']), Path(saved['path']).read_bytes()))
            self.assertEqual([a['number'] for a in saved['answers']], list(range(1, number + 1)))
            self.assertEqual([q['number'] for q in saved['missing_questions']], list(range(number + 1, 4)))
            self.assertEqual(saved['writing_quality']['ready_to_use'], number == 3)
            self.assertIn('```text\n' + incoming[0]['text'] + '\n```', saved['copy_ready_markdown'])
            for previous in f.answers[:number - 1]:
                self.assertNotIn(previous['text'], saved['copy_ready_markdown'])
            self.assertEqual(len(f.store.list('applications')), 1)
            self.assertEqual([q['status'] for q in saved['writing_quality']['questions']], ['ready'] * number)
        appid = saved['application_id']
        submitted = f.api.submitted_version(appid, 'seven-progress-submitted')
        frozen = copy.deepcopy(f.store.get('application_versions', submitted['id']))
        ctx, plan, eid = f.plan('seven-progress-edit-plan', appid)
        changed = [dict(f.answers[1], text='화면 담당자와 실패 상태를 정한 뒤 안내 문구를 함께 확인했습니다. 실제 출시와 성능 수치는 확인하지 않았습니다.')]
        review = f.review(plan, eid, changed, 'seven-progress-edit-review')
        reader = f.reader(changed, 'seven-progress-edit-reader')
        args = dict(application_id=appid, revision=saved['revision'], reader_review_id=reader)
        updated = f.save('seven-progress-edit', ctx, plan, review, changed, **args)
        self.assertTrue(updated['writing_quality']['ready_to_use'])
        self.assertEqual(updated['answers'][0]['text'], f.answers[0]['text'])
        self.assertEqual(updated['answers'][2]['text'], f.answers[2]['text'])
        self.assertEqual(updated['answers'][1]['text'], changed[0]['text'])
        self.assertEqual(updated['missing_questions'], [])
        self.assertEqual(Path(updated['path']).read_text(encoding='utf-8'), f.store.get('applications', appid)['markdown'])
        self.assertTrue(f.save('seven-progress-edit', ctx, plan, review, changed, **args)['replay'])
        with self.assertRaises(ConflictError):
            f.save('seven-progress-old-revision', ctx, plan, review, changed, **args)
        for _, path, body in versions:
            self.assertEqual(path.read_bytes(), body)
        self.assertEqual(f.store.get('application_versions', submitted['id']), frozen)
        self.assertEqual(f.store.snapshot(tuple(preserved)), preserved)
        self.assertEqual(f.store.profile(), profile)
        self.assertEqual(f.store.get('settings', 'user-custom-style'), setting)
        interview = f.api.interview_prepare(appid)
        self.assertEqual(interview['basis_type'], 'submitted')
        self.assertEqual(interview['basis_version_id'], submitted['id'])
        raw, _ = export_backup(f.store, 'synthetic-seven')
        restored = Store(Path(f.tmp.name) / 'restored-seven', recover=False)
        self.addCleanup(restored.close)
        restore_data(restored, raw)
        self.assertEqual(restored.get('applications', appid)['answers'], f.store.get('applications', appid)['answers'])
        self.assertEqual(restored.get('application_versions', submitted['id']), frozen)
        self.assertEqual(restored.get('settings', 'user-custom-style'), setting)
        self.assertTrue(Writing(restored, Career(restored)).summary(restored.get('applications', appid))['ready_to_use'])

    def test_later_question_without_repeating_form_is_appended_and_original_kept(self):
        f = self.fixture()
        first = f.api.application_save('seven-one', f.job['id'], f.answers[:1])
        original = Path(first['path']).read_bytes()
        second = f.api.application_save('seven-add', f.job['id'], f.answers[1:], application_id=first['application_id'], revision=first['revision'])
        self.assertEqual(second['application_id'], first['application_id'])
        self.assertEqual([a['text'] for a in second['answers']], [a['text'] for a in f.answers])
        self.assertEqual(Path(first['path']).read_bytes(), original)
        self.assertFalse(second['writing_quality']['ready_to_use'])

    def test_partial_draft_disk_failure_unknown_number_and_conflict_preserve_input(self):
        f = self.fixture()
        first = f.api.application_save('seven-raw-first', f.job['id'], f.answers[:1], questions=f.raw)
        original = Path(first['path']).read_bytes()
        unknown = [dict(f.answers[1], number=99)]
        with self.assertRaisesRegex(ValueError, '공고에 없는 문항'):
            f.api.application_save('seven-unknown', f.job['id'], unknown, application_id=first['application_id'], revision=1, questions=f.raw)
        with patch.object(Career, '_write', side_effect=OSError('synthetic disk full')):
            with self.assertRaises(OSError):
                f.api.application_save('seven-disk-add', f.job['id'], f.answers[1:], application_id=first['application_id'], revision=1, questions=f.raw)
        pending = f.store.get('career_inputs', hashlib.sha256(b'seven-disk-add').hexdigest()[:32])
        self.assertEqual(pending['payload']['answers'], f.answers[1:])
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(f.store.get('applications', first['application_id'])['answers'], f.answers[:1])
        self.assertEqual(Path(first['path']).read_bytes(), original)
        saved = f.api.application_save('seven-disk-add', f.job['id'], f.answers[1:], application_id=first['application_id'], revision=1, questions=f.raw)
        self.assertEqual(saved['revision'], 2)

    def test_concurrent_new_question_append_keeps_one_revision_and_loser_raw_input(self):
        f = self.fixture()
        self.normal_three_questions(f)
        first = f.api.application_save('seven-concurrent-first', f.job['id'], f.answers[:1], questions=f.raw)
        other = Store(f.store.directory, recover=False)
        self.addCleanup(other.close)
        gate = threading.Barrier(2)
        results, errors = [], []
        def run(store, index):
            try:
                gate.wait()
                Career(store).application_save('seven-concurrent-' + str(index), f.job['id'], [f.answers[index]], application_id=first['application_id'], revision=1, questions=f.raw)
                results.append('saved')
            except ConflictError:
                results.append('conflict')
            except BaseException as error:
                errors.append(error)
        threads = [threading.Thread(target=run, args=(store, index)) for store, index in ((f.store, 1), (other, 2))]
        for thread in threads: thread.start()
        for thread in threads: thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertCountEqual(results, ['saved', 'conflict'])
        app = f.store.get('applications', first['application_id'])
        self.assertEqual(app['revision'], 2)
        self.assertEqual(app['answers'][0], f.answers[0])
        self.assertEqual(len(app['answers']), 2)
        self.assertTrue(any(row['status'] == 'pending' for row in f.store.list('career_inputs')))
