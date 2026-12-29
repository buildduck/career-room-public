"""Preserve old originals and historical forms while allowing progressive drafts.

All records, review reports and output files are synthetic and isolated.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from backups import export_backup, restore_data
from forms import parse_questions
from store import Store
from workspace import call_tool
import test_reader_review_audit as reader_fixtures
import test_writing_flow as flow_fixtures


class ApplicationPreservingDraftTests(unittest.TestCase):
    def fixture(self, kind=reader_fixtures.ReaderReviewAuditTests):
        f = kind()
        f.setUp()
        self.addCleanup(f.doCleanups)
        return f

    def legacy(self, f):
        original = '  예전에 쓴 자유 형식 초안입니다.\r\n\r\n경험과 판단을 아직 문항별로 나누지 않았습니다.😀  '
        app = f.store.create('applications', job_id=f.job['id'], company=f.job['company'],
            title=f.job['title'], status='done', revision=0, questions=f.questions, markdown=original,
            analysis='사용자가 수정한 작성 메모', pipeline='applied')
        return app, original

    def test_legacy_original_is_versioned_exactly_before_partial_append_edit_and_replay(self):
        f = self.fixture()
        app, original = self.legacy(f)
        settings = f.store.create('settings', value='사용자 지정 설정')
        untouched = f.store.snapshot(('memories', 'career_documents'))
        ctx = f.api.context(application_id=app['id'])
        args = dict(request_id='preserve-legacy-two', job_id=f.job['id'], application_id=app['id'],
                    revision=0, context_id=ctx['context_id'], answers=f.answers[1:])
        first = call_tool(f.store, 'career_application_save', args)
        preserved = f.store.get('application_versions', first['preserved_draft_version_id'])
        self.assertEqual(preserved['kind'], 'draft')
        self.assertEqual(preserved['revision'], 0)
        self.assertIsNone(preserved['confirmed_at'])
        self.assertEqual(preserved['markdown'], original)
        self.assertEqual(preserved['sha256'], hashlib.sha256(original.encode()).hexdigest())
        self.assertEqual(preserved['answers'][0]['text'], original)
        self.assertTrue(preserved['answers'][0]['is_full_document'])
        self.assertEqual(Path(first['preserved_draft_path']).read_bytes(), original.encode())
        self.assertEqual([a['number'] for a in first['answers']], [2])
        self.assertEqual([q['number'] for q in first['missing_questions']], [1])
        self.assertFalse(first['writing_quality']['ready_to_use'])
        versions = f.store.snapshot(('application_versions',))
        replay = call_tool(f.store, 'career_application_save', args)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['preserved_draft_version_id'], preserved['id'])
        self.assertEqual(f.store.snapshot(('application_versions',)), versions)
        current = f.store.get('applications', app['id'])
        second = f.api.application_save(request_id='preserve-add-one', job_id=f.job['id'],
            application_id=app['id'], revision=current['revision'], answers=f.answers[:1])
        changed = dict(f.answers[1], text='담당자와 안내 문구를 다시 확인했습니다.😀')
        # Deliberately opaque body: storage must preserve exact Unicode, not rewrite it.
        third = f.api.application_save(request_id='preserve-edit-two', job_id=f.job['id'],
            application_id=app['id'], revision=second['revision'], answers=[changed])
        self.assertEqual(third['answers'][0]['text'], f.answers[0]['text'])
        self.assertEqual(third['answers'][1]['text'], changed['text'])
        self.assertEqual(f.store.get('application_versions', preserved['id']), preserved)
        self.assertEqual(f.store.get('applications', app['id'])['analysis'], app['analysis'])
        self.assertEqual(f.store.get('applications', app['id'])['pipeline'], app['pipeline'])
        self.assertEqual(f.store.get('settings', settings['id']), settings)
        self.assertEqual(f.store.snapshot(tuple(untouched)), untouched)
        archive, _ = export_backup(f.store, 'synthetic-preserved-legacy')
        restored = Store(f.root / 'restored', recover=False)
        self.addCleanup(restored.close)
        restore_data(restored, archive)
        self.assertEqual(restored.get('application_versions', preserved['id']), preserved)
        self.assertEqual(restored.get('applications', app['id'])['answers'],
                         f.store.get('applications', app['id'])['answers'])
        self.assertEqual(restored.get('settings', settings['id']), settings)
        recovered = call_tool(restored, 'career_context', dict(application_id=app['id'], query='구버전 전체 초안'))
        reference = recovered['application']['preserved_draft']
        self.assertEqual(reference['version_id'], preserved['id'])
        evidence = reference['evidence_ids'][0]
        self.assertFalse(recovered['evidence_catalog'][evidence]['fact_usage'])
        chunk = call_tool(restored, 'career_evidence_chunk', dict(context_id=recovered['context_id'], evidence_id=evidence, chunk_index=0))
        self.assertEqual(chunk['text'], original)

    def test_original_preservation_failure_keeps_previous_application_and_versions(self):
        f = self.fixture()
        app, _ = self.legacy(f)
        before = f.store.snapshot(('applications', 'application_versions'))
        with patch.object(f.api, '_write', side_effect=OSError('synthetic disk failure')):
            with self.assertRaises(OSError):
                f.api.application_save(request_id='preserve-disk-fail', job_id=f.job['id'],
                    application_id=app['id'], revision=0, answers=f.answers[1:])
        self.assertEqual(f.store.snapshot(tuple(before)), before)

    def test_later_file_failure_rolls_back_preserved_version_and_can_retry(self):
        f = self.fixture()
        app, original = self.legacy(f)
        before = f.store.snapshot(('applications', 'application_versions'))
        args = dict(request_id='preserve-later-file-fail', job_id=f.job['id'],
                    application_id=app['id'], revision=0, answers=f.answers[1:])
        real_write = f.api._write
        def fail_new_draft(appid, label, body):
            if label.startswith('draft-'):
                raise OSError('synthetic new draft write failure')
            return real_write(appid, label, body)
        with patch.object(f.api, '_write', side_effect=fail_new_draft), self.assertRaises(OSError):
            f.api.application_save(**args)
        self.assertEqual(f.store.snapshot(tuple(before)), before)
        saved = f.api.application_save(**args)
        self.assertEqual(len(f.store.list('application_versions')), 2)
        self.assertEqual(f.store.get('application_versions', saved['preserved_draft_version_id'])['markdown'], original)

    def test_existing_matching_version_is_not_duplicated(self):
        f = self.fixture()
        app, original = self.legacy(f)
        frozen = f.api.domain.freeze_version(app['id'], 'preserve-before-migration', kind='draft')
        receipt = f.api.application_save(request_id='preserve-existing-version', job_id=f.job['id'],
            application_id=app['id'], revision=0, answers=f.answers[1:])
        self.assertEqual(receipt['preserved_draft_version_id'], frozen['id'])
        originals = [v for v in f.store.list('application_versions') if v['markdown'] == original]
        self.assertEqual(len(originals), 1)
        self.assertEqual(originals[0], frozen)

    def test_restored_version_label_cannot_redirect_original_preservation(self):
        for kind in ('absolute', 'relative'):
            with self.subTest(kind=kind):
                f = self.fixture()
                app, original = self.legacy(f)
                frozen = f.api.domain.freeze_version(app['id'], 'preserve-restored-label', kind='draft')
                frozen['file_label'] = str(f.root / 'restored-file-path') if kind == 'absolute' else '../restored-neighbor-path'
                f.store.put('application_versions', frozen)
                saved = f.api.application_save(request_id='preserve-restored-label-save', job_id=f.job['id'],
                    application_id=app['id'], revision=0, answers=f.answers[1:])
                target = Path(saved['preserved_draft_path'])
                self.assertEqual(target.parent.name, app['id'])
                self.assertEqual(target.name, 'preserved-draft-' + hashlib.sha256(original.encode()).hexdigest()[:24] + '.md')
                self.assertEqual(target.read_bytes(), original.encode())
                self.assertFalse((target.parent / (frozen['file_label'] + '.md')).resolve().exists())
                self.assertEqual(saved['preserved_draft_version_id'], frozen['id'])
                self.assertEqual(f.store.get('application_versions', frozen['id']), frozen)

    def test_omitted_form_reuses_all_known_plan_questions_not_just_saved_answers(self):
        f = self.fixture(flow_fixtures.WritingFlowTests)
        # The submitted question title can contain a formatting-equivalent limit.
        f.questions[0]['question'] += ' (300자 이내)'
        f.answers[0]['question'] = f.questions[0]['question']
        ctx, plan, evidence = f.plan()
        selected = f.answers[:1]
        review = f.review(plan, evidence, selected)
        reader = f.reader(selected)
        saved = call_tool(f.store, 'career_application_save', dict(request_id='preserve-known-form',
            job_id=f.job['id'], answers=selected, context_id=ctx['context_id'], writing_plan_id=plan,
            content_review_id=review, reader_review_id=reader))
        self.assertEqual([q['number'] for q in saved['missing_questions']], [2])
        self.assertEqual(saved['writing_quality']['answered_status'], 'ready')
        self.assertFalse(saved['writing_quality']['ready_to_use'])
        app = f.store.get('applications', saved['application_id'])
        self.assertIn('협업과 결과', app['questions'])
        second = f.api.application_save(request_id='preserve-known-form-add', job_id=f.job['id'],
            application_id=app['id'], revision=app['revision'], answers=f.answers[1:])
        self.assertEqual(second['missing_questions'], [])
        self.assertEqual(second['answers'][0]['text'], selected[0]['text'])

    def test_legacy_replay_uses_historical_form_after_later_append_and_limit_change(self):
        f = self.fixture()
        args = dict(request_id='preserve-replay-first', job_id=f.job['id'], answers=copy.deepcopy(f.answers),
                    questions=f.questions)
        first = f.api.application_save(**args)
        version = f.store.get('application_versions', first['version_id'])
        for key in ('job_id', 'title', 'questions', 'writing_quality', 'writing_quality_by_question', 'writing_plan_id'):
            version.pop(key, None)
        f.store.put('application_versions', version)
        original = copy.deepcopy(version)
        f.api.application_save(request_id='preserve-replay-append', job_id=f.job['id'],
            application_id=first['application_id'], revision=first['revision'],
            answers=[dict(number=3, question='앞으로의 계획', text='확인한 역할부터 배우겠습니다.')],
            questions=f.questions.replace('500자', '5자') + '\n[문항 3] 앞으로의 계획 (500자 이내)')
        replay = f.api.application_save(**args)
        self.assertTrue(replay['replay'])
        self.assertEqual(replay['writing_quality']['missing_questions'], [])
        self.assertEqual([q['status'] for q in replay['writing_quality']['questions']],
                         [q['status'] for q in first['writing_quality']['questions']])
        self.assertEqual(f.store.get('application_versions', first['version_id']), original)
        self.assertEqual(Path(replay['path']).read_bytes(), Path(first['path']).read_bytes())

    def test_plan_fallback_keeps_minimum_and_space_excluded_byte_limits(self):
        f = self.fixture(flow_fixtures.WritingFlowTests)
        f.questions[0].update(minimum=20, limit=300, unit='bytes', without_spaces=True)
        ctx, plan, _ = f.plan()
        saved = f.api.application_save(request_id='preserve-typed-constraints', job_id=f.job['id'],
            answers=f.answers[:1], context_id=ctx['context_id'], writing_plan_id=plan)
        app = f.store.get('applications', saved['application_id'])
        parsed = parse_questions(app['questions'])
        self.assertEqual([q['number'] for q in parsed], [1, 2])
        self.assertEqual(parsed[0]['limit'], dict(value=300, minimum=20, unit='bytes', without_spaces=True))
        self.assertEqual(parsed[1]['limit'], dict(value=500, unit='chars', without_spaces=False))
        self.assertEqual([q['number'] for q in saved['missing_questions']], [2])
        self.assertFalse(saved['writing_quality']['ready_to_use'])


if __name__ == '__main__':
    unittest.main()
