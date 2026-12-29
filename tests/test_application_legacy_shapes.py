"""Old application shapes remain editable without losing their exact originals."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from backups import PROFILE_FIELDS, export_backup, restore_data
from career import Career
from store import Store
from workspace import call_tool
import test_writing_flow as fixtures


class LegacyApplicationShapeTests(unittest.TestCase):
    def fixture(self):
        f = fixtures.WritingFlowTests()
        f.setUp()
        f.root = Path(f.tmp.name)
        self.addCleanup(f.doCleanups)
        return f

    def legacy(self, f, answers, body):
        return f.store.create('applications', job_id=f.job['id'], company=f.job['company'],
            title=f.job['title'], revision=0, status='done', questions=f.raw,
            answers=copy.deepcopy(answers), markdown=body,
            analysis='사용자가 직접 수정한 작성 메모', pipeline='applied')

    def test_restored_numbered_aliases_support_append_edit_replay_and_keep_originals(self):
        for title_field in ('question_text', 'title'):
            with self.subTest(title_field=title_field):
                f = self.fixture()
                text = '  사용자가 직접 고친 첫 답변입니다.\r\n\r\n판단과 행동을 보존합니다.😀  '
                old_answers = [dict(number=1, text=text, **{title_field: f.answers[0]['question']})]
                original = '## 문항 1. 기존 질문\r\n\r\n' + text
                app = self.legacy(f, old_answers, original)
                archive, _ = export_backup(f.store, 'legacy-synthetic')
                restored = Store(f.root / ('restored-' + title_field), recover=False)
                self.addCleanup(restored.close)
                restore_data(restored, archive)
                api = Career(restored)
                untouched = restored.snapshot(('memories', 'career_documents', 'representative_experiences',
                    'experience_links', 'experience_labels', 'settings', 'profile'))
                ctx = api.context(application_id=app['id'])
                args = dict(request_id='legacy-alias-add', job_id=f.job['id'], application_id=app['id'],
                    revision=0, answers=f.answers[1:], context_id=ctx['context_id'])
                receipt = api.application_save(**args)
                current = restored.get('applications', app['id'])
                self.assertEqual([a['number'] for a in current['answers']], [1, 2])
                self.assertEqual(current['answers'][0]['text'], text)
                self.assertEqual(current['analysis'], app['analysis'])
                self.assertEqual(current['pipeline'], app['pipeline'])
                frozen = copy.deepcopy(restored.get('application_versions', receipt['preserved_draft_version_id']))
                self.assertEqual(frozen['markdown'], original)
                self.assertEqual(frozen['answers'], old_answers)
                self.assertEqual(frozen['sha256'], hashlib.sha256(original.encode()).hexdigest())
                self.assertEqual(Path(receipt['preserved_draft_path']).read_bytes(), original.encode())
                before_versions = restored.snapshot(('application_versions',))
                self.assertTrue(api.application_save(**args)['replay'])
                self.assertEqual(restored.snapshot(('application_versions',)), before_versions)
                changed = dict(f.answers[1], text='  두 번째 문항만 수정했습니다.\r\n한글·줄바꿈 유지😀  ')
                updated = api.application_save(request_id='legacy-alias-edit', job_id=f.job['id'],
                    application_id=app['id'], revision=current['revision'], answers=[changed])
                self.assertEqual(updated['answers'][0]['text'], text)
                self.assertEqual(updated['answers'][1]['text'], changed['text'])
                self.assertEqual(restored.get('application_versions', frozen['id']), frozen)
                self.assertEqual(restored.snapshot(tuple(untouched)), untouched)

    def test_whole_document_placeholder_is_preserved_before_partial_save_and_later_add(self):
        f = self.fixture()
        original = '  문항을 나누기 전 작성한 원문입니다.\r\n\r\n사용자의 판단과 경험😀  '
        old_answers = [dict(number=None, title='전체 초안', question_text='',
                            text=original, is_full_document=True)]
        app = self.legacy(f, old_answers, original)
        ctx = f.api.context(application_id=app['id'])
        first = call_tool(f.store, 'career_application_save', dict(request_id='legacy-whole-first',
            job_id=f.job['id'], application_id=app['id'], revision=0, answers=f.answers[1:],
            context_id=ctx['context_id']))
        self.assertEqual([a['number'] for a in first['answers']], [2])
        self.assertEqual([q['number'] for q in first['missing_questions']], [1])
        frozen = copy.deepcopy(f.store.get('application_versions', first['preserved_draft_version_id']))
        self.assertEqual(frozen['answers'], old_answers)
        self.assertEqual(Path(first['preserved_draft_path']).read_bytes(), original.encode())
        second = f.api.application_save(request_id='legacy-whole-add', job_id=f.job['id'],
            application_id=app['id'], revision=first['revision'], answers=f.answers[:1])
        self.assertEqual(second['missing_questions'], [])
        self.assertEqual(second['answers'][1]['text'], f.answers[1]['text'])
        self.assertEqual(f.store.get('application_versions', frozen['id']), frozen)
        archive, _ = export_backup(f.store, 'legacy-whole-synthetic')
        restored = Store(f.root / 'restored-whole', recover=False)
        self.addCleanup(restored.close)
        restore_data(restored, archive)
        ctx = call_tool(restored, 'career_context', dict(application_id=app['id'], query='구버전 전체 초안'))
        evidence_id = ctx['application']['preserved_draft']['evidence_ids'][0]
        self.assertFalse(ctx['evidence_catalog'][evidence_id]['fact_usage'])
        part = call_tool(restored, 'career_evidence_chunk', dict(context_id=ctx['context_id'],
            evidence_id=evidence_id, chunk_index=0))
        self.assertEqual(part['text'], original)
        self.assertEqual(restored.get('application_versions', frozen['id']), frozen)

    def test_mixed_numbered_and_unassigned_legacy_text_is_not_discarded(self):
        f = self.fixture()
        loose = '문항이 아직 정해지지 않은 별도 사용자 메모입니다.😀'
        old_answers = [dict(number=None, title='전체 초안', text=loose, is_full_document=True),
            dict(number=1, question_text=f.answers[0]['question'], text=f.answers[0]['text'])]
        original = loose + '\n\n## 문항 1. 첫 질문\n\n' + f.answers[0]['text']
        app = self.legacy(f, old_answers, original)
        result = f.api.application_save(request_id='legacy-mixed-add', job_id=f.job['id'],
            application_id=app['id'], revision=0, answers=f.answers[1:])
        self.assertEqual([a['number'] for a in result['answers']], [1, 2])
        frozen = f.store.get('application_versions', result['preserved_draft_version_id'])
        self.assertEqual(frozen['answers'], old_answers)
        self.assertEqual(frozen['markdown'], original)
        self.assertEqual(result['answers'][0]['text'], f.answers[0]['text'])

    def test_write_failure_keeps_legacy_rows_and_allows_exact_retry(self):
        f = self.fixture()
        old_answers = [dict(number=1, title=f.answers[0]['question'], text=f.answers[0]['text'])]
        original = '사용자 원문\r\n' + f.answers[0]['text']
        app = self.legacy(f, old_answers, original)
        before = f.store.snapshot(('applications', 'application_versions', 'settings',
                                   'representative_experiences', 'memories'))
        args = dict(request_id='legacy-write-retry', job_id=f.job['id'],
            application_id=app['id'], revision=0, answers=f.answers[1:])
        write = f.api._write
        def fail_draft(app_id, label, body):
            if label.startswith('draft-'):
                raise OSError('synthetic disk failure')
            return write(app_id, label, body)
        with patch.object(f.api, '_write', side_effect=fail_draft), self.assertRaises(OSError):
            f.api.application_save(**args)
        self.assertEqual(f.store.snapshot(tuple(before)), before)
        self.assertEqual(f.store.list('career_inputs')[0]['payload']['answers'], f.answers[1:])
        result = f.api.application_save(**args)
        self.assertTrue(f.api.application_save(**args)['replay'])
        self.assertEqual(f.store.get('application_versions', result['preserved_draft_version_id'])['answers'], old_answers)

    def test_missing_markdown_preserves_whole_and_numbered_originals_before_edit(self):
        for body in ('', None, 'absent'):
            for number in (None, 1):
                with self.subTest(markdown=body, number=number):
                    f = self.fixture()
                    original = '  Markdown 없이 남아 있던 사용자 원문입니다.\r\n\r\n판단과 행동😀  '
                    old_answers = [dict(number=number, title='구버전 답변', text=original,
                                        is_full_document=number is None)]
                    app = self.legacy(f, old_answers, body)
                    if body == 'absent':
                        app.pop('markdown')
                        f.store.put('applications', app)
                    incoming = dict(f.answers[0], text='편집한 새 답변입니다.')
                    saved = f.api.application_save(request_id='missing-markdown-edit',
                        job_id=f.job['id'], application_id=app['id'], revision=0, answers=[incoming])
                    preserved = f.store.get('application_versions', saved['preserved_draft_version_id'])
                    self.assertEqual(preserved['answers'], old_answers)
                    self.assertEqual(preserved['legacy_original_markdown'], app.get('markdown', ''))
                    self.assertTrue(preserved['legacy_markdown_reconstructed'])
                    self.assertIn(original, Path(saved['preserved_draft_path']).read_bytes().decode('utf-8'))
                    archive, _ = export_backup(f.store, 'missing-markdown-synthetic')
                    restored = Store(f.root / 'restored-missing-markdown', recover=False)
                    self.addCleanup(restored.close)
                    restore_data(restored, archive)
                    self.assertEqual(restored.get('application_versions', preserved['id']), preserved)
                    ctx = Career(restored).context(application_id=app['id'])
                    refs = [ev for ev in ctx['evidence_catalog'].values()
                            if ev.get('version_id') == preserved['id']]
                    self.assertTrue(any(original in (ev.get('text') or '') for ev in refs))
                    self.assertTrue(all(ev['fact_usage'] is False for ev in refs))

    def test_same_markdown_with_different_legacy_answers_requires_a_new_snapshot(self):
        f = self.fixture()
        original = '예전 파일에는 같은 문장이 남아 있습니다.'
        old_answers = [dict(number=None, title='전체 초안', text=original, is_full_document=True)]
        app = self.legacy(f, old_answers, original)
        frozen = copy.deepcopy(f.api.domain.freeze_version(app['id'], 'same-markdown-old', kind='draft'))
        loose = '  파일에는 없고 답변 기록에만 추가한 사용자 메모입니다.\r\n😀  '
        app['answers'].append(dict(number=None, title='추가 메모', text=loose, is_full_document=True))
        f.store.put('applications', app)
        current_originals = copy.deepcopy(app['answers'])
        saved = f.api.application_save(request_id='same-markdown-edit', job_id=f.job['id'],
            application_id=app['id'], revision=0, answers=f.answers[:1])
        self.assertNotEqual(saved['preserved_draft_version_id'], frozen['id'])
        preserved = f.store.get('application_versions', saved['preserved_draft_version_id'])
        self.assertEqual(preserved['markdown'], original)
        self.assertEqual(preserved['answers'], current_originals)
        self.assertEqual(f.store.get('application_versions', frozen['id']), frozen)
        ctx = f.api.context(application_id=app['id'])
        refs = [ev for ev in ctx['evidence_catalog'].values() if ev.get('version_id') == preserved['id']]
        self.assertTrue(any(loose in (ev.get('text') or '') for ev in refs))
        self.assertTrue(all(ev['fact_usage'] is False for ev in refs))

    def test_legacy_to_partial_review_reuse_add_and_edit_journey_preserves_user_state(self):
        f = self.fixture()
        old_answers = [dict(number=1, question_text=f.answers[0]['question'], text=f.answers[0]['text'])]
        original = '## 문항 1. ' + f.answers[0]['question'] + '\r\n\r\n' + f.answers[0]['text']
        app = self.legacy(f, old_answers, original)
        user_state = f.store.snapshot(('memories', 'career_documents', 'representative_experiences',
            'experience_links', 'experience_labels', 'profile'))
        # MCP observation is device-local runtime state, excluded from backups.
        # The user's own settings must remain byte-for-byte unchanged.
        user_settings = copy.deepcopy(f.store.get('settings', 'user-custom-style'))
        ctx, plan, evidence = f.plan('legacy-journey-plan', application_id=app['id'])
        review = f.review(plan, evidence, f.answers, 'legacy-journey-review')
        reader = f.reader(f.answers, 'legacy-journey-reader')
        first_args = dict(request_id='legacy-journey-first', job_id=f.job['id'],
            application_id=app['id'], revision=0, answers=f.answers[:1], context_id=ctx['context_id'],
            writing_plan_id=plan, content_review_id=review, reader_review_id=reader)
        first = f.api.application_save(**first_args)
        preserved = copy.deepcopy(f.store.get('application_versions', first['preserved_draft_version_id']))
        self.assertTrue(f.api.application_save(**first_args)['replay'])
        first_bytes = Path(first['path']).read_bytes()
        third = dict(number=3, question='앞으로의 계획을 설명하세요.', text='확인한 업무부터 배우고 맡은 안내를 점검하겠습니다.')
        f.raw += '\n[문항 3] ' + third['question'] + ' (500자 이내)'
        appended = f.api.application_save(request_id='legacy-journey-third', job_id=f.job['id'],
            application_id=app['id'], revision=first['revision'], answers=[third], questions=f.raw)
        reused = f.api.application_save(request_id='legacy-journey-reuse', job_id=f.job['id'],
            application_id=app['id'], revision=appended['revision'], answers=f.answers[:1],
            context_id=ctx['context_id'], writing_plan_id=plan, content_review_id=review,
            reader_review_id=reader)
        self.assertEqual([a['number'] for a in reused['answers']], [1, 3])
        self.assertEqual([q['number'] for q in reused['missing_questions']], [2])
        self.assertEqual(reused['writing_quality_by_question']['1']['status'], 'ready')
        questions = f.questions
        f.questions = questions[1:]
        ctx2, plan2, evidence2 = f.plan('legacy-journey-plan-two', application_id=app['id'])
        review2 = f.review(plan2, evidence2, f.answers[1:], 'legacy-journey-review-two')
        reader2 = f.reader(f.answers[1:], 'legacy-journey-reader-two')
        f.questions = questions
        filled = f.api.application_save(request_id='legacy-journey-fill', job_id=f.job['id'],
            application_id=app['id'], revision=reused['revision'], answers=f.answers[1:], questions=f.raw,
            context_id=ctx2['context_id'], writing_plan_id=plan2, content_review_id=review2, reader_review_id=reader2)
        self.assertEqual(filled['missing_questions'], [])
        self.assertEqual(filled['writing_quality_by_question']['1']['status'], 'ready')
        submitted = f.api.submitted_version(app['id'], 'legacy-journey-submitted')
        frozen = copy.deepcopy(f.store.get('application_versions', submitted['id']))
        changed = dict(f.answers[0], text=f.answers[0]['text'].replace('맡았습니다.', '담당했습니다.'))
        edited = f.api.application_save(request_id='legacy-journey-edit', job_id=f.job['id'],
            application_id=app['id'], revision=filled['revision'], answers=[changed])
        self.assertEqual(edited['answers'][1]['text'], f.answers[1]['text'])
        self.assertEqual(edited['answers'][2]['text'], third['text'])
        self.assertEqual(edited['writing_quality_by_question']['2']['status'], 'ready')
        self.assertEqual(f.store.get('application_versions', frozen['id']), frozen)
        self.assertEqual(f.store.get('application_versions', preserved['id']), preserved)
        self.assertEqual(Path(first['path']).read_bytes(), first_bytes)
        self.assertEqual(f.store.snapshot(tuple(user_state)), user_state)
        self.assertEqual(f.store.get('settings', 'user-custom-style'), user_settings)
        archive, _ = export_backup(f.store, 'legacy-journey-synthetic')
        restored = Store(f.root / 'restored-journey', recover=False)
        self.addCleanup(restored.close)
        restore_data(restored, archive)
        self.assertEqual(restored.get('applications', app['id'])['answers'],
                         f.store.get('applications', app['id'])['answers'])
        self.assertEqual(restored.get('application_versions', frozen['id']), frozen)
        self.assertEqual(restored.get('application_versions', preserved['id']), preserved)
        # Restore creates a new local profile revision and may reorder records.
        # Compare user content, keeping runtime revision metadata separate.
        self.assertEqual({kind: {row['id']: row for row in rows}
                          for kind, rows in restored.snapshot(tuple(user_state)).items() if kind != 'profile'},
                         {kind: {row['id']: row for row in rows} for kind, rows in user_state.items() if kind != 'profile'})
        self.assertEqual({key: restored.profile().get(key) for key in PROFILE_FIELDS},
                         {key: f.store.profile().get(key) for key in PROFILE_FIELDS})
        self.assertEqual(restored.get('settings', 'user-custom-style'), user_settings)


if __name__ == '__main__':
    unittest.main()
