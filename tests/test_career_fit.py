"""Career criteria are facts/preferences, never inferred from project duration."""
from pathlib import Path
import json
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from store import Store
from career_fit import CareerFit, assess, signature, empty_requirements
from career_discovery import CareerDiscovery
from career_keywords import CareerKeywords
from interviews import ConflictError
from workspace import call_tool


class CareerFitTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'data',recover=False);self.addCleanup(self.store.close)
        self.fit=CareerFit(self.store)

    def save(self,key='save',**changes):
        values=dict(request_id=key,revision=0,career_level='entry',experience_months=0,role='서비스 기획',location='서울')
        return self.fit.save(**dict(values,**changes))

    def criteria(self,**kw):
        return dict(dict(career_level='entry',experience_months=0,role='서비스 기획',location='서울'),**kw)

    def requirement(self,**kw):
        values=dict(career=dict(track='any',min_months=None,quote='신입·경력 무관'),
            role=dict(fit='match',quote='서비스 기획'),location=dict(fit='match',quote='서울 강남구 근무'))
        return dict(values,**kw)

    def assess(self,requirements=None,criteria=None,text=None):
        req=requirements or self.requirement()
        return assess(criteria or self.criteria(),req,text if text is not None else '\n'.join(v['quote'] for v in req.values()))

    def test_common_location_only_preserves_derived_career_and_provenance(self):
        self.store.save_profile({'resume':'총 직무 경력 3년', 'role':'개발자'})
        before=self.fit.get()
        self.assertEqual(before['experience_months'],36)
        result=self.fit.save_common('location-only-derived',self.store.profile()['revision'],0,{'location':'부산'})
        self.assertEqual(result['preferences']['experience_months'],36)
        self.assertEqual(result['preferences']['career_source'],before['career_source'])
        self.fit.save_common('explicit-unknown',result['profile']['revision'],result['preferences']['revision'],{'career_level':'unknown'})
        self.assertEqual(self.fit.get()['career_source'],'직접 확인')
        self.assertIsNone(self.fit.get()['experience_months'])

    def test_missing_career_is_not_entry_and_project_school_registration_do_not_count(self):
        self.store.save_profile(dict(resume='대학 4년, 프로젝트 개발 3년, 사업자 등록 5년',role='서비스 기획',location='서울'))
        result=self.fit.get()
        self.assertEqual(result['career_level'],'unknown');self.assertIsNone(result['experience_months'])
        self.assertEqual(result['missing'],['실제 직무 경력'])

    def test_confirmation_requires_saved_preferences_even_with_explicit_profile(self):
        self.assertIs(self.fit.get()['confirmed'],False)
        self.store.save_profile(dict(status='신입',role='서비스 기획',location='서울'))
        inferred=self.fit.get()
        self.assertIs(inferred['confirmed'],False)
        self.assertEqual(inferred['experience_months'],0)
        saved=self.save()
        self.assertIs(saved['confirmed'],True)
        self.assertIs(self.fit.get()['confirmed'],True)
        # Existing saved rows have no confirmation field or migration requirement.
        self.assertNotIn('confirmed',self.store.get('settings','career_discovery_preferences'))

    def test_explicit_total_in_shared_source_can_prefill_but_private_and_practice_are_excluded(self):
        self.store.create('career_documents',text='총 직무 경력: 2년 6개월',scope='shared',status='active',doc_type='resume')
        self.store.create('career_documents',text='총 경력: 8년',scope='personal',status='active')
        self.store.create('career_documents',text='총 경력: 10년',scope='shared',status='active',source_type='ai_generated')
        r=self.fit.get();self.assertEqual(r['experience_months'],30);self.assertIn('자료에 명시',r['career_source'])
        self.assertNotIn('text',r);self.assertNotIn('총 직무 경력',json.dumps(r,ensure_ascii=False))

    def test_conflicting_totals_are_unknown_and_confirmed_unknown_stays_unknown(self):
        self.store.save_profile(dict(resume='총 경력: 2년\n총 경력: 4년'))
        r=self.fit.get();self.assertIsNone(r['experience_months']);self.assertIn('진술이 달라',r['career_source'])
        self.save(career_level='unknown',experience_months=None)
        self.store.save_profile(dict(resume='총 경력: 3년'))
        self.assertIsNone(self.fit.get()['experience_months'])
        self.assertIs(self.fit.get()['confirmed'],True)

    def test_save_replay_revision_conflict_and_invalid_values(self):
        first=self.save();replay=self.save();replay.pop('replay',None);self.assertEqual(first,replay)
        with self.assertRaises(ConflictError):self.save('conflict',role='다른 직무')
        for extra in (dict(experience_months=True),dict(experience_months=601),dict(experience_months=12),dict(career_level='unknown',experience_months=24),dict(role='a\nb')):
            with self.subTest(extra=extra),self.assertRaises(ValueError):self.save('invalid',**extra)
        self.assertEqual(self.fit.get()['revision'],1)

    def test_profile_edits_refresh_default_role_location_and_invalidate_saved_search(self):
        self.store.save_profile(dict(role='기획',location='서울'))
        self.save(role='서비스 기획');old=signature(self.store)
        self.store.save_profile(dict(role='교육 운영',location='대전'))
        self.assertNotEqual(old,signature(self.store));self.assertEqual(self.fit.get()['location'],'대전')
        self.assertEqual(self.fit.get()['role'],'교육 운영')

    def test_state_signature_does_not_load_source_text(self):
        with patch('career_keywords.CareerKeywords._sources',side_effect=AssertionError('poll reads source text')):
            self.assertEqual(len(signature(self.store)),64)

    def test_new_grad_and_24_or_36_months_required_are_mismatch(self):
        for years in (2,3):
            req=self.requirement(career=dict(track='experienced',min_months=0,quote=f'관련 직무 경력 {years}년 이상 필수'))
            r=self.assess(req);self.assertEqual(r['status'],'mismatch');self.assertIn('짧아요',r['reasons'][0])

    def test_total_experience_equal_minimum_and_entry_alternative(self):
        req=self.requirement(career=dict(track='experienced',min_months=24,quote='서비스 기획 경력 2년 이상'))
        self.assertEqual(self.assess(req,self.criteria(career_level='experienced',experience_months=24))['status'],'match')
        req=self.requirement(career=dict(track='entry_or_experienced',min_months=36,quote='신입 또는 경력 3년 이상'))
        self.assertEqual(self.assess(req)['status'],'match')

    def test_verified_unrestricted_career_accepts_common_label_separators(self):
        for quote in ('ㆍ경력 : 무관','경력:무관','경력：무관','경력 / 무관',
                      '경력\t:\t무관','경력　：　무관','경력무관','경력 무관',
                      '경력\n무관','경력: 제한 없음','경력/제한없음'):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='any',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],'match')

    def test_unrestricted_label_does_not_accept_negation_or_unrelated_labels(self):
        for quote in ('경력 : 미확인','경력 : 협의','경력 : 무관하지 않음',
                      '경력：무관 아님','경력/무관한 업무','경력 - 무관',
                      '학력 : 무관','성별 : 무관','경력 : 제한 있음','경력: 제한 없음 아님'):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='any',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],'check')

    def test_unrestricted_label_cannot_override_required_experience(self):
        for quote in ('경력 구분 무관\n관련 직무 경력 2년 이상 필수',
                      '경력 : 무관\n관련 직무 경력 2년 이상 필수',
                      '경력：무관 / 지원 자격: 경력 24개월 이상',
                      '경력/무관, 최소 경력 3년 이상',
                      '경력: 무관, 경력 3년 이상 우대, 관련 직무 경력 2년 이상 필수'):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='any',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],'mismatch')
                unknown=self.criteria(career_level='unknown',experience_months=None)
                self.assertEqual(self.assess(req,unknown)['status'],'check')

    def test_common_career_field_names_preserve_quote_proof_and_negation(self):
        for quote in ('경력 구분 무관','경력구분: 무관','경력 사항 ： 무관'):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='entry_or_experienced',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],'match')
                self.assertEqual(self.assess(req,text='경력 무관\n서비스 기획\n서울')['status'],'check')
        for quote in ('경력 구분 무관 아님','경력 사항 무관하지 않음','경력 구분 무관 (신입 불가)'):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='any',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],'check')

    def test_unrestricted_label_keeps_entry_exclusions_and_unknown_tracks(self):
        for quote in ('경력 : 무관 (신입 불가)','경력：무관 / 신입 제외',
                      '경력/무관; 신입 지원 불가','경력 : 무관, 신입 지원할 수 없음'):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='any',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],'check')
        for track in ('unknown','experienced'):
            with self.subTest(track=track):
                req=self.requirement(career=dict(track=track,min_months=0,quote='경력 : 무관'))
                self.assertEqual(self.assess(req)['status'],'check')

    def test_unrestricted_label_keeps_preferred_and_required_years_distinct(self):
        for quote,status in (('경력 : 무관, 관련 경력 3년 이상 우대','match'),
                             ('관련 경력 3년 이상 우대','check'),
                             ('관련 경력 3년 이상 필수','mismatch'),
                             ('경력 : 무관, 관련 경력 3년 이상 우대·필수','mismatch')):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='any',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],status)

    def test_unrestricted_label_still_requires_its_original_quote(self):
        req=self.requirement(career=dict(track='any',min_months=0,quote='ㆍ경력 : 무관'))
        for career_text in ('ㆍ경력 : 2년 이상 필수','ㆍ경력 무관','ㆍ경력/무관','경력 미확인',''):
            with self.subTest(career_text=career_text):
                text='\n'.join((career_text,req['role']['quote'],req['location']['quote']))
                result=self.assess(req,text=text)
                self.assertEqual(result['status'],'check')
                self.assertIn('필수 경력을 원문 인용으로 확인하지 못했어요.',result['unknowns'])

    def test_existing_english_no_experience_statements_stay_supported(self):
        for quote in ('No experience required','No prior experience required','required experience: none'):
            with self.subTest(quote=quote):
                req=self.requirement(career=dict(track='any',min_months=0,quote=quote))
                self.assertEqual(self.assess(req)['status'],'match')

    def test_unknown_career_not_imputed_and_unbacked_numbers_are_not_used(self):
        req=self.requirement(career=dict(track='experienced',min_months=24,quote='경력 2년 이상'))
        self.assertEqual(self.assess(req,self.criteria(career_level='unknown',experience_months=None))['status'],'check')
        req['career'].update(quote='경력자 우대',min_months=120)
        self.assertEqual(self.assess(req)['status'],'check')

    def test_unverified_quotes_cannot_establish_positive_match(self):
        self.assertEqual(self.assess(text='전혀 다른 페이지')['status'],'check')
        self.assertEqual(self.assess(empty_requirements())['status'],'check')

    def test_location_mismatch_and_hybrid_not_treated_as_fully_remote(self):
        req=self.requirement(location=dict(fit='match',quote='부산 근무'))
        self.assertEqual(self.assess(req)['status'],'mismatch')
        req=self.requirement(location=dict(fit='match',quote='주 2일 재택 근무'))
        self.assertEqual(self.assess(req,self.criteria(location='재택'))['status'],'check')
        req['location']['quote']='100% 원격 근무'
        self.assertEqual(self.assess(req,self.criteria(location='원격'))['status'],'match')

    def test_role_mismatch_and_unset_preferences_are_never_positive(self):
        req=self.requirement(role=dict(fit='mismatch',quote='데이터 엔지니어'))
        self.assertEqual(self.assess(req)['status'],'mismatch')
        self.assertEqual(self.assess(criteria=self.criteria(role='',location=''))['status'],'check')

    def test_seniority_range_entry_only_and_preferred_years_are_distinguished(self):
        req=self.requirement(career=dict(track='experienced',min_months=24,quote='관련 경력 2~3년'))
        self.assertEqual(self.assess(req,self.criteria(career_level='experienced',experience_months=24))['status'],'match')
        self.assertEqual(self.assess(req,self.criteria(career_level='experienced',experience_months=60))['status'],'mismatch')
        req['career']=dict(track='entry',min_months=None,quote='신입 채용')
        self.assertEqual(self.assess(req,self.criteria(career_level='experienced',experience_months=24))['status'],'mismatch')
        req['career']=dict(track='experienced',min_months=36,quote='경력 3년 이상 우대')
        self.assertEqual(self.assess(req)['status'],'check')

    def test_web_preferences_snapshot_and_stale_after_later_edit(self):
        from server import CareerApp
        app=CareerApp(Path(self.tmp.name)/'web-prefs');self.addCleanup(app.close)
        payload=dict(action='save_preferences',request_id='web',revision=0,career_level='entry',experience_months=None,role='기획',location='서울')
        code,saved=app.post('/api/career-discovery',payload);self.assertEqual(code,200)
        self.assertEqual(saved['experience_months'],0)
        CareerKeywords(app.store).save(0,[dict(term='기획',priority='high')],'kw')
        api=CareerDiscovery(app.store);plan=api.prepare('plan',1)
        app.post('/api/career-discovery',dict(payload,request_id='web2',revision=1,location='부산'))
        self.assertEqual(plan['criteria']['location'],'서울')
        self.assertEqual(api._row(plan['discovery_id'])['criteria']['location'],'서울')
        self.assertTrue(api.status(plan['discovery_id'])['stale'])

    def test_native_preferences_and_minimized_search_context_without_web(self):
        self.store.save_profile(dict(name='PRIVATE NAME',resume='PRIVATE RESUME',location='PRIVATE ADDRESS'))
        call_tool(self.store,'career_discover',dict(action='save_preferences',request_id='native-pref',revision=0,
            career_level='entry',experience_months=0,role='서비스 기획',location='서울 강남구 PRIVATE STREET 123'))
        self.assertEqual(call_tool(self.store,'career_discover',dict(action='preferences'))['experience_months'],0)
        CareerKeywords(self.store).save(0,[dict(term='교육',priority='high')],'kw')
        r=CareerDiscovery(self.store).prepare('prepare',1)
        c=r['search_context'];self.assertNotIn('PRIVATE',json.dumps(c));self.assertEqual(c['criteria']['location'],'서울')
        self.assertEqual(c['criteria']['experience_months'],0)

    def test_actual_required_conditions_override_model_order_and_staleness(self):
        from server import CareerApp
        app=CareerApp(Path(self.tmp.name)/'app');self.addCleanup(app.close)
        CareerFit(app.store).save('prefs',0,'entry',0,'서비스 기획','서울')
        CareerKeywords(app.store).save(0,[dict(term='기획',priority='high')],'kw')
        api=CareerDiscovery(app.store);did=api.prepare('p',1)['discovery_id']
        def job(title,req):return dict(company='테스트',title=title,location='서울',url='https://careers.example.org/'+title,
            deadline='',excerpt='서비스 기획과 고객 이용 흐름을 개선하는 담당 업무입니다.',availability='unknown',reason='기획 관련 업무',matched_terms=['기획'],cautions=[],requirements=req)
        bad=job('senior',self.requirement(career=dict(track='experienced',min_months=24,quote='경력 2년 이상')))
        good=job('entry',self.requirement())
        page='신입·경력 무관\n경력 2년 이상\n서비스 기획\n서울 강남구 근무'
        with patch('job_pages.check_candidate',return_value=dict(status='readable',text=page)):
            out=api.record(did,[bad,good],[],[])
        self.assertEqual(out['fit_counts'],dict(match=1,check=0,mismatch=1))
        self.assertEqual([j['title'] for j in app.state()['jobs']],['entry','senior'])
        self.assertFalse(api.status(did)['stale'])
        CareerFit(app.store).save('changed',1,'entry',0,'서비스 기획','부산')
        self.assertTrue(api.status(did)['stale']);self.assertTrue(app.state()['jobs'][0]['recommendation']['stale'])


