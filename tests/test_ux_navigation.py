"""Real-browser navigation boundaries for the simplified library UI."""
import json
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from materials import Materials
from experience_catalog import ExperienceCatalog
from server import CareerApp, LocalServer

ROOT = Path(__file__).resolve().parents[1]

@unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER') == '1', 'opt-in browser fixture')
class UXNavigationTest(unittest.TestCase):
    def test_exact_source_paging_private_consent_and_preserved_profile_draft(self):
        with tempfile.TemporaryDirectory(prefix='career-ux-nav-') as temp:
            root=Path(temp)
            with patch.dict(os.environ,CODEX_HOME=str(root/'codex')):
                app=CareerApp(root/'data')
                docs=[]
                for i in range(43):
                    result=Materials(app.store).import_text(dict(text=f'[가상 원문 {i:02d}] 맡은 역할을 기록합니다.',title=f'찾기 자료 {i:02d}.md',scope='shared',request_id=f'nav-source-{i}'))
                    docs.append(result['document_ids'][0])
                private=Materials(app.store).import_text(dict(text='[가상 개인 보관] 확인 후 읽는 원문입니다.',title='개인 메모.md',scope='personal',request_id='nav-personal'))['document_ids'][0]
                personal_doc=app.store.get('career_documents',private)
                app.store.save_memory(dict(content=personal_doc['text'],kind='experience',scope='personal',origin='document',source_document_id=private,source_sha256=personal_doc['sha256'],source_text_sha256=hashlib.sha256(personal_doc['text'].encode()).hexdigest(),source_quote=personal_doc['text'],evidence=[dict(document_id=private,sha256=personal_doc['sha256'],text_sha256=hashlib.sha256(personal_doc['text'].encode()).hexdigest(),quote=personal_doc['text'])]))
                catalog=ExperienceCatalog(app.store);catalog.migrate()
                private_experience=catalog.list(include_personal=True)['items'][0]['id']
                public_experience=app.store.create('representative_experiences', title='가상 공개 프로젝트', scope='shared', status='active')
                public_claim=app.store.create('memories', content='가상 공개 프로젝트에서 화면을 설계했습니다.',
                    kind='experience', scope='shared', status='active')
                app.store.create('experience_links', claim_id=public_claim['id'], experience_id=public_experience['id'],
                    scope='shared', status='active')
                source=app.state()['materials']['documents'][28]['id']
                old_doc=app.store.get('career_documents',docs[0]);old_doc['status']='superseded';app.store.put('career_documents',old_doc)
                for aid,company in [('a'*32,'가상 회사 A'),('b'*32,'가상 회사 B')]:
                    app.store.put('applications',dict(id=aid,company=company,title='가상 직무',status='done',answers=[dict(number=1,question='역할을 설명해 주세요.',text='[가상] 맡은 일을 기록합니다.')],text='[가상] 맡은 일을 기록합니다.'))
                server=LocalServer(0,app);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    script=r'''
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});try{
const page=await browser.newPage({viewport:{width:1440,height:950}}),base=process.env.UX_NAV_BASE;page.setDefaultTimeout(8000);
const errors=[],reads=[];page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(r.url().endsWith('/api/materials/read'))reads.push(r.postDataJSON());});
await page.goto(base+'/#profile?tab=files&source='+process.env.UX_SOURCE);
await page.locator('#material-preview .material-document').waitFor({state:'visible'});
assert.equal(await page.locator('#materials-list details[open]').getAttribute('data-document-id'),process.env.UX_SOURCE);
// The reading surface is mounted before the async source response arrives.
// Wait for the requested content, not just its empty visible container.
await page.waitForFunction(()=>document.querySelector('#material-preview .material-document')?.textContent.includes('맡은 역할을 기록합니다.'));
assert((await page.locator('#material-preview').innerText()).includes('맡은 역할을 기록합니다.'));
// A URL flag is not consent to read personal material.
await page.goto(base+'/#profile?tab=files&source='+process.env.UX_PRIVATE+'&personal=1');
await page.getByRole('button',{name:'이 개인 보관 원문 열기',exact:true}).waitFor();
assert(!reads.some(r=>r.document_id===process.env.UX_PRIVATE));
await page.getByRole('button',{name:'이 개인 보관 원문 열기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('#material-preview .material-document')?.textContent.includes('확인 후 읽는 원문'));
assert(reads.some(r=>r.document_id===process.env.UX_PRIVATE&&r.include_personal===true));
// Neither the map nor a representative bookmark grants private scope.
const mapCalls=[];page.on('request',r=>{if(r.url().endsWith('/api/materials/map'))mapCalls.push(r.postDataJSON());});
const mapResponse=page.waitForResponse(r=>r.url().endsWith('/api/materials/map'));
await page.goto(base+'/#profile?tab=keywords&view=map&experience='+process.env.UX_PRIVATE_EXP+'&personal=1');
await page.locator('.experience-map').waitFor({state:'visible'});
await mapResponse;
assert(!mapCalls.some(r=>r.include_personal===true));
await page.locator('#map-back-link').click();
await page.locator('.experience-catalog-options > summary').click();await page.locator('#experience-catalog').getByLabel('개인 보관도 보기',{exact:true}).check();
await page.getByRole('button',{name:'[가상 개인 보관] 확인 후 읽는 원문입니다.',exact:true}).click();
await page.locator('.experience-source-reference blockquote').first().waitFor({state:'visible'});
await page.setViewportSize({width:390,height:844});
await page.locator('#experience-catalog .experience-source-open').click();
await page.locator('#material-preview .material-document').getByText(/확인 후 읽는 원문/).waitFor();
await page.locator('.materials-sidebar').waitFor({state:'hidden'});
const linkedTitle=page.locator('#material-preview .material-preview-title');
await page.waitForFunction(()=>document.activeElement?.id==='source-return-experience');
await linkedTitle.evaluate(node=>{ if (node.getBoundingClientRect().bottom>innerHeight) throw new Error('Linked original is below the fold'); });
await page.getByRole('link',{name:'← 경험으로 돌아가기',exact:true}).click();
await page.setViewportSize({width:1440,height:950});
assert(await page.locator('#experience-catalog').getByLabel('개인 보관도 보기',{exact:true}).isChecked());
await page.locator('.experience-catalog-detail').getByText('[가상 개인 보관] 확인 후 읽는 원문입니다.',{exact:true}).first().waitFor({state:'visible'});
await page.locator('#library-map-link').click();
await page.locator('.map-inspector').getByRole('heading',{name:'[가상 개인 보관] 확인 후 읽는 원문입니다.',exact:true}).waitFor();
await page.getByText('지도 옵션',{exact:true}).click();
assert(await page.locator('#experience-map-options').getByLabel('개인 보관도 보기',{exact:true}).isChecked());
assert(mapCalls.some(r=>r.action==='focus'&&r.node_id==='experience:'+process.env.UX_PRIVATE_EXP&&r.include_personal===true));
await page.getByRole('searchbox',{name:'지도에서 경험·자료 찾기'}).fill('가상 공개 프로젝트');
await page.locator('.map-search-panel').getByRole('button',{name:/가상 공개 프로젝트/}).click();
await page.waitForFunction(id=>document.querySelector('#map-back-link').href.endsWith('experience='+id),process.env.UX_PUBLIC_EXP);
await page.locator('#map-back-link').click();
await page.locator('.experience-catalog-detail').getByRole('heading',{name:'가상 공개 프로젝트',exact:true}).waitFor();

await page.setViewportSize({width:390,height:844});
await page.locator('#library-map-link').click();
const openMapped=page.getByRole('button',{name:'경험 상세 열기',exact:true});
await openMapped.waitFor();
await openMapped.evaluate(node=>{const r=node.getBoundingClientRect(); if (r.top<0 || r.bottom>innerHeight) throw new Error('Mobile map action is offscreen');});
await openMapped.click();
await page.locator('.experience-catalog-detail').getByRole('heading',{name:'가상 공개 프로젝트',exact:true}).waitFor();
await page.waitForFunction(()=>document.activeElement?.classList.contains('experience-catalog-back'));
await page.goto(base+'/#profile?tab=files&source=missing&returnExperience='+process.env.UX_PUBLIC_EXP);
await page.getByRole('link',{name:'원문 자료 목록 열기',exact:true}).click();
await page.locator('.materials-sidebar').waitFor({state:'visible'});
await page.setViewportSize({width:1440,height:950});

await page.goto(base+'/#jobs?view=keywords');
await page.locator('#job-keywords-heading').waitFor();
await page.locator('#job-keywords-back').press('Enter');
await page.waitForFunction(()=>document.activeElement?.id==='job-keywords-entry');

// Older referenced sources stay readable without replacing the chosen source.
await page.goto(base+'/#profile?tab=files&source='+process.env.UX_OLD);
await page.locator('#material-preview .material-document').waitFor({state:'visible'});assert.equal(await page.locator('#materials-filter').inputValue(),'all');
assert.equal(await page.locator('#materials-list details[open]').getAttribute('data-document-id'),process.env.UX_OLD);
// Back restores the source browser's search/filter/page rather than silently selecting another source.
await page.goto(base+'/#profile?tab=files');await page.locator('#materials-filter').selectOption('active');
await page.locator('#materials-search').fill('찾기 자료');await page.locator('#materials-pages').getByRole('button',{name:'다음',exact:true}).click();
const selected=(await page.locator('#materials-list details').first().getAttribute('data-document-id'));
await page.locator('#materials-list details').first().locator(':scope > summary').click();
await page.getByRole('tab',{name:'기본 정보',exact:true}).click();await page.goBack();
assert.equal(await page.locator('#materials-search').inputValue(),'찾기 자료');assert.equal(await page.locator('#materials-filter').inputValue(),'active');
assert.equal(await page.locator('#materials-list details').first().getAttribute('data-document-id'),selected);
// Unsaved focused edits survive app navigation and register the existing close warning.
await page.getByRole('tab',{name:'기본 정보',exact:true}).click();await page.getByRole('button',{name:'기본 정보 수정',exact:true}).click();
await page.getByRole('dialog').getByLabel('이름',{exact:true}).fill('보존할 가상 초안');await page.getByRole('button',{name:'닫기',exact:true}).click();
assert(await page.evaluate(()=>{const e=new Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented;}));
await page.getByRole('tab',{name:'원문 자료',exact:true}).click();await page.getByRole('tab',{name:'기본 정보',exact:true}).click();await page.getByRole('button',{name:'기본 정보 수정',exact:true}).click();
assert.equal(await page.getByRole('dialog').getByLabel('이름',{exact:true}).inputValue(),'보존할 가상 초안');await page.getByRole('button',{name:'취소',exact:true}).click();
// A slow evidence result for A must not navigate away from the newly selected B.
let releaseEvidence,beginEvidence;const evidenceGate=new Promise(r=>releaseEvidence=r),evidenceStarted=new Promise(r=>beginEvidence=r);
await page.route('**/writing-quality',r=>r.fulfill({json:{writing_quality:{status:'ready'},writing_quality_by_question:{'1':{status:'ready',claims:[{quote:'가상 주장',support:'supported',refs:[{evidence_id:'ev-test',quote:'가상 인용'}]}]}}}}));
await page.route('**/evidence/ev-test?question=1',async r=>{beginEvidence();await evidenceGate;await r.fulfill({json:{evidence_id:'ev-test',document_id:process.env.UX_SOURCE,quotes:['가상 인용']}});});
await page.goto(base+'/#applications?application='+'a'.repeat(32)+'&question=1');
await page.locator('details[data-application-panel="writing-quality"] > summary').click();
await page.getByRole('button',{name:'원문 근거 읽기',exact:true}).click({noWaitAfter:true});await evidenceStarted;
await page.locator('#main-nav [data-view=applications]').click();
await page.locator('.application-list-link[data-application-preview="'+ 'b'.repeat(32)+'"]').click();await page.locator('.application-preview-question').click();
const lateResponse=page.waitForResponse(r=>r.url().includes('/evidence/ev-test'));releaseEvidence();await lateResponse;
await page.locator('#view-applications').evaluate(n=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
assert(page.url().includes('application='+'b'.repeat(32)));assert.equal(await page.getByRole('dialog').count(),0);
assert.deepEqual(errors,[]);console.log('Exact source beyond page 1, explicit private read, source back state and unsaved profile guard passed');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
'''
                    subprocess.run(['node','-e',script],cwd=ROOT,env=dict(os.environ,UX_NAV_BASE=f'http://127.0.0.1:{server.server_address[1]}',UX_SOURCE=source,UX_PRIVATE=private,UX_OLD=docs[0],UX_PRIVATE_EXP=private_experience,UX_PUBLIC_EXP=public_experience['id']),check=True,timeout=90)
                finally:
                    server.shutdown();thread.join();server.server_close();app.close()
