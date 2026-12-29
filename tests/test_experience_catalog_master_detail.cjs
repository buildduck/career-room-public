// CAREER_CATALOG_COMPONENT_BROWSER=1 node --test tests/test_experience_catalog_master_detail.cjs
// Standalone component verification: all browser requests are fulfilled from static files.
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname,'..');

test('browser: compact master/detail, evidence navigation, independent editor and responsive layout',
  {skip:process.env.CAREER_CATALOG_COMPONENT_BROWSER !== '1'}, async () => {
    const {chromium} = require('playwright');
    const browser = await chromium.launch({channel:'chrome',headless:true});
    try {
      const context = await browser.newContext({viewport:{width:1536,height:1024},reducedMotion:'reduce',serviceWorkers:'block'});
      const page = await context.newPage(), errors = [], external = [];
      page.on('pageerror',error => errors.push(error.message));
      const styles = [...fs.readFileSync(path.join(root,'static/index.html'),'utf8').matchAll(/<link rel="stylesheet" href="([^"]+)"/g)].map(match => match[1]);
      await page.route('**/*',route => {
        const url = new URL(route.request().url());
        if (url.hostname !== 'catalog-component.test') {external.push(url.href); return route.abort();}
        if (url.pathname === '/') return route.fulfill({contentType:'text/html',body:`<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">${styles.map(href => `<link rel="stylesheet" href="${href}">`).join('')}</head><body data-product="career"><main style="margin:0 auto;padding:24px;max-width:1250px"><h1 style="margin-bottom:24px">내 자료</h1><div id="experience-catalog"></div></main></body></html>`});
        const file = path.resolve(root,'static','.'+url.pathname);
        if (file.startsWith(path.join(root,'static')+path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) return route.fulfill({body:fs.readFileSync(file),contentType:{'.css':'text/css','.webp':'image/webp','.woff2':'font/woff2'}[path.extname(file)] || 'application/octet-stream'});
        return route.fulfill({status:404,body:''});
      });
      await page.goto('https://catalog-component.test/');
      const palette = await page.evaluate(() => ['--blue','--ink','--muted'].map(name => getComputedStyle(document.documentElement).getPropertyValue(name)));
      await page.addScriptTag({content:fs.readFileSync(path.join(root,'static/experience-catalog.js'),'utf8')});
      await page.evaluate(() => {
        window.revision = 7; window.catalogCalls = []; window.evidenceCalls = []; window.mapCalls = []; window.selections = [];
        window.entries = Array.from({length:21},(_,i) => ({id:String(i),title:i === 0 ? '좌석 예약 서비스 개선' : `합성 경험 ${i}`,summary:'실제로 확인한 역할과 행동을 기록했어요.',scope:'shared',importance:i === 0 ? 4 : null,importance_source:i === 0 ? 'user' : 'default',use_for_applications:i !== 3,document_count:2,claim_count:3,review_count:0,labels:i === 0 ? [{term:'문제 해결',category:'strength'}] : []}));
        window.catalog = CareerExperienceCatalog.mount(document.querySelector('#experience-catalog'),{
          post:async (_,payload) => {
            catalogCalls.push(structuredClone(payload));
            if (payload.action === 'update') {Object.assign(entries.find(item => item.id === payload.id),payload.changes); return {revision:++window.revision};}
            if (payload.action === 'detail') {
              const entry=entries.find(item=>item.id===payload.id);
              if(!entry || entry.scope==='personal'&&!payload.include_personal) throw Object.assign(new Error('현재 범위 밖'),{status:403});
              return {revision:window.revision,item:structuredClone(entry),claims:[
              {id:1,aspect:'role',content:'예약 안내 설계를 맡았어요.',evidence:[{document_id:'actual-document-id',quote:'문서에 보존된 역할의 원문'}]},
              {id:2,aspect:'action',content:'중복 예약 상황과 안내 흐름을 정리했어요.',evidence:[{document_id:'flow-document-id',title:'예약 흐름 정리.pdf',quote:'정리한 흐름의 원문'}]},
              {id:3,aspect:'result',content:'개선안과 테스트 시나리오를 작성했어요.',uncertainty:'실제 적용 여부 확인 전',evidence:[]}
            ],history:[{id:'event-1',action:'update',created_at:'2026-11-05'}]};}
            const visible=entries.filter(item=>item.scope!=='personal'||payload.include_personal);
            const items = payload.q ? visible.filter(item => item.title.includes(payload.q)) : visible;
            return {revision:window.revision,items:structuredClone(items.slice(payload.offset,payload.offset+20)),total:items.length,offset:payload.offset,stats:{representatives:items.length,review_count:0}};
          },
          showInMap:item => mapCalls.push(item.id),
          openEvidence:(id,options) => evidenceCalls.push([id,options]),onSelection:id => selections.push(id)
        });
        catalog.update({materials:{counts:{shared:2}}});
      });
      const catalog = page.locator('#experience-catalog'), pane = catalog.locator('.experience-catalog-detail');
      await catalog.getByRole('button',{name:'좌석 예약 서비스 개선',exact:true}).click();
      await pane.getByRole('button',{name:'내용 수정',exact:true}).waitFor();
      assert.equal(await page.locator('dialog').count(),0);
      assert.equal(await pane.getByRole('heading',{name:'맡은 일',exact:true}).count(),1);
      assert.equal(await pane.getByRole('heading',{name:'행동',exact:true}).count(),1);
      assert.equal(await pane.getByRole('heading',{name:'결과',exact:true}).count(),1);
      assert.equal(await pane.getByText('확인 필요 · 실제 적용 여부 확인 전',{exact:true}).isVisible(),true);
      for (const text of ['실제로 확인한 역할과 행동을 기록했어요.','예약 안내 설계를 맡았어요.',
        '문서에 보존된 역할의 원문','중복 예약 상황과 안내 흐름을 정리했어요.','정리한 흐름의 원문','문제 해결']) {
        const value = pane.getByText(text,{exact:true});
        assert.equal(await value.isVisible(),true,`${text} is visible without opening a disclosure`);
        assert.equal(await value.evaluate(node => !!node.closest('details')),false,`${text} is inline`);
      }
      assert.equal(await pane.locator('.experience-read-evidence').count(),0);
      assert.equal(await pane.getByText('연결된 원문 1',{exact:true}).isVisible(),true);
      assert(!(await pane.textContent()).includes('actual-document-id'));
      await pane.getByRole('button',{name:'연결된 원문 1 원문 보기',exact:true}).click();
      await pane.getByRole('button',{name:'지도에서 보기',exact:true}).click();
      assert.deepEqual(await page.evaluate(() => evidenceCalls),[['actual-document-id',{includePersonal:false,experienceId:'0'}]]);
      assert.deepEqual(await page.evaluate(() => mapCalls),['0']);
      assert.equal(await catalog.getByRole('checkbox').count(),0,'Merge checkboxes stay out of the accessibility tree until selection mode');
      for (const width of [1536,1024,390]) {
        await page.setViewportSize({width,height:1024});
        // Viewport metrics can settle before the asynchronous matchMedia change event.
        await catalog.locator('.experience-catalog-sidebar').waitFor({state:width <= 760 ? 'hidden' : 'visible'});
        await pane.waitFor({state:'visible'});
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth+1),false,`${width}: page overflow`);
        assert.equal(await pane.evaluate(node => node.scrollWidth > node.clientWidth+1),false,`${width}: detail overflow`);
        const bounds = await catalog.evaluate(node => {
          const sidebar = node.querySelector('.experience-catalog-sidebar').getBoundingClientRect(), detail = node.querySelector('.experience-catalog-detail').getBoundingClientRect();
          const rows = [...node.querySelectorAll('.experience-catalog-row')].slice(1,3).map(row => row.getBoundingClientRect());
          return {sidebar:{x:sidebar.x,y:sidebar.y,right:sidebar.right,bottom:sidebar.bottom},detail:{x:detail.x,y:detail.y},oneColumn:rows[1].y > rows[0].y};
        });
        if (width > 760) {assert.equal(bounds.oneColumn,true,'Sidebar rows form one compact column');assert(bounds.detail.x >= bounds.sidebar.right,'Detail sits beside the list');}
        else {
          assert.equal(await catalog.locator('.experience-catalog-sidebar').isVisible(),false);
          assert.equal(await pane.isVisible(),true);
          await pane.getByRole('button',{name:'경험 목록으로',exact:true}).click();
          assert.equal(await pane.isVisible(),false);assert.equal(await catalog.locator('.experience-catalog-sidebar').isVisible(),true);
          await catalog.getByRole('button',{name:'좌석 예약 서비스 개선',exact:true}).click();
        }
        if (process.env.CAREER_CATALOG_SCREENSHOT_DIR) {
          fs.mkdirSync(process.env.CAREER_CATALOG_SCREENSHOT_DIR,{recursive:true});
          await catalog.screenshot({path:path.join(process.env.CAREER_CATALOG_SCREENSHOT_DIR,`catalog-master-detail-${width}.png`)});
        }
      }
      await page.setViewportSize({width:1536,height:1024});
      await catalog.locator('.experience-catalog-sidebar').waitFor({state:'visible'});
      await catalog.getByRole('button',{name:'여러 경험 선택',exact:true}).click();
      const check = catalog.getByRole('checkbox',{name:'좌석 예약 서비스 개선 합칠 경험으로 선택',exact:true}); await check.check();
      assert.equal(await catalog.getByRole('button',{name:'선택한 경험 합치기',exact:true}).isVisible(),true);
      await catalog.getByRole('button',{name:'선택 모드 끝내기',exact:true}).click(); assert.equal(await check.isVisible(),false);
      await pane.getByRole('button',{name:'내용 수정',exact:true}).click();
      const modal = page.locator('.experience-catalog-dialog'), draft = modal.getByLabel('경험 제목 · 나를 설명하는 키워드',{exact:true});
      await draft.fill('직접 수정하는 경험 제목');
      await draft.evaluate(node => {window.draftNode = node; node.focus(); node.setSelectionRange(1,3); node.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true,data:'경'}));});
      await page.evaluate(async () => {window.revision++; await catalog.refresh();});
      assert.deepEqual(await draft.evaluate(node => ({same:node === window.draftNode,focus:node === document.activeElement,start:node.selectionStart,end:node.selectionEnd})),{same:true,focus:true,start:1,end:3});
      await draft.evaluate(node => node.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true,data:'경험'})));
      for (const width of [1536,1024,390]) {
        await page.setViewportSize({width,height:1024});
        assert.equal(await modal.evaluate(node => node.scrollWidth > node.clientWidth+1),false,`${width}: editor overflow`);
      }
      await modal.getByLabel('내가 정한 중요도',{exact:true}).selectOption('5');
      await modal.getByRole('button',{name:'경험 저장',exact:true}).click();
      await page.waitForFunction(() => document.querySelector('.experience-catalog-dialog [name=title]')?.value === '직접 수정하는 경험 제목' && !document.querySelector('.experience-catalog-dialog [type=submit]')?.disabled);
      const writes = await page.evaluate(() => catalogCalls.filter(call => call.action === 'update'));
      assert.equal(writes.length,1); assert.deepEqual(writes[0].changes,{title:'직접 수정하는 경험 제목',importance:5}); assert.equal(writes[0].id,'0');
      await modal.getByRole('button',{name:'닫기',exact:true}).click(); await modal.waitFor({state:'detached'});
      assert.equal(await pane.getByRole('heading',{name:'직접 수정하는 경험 제목',exact:true}).isVisible(),true);
      assert.deepEqual(await page.evaluate(() => selections),['0']);
      assert.deepEqual(await page.evaluate(() => ['--blue','--ink','--muted'].map(name => getComputedStyle(document.documentElement).getPropertyValue(name))),palette);
      await page.setViewportSize({width:1536,height:1024});
      await catalog.locator('.experience-catalog-sidebar').waitFor({state:'visible'});
      await page.evaluate(async()=>{
        window.entries=[{...entries[0],id:'private',scope:'personal',title:'개인 보관의 합성 경험'}];window.revision++;
        catalog.update({materials:{counts:{shared:43,personal:1}}});
        catalog.setPreparation({documents:43,pending:43,completed:0,active:0,errors:0,memories:0,jobs:[]});
        await catalog.refresh();await catalog.select('private',{includePersonal:true});
      });
      const hero=catalog.locator('.experience-catalog-preparation'),settings=hero.locator('.experience-catalog-options');
      await catalog.locator('.experience-catalog-sidebar').waitFor({state:'hidden'});await pane.waitFor({state:'hidden'});
      assert.equal(await hero.isVisible(),true);assert.equal(await settings.locator(':scope > summary').isVisible(),true);
      assert.equal(await settings.getAttribute('open'),null);assert.equal(await catalog.getByLabel('개인 보관도 보기',{exact:true}).isChecked(),false);
      assert.equal(await catalog.locator('.experience-catalog-tools').isVisible(),false);
      await settings.locator(':scope > summary').click();
      await settings.getByLabel('개인 보관도 보기',{exact:true}).check();
      await catalog.getByRole('button',{name:'개인 보관의 합성 경험',exact:true}).click();
      await pane.getByRole('heading',{name:'개인 보관의 합성 경험',exact:true}).waitFor();
      await catalog.getByLabel('개인 보관도 보기',{exact:true}).uncheck();
      await settings.locator(':scope > summary').waitFor({state:'visible'});
      assert.equal(await catalog.getByRole('button',{name:'개인 보관의 합성 경험',exact:true}).count(),0);
      assert.deepEqual(external,[]); assert.deepEqual(errors,[]);
      await page.evaluate(() => catalog.unmount());
    } finally {await browser.close();}
  });
