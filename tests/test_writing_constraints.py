"""Explicit real-form bounds through the public skill tools; synthetic reviewer fixtures."""
import copy
import sys
import unittest
from pathlib import Path

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import test_writing_flow as fixtures
from writing import Writing, _questions


class WritingConstraintTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.WritingFlowTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def assert_bodies(self,result):
        self.assertEqual([{k:a[k] for k in ('number','question','text')} for a in result['answers']],self.f.answers)

    def configure(self, annotation, **fields):
        q=self.f.questions[0]
        q.pop('limit',None);q.pop('unit',None);q.update(fields)
        self.f.raw=f"[문항 1] {q['question']} ({annotation})\n[문항 2] {self.f.questions[1]['question']} (500자 이내)"

    def save(self):
        ctx,plan,eid=self.f.plan()
        review=self.f.review(plan,eid,self.f.answers)
        return self.f.save('bounded-save',ctx,plan,review,reader_review_id=self.f.reader(self.f.answers))

    def test_approximate_target_does_not_force_confirmation(self):
        # The real SMGI form says 600자 내외, not a mandatory 600-character cap.
        self.configure('600자 내외')
        result=self.save()
        self.assertTrue(result['writing_quality']['ready_to_use'])
        self.assert_bodies(result)

    def test_explicit_range_passes_and_keeps_exact_copy(self):
        self.configure('최소 20자, 최대 300자',minimum=20,limit=300,unit='with_spaces')
        result=self.save()
        self.assertTrue(result['writing_quality']['ready_to_use'])
        self.assert_bodies(result)
        self.assertIn('```text\n'+self.f.answers[0]['text']+'\n```',result['copy_ready_markdown'])

    def test_below_min_is_preserved_as_unready_without_auto_padding(self):
        self.configure('100~300자',minimum=100,limit=300,unit='with_spaces')
        result=self.save()
        self.assertFalse(result['writing_quality']['ready_to_use'])
        entry=result['writing_quality_by_question']['1']
        self.assertEqual(entry['status'],'needs_confirmation')
        self.assertTrue(any('최소' in i['reason'] for i in entry['issues']))
        self.assert_bodies(result)

    def test_minimum_only_has_no_fabricated_maximum(self):
        self.configure('최소 20자',minimum=20,unit='with_spaces')
        result=self.save()
        self.assertTrue(result['writing_quality']['ready_to_use'])
        plan=self.f.store.get('writing_plans',result['writing_quality']['writing_plan_id'])
        self.assertNotIn('limit',plan['questions'][0])

    def test_byte_limit_excludes_spaces_on_both_sides(self):
        used=len(''.join(self.f.answers[0]['text'].split()).encode('utf-8'))
        self.configure(f'최소 1바이트, 최대 {used}바이트, 공백 제외',minimum=1,limit=used,unit='bytes',without_spaces=True)
        result=self.save()
        self.assertTrue(result['writing_quality']['ready_to_use'])

    def test_small_explicit_maximum_not_silently_ignored(self):
        self.configure('최대 20자',limit=20,unit='with_spaces')
        result=self.save()
        self.assertFalse(result['writing_quality']['ready_to_use'])

    def test_ambiguous_raw_limits_keep_body_and_require_confirmation(self):
        self.configure('최소 300자, 최대 100자',limit=300,unit='with_spaces')
        result=self.save()
        self.assertFalse(result['writing_quality']['ready_to_use'])
        self.assert_bodies(result)

    def test_actual_minimum_cannot_be_omitted_from_plan_to_get_ready(self):
        self.configure('최소 100자, 최대 300자',limit=300,unit='with_spaces')
        result=self.save()
        self.assertFalse(result['writing_quality']['ready_to_use'])

    def test_new_minimum_invalidates_only_affected_question(self):
        self.configure('최소 20자, 최대 300자',minimum=20,limit=300,unit='with_spaces')
        first=self.save();appid=first['application_id']
        submitted=self.f.api.submitted_version(appid,'bounded-submitted')
        original=copy.deepcopy(self.f.store.get('application_versions',submitted['id']))
        raw=self.f.raw.replace('최소 20자','최소 120자')
        self.f.store.update('applications',appid,questions=raw)
        current=Writing(self.f.store,self.f.api).summary(self.f.store.get('applications',appid))
        states={q['number']:q['status'] for q in current['questions']}
        self.assertEqual(states,{1:'needs_confirmation',2:'ready'})
        self.assertFalse(current['ready_to_use'])
        self.assertEqual(self.f.store.get('application_versions',submitted['id']),original)

    def test_invalid_typed_bounds_are_rejected_not_swapped(self):
        for fields in [dict(minimum=300,limit=100),dict(minimum=True),dict(minimum=0),
                       dict(minimum=10,unit='with_spaces',without_spaces=True)]:
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                _questions([dict(number=1,question='확인한 역할',**fields)])


if __name__=='__main__':unittest.main()