class CommonProfileTests(unittest.TestCase):
    """Only temporary synthetic stores; never the running app's data folder."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'synthetic',recover=False); self.addCleanup(self.store.close)
        self.fit=CareerFit(self.store)

    def save(self,changes,request_id='common',**revisions):
        return self.fit.save_common(request_id,revisions.get('profile_revision',self.store.profile()['revision']),
                                   revisions.get('revision',self.fit.get()['revision']),changes)

    def rows(self):
        return self.store.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()

    def test_empty_request_is_idempotent_without_creating_either_ledger(self):
        first=self.save({})
        self.assertEqual(first['profile']['revision'],0); self.assertEqual(first['preferences']['revision'],0)
        self.assertFalse(first['preferences']['confirmed'])
        self.assertEqual(self.store.list('profile_revisions'),[])
        self.assertEqual(self.store.list('settings'),[])
        replay=self.save({}); self.assertTrue(replay.pop('replay')); self.assertEqual(first,replay)
        mutation=self.store.get('interview_mutations','common')
        self.assertIsNone(mutation['before']['preferences'])

    def test_name_work_and_exact_resume_change_only_profile(self):
        exact='  첫 줄😀\r\n\r\n**원문**\t<img src=x onerror=alert(1)>  \n'
        self.store.save_profile(dict(name='기존',role='기획',resume=exact,draining='교대',preferences='시간제'))
        self.fit.save('legacy',0,'experienced',12,'운영','부산')
        previous=self.store.get('settings','career_discovery_preferences')
        result=self.save(dict(name='새 이름',culture='자율'))
        self.assertEqual(result['profile']['resume'],exact)
        self.assertEqual(result['profile']['draining'],'교대')
        self.assertEqual(result['profile']['preferences'],'시간제')
        self.assertEqual(self.store.get('settings','career_discovery_preferences'),previous)
        result=self.save(dict(resume=exact+'\r\n  끝  '),'resume')
        self.assertEqual(result['profile']['resume'],exact+'\r\n  끝  ')
        self.assertEqual(self.store.get('profile_revisions','1')['resume'],exact)

    def test_settings_only_actual_career_does_not_change_profile_or_sources(self):
        self.store.save_profile(dict(status='졸업 예정',resume='총 경력: 2년'))
        source=self.store.create('career_documents',scope='shared',text='총 경력: 2년',status='active')
        before=self.store.profile(); versions=self.store.list('profile_revisions')
        result=self.save(dict(career_level='entry',experience_months=0))
        self.assertEqual(result['profile'],before); self.assertEqual(self.store.list('profile_revisions'),versions)
        self.assertEqual(self.store.get('career_documents',source['id']),source)
        self.assertEqual(result['preferences']['experience_months'],0)

    def test_derived_months_only_uses_effective_level_and_confirms_both_fields(self):
        original=self.store.save_profile(dict(resume='  총 경력: 3년\r\n',location='서울'))
        self.assertEqual(self.fit.get()['experience_months'],36)
        changes={'experience_months':48}
        result=self.save(changes)
        self.assertEqual(changes,{'experience_months':48})
        self.assertEqual(result['profile'],original)
        self.assertEqual(result['preferences']['career_level'],'experienced')
        self.assertEqual(result['preferences']['experience_months'],48)
        self.assertEqual(result['preferences']['career_source'],'직접 확인')
        row=self.store.get('settings','career_discovery_preferences')
        self.assertEqual((row['career_level'],row['experience_months']),('experienced',48))
        self.assertNotIn('location',row)
        self.assertIsNone(self.store.get('interview_mutations','common')['before']['preferences'])
        replay=self.save(changes,profile_revision=original['revision'],revision=0)
        self.assertTrue(replay['replay']);self.assertEqual(replay['preferences'],result['preferences'])

    def test_derived_months_only_after_location_save_keeps_existing_basis(self):
        self.store.save_profile(dict(resume='총 경력: 3년',role='작성 직무',location='서울'))
        self.save({'location':'부산'},'location')
        before=self.store.get('settings','career_discovery_preferences')
        self.assertNotIn('career_level',before)
        result=self.save({'experience_months':48},'months')
        row=self.store.get('settings','career_discovery_preferences')
        self.assertEqual((row['career_level'],row['experience_months']),('experienced',48))
        self.assertEqual(row['profile_basis'],before['profile_basis'])
        self.assertEqual(result['profile']['location'],'부산')
        self.assertEqual(result['preferences']['career_source'],'직접 확인')

    def test_level_only_confirms_effective_derived_months(self):
        original=self.store.save_profile(dict(resume='총 경력: 3년'))
        result=self.save({'career_level':'experienced'})
        row=self.store.get('settings','career_discovery_preferences')
        self.assertEqual((row['career_level'],row['experience_months']),('experienced',36))
        self.assertEqual(result['profile'],original)
        self.assertEqual(result['preferences']['career_source'],'직접 확인')

    def test_level_only_unknown_explicitly_clears_derived_months(self):
        original=self.store.save_profile(dict(resume='총 경력: 3년'))
        result=self.save({'career_level':'unknown'})
        row=self.store.get('settings','career_discovery_preferences')
        self.assertEqual((row['career_level'],row['experience_months']),('unknown',None))
        self.assertEqual(result['profile'],original)
        self.assertEqual(result['preferences']['career_source'],'직접 확인')
        self.assertIsNone(self.fit.get()['experience_months'])

    def test_level_only_entry_resets_derived_months_to_zero(self):
        original=self.store.save_profile(dict(resume='총 경력: 3년'))
        result=self.save({'career_level':'entry'})
        row=self.store.get('settings','career_discovery_preferences')
        self.assertEqual((row['career_level'],row['experience_months']),('entry',0))
        self.assertEqual(result['profile'],original)
        self.assertEqual(result['preferences']['career_source'],'직접 확인')

    def test_explicit_role_applies_to_both_and_after_profile_basis_only(self):
        self.store.save_profile(dict(role='작성 직무',location='서울',resume='원문'))
        self.fit.save('legacy',0,'entry',0,'추천 직무','부산')
        before=self.store.get('settings','career_discovery_preferences')
        result=self.save(dict(role='  교육 운영  '))
        after=self.store.get('settings','career_discovery_preferences')
        self.assertEqual(result['profile']['role'],'교육 운영'); self.assertEqual(result['preferences']['role'],'교육 운영')
        self.assertEqual(after['profile_basis']['role'],'교육 운영')
        self.assertEqual(after['profile_basis']['location'],before['profile_basis']['location'])
        self.assertEqual(result['profile']['location'],'서울'); self.assertEqual(result['preferences']['location'],'부산')
        self.assertEqual(self.store.get('interview_mutations','common')['before']['preferences'],before)

    def test_untouched_profile_followup_effective_semantics_and_legacy_absent_basis_survive(self):
        self.store.save_profile(dict(role='초기',location='서울'))
        self.fit.save('legacy',0,'entry',0,'추천','부산')
        self.store.save_profile(dict(location='대전'))
        result=self.save(dict(role='직접 수정'))
        self.assertEqual(result['preferences']['location'],'대전')
        row=self.store.get('settings','career_discovery_preferences')
        self.assertEqual(row['location'],'부산'); self.assertEqual(row['profile_basis']['location'],'서울')
        del row['profile_basis']; self.store.put('settings',row)
        self.save(dict(career_level='experienced',experience_months=24),'career')
        self.assertNotIn('profile_basis',self.store.get('settings','career_discovery_preferences'))
        self.assertEqual(self.fit.get()['location'],'부산')

    def test_explicit_blanks_clear_both_selected_fields_only(self):
        self.store.save_profile(dict(role='작성',location='서울',name='이름',resume=' 원문\n'))
        self.fit.save('legacy',0,'entry',0,'추천','부산')
        result=self.save(dict(location='',resume='',name=''))
        self.assertEqual(result['profile']['location'],''); self.assertEqual(result['preferences']['location'],'')
        self.assertEqual(result['profile']['role'],'작성'); self.assertEqual(result['preferences']['role'],'추천')
        self.assertEqual(result['profile']['resume'],''); self.assertEqual(result['profile']['name'],'')
        self.assertEqual(self.store.get('interview_mutations','common')['before']['profile']['resume'],' 원문\n')

    def test_untouched_legacy_long_strings_are_not_revalidated_or_trimmed(self):
        self.store.save_profile(dict(role='x'*300,location='  구형 지역  ',culture='  유지  '))
        self.save(dict(role='새 직무'))
        self.assertEqual(self.store.profile()['location'],'  구형 지역  ')
        self.assertEqual(self.fit.get()['location'],'  구형 지역  ')
        self.assertEqual(self.store.profile()['culture'],'  유지  ')

    def test_both_revision_checks_prevent_partial_writes_and_keep_draft_data_in_error(self):
        self.save(dict(name='첫 저장',role='기획'))
        before=self.rows()
        for revisions in (dict(profile_revision=0),dict(revision=0)):
            with self.subTest(revisions=revisions),self.assertRaises(ConflictError) as exc:
                self.save(dict(name='충돌',location='대구'),'conflict',**revisions)
            self.assertEqual(exc.exception.current_state['profile']['name'],'첫 저장')
            self.assertEqual(self.rows(),before)

    def test_exact_retry_after_other_writes_replays_original_receipt_and_id_conflicts(self):
        first=self.save(dict(name='처음',role='교육'),profile_revision=0,revision=0)
        self.save(dict(name='나중'),'other')
        replay=self.save(dict(name='처음',role='교육'),profile_revision=0,revision=0)
        self.assertTrue(replay.pop('replay')); self.assertEqual(replay,first)
        self.assertEqual(self.store.profile()['name'],'나중')
        with self.assertRaises(ConflictError): self.save(dict(name='다른 payload'))

    def test_limits_unknown_keys_types_and_career_inconsistency_are_atomic(self):
        before=self.rows()
        invalid=[{'extra':'x'},{'name':None},{'resume':'x'*200001},{'culture':'x'*10001},
                 {'role':'x'*201},{'location':'a\nb'},{'experience_months':True},
                 {'career_level':'experienced','experience_months':0},
                 {'career_level':'unknown','experience_months':12},
                 {'career_level':'entry','experience_months':13}]
        for i,changes in enumerate(invalid):
            with self.subTest(changes=list(changes)),self.assertRaises(ValueError): self.save(changes,str(i))
            self.assertEqual(self.rows(),before)
        for value in (-1,True,'0',None):
            with self.subTest(value=value),self.assertRaises(ValueError): self.save({},profile_revision=value)

    def test_profile_and_settings_and_history_rollback_if_receipt_fails(self):
        self.store.save_profile(dict(name='보존',resume=' 원문\r\n'))
        self.fit.save('legacy',0,'entry',0,'직무','서울')
        before=self.rows()
        with patch.object(self.fit.domain,'_record_mutation',side_effect=RuntimeError('synthetic disk failure')):
            with self.assertRaises(RuntimeError): self.save(dict(name='새 값',location='부산'))
        self.assertEqual(self.rows(),before)
        # The same ID remains available after the complete rollback.
        self.assertTrue(self.save(dict(name='새 값',location='부산'))['saved'])

    def test_profile_rollback_if_second_ledger_write_fails(self):
        before=self.rows(); original=self.fit.domain._put_raw
        def fail_settings(db,kind,row):
            if kind == 'settings': raise RuntimeError('synthetic settings write failed')
            return original(db,kind,row)
        with patch.object(self.fit.domain,'_put_raw',side_effect=fail_settings):
            with self.assertRaises(RuntimeError): self.save(dict(name='변경',role='새 직무'))
        self.assertEqual(self.rows(),before)

    def test_concurrent_writers_cannot_save_two_halves_or_reuse_one_revision(self):
        barrier=threading.Barrier(2); results=[]
        def writer(i):
            barrier.wait()
            try: results.append(self.fit.save_common(str(i),0,0,dict(name=str(i),location=str(i))))
            except ConflictError: results.append('conflict')
        threads=[threading.Thread(target=writer,args=(i,)) for i in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(timeout=5); self.assertFalse(thread.is_alive())
        self.assertEqual(results.count('conflict'),1)
        profile=self.store.profile(); self.assertEqual(profile['name'],self.fit.get()['location'])
        self.assertEqual(profile['revision'],1); self.assertEqual(self.fit.get()['revision'],1)
        self.assertEqual(len(self.store.list('interview_mutations')),1)

    def test_dispatch_and_command_share_strict_contract_and_keep_legacy_save(self):
        api=CareerDiscovery(self.store)
        first=api.command('save_common',request_id='common',profile_revision=0,revision=0,changes=dict(name='이름'))
        replay=api.call('save_common',request_id='common',profile_revision=0,revision=0,changes=dict(name='이름'))
        self.assertEqual(first['profile'],replay['profile']); self.assertTrue(replay['replay'])
        with self.assertRaises(ValueError): api.command('save_common',request_id='missing')
        legacy=api.call('save_preferences',request_id='legacy',revision=0,career_level='entry',experience_months=None,role='직무',location='서울')
        self.assertEqual(legacy['experience_months'],0)


if __name__=='__main__':unittest.main()
