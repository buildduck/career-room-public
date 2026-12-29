"""Real HTTP + browser UX checks in an isolated synthetic workspace."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from server import CareerApp, LocalServer
from store import now

ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER')=='1','opt-in browser fixture')
class WorkspaceUXTest(unittest.TestCase):
    def test_mobile_job_to_saved_application_and_failed_status_retry(self):
        with tempfile.TemporaryDirectory(prefix='career-mobile-jobs-') as temporary:
            root = Path(temporary)
            home = root / 'codex'; home.mkdir()
            with patch.dict(os.environ, CODEX_HOME=str(home)):
                app = CareerApp(root / 'data')
                job = app.store.create('jobs', company='가상 도서관', title='서비스 기획자', location='서울', url='https://example.org/jobs/design')
                app.store.create('jobs', company='가상 북카페', title='콘텐츠 담당자', location='서울')
                answer = app.store.create('applications', job_id=job['id'], company=job['company'], title=job['title'],
                    status='done', pipeline='drafted', text='합성 자료를 바탕으로 정리한 답변입니다.',
                    answers=[dict(number=1, question='어떤 역할을 맡았나요?', text='합성 자료를 바탕으로 정리한 답변입니다.')])
                failed = app.store.create('applications', company='가상 작성 실패 회사', title='가상 직무', status='error', error='합성 작성 실패')
                server = LocalServer(0, app)
                thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
                try:
                    script = r'''
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
try {
  const base=process.env.CAREER_UX_BASE, aid=process.env.CAREER_UX_APP, jid=process.env.CAREER_UX_JOB;
  const mobileOptions={viewport:{width:390,height:844},hasTouch:true,isMobile:true};
  const context=await browser.newContext(mobileOptions);
  const page=await context.newPage();
  page.setDefaultTimeout(8000);const errors=[];page.on('pageerror',error=>errors.push(error.message));
  await page.context().grantPermissions(['clipboard-read','clipboard-write'],{origin:base});
  await page.goto(base+'/#home');
  await page.locator('#home-result-errors a').waitFor({state:'visible'});
  assert.equal(await page.locator('#home-results-count').innerText(),'1');
  assert.match(await page.locator('#home-result-errors').innerText(),/작성 실패/);
  assert.equal(await page.locator('#home-result-errors a').getAttribute('href'),'#applications?application='+process.env.CAREER_UX_FAILED);
  await page.locator('#nav-toggle').click();await page.locator('#main-nav a[data-view=jobs]').click();
  await page.locator('#jobs-saved-tab').click();
  await page.locator('#job-search').fill('도서관');
  const choice=page.getByRole('button',{name:/가상 도서관.*서비스 기획자/});
  assert.equal(await page.locator('.job-browser-choices button').count(),1);
  await choice.scrollIntoViewIfNeeded();
  await choice.tap();
  await page.waitForFunction(id=>location.hash==='#jobs?job='+id&&document.activeElement?.textContent==='서비스 기획자',jid);
  assert.equal(await page.locator('.job-browser-choices').isVisible(),false);
  const title=page.locator('.job-card:not([hidden]) h3');
  assert((await title.boundingBox()).y+30 < 844);
  await page.getByRole('button',{name:'Codex 작성 요청 복사',exact:true}).tap();
  const prompt=await page.evaluate(()=>navigator.clipboard.readText());
  for(const item of [jid,'가상 도서관','서비스 기획자','https://example.org/jobs/design']) assert(prompt.includes(item));
  await page.getByRole('link',{name:'작성한 지원서 열기',exact:true}).tap();
  const body=page.locator('.application-answer .answer-body');
  await body.waitFor({state:'visible'});
  assert.equal(await body.innerText(),'합성 자료를 바탕으로 정리한 답변입니다.');
  await page.goBack();await page.locator('.job-card:not([hidden]) h3').waitFor({state:'visible'});
  const openSaved=page.getByRole('link',{name:'작성한 지원서 열기',exact:true});
  await openSaved.focus();
  await page.goBack();
  await choice.evaluate(node=>node.addEventListener('click',()=>{window.jobSelectionScroll=scrollY;},{once:true}));
  await choice.tap();
  await page.waitForFunction(()=>document.activeElement?.textContent==='서비스 기획자');
  const beforeScroll=await page.evaluate(()=>window.jobSelectionScroll);
  await page.getByRole('link',{name:'← 보관한 공고로',exact:true}).tap();
  await page.waitForFunction(top=>location.hash==='#jobs?view=saved'&&Math.abs(scrollY-top)<=2,beforeScroll);
  assert.equal(await page.locator('#job-search').inputValue(),'도서관');
  assert.equal(await page.locator('.job-browser-choices button').count(),1);
  await page.waitForFunction(id=>document.activeElement?.dataset.jobId===id,jid);
  await choice.tap();await page.getByRole('link',{name:'작성한 지원서 열기',exact:true}).tap();
  await page.getByRole('button',{name:'제출본 · 관리',exact:true}).click();
  const status=page.getByRole('combobox',{name:'지원 진행 상태 · 직접 기록'});
  assert.equal(await status.inputValue(),'drafted');
  let attempts=0;
  const requestIds=[];
  await page.route('**/api/applications/'+aid+'/status',route=>{
    attempts++;
    requestIds.push(route.request().postDataJSON().request_id);
    return attempts===1?route.fulfill({status:503,json:{error:'합성 저장 오류'}}):route.continue();
  });
  await status.selectOption('applied');
  const failure=page.locator('.application-pipeline').getByRole('alert');
  await failure.waitFor({state:'visible'});
  assert.match(await failure.innerText(),/저장하지 못했어요/);
  assert.equal(await status.inputValue(),'drafted');
  const stored=async()=> (await page.request.get(base+'/api/state').then(r=>r.json())).applications.find(a=>a.id===aid);
  assert.equal((await stored()).pipeline,'drafted');
  await page.getByRole('button',{name:'상태 저장 다시 시도',exact:true}).tap();
  await page.waitForFunction(()=>document.querySelector('.application-pipeline select')?.value==='applied'&&!document.querySelector('.application-pipeline [role=alert]'));
  assert.equal((await stored()).pipeline,'applied');
  assert.equal((await stored()).answers[0].text,await body.innerText());
  assert.equal(attempts,2);
  assert.match(requestIds[0],/^[a-f0-9-]{36}$/);
  assert.equal(requestIds[0],requestIds[1]);
  // Replaying the HTTP write after a lost response must not record another event.
  const token=(await page.request.get(base+'/api/session').then(response=>response.json())).token;
  const replay=await page.request.post(base+'/api/applications/'+aid+'/status',{
    headers:{'X-Career-Token':token,Origin:base},data:{status:'applied',request_id:requestIds[0]}
  });
  assert.equal(replay.status(),200);
  await page.reload();await page.getByRole('button',{name:'제출본 · 관리',exact:true}).click();
  assert.equal(await status.inputValue(),'applied');
  const bookmark=await browser.newPage(mobileOptions);
  await bookmark.goto(base+'/#jobs?job='+jid);
  await bookmark.waitForFunction(()=>document.activeElement?.textContent==='서비스 기획자');
  assert.equal(await bookmark.locator('.job-browser-choices').isVisible(),false);
  await bookmark.close();
  assert.deepEqual(errors,[]);
  console.log('390px mobile bookmark, reselect heading focus, exact job prompt, saved answer, Back restoration, HTTP 503 rollback and idempotent retry passed');
} finally {await browser.close();}})().catch(error=>{console.error(error);process.exit(1);});
'''
                    env=dict(os.environ,CAREER_UX_BASE=f'http://127.0.0.1:{server.server_address[1]}',
                        CAREER_UX_APP=answer['id'],CAREER_UX_JOB=job['id'],CAREER_UX_FAILED=failed['id'])
                    subprocess.run(['node'],input=script,text=True,encoding='utf-8',cwd=ROOT,env=env,check=True,timeout=90)
                    persisted = app.store.get('applications',answer['id'])
                    self.assertEqual([entry['status'] for entry in persisted['pipeline_history']], ['applied'])
                finally:
                    server.shutdown();thread.join();server.server_close();app.close()

    def test_space_experience_tab_keeps_existing_memory_view(self):
        with tempfile.TemporaryDirectory(prefix='career-space-ux-') as temporary:
            root=Path(temporary); home=root/'codex'; home.mkdir()
            with patch.dict(os.environ,CODEX_HOME=str(home)):
                app=CareerApp(root/'data',product='space')
                app.store.create('memories',kind='experience',content='가상 공간의 기존 경험',status='active',scope='personal')
                server=LocalServer(0,app); thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
                try:
                    script=r'''
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
try {const page=await browser.newPage();await page.goto(process.env.CAREER_UX_BASE+'/#profile');
await page.getByRole('tab',{name:'정리한 경험',exact:true}).click();
await page.locator('#view-memory').waitFor({state:'visible'});assert(page.url().endsWith('#memory'));
assert((await page.locator('#memories-list').innerText()).includes('가상 공간의 기존 경험'));
await page.goto(process.env.CAREER_UX_BASE+'/#profile?tab=keywords');
await page.locator('#experience-catalog .experience-catalog-tools input[type="search"]').waitFor({state:'attached'});
assert.equal(await page.locator('#experience-list-search input').count(),0,'Space keeps its own catalog search field');
await page.goto(process.env.CAREER_UX_BASE+'/#profile?tab=experiences');
await page.locator('#view-memory').waitFor({state:'visible'});assert(page.url().endsWith('#memory'));
await page.locator('#memory-manual-fold > summary').click();
assert.equal(await page.locator('#memory-form').isVisible(),true);
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
'''
                    subprocess.run(['node','-e',script],cwd=ROOT,env=dict(os.environ,CAREER_UX_BASE=f'http://127.0.0.1:{server.server_address[1]}'),check=True,timeout=60)
                finally:
                    server.shutdown();thread.join();server.server_close();app.close()

    def test_real_save_routing_copy_and_responsive_workspace(self):
        with tempfile.TemporaryDirectory(prefix='career-ux-') as temporary:
            root=Path(temporary);home=root/'codex';home.mkdir()
            with patch.dict(os.environ,CODEX_HOME=str(home)):
                app=CareerApp(root/'data')
                app.store.put('settings',dict(id='codex_connection',status='observed',last_call_at='2026-10-14T00:01:00+00:00',tool='career_context'))
                aid='b'*32
                body='도서관 좌석 예약 서비스를 기획하며 사용자 인터뷰 질문을 정리했습니다.\n\n예약 흐름을 팀과 검토했습니다.'
                app.store.put('applications',dict(id=aid,company='가상 도서관 서비스',title='신입 서비스 기획자',status='done',text='## 문항 1\n'+body,answers=[dict(number=1,question='프로젝트에서 맡은 역할은?',text=body)],created_at=now(),updated_at=now()))
                server=LocalServer(0,app);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    script=r'''
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
try {const page=await browser.newPage({viewport:{width:1440,height:900}});page.setDefaultTimeout(8000);const errors=[];page.on('pageerror',e=>errors.push(e.message));
const base=process.env.CAREER_UX_BASE;
await page.context().grantPermissions(['clipboard-read','clipboard-write'],{origin:base});
await page.goto(base+'/#profile?tab=profile');await page.getByRole('button',{name:'기본 정보 수정',exact:true}).click();await page.getByRole('dialog').getByLabel('이름',{exact:true}).fill('저장하지 않은 가상 이름');await page.getByRole('button',{name:'닫기',exact:true}).click();
await page.getByRole('tab',{name:'원문 자료',exact:true}).click();
await page.getByRole('tab',{name:'기본 정보',exact:true}).click();await page.getByRole('button',{name:'기본 정보 수정',exact:true}).click();assert.equal(await page.getByRole('dialog').getByLabel('이름',{exact:true}).inputValue(),'저장하지 않은 가상 이름');await page.getByRole('button',{name:'취소',exact:true}).click();
await page.goto(base+'/#memory');await page.locator('#view-memory').waitFor({state:'visible'});assert(page.url().endsWith('#profile?tab=keywords&view=records'));
await page.locator('#memory-manual-fold > summary').click();await page.locator('#memory-form').waitFor({state:'visible'});
await page.getByRole('tab',{name:'원문 자료',exact:true}).click();await page.locator('.library-header [data-add-materials]').click();
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();
const raw='가상 개인 보관 경험입니다. 도서관 프로젝트에서 맡은 역할을 아직 확인 중입니다.';
await page.locator('#tutorial-text').fill(raw);await page.locator('input[name="tutorial-text-scope"][value=personal]').check();
await page.getByRole('button',{name:'이 내용 저장하기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.onboarding-saved')?.textContent.includes('개인 보관'));
const persisted=await page.request.get(base+'/api/state').then(r=>r.json());assert.equal(persisted.profile.resume,'');assert.equal(persisted.materials.counts.personal,1);assert.equal(persisted.materials.counts.shared,0);assert.equal(persisted.memories.length,0);
// Approved flow: selecting a company previews its questions before opening an answer.
const appId=process.env.CAREER_UX_APP,expected=process.env.CAREER_UX_ANSWER;
const savedApplication=persisted.applications.find(a=>a.id===appId);assert(savedApplication);
const applicationPosts=[];page.on('request',request=>{if(request.method()==='POST'&&new URL(request.url()).pathname.startsWith('/api/applications/'))applicationPosts.push(request.url());});
await page.goto(base+'/#applications');
const listEntry=page.locator('.application-list-link');await listEntry.waitFor({state:'visible'});assert.equal(await listEntry.count(),1);
assert.equal(await listEntry.getAttribute('href'),'#applications?application='+appId);
await listEntry.click();
assert.equal(new URL(page.url()).hash,'#applications');
assert.equal(await page.locator('.application-list-link[aria-current="true"]').getAttribute('data-application-preview'),appId);
const preview=page.locator('.application-preview');assert.equal(await preview.isVisible(),true);
assert.equal(await preview.locator('h2').innerText(),'가상 도서관 서비스');
const question=preview.locator('.application-preview-question');assert.equal(await question.count(),1);
assert.equal(await question.locator('.application-question-title').innerText(),'프로젝트에서 맡은 역할은?');
assert.equal(await question.getAttribute('href'),'#applications?application='+appId+'&question=1');
assert.equal(await page.locator('.answer-body').count(),0);
await question.click();
const answer=page.locator('.application-answer');await answer.waitFor({state:'visible'});
assert.equal(new URL(page.url()).hash,'#applications?application='+appId+'&question=1');
assert.equal(await answer.count(),1);assert.equal(await answer.locator('.answer-body').innerText(),expected);
assert.equal(await page.locator('.answer-jump-button[aria-current="true"]').count(),1);
await answer.getByRole('button',{name:'답변 본문 복사',exact:true}).click();
// The native Windows clipboard converts LF to CRLF. Preserve every character,
// space and paragraph; only the OS newline representation is equivalent.
const clipboard=await page.evaluate(()=>navigator.clipboard.readText());
assert.equal(clipboard.replace(/\r\n/g,'\n'),expected);
await answer.getByRole('button',{name:'이 문항 수정 요청 복사',exact:true}).click();const prompt=await page.evaluate(()=>navigator.clipboard.readText());assert(prompt.includes(appId));assert(prompt.includes('다른 문항'));assert(prompt.includes('수정할 문항: 1. 프로젝트에서 맡은 역할은?'));
assert.equal(await answer.locator('.answer-body').innerText(),expected);assert.equal(new URL(page.url()).hash,'#applications?application='+appId+'&question=1');
const afterCopy=await page.request.get(base+'/api/state').then(r=>r.json()),unchangedApplication=afterCopy.applications.find(a=>a.id===appId);
assert.deepEqual(unchangedApplication.answers,savedApplication.answers);assert.equal(unchangedApplication.text,savedApplication.text);assert.equal(unchangedApplication.status,savedApplication.status);assert.equal(unchangedApplication.latest_submitted_version_id,savedApplication.latest_submitted_version_id);assert.deepEqual(applicationPosts,[]);
const reviewStatus=page.locator('.application-warnings .application-writing-status');assert.equal(await reviewStatus.count(),1);
assert((await reviewStatus.innerText()).includes('미검토'));assert(!(await reviewStatus.innerText()).includes('모두 통과'));
for(const width of [1440,1024,390]){await page.setViewportSize({width,height:900});for(const hash of ['#home','#profile','#profile?tab=experiences','#profile?tab=profile','#applications?application='+process.env.CAREER_UX_APP,'#settings']){await page.goto(base+'/'+hash);await page.locator('#breadcrumb').waitFor();await page.waitForFunction(()=>document.querySelector('#connection-label')?.textContent.includes('자료 조회'));const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);assert(!overflow,`${width} ${hash} overflows`);}}
await page.goto(base+'/#profile');assert.equal(await page.locator('#main-nav').isVisible(),false);assert((await page.locator('.sidebar').boundingBox()).height<100);await page.locator('#nav-toggle').press('Enter');assert.equal(await page.locator('#main-nav').isVisible(),true);await page.locator('#main-nav a[data-view=applications]').click();await page.locator('#view-applications').waitFor({state:'visible'});await page.locator('#main-nav').waitFor({state:'hidden'});assert.equal(await page.locator('#main-nav').isVisible(),false);
await page.goto(base+'/#settings');await page.locator('.import-backup summary').click();await page.locator('#backup-import').focus();assert.equal(await page.evaluate(()=>document.activeElement.id),'backup-import');
assert.deepEqual(errors,[]);console.log('Real HTTP save, private scope, legacy routes, preserved editor, exact clipboard, responsive states, mobile menu and keyboard backup passed');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
'''
                    env=dict(os.environ,CAREER_UX_BASE=f'http://127.0.0.1:{server.server_address[1]}',CAREER_UX_APP=aid,CAREER_UX_ANSWER=body)
                    subprocess.run(['node','-e',script],cwd=ROOT,env=env,check=True,timeout=120)
                    docs=app.store.list('career_documents');self.assertEqual(len(docs),1);self.assertEqual(docs[0]['text'],'가상 개인 보관 경험입니다. 도서관 프로젝트에서 맡은 역할을 아직 확인 중입니다.');self.assertEqual(docs[0]['scope'],'personal')
                finally:
                    server.shutdown();thread.join();server.server_close();app.close()
