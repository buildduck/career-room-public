"""Experience map through the actual authenticated local HTTP server and browser."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server import CareerApp, LocalServer

ROOT = Path(__file__).resolve().parents[1]


class ExperienceMapHTTPTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='career-map-http-')
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name) / 'codex'; home.mkdir()
        environment = patch.dict(os.environ, CODEX_HOME=str(home)); environment.start()
        self.addCleanup(environment.stop)
        self.app = CareerApp(Path(self.temp.name) / 'data')
        self.addCleanup(self.app.close)
        self.app.store.put('career_documents', dict(id='doc-a', status='active', scope='shared',
            doc_type='portfolio', sha256='synthetic-a', text='[합성] 프로젝트 원문\n\n본인 역할은 확인 중입니다.',
            source=dict(title='[합성] 예약 서비스 기록', path='project.md')))
        self.app.store.put('career_documents', dict(id='doc-b', status='active', scope='shared',
            doc_type='resume', sha256='synthetic-b', text='[합성] 두 번째 자료', source=dict(title='[합성] 이력서', path='resume.md')))
        self.app.store.put('career_documents', dict(id='doc-private', status='active', scope='personal',
            text='PRIVATE-BODY-TEST-ONLY', source=dict(title='PRIVATE-TITLE-TEST-ONLY', path='private.md')))
        self.app.store.put('memories', dict(id='memory-a', kind='experience', status='active', scope='shared',
            content='[합성] 도서관 좌석 예약 프로젝트', evidence=[
                dict(document_id='doc-a', sha256='synthetic-a'),
                dict(document_id='doc-b', sha256='synthetic-b')]))
        self.app.store.put('representative_experiences', dict(id='11111111111111111111111111111111', status='active', scope='shared',
            title='[합성] 도서관 좌석 예약 프로젝트', summary='', user_fields=[], needs_organization=False))
        self.app.store.put('experience_links', dict(id='link-a', experience_id='11111111111111111111111111111111',
            claim_id='memory-a', scope='shared', status='active'))
        self.server = LocalServer(0, self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = 'http://127.0.0.1:' + str(self.server.server_address[1])

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def test_route_requires_auth_and_valid_scope_without_expanding_state(self):
        body = json.dumps(dict(action='read')).encode()
        for headers in ({}, {'X-Career-Token': 'invalid'}):
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(self.base + '/api/materials/map', data=body, headers=headers))
            self.assertEqual(error.exception.code, 403)
        token = json.load(urlopen(self.base + '/api/session'))['token']
        headers = {'Content-Type': 'application/json', 'X-Career-Token': token}
        response = json.load(urlopen(Request(self.base + '/api/materials/map', data=body, headers=headers)))
        self.assertEqual(response['stats']['documents'], 2)
        self.assertNotIn('PRIVATE-', json.dumps(response))
        headers['Origin'] = 'https://untrusted.example.com'
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.base + '/api/materials/map', data=body, headers=headers))
        self.assertEqual(error.exception.code, 403)
        headers.pop('Origin')
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.base + '/api/materials/map',
                data=json.dumps(dict(action='read', include_personal='false')).encode(), headers=headers))
        self.assertEqual(error.exception.code, 400)
        state = json.load(urlopen(self.base + '/api/state'))
        self.assertNotIn('experience_map', state)
        self.assertNotIn('nodes', state)

    @unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER') == '1', 'opt-in browser fixture')
    def test_actual_graph_edit_restore_privacy_copy_and_responsive(self):
        script = r'''
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
try{
const page=await browser.newPage({viewport:{width:1440,height:1000}});page.setDefaultTimeout(8000);
const errors=[];page.on('pageerror',e=>errors.push(e.message));const base=process.env.CAREER_MAP_BASE;
const openOptions=async()=>{if(await page.locator('details.map-options').getAttribute('open')===null)await page.getByText('지도 옵션',{exact:true}).click();};
await page.goto(base+'/#profile?tab=keywords');
await page.getByRole('link',{name:'연결 지도',exact:true}).click();
await page.locator('[data-node-id="experience:11111111111111111111111111111111"]').waitFor();
assert.equal(await page.locator('#library-map-link').getAttribute('aria-current'),'page');
assert.equal(await page.locator('[data-node-id="document:doc-a"]').count(),0,'raw folders start collapsed');
assert.equal(await page.locator('.map-node[data-scope=personal]').count(),0);
const token=(await page.request.get(base+'/api/session').then(r=>r.json())).token;
const headers={'X-Career-Token':token};
// Hover changes presentation only: anchors, revision and stored importance stay intact.
const hoverTarget=page.locator('[data-node-id="experience:11111111111111111111111111111111"]');
const anchors=await page.locator('.map-node').evaluateAll(es=>es.map(e=>[e.dataset.nodeId,e.style.left,e.style.top]));
const hoverBox=await hoverTarget.boundingBox();
await page.mouse.move(hoverBox.x+hoverBox.width/2+15,hoverBox.y+hoverBox.height/2);
await page.waitForFunction(()=>document.querySelector('[data-node-id="experience:11111111111111111111111111111111"]')?.dataset.focus==='primary');
assert.deepEqual(await page.locator('.map-node').evaluateAll(es=>es.map(e=>[e.dataset.nodeId,e.style.left,e.style.top])),anchors);
assert.equal(await hoverTarget.locator('.map-node-face').count(),1);
assert.equal(await hoverTarget.locator('.map-folder-paper').count(),3);
await page.mouse.move(10,10);
await page.waitForFunction(()=>document.querySelector('.experience-map')?.dataset.mode==='overview');
const read=async()=>page.request.post(base+'/api/materials/map',{headers,data:{action:'focus',node_id:'document:doc-a',include_personal:true}}).then(r=>r.json());
// The representative view loads linked originals when the experience is selected.
await hoverTarget.press('Enter');
await page.locator('[data-node-id="document:doc-a"]').waitFor();
await page.locator('[data-node-id="document:doc-a"]').click();
await page.locator('.map-inspector').getByRole('button',{name:'원문 읽기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.map-reading pre')?.textContent.includes('본인 역할'));
assert.equal(await page.locator('.map-reading pre').textContent(),'[합성] 프로젝트 원문\n\n본인 역할은 확인 중입니다.');
await page.getByRole('button',{name:'대표 · 중요도 5',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.map-importance button[aria-label="대표 · 중요도 5"]')?.getAttribute('aria-pressed')==='true');
const big=await page.locator('[data-node-id="document:doc-a"] .map-folder-icon').evaluate(e=>e.getBoundingClientRect().width);
await page.getByRole('button',{name:'가볍게 · 중요도 1',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.map-importance button[aria-label="가볍게 · 중요도 1"]')?.getAttribute('aria-pressed')==='true');
const small=await page.locator('[data-node-id="document:doc-a"] .map-folder-icon').evaluate(e=>e.getBoundingClientRect().width);assert(big>small*1.3);
await page.locator('[data-node-id="document:doc-a"]').press('ArrowRight');
await page.waitForFunction(()=>document.querySelector('.map-status')?.textContent.includes('저장했어요'));
let snapshot=await read();const saved=snapshot.nodes.find(n=>n.id==='document:doc-a');assert(saved.position.x!==undefined);
await page.reload();await page.locator('[data-node-id="experience:11111111111111111111111111111111"]').press('Enter');
await page.locator('[data-node-id="document:doc-a"]').waitFor();
assert(Math.abs(await page.locator('[data-node-id="document:doc-a"]').evaluate(e=>parseFloat(e.style.left))-saved.position.x)<.01);
assert.equal((await read()).nodes.find(n=>n.id==='document:doc-a').importance,1);
// Real pointer dragging stores coordinates, while panning/zooming only affect the camera.
const box=await page.locator('[data-node-id="document:doc-a"]').boundingBox();
await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await page.mouse.down();await page.mouse.move(box.x+box.width/2+30,box.y+box.height/2+20,{steps:6});await page.mouse.up();
await page.waitForFunction(()=>document.querySelector('.map-status')?.textContent.includes('저장했어요'));
assert.notEqual((await read()).nodes.find(n=>n.id==='document:doc-a').position.x,saved.position.x);
let zoom=await page.locator('.map-zoom-label').innerText();await page.getByRole('button',{name:'지도 확대',exact:true}).click();assert.notEqual(await page.locator('.map-zoom-label').innerText(),zoom);
await page.getByRole('button',{name:'전체 보기',exact:true}).click();
assert.equal(await page.locator('.experience-map').getAttribute('data-mode'),'overview','Canvas controls must release the lens');
await openOptions();
// Private opt-in, including a late response after the toggle has been turned off.
await page.getByRole('checkbox',{name:'개인 보관도 보기',exact:true}).check();
await page.getByRole('searchbox',{name:'지도에서 경험·자료 찾기',exact:true}).fill('PRIVATE-TITLE-TEST-ONLY');
await page.getByRole('searchbox',{name:'지도에서 경험·자료 찾기',exact:true}).press('Enter');
await page.locator('[data-node-id="document:doc-private"]').waitFor();
await page.getByRole('button',{name:'원문 읽기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.map-reading pre')?.textContent==='PRIVATE-BODY-TEST-ONLY');
assert.equal(await page.locator('.map-reading pre').textContent(),'PRIVATE-BODY-TEST-ONLY');
await page.getByRole('checkbox',{name:'개인 보관도 보기',exact:true}).uncheck();
await page.waitForFunction(()=>!document.querySelector('.map-node[data-scope=personal]'));
assert(!(await page.locator('#materials-map').textContent()).includes('PRIVATE-'));
let release,signal,timer;const gate=new Promise(r=>release=r),intercepted=new Promise(r=>signal=r);
await page.route('**/api/materials/map',async route=>{if(route.request().postDataJSON().action==='read'&&route.request().postDataJSON().include_personal){const response=await route.fetch();signal();await gate;return route.fulfill({response});}return route.continue();});
try {
  await page.getByRole('checkbox',{name:'개인 보관도 보기',exact:true}).check();
  await Promise.race([intercepted,new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('Personal map request was not intercepted')),8000);})]);
  await page.getByRole('checkbox',{name:'개인 보관도 보기',exact:true}).uncheck();
} finally {clearTimeout(timer);release();}
await page.waitForFunction(()=>document.querySelector('.map-summary')?.textContent.includes('자료 2개'));
assert(!(await page.locator('#materials-map').textContent()).includes('PRIVATE-'));await page.unroute('**/api/materials/map');
await page.getByText('지도 옵션',{exact:true}).click();
// Search opens the relevant raw folder and supports keyboard selection.
await page.getByRole('searchbox',{name:'지도에서 경험·자료 찾기',exact:true}).fill('[합성] 예약 서비스');
await page.getByRole('searchbox',{name:'지도에서 경험·자료 찾기',exact:true}).press('Enter');
await page.waitForFunction(()=>document.querySelector('.map-inspector h3')?.textContent==='[합성] 예약 서비스 기록');
await page.getByRole('searchbox',{name:'지도에서 경험·자료 찾기',exact:true}).fill('');
await page.getByRole('button',{name:'폴더 상세 닫기',exact:true}).click();
await openOptions();
await page.getByRole('button',{name:'움직임 멈추기',exact:true}).click();assert.equal(await page.locator('.experience-map').getAttribute('data-motion'),'paused');
await page.emulateMedia({reducedMotion:'reduce'});await page.getByRole('button',{name:'움직임 켜기',exact:true}).click();assert.equal(await page.locator('.experience-map').getAttribute('data-motion'),'paused');
await page.getByText('지도 옵션',{exact:true}).click();
for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});await page.getByRole('button',{name:'전체 보기',exact:true}).click();assert(!await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1));
assert(await page.locator('.map-node.is-landmark').evaluateAll(es=>es.every(e=>{const a=e.getBoundingClientRect(),b=e.querySelector('.map-node-label').getBoundingClientRect();return Math.abs(a.x+a.width/2-b.x-b.width/2)<2;})), 'Zoomed-out landmark labels must stay centered on their folders');const target=page.locator('[data-node-id="experience:11111111111111111111111111111111"]');await target.press('Enter');await page.locator('.map-inspector').waitFor({state:'visible'});await page.getByRole('button',{name:'폴더 상세 닫기',exact:true}).click();}
await page.locator('#tab-files').click();await page.locator('#materials-list-view').waitFor({state:'visible'});assert.equal(await page.locator('#materials-list .material-item').count(),3);
await page.locator('#tab-keywords').click();await page.getByRole('link',{name:'연결 지도',exact:true}).click();assert.equal(await page.locator('#materials-list-view').isVisible(),false);assert.deepEqual(errors,[]);
const touch=await browser.newPage({viewport:{width:390,height:1000},hasTouch:true,isMobile:true});
await touch.goto(base+'/#profile?tab=keywords');await touch.getByRole('link',{name:'연결 지도',exact:true}).tap();await touch.locator('[data-node-id="experience:11111111111111111111111111111111"]').waitFor();
assert.equal(await touch.locator('[data-node-id="document:doc-b"]').count(),0);
await touch.getByText('지도 옵션',{exact:true}).tap();
await touch.getByRole('button',{name:'＋ 경험 묶기',exact:true}).tap();
const touchDialog=touch.locator('.map-group-dialog');
await touchDialog.locator('input[value="doc-b"]').waitFor();
assert.equal(await touchDialog.locator('input[value="doc-private"]').count(),0);
await touchDialog.getByRole('button',{name:'취소',exact:true}).tap();
await touchDialog.waitFor({state:'detached'});
await touch.getByText('지도 옵션',{exact:true}).tap();
await touch.locator('[data-node-id="experience:11111111111111111111111111111111"]').tap();await touch.locator('.map-inspector').waitFor({state:'visible'});
await touch.waitForFunction(()=>document.querySelector('[data-node-id="experience:11111111111111111111111111111111"]')?.dataset.focus==='primary');await touch.close();
// Start from an unfocused overview, whose bounded snapshot contains no documents.
await page.reload();await page.locator('[data-node-id="experience:11111111111111111111111111111111"]').waitFor();
assert.equal(await page.locator('[data-node-id="document:doc-a"]').count(),0);
await openOptions();
// Explicit grouping preserves source documents and never registers a personal experience fact.
await page.getByRole('button',{name:'＋ 경험 묶기',exact:true}).click();
await page.getByRole('textbox',{name:'경험 이름',exact:true}).fill('[합성] 직접 묶은 프로젝트');
await page.locator('.map-group-dialog input[value="doc-a"]').check();
assert.equal(await page.locator('.map-group-dialog input[value="doc-b"]').count(),1);
assert.equal(await page.locator('.map-group-dialog input[value="doc-private"]').count(),0);
assert(!(await page.locator('.map-group-dialog').textContent()).includes('PRIVATE-'));
await page.getByRole('button',{name:'경험 폴더 만들기',exact:true}).click();
await page.locator('.map-group-dialog').waitFor({state:'detached'});
await page.waitForFunction(()=>document.querySelector('.map-inspector h3')?.textContent==='[합성] 직접 묶은 프로젝트');
const groupId=await page.locator('.map-node[data-node-id^="group:"]').getAttribute('data-node-id');
await page.getByRole('button',{name:'자료 연결하기',exact:true}).click();
const linkChoice=page.locator('.map-group-dialog').getByRole('button',{name:'[합성] 이력서',exact:true});
await linkChoice.waitFor();
assert(!(await page.locator('.map-group-dialog').textContent()).includes('PRIVATE-'));
await linkChoice.click();
await page.locator('.map-group-dialog').waitFor({state:'detached'});
const readGroup=async()=>page.request.post(base+'/api/materials/map',{headers,data:{action:'focus',node_id:groupId,include_personal:false}}).then(r=>r.json());
const linkedGroup=await readGroup();
assert(linkedGroup.edges.some(e=>e.source===groupId&&e.target==='document:doc-a'));
assert(linkedGroup.edges.some(e=>e.source===groupId&&e.target==='document:doc-b'&&e.origin==='user'));
await page.locator('.map-inspector .map-unlink').click();
await page.locator('.map-inspector .map-unlink').waitFor({state:'detached'});
const afterUnlink=await read();assert.equal(afterUnlink.stats.experiences,2);
const unlinkedGroup=await readGroup();
assert(unlinkedGroup.edges.some(e=>e.source===groupId&&e.target==='document:doc-a'));
assert(!unlinkedGroup.edges.some(e=>e.source===groupId&&e.target==='document:doc-b'&&e.origin==='user'));
console.log('Graph persistence, exact source reading, explicit grouping, scope-race protection, keyboard, drag/zoom, motion and responsive list fallback passed');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
'''
        subprocess.run(['node', '-e', script], cwd=ROOT, env=dict(os.environ, CAREER_MAP_BASE=self.base), check=True, timeout=120)
        self.assertEqual(len(self.app.store.list('career_documents')), 3)
        self.assertEqual(len(self.app.store.list('memories')), 1)

    @unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER') == '1', 'opt-in browser fixture')
    def test_large_graph_search_browse_and_focus_lens(self):
        # Real server/storage with synthetic sources, never an existing user folder.
        for index in range(1200):
            self.app.store.put('career_documents', dict(id=f'scale-{index:04d}', status='active', scope='shared',
                doc_type='portfolio', text='SYNTHETIC BODY MUST NOT BE IN THE MAP',
                source=dict(title=f'[합성] 프로젝트 자료 {index:04d}', path=f'source-{index:04d}.md')))
        for index in range(36):
            self.app.store.put('memories', dict(id=f'scale-experience-{index:02d}', kind='experience', status='active',
                scope='shared', content=f'[합성] 프로젝트 경험 {index+1}', evidence=[]))
            self.app.store.put('representative_experiences', dict(id=f'{index + 2:032x}',
                title=f'[합성] 프로젝트 경험 {index+1}', status='active', scope='shared',
                summary='', user_fields=[], needs_organization=False))
            self.app.store.put('experience_links', dict(id=f'scale-link-{index:02d}',
                experience_id=f'{index + 2:032x}', claim_id=f'scale-experience-{index:02d}',
                status='active', scope='shared'))
        script = r'''
const {chromium}=require('playwright'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});try{
  const page=await browser.newPage({viewport:{width:1440,height:1100}});page.setDefaultTimeout(12000);
  const errors=[];page.on('pageerror',e=>errors.push(e.message));const base=process.env.CAREER_MAP_BASE;
  await page.goto(base+'/#profile?tab=keywords');await page.getByRole('link',{name:'연결 지도',exact:true}).click();await page.locator('[data-node-id="experience:11111111111111111111111111111111"]').waitFor();
  const token=(await page.request.get(base+'/api/session').then(r=>r.json())).token,headers={'X-Career-Token':token};
  const api=data=>page.request.post(base+'/api/materials/map',{headers,data}).then(async r=>{assert.equal(r.status(),200);return r.json();});
  const initial=await api({action:'read'});assert.equal(initial.mode,'representative');assert.equal(initial.stats.documents,1202);assert(initial.nodes.length<=400);
  assert(!JSON.stringify(initial).includes('SYNTHETIC BODY MUST NOT BE IN THE MAP'));
  assert(!initial.nodes.some(n=>n.id==='document:scale-1199'));
  await page.getByText('지도 옵션',{exact:true}).click();
  await page.getByRole('button',{name:'원문 자료까지',exact:true}).click();
  await page.getByRole('checkbox',{name:'원문 폴더 펼치기',exact:true}).check();
  await page.getByText('지도 옵션',{exact:true}).click();
  await page.getByRole('button',{name:'전체 보기',exact:true}).click();
  assert(await page.locator('.map-node').count()<=160);
  const target=page.locator('[data-node-id="experience:11111111111111111111111111111111"]'),box=await target.boundingBox();
  const coords=await page.locator('.map-node').evaluateAll(es=>es.map(e=>[e.dataset.nodeId,e.style.left,e.style.top]));
  await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
  await page.waitForFunction(()=>document.querySelector('[data-node-id="experience:11111111111111111111111111111111"]')?.dataset.focus==='primary');
  assert.deepEqual(await page.locator('.map-node').evaluateAll(es=>es.map(e=>[e.dataset.nodeId,e.style.left,e.style.top])),coords);
  await page.waitForFunction(()=>document.querySelector('.experience-map').dataset.lensAnimating==='false');
  assert(await page.locator('.map-node').evaluateAll(es=>{
    const boxes=es.map(e=>{const r=e.getBoundingClientRect(),icon=e.querySelector('.map-folder-icon').getBoundingClientRect();
      const base=e.dataset.kind==='root'?.92:e.classList.contains('is-landmark')?.8:.62;
      const scale=Number(e.querySelector('.map-node-face').style.transform.replace('scale(','').replace(')',''));
      return {expanded:scale>base+.02,left:Math.min(r.left,icon.left),right:Math.max(r.right,icon.right),
        top:Math.min(r.top,icon.top),bottom:Math.max(r.bottom,icon.bottom)};});
    return boxes.filter(a=>a.expanded).every(a=>boxes.every(b=>a===b||a.right<=b.left||b.right<=a.left||a.bottom<=b.top||b.bottom<=a.top));
  }), 'Enlarged folders and their click areas must not be covered by neighboring folders');
  assert(await page.locator('.map-node-label').evaluateAll(es=>es.every(e=>getComputedStyle(e).fontSize==='13px')),
    'Hover must not rewrite font sizes');
  const output=process.env.CAREER_MAP_OUTPUT;
  if(output){fs.mkdirSync(output,{recursive:true});await page.locator('.experience-map').screenshot({path:path.join(output,'dense-hover.png')});}
  await page.mouse.move(0,0);await page.waitForFunction(()=>document.querySelector('.experience-map').dataset.lensAnimating==='false');
  assert(await page.locator('.map-node').evaluateAll(es=>es.every(e=>e.style.transform==='translate(calc(-50% + 0px), calc(-50% + 0px))')),
    'Leaving the graph must restore temporary offsets');
  assert.deepEqual(await page.locator('.map-node').evaluateAll(es=>es.map(e=>[e.dataset.nodeId,e.style.left,e.style.top])),coords);
  const search=page.getByRole('searchbox',{name:'지도에서 경험·자료 찾기',exact:true});
  await search.fill('프로젝트 자료 1199');await search.press('Enter');
  await page.waitForFunction(()=>document.querySelector('.map-inspector h3')?.textContent==='[합성] 프로젝트 자료 1199');
  await page.getByRole('button',{name:'대표 · 중요도 5',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.map-importance button[aria-label="대표 · 중요도 5"]')?.getAttribute('aria-pressed')==='true');
  const late=await api({action:'focus',node_id:'document:scale-1199'});assert.equal(late.nodes.find(n=>n.id==='document:scale-1199').importance,5);
  await search.fill('');await page.getByRole('button',{name:'전체 보기',exact:true}).click();
  assert.equal(await page.locator('.map-inspector').isVisible(),false,'Whole view releases pinned selection');
  // Browse every source in a collection through bounded pages, not duplicated giant DOM lists.
  const collection=page.locator('[data-node-id="collection:portfolio"]'),collectionBox=await collection.boundingBox();
  await page.mouse.move(collectionBox.x+collectionBox.width/2,collectionBox.y+collectionBox.height/2);
  await page.waitForFunction(()=>document.querySelector('[data-node-id="collection:portfolio"]')?.dataset.focus==='primary');
  await collection.click();
  await page.waitForFunction(()=>document.querySelector('.map-inspector .map-browse h4')?.textContent==='안에 있는 자료 1201개');
  assert.equal(await page.locator('.map-inspector .map-browse-result').count(),20);
  await page.locator('.map-inspector .map-browse-more').click();
  await page.waitForFunction(()=>document.querySelectorAll('.map-inspector .map-browse-result').length===40);
  await page.getByRole('button',{name:'전체 보기',exact:true}).click();
  for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1100});await page.getByRole('button',{name:'전체 보기',exact:true}).click();
    assert(!await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1));
    const pick=page.locator('[data-node-id="experience:11111111111111111111111111111111"]');await pick.press('Enter');
    await page.locator('.map-inspector').waitFor({state:'visible'});
    if(output&&width===390)await page.locator('.experience-map').screenshot({path:path.join(output,'dense-mobile.png')});
    await page.getByRole('button',{name:'폴더 상세 닫기',exact:true}).click();
  }
  // The chooser pages through the full shared archive, not just drawn nodes.
  await page.setViewportSize({width:1440,height:1100});await page.reload();
  await page.locator('[data-node-id="experience:11111111111111111111111111111111"]').waitFor();
  await page.getByText('지도 옵션',{exact:true}).click();
  await page.getByRole('button',{name:'＋ 경험 묶기',exact:true}).click();
  const dialog=page.locator('.map-group-dialog'),more=dialog.getByRole('button',{name:'자료 더 보기',exact:true});
  await more.waitFor({state:'visible'});
  await page.waitForFunction(()=>document.querySelectorAll('.map-group-dialog .map-group-documents input').length>0);
  const firstPage=await dialog.locator('.map-group-documents input').count();
  assert(firstPage>0&&firstPage<=60);
  assert.equal(await dialog.locator('input[value="scale-1199"]').count(),0);
  assert.equal(await dialog.locator('input[value="doc-private"]').count(),0);
  await more.click();
  await page.waitForFunction(n=>document.querySelectorAll('.map-group-dialog .map-group-documents input').length>n,firstPage);
  const choiceIds=await dialog.locator('.map-group-documents input').evaluateAll(es=>es.map(e=>e.value));
  assert(choiceIds.length<=120);assert.equal(new Set(choiceIds).size,choiceIds.length);
  await dialog.getByRole('button',{name:'취소',exact:true}).click();
  await dialog.waitFor({state:'detached'});
  assert.deepEqual(errors,[]);console.log('1,202 shared synthetic sources: bounded render, hover anchors, global search, far-source mutation, collection paging and responsive passed');
}finally{await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
'''
        subprocess.run(['node', '-e', script], cwd=ROOT,
                       env=dict(os.environ, CAREER_MAP_BASE=self.base), check=True, timeout=120)
