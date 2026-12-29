"""Native-Codex UI invariants. Browser checks use synthetic state only.

Run optional browser checks with CAREER_FRONTEND_BROWSER=1 and Playwright on NODE_PATH.
"""
from html.parser import HTMLParser
from pathlib import Path
import os
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / 'static/index.html').read_text(encoding='utf-8')
JS = (ROOT / 'static/app.js').read_text(encoding='utf-8')
SCRIPTS = ('app.js', 'tutorial.js', 'applications.js', 'experience-map.js', 'career-keywords.js',
           'career-experiences.js', 'career-discovery.js', 'experience-guidance.js')
ALL_JS = '\n'.join((ROOT / 'static' / name).read_text(encoding='utf-8') for name in SCRIPTS)


class IDs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
    def handle_starttag(self, tag, attrs):
        self.ids.extend(v for k, v in attrs if k == 'id')


class CodexFrontendTest(unittest.TestCase):
    def test_static_selectors_exist(self):
        parser = IDs()
        parser.feed(HTML)
        self.assertEqual(len(parser.ids), len(set(parser.ids)))
        referenced = set(re.findall(r"\$\(['\"]([^'\"]+)['\"]\)", JS))
        self.assertFalse(referenced - set(parser.ids), referenced - set(parser.ids))
        for view in ('home', 'assistant', 'memory', 'profile', 'jobs', 'applications', 'settings'):
            self.assertIn('view-' + view, parser.ids)

    def test_no_web_ai_controls_or_requests(self):
        for identifier in ('assistant-form', 'assistant-model', 'model-select', 'draft-form',
                           'evaluate-jobs', 'codex-login', 'codex-reconnect', 'cross-run', 'sync-settings-form'):
            self.assertNotIn('id="' + identifier + '"', HTML)
        for path in ('/api/assistant', '/api/codex/login', '/api/codex/reconnect',
                     '/api/jobs/evaluate', '/api/import/propose', '/memory-retry', '/fit`',
                     '/edit`', '/review`', '/interview`', '/followup`', '/sync`'):
            self.assertNotIn(path, ALL_JS)

    def test_security_and_native_contract(self):
        self.assertIn("'X-Career-Token':t", JS)
        self.assertIn("credentials:'same-origin'", JS)
        self.assertIn("post('/api/workspace/open')", JS)
        self.assertIn('crypto.randomUUID()', JS)
        self.assertIn('request_id:requestId', JS)
        self.assertIn('/submitted-version', JS)
        self.assertNotIn('state.codex.models', JS)
        self.assertNotIn('state.codex.connected', JS)
        self.assertIn('workspace.confirmed', JS)

    def test_optional_career_gui_retains_legacy_surfaces(self):
        self.assertIn('data-product="career"', HTML)
        self.assertIn('웹을 열거나 별도 API 키를 입력할 필요는 없습니다.', HTML)
        self.assertIn('웹 없이 스킬만 사용하기', HTML)
        self.assertIn('&lt;skill-dir&gt;/scripts/career_room.py setup', HTML)
        for label in ('내 자료', '지원서', '보관한 공고', '설정'):
            self.assertIn(label, HTML)
        for tab in ('files', 'experiences', 'profile'):
            self.assertIn('data-library-tab="' + tab + '"', HTML)
        for asset in (*SCRIPTS, 'workspace.css'):
            self.assertIn(asset, HTML)
        self.assertIn('data-view="assistant" data-space-only hidden', HTML)
        self.assertIn('class="personal-space panel" data-space-only hidden', HTML)
        home = HTML.split('id="view-home"',1)[1].split('id="view-memory"',1)[0]
        profile = HTML.split('id="view-profile"',1)[1].split('id="view-applications"',1)[0]
        settings = HTML.split('id="view-settings"',1)[1].split('id="view-tutorial"',1)[0]
        for identifier in ('home-materials','workspace-open','home-results-list','home-results',
                           'home-title','home-next','home-next-title','home-next-description',
                           'home-next-action','home-files-status','home-experiences-status',
                           'home-keywords-status','home-organize','home-keywords'):
            self.assertIn('id="'+identifier+'"', home)
        for identifier in ('materials-panel','materials-list','skill-only-guide','home-memory-list'):
            self.assertNotIn('id="'+identifier+'"', home)
        self.assertIn('id="materials-panel"', profile)
        self.assertIn('id="skill-only-guide"', settings)
        self.assertIn("state.product_mode === 'space'", JS)
        self.assertIn("product_mode:data.product_mode === 'space' ? 'space' : 'career'", JS)
        self.assertIn("changed('materials',state.materials,renderMaterials)", JS)

    def test_javascript_syntax(self):
        if not shutil.which('node'):
            self.skipTest('Node unavailable')
        for name in SCRIPTS:
            subprocess.run(['node', '--check', str(ROOT / 'static' / name)], check=True)

    def test_tutorial_first_use_scope_and_download_consistency(self):
        if not shutil.which('node'):
            self.skipTest('Node unavailable')
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const context={window:{}};
vm.runInNewContext(fs.readFileSync('static/tutorial.js','utf8'),context);
const t=context.window.CareerTutorial;
assert(t.isFresh({product_mode:'career',profile:{},materials:{counts:{personal:2,shared:0}}}));
for (const state of [{product_mode:'space'},{demo:{synthetic:true}},
  {materials:{counts:{shared:1}}},{profile:{resume:'Confirmed source text'}},
  {memories:[{status:'active',scope:'shared'}]}, {applications:[{id:'fixture'}]},
  {jobs:[{id:'fixture'}]}, {workspace:{confirmed:true}}]) assert(!t.isFresh(state));
assert(t.isFresh({memories:[{status:'active',scope:'personal'},{status:'superseded',scope:'shared'}]}));
assert(!t.hasMaterials({profile:{resume:'  '},readiness:{has_materials:false},
  materials:{counts:{active:1,personal:1,shared:0},documents:[{scope:'personal',status:'active'}]},
  memories:[{scope:'personal',status:'active'}]}));
assert(t.hasMaterials({readiness:{has_materials:true}}));
assert(t.hasMaterials({materials:{counts:{shared:1}}}));
assert.notEqual(t.progressKey('/fixture/workspace-a'),t.progressKey('/fixture/workspace-b'));
assert(!t.progressKey('/fixture/workspace-a').includes('/fixture'));
const checkedGuide=fs.readFileSync('packaging/처음사용_튜토리얼.md','utf8');
for (const guide of [checkedGuide,checkedGuide.replace(/\r?\n/g,'\r\n')])
  assert(t.markdown()===guide.replace(/\r\n/g,'\n'),'Generated tutorial must match the packaged guide');
'''
        subprocess.run(['node', '-e', script], cwd=ROOT, check=True)

    @unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER') == '1', 'opt-in browser fixture')
    def test_browser_synthetic_native_flows(self):
        script = r'''
const {chromium} = require('playwright');
const fs = require('fs'), path = require('path'), assert = require('assert');
(async () => {
const browser = await chromium.launch({channel:'chrome',headless:true});
try {
let page = await browser.newPage({viewport:{width:1280,height:900}});
page.setDefaultTimeout(5000); page.setDefaultNavigationTimeout(8000);
const errors=[], posts=[], observations=[], explicitScopeChoices={text:0,files:0}; let copied=''; let submittedSupported=true; let failWorkspace=false;
let failText=false, textGate=null, releaseText=null, textSuccesses=0;
let failState=false, stateGate=null, releaseState=null, afterImport=null, afterText=null;
let scannedFolder='C:\\fixtures';
let pickedFolder={unsupported:true};
let pickerGate=null,releasePicker=null;
let failDocuments=false,failHistory=false;
const historyPosts=()=>posts.filter(([p])=>p==='/api/codex-history');
let workspaceVisit=0;
let scanResponse={scan_id:'fixture-scan-legacy',files:[{path:'C:\\fixture.txt',status:'ready'}]};
const profilePosts=()=>posts.filter(([p])=>p==='/api/profile');
const textPosts=()=>posts.filter(([p])=>p==='/api/materials/text');
const documentPosts=()=>posts.filter(([p])=>p==='/api/import/documents');
const hasMaterials=()=>!!(state.profile.resume?.trim() || state.materials?.counts?.shared ||
  state.memories.some(m=>m.status==='active'&&m.scope==='shared'));
function updateCounts() {
  const docs=state.materials.documents;
  state.materials.counts={active:docs.filter(d=>d.status==='active').length,
    shared:docs.filter(d=>d.status==='active'&&d.scope==='shared').length,
    personal:docs.filter(d=>d.status==='active'&&d.scope==='personal').length,
    superseded:docs.filter(d=>d.status==='superseded').length};
}
page.on('pageerror',e=>errors.push(e.message));
const exact='  First line\n\n**Second** line  \n';
const state={profile:{},codex:{connected:false,models:[],mode:'native',error:'AI 작업은 Codex에서'},workspace:{path:'C:\\CareerRoom\\workspace',connection:'configured',confirmed:false},jobs:[{id:'j1',company:'Fixture',title:'Engineer',description:'Original posting'}],applications:[{id:'a1',job_id:'j1',status:'done',text:'## 문항 1\nLEGACY WRONG\n# 기업 조사\nNOT AN ANSWER',answers:[{number:1,question:'Question heading',text:exact}]}],sources:[],tasks:[],memories:[],conversations:[{id:'c1',message:'Saved input',text:'Saved output',memory_status:'error',memory_error:'old error'}]};
state.materials={counts:{active:2,shared:1,personal:1,superseded:1},structure:{documents:'Stored source versions'},documents:[
{id:'d1',scope:'shared',status:'active',doc_type:'resume',source:{folder:'C:\\fixtures',path:'resume.md'},sha256:'a'.repeat(64),length:120,supersedes:'d0'},
{id:'d0',scope:'shared',status:'superseded',doc_type:'resume',source:{folder:'C:\\fixtures',path:'resume.md'},sha256:'b'.repeat(64),length:80},
{id:'d2',scope:'personal',status:'active',doc_type:'reference',source:{folder:'C:\\fixtures',path:'<img src=x onerror=alert(1)>.md'},sha256:'c'.repeat(64),length:60}]};
await page.exposeFunction('captureCopy',s=>copied=s);
await page.exposeFunction('getCopyResult',()=>copied);
await page.addInitScript(()=>{
Object.defineProperty(navigator,'clipboard',{value:{writeText:s=>window.captureCopy(s)}});
const interval=window.setInterval.bind(window);
window.setInterval=(fn,ms,...args)=>interval(ms===3000?()=>{if(!window.fixturePausePolling)fn(...args);}:fn,ms===3000?200:ms,...args);
});
const routeFixture = async route=>{
const req=route.request(), url=new URL(req.url());
if(url.origin!=='http://localhost:4179') {
errors.push('Unexpected external request: '+url.origin);
return route.abort('blockedbyclient');
}
if(url.pathname==='/api/session') return route.fulfill({json:{token:'fixture-token'}});
if(url.pathname==='/api/state') {
if(stateGate) await stateGate;
if(failState) return route.fulfill({status:503,json:{error:'Synthetic metadata refresh failed'}});
state.readiness={has_materials:hasMaterials()};
return route.fulfill({json:state});
}
if(req.method()==='POST') {
assert.equal(req.headers()['x-career-token'],'fixture-token');
// Controller reads are observations, separate from the existing mutation-count assertions.
const payload=['/api/career-experiences','/api/career-keywords','/api/career-discovery','/api/experience-catalog','/api/materials/read'].includes(url.pathname) ? req.postDataJSON() : null;
if(url.pathname==='/api/career-experiences' && payload.action==='status') {
observations.push([url.pathname,payload]);
const documents=(state.materials?.documents||[]).filter(d=>d.status==='active'&&d.scope==='shared'&&d.doc_type!=='posting').length;
return route.fulfill({json:{documents,pending:documents,completed:0,active:0,errors:0,
  memories:state.memories.filter(m=>m.status==='active'&&m.scope==='shared').length,jobs:[],pipeline:null}});
}
if(url.pathname==='/api/career-keywords' && payload.action==='get') {
observations.push([url.pathname,payload]);
return route.fulfill({json:{revision:0,items:[],last_analysis:null}});
}
if(url.pathname==='/api/career-discovery' && ['get','preferences'].includes(payload.action)) {
observations.push([url.pathname,payload]);
return route.fulfill({json:payload.action==='get'?{discovery:null}:{revision:0,confirmed:false,
  career_level:'unknown',experience_months:null,role:'',location:'',signature:'fixture-preferences'}});
}
if(url.pathname==='/api/experience-catalog' && payload.action==='list') {
assert.deepEqual(payload,{action:'list',include_personal:false,q:'',offset:0,limit:20});
observations.push([url.pathname,payload]);
const claims=state.memories.filter(m=>m.status==='active'&&m.scope==='shared').length;
return route.fulfill({json:{revision:0,items:[],total:0,offset:0,limit:20,
  stats:{representatives:0,claims,unassigned:claims,review_count:0}}});
}
if(url.pathname==='/api/materials/read') {
const doc=state.materials.documents.find(d=>d.id===payload.document_id);assert(doc);
assert.deepEqual(payload,{document_id:doc.id,chunk_index:0,include_personal:doc.scope==='personal'});
observations.push([url.pathname,payload]);
return route.fulfill({json:{document_id:doc.id,chunk_index:0,chunk_count:1,
  text:doc.text||'Stored fixture source '+doc.id,limitations:'Synthetic stored source'}});
}
if(url.pathname==='/api/import-file' || url.pathname==='/api/import/file') {posts.push([url.pathname,{}]);return route.fulfill({json:{text:'Extracted fixture text'}});}
posts.push([url.pathname,req.postDataJSON()]);
if(url.pathname==='/api/workspace/open') return failWorkspace ? route.fulfill({status:503,json:{error:'Synthetic Codex open failure'}}) : route.fulfill({json:{opened:false,path:state.workspace.path,message:'Manual Windows handoff'}});
if(['/api/pick-folder','/api/pick-materials'].includes(url.pathname)) {if(pickerGate)await pickerGate;return route.fulfill({json:pickedFolder});}
if(url.pathname==='/api/import/scan') {
scannedFolder=req.postDataJSON().folder;
return route.fulfill({json:scanResponse});
}
if(url.pathname==='/api/codex-history') {
const payload=req.postDataJSON();
if(payload.action==='projects') return route.fulfill({json:{projects:[
 {project_id:'history-one',label:'Fixture project',project:'/fixture/one/project',sessions:2,last_updated:'2026-10-14T12:00:00Z'},
 {project_id:'history-two',label:'Fixture project',project:'/fixture/two/project',sessions:1,last_updated:'2026-10-13T12:00:00Z'}]}});
if(payload.action==='scan') {
assert.equal(payload.project_id,'history-one');assert.equal(payload.query,'my role');
return route.fulfill({json:{scan_id:'history-ticket',candidates:[{id:'history-candidate',title:'Saved user story',
 preview:'User message preview',length:36,timestamp:'2026-10-14T12:00:00Z',project:'/fixture/one/project'}]}});
}
if(payload.action==='read') {
assert.equal(payload.scan_id,'history-ticket');assert.equal(payload.candidate_id,'history-candidate');
return route.fulfill({json:{text:'  Synthetic user story\n\nMy own role  \n',
 source:{title:'Saved user story',project:'/fixture/one/project'},limitations:'User claim; not a verified achievement'}});
}
assert.equal(payload.action,'import');
assert.deepEqual(payload.candidate_ids,['history-candidate']);assert.equal(payload.confirmed,true);
assert.equal(payload.scan_id,'history-ticket');assert.equal(payload.scope,'personal');
if(failHistory)return route.fulfill({status:503,json:{error:'Synthetic history import failed'}});
const doc={id:'history-document',scope:payload.scope,status:'active',doc_type:'codex_history',
 source:{title:'Saved user story',project:'/fixture/one/project',session_id:'fixture-history-session',path:'story.txt'},
 sha256:'9'.repeat(64),length:36,text:'HISTORY_RAW_BODY_MUST_NOT_RENDER'};
state.materials.documents.push(doc);updateCounts();
return route.fulfill({json:{saved:1,already:0,documents:[doc],already_documents:[]}});
}
if(url.pathname==='/api/profile') {
state.profile={...state.profile,...req.postDataJSON()};
return route.fulfill({json:state.profile});
}
if(url.pathname==='/api/materials/text') {
const payload=req.postDataJSON();
assert.deepEqual(Object.keys(payload).sort(),['request_id','scope','text','title']);
assert.match(payload.request_id,/^[0-9a-f-]{36}$/);
assert(['shared','personal'].includes(payload.scope));
if(textGate) await textGate;
if(failText) return route.fulfill({status:503,json:{error:'Synthetic raw material save failed'}});
const doc={id:'text-'+textSuccesses,scope:payload.scope,status:'active',doc_type:'experience',
  source:{type:'direct_text',title:payload.title||'직접 입력한 자료',folder:'text://materials',path:'request:'+payload.request_id},
  text:payload.text,sha256:String(textSuccesses%10).repeat(64),length:payload.text.length};
state.materials.documents.push(doc);updateCounts();textSuccesses++;
if(afterText) {afterText();afterText=null;}
return route.fulfill({json:{saved:1,already:0,scope:payload.scope,documents:[doc],already_documents:[]}});
}
if(url.pathname==='/api/import/documents') {
const payload=req.postDataJSON();
if(failDocuments)return route.fulfill({status:503,json:{error:'Synthetic atomic import failure'}});
assert.equal(payload.scan_id,scanResponse.scan_id);
assert(payload.paths.every(p=>scanResponse.files.some(f=>f.path===p&&['ready','duplicate'].includes(f.status))));
if(payload.scan_id==='fixture-scan-legacy') {
// Retain the legacy GUI's explicit personal import contract.
assert.equal(payload.scope,'personal');
const doc={id:'d3',scope:payload.scope,status:'active',doc_type:'reference',source:{folder:'C:\\fixtures',path:payload.paths[0]},sha256:'d'.repeat(64),length:40};
state.materials.documents.push(doc);
state.materials.counts.active++; state.materials.counts.personal++;
return route.fulfill({json:{saved:1,already:0,documents:[doc],already_documents:[]}});
}
assert.equal(payload.scope,'shared');
const documents=[], already_documents=[];
for(const selected of payload.paths) {
const scanned=scanResponse.files.find(f=>f.path===selected);
const digest=scanned.sha256 || (selected==='private.md'?'f':'e').repeat(64);
const prior=state.materials.documents.find(d=>d.status==='active'&&d.sha256===digest);
if(prior) {already_documents.push(prior);continue;}
const doc={id:'wizard-'+state.materials.documents.length,scope:payload.scope,status:'active',
  doc_type:selected.endsWith('resume.md')?'resume':selected.endsWith('application.md')?'past_application':'other',
  source:{folder:scanned.folder||scannedFolder,path:scanned.source_path||selected},sha256:digest,length:50,
  text:'SHARED_RAW_BODY_MUST_NOT_RENDER '+selected};
state.materials.documents.push(doc); documents.push(doc);
}
updateCounts();
if(afterImport) {afterImport();afterImport=null;}
// The real receipt omits doc_type and status; those must come from a fresh state GET.
const receiptDoc=({id,scope,source,sha256})=>({id,scope,source,sha256});
return route.fulfill({json:{saved:documents.length,already:already_documents.length,
  documents:documents.map(receiptDoc),already_documents:already_documents.map(receiptDoc)}});
}
if(url.pathname.endsWith('/submitted-version')) return submittedSupported ? route.fulfill({json:{id:'version-fixture'}}) : route.fulfill({status:404,json:{error:'unsupported'}});
return route.fulfill({json:{}});
}
const file=url.pathname==='/'?'index.html':url.pathname.slice(1);
const resolved=path.join(process.cwd(),'static',file);
if(fs.existsSync(resolved)&&fs.statSync(resolved).isFile()) return route.fulfill({path:resolved});
return route.fulfill({status:404,body:''});
};
await page.route('**/*',routeFixture);
await page.goto('http://localhost:4179/');
await page.waitForFunction(()=>document.querySelector('#stat-jobs').textContent==='1');
assert.equal(await page.locator('#errors').innerText(),'');
assert.equal(await page.title(),'CareerRoom');
assert.equal(await page.locator('body').getAttribute('data-product'),'career');
assert.equal(await page.locator('a[data-view=assistant]').isVisible(),false);
assert.equal(await page.locator('.personal-space').isVisible(),false);
assert.equal(await page.locator('#start-panel').isVisible(),false);
assert.equal(await page.locator('#materials-list .material-item').count(),2);
assert.equal(await page.locator('#materials-list img').count(),0);
assert((await page.locator('#materials-counts').innerText()).includes('2개'));
// Homepage summarizes usable raw sources even before any facts are extracted.
assert((await page.locator('#home-materials-summary').innerText()).includes('취업 자료 1개'));
assert.equal(await page.locator('#home-materials-note').innerText(),'필요한 자료와 경험만 확인하세요.');
assert.equal(await page.locator('#view-home #materials-list').count(),0);
assert.equal(await page.locator('#view-home #home-memory-list').count(),0);
assert.equal(await page.locator('#view-home #skill-only-guide').count(),0);
assert.equal(await page.getByRole('button',{name:'Codex에서 작성',exact:true}).isVisible(),true);
await page.locator('#home-results').getByRole('heading',{name:/최근 지원서/}).waitFor({state:'visible'});
await page.locator('#home-results-list .home-result').first().waitFor({state:'visible'});
assert.equal(await page.locator('#home-results-list .home-result h3').first().innerText(),'Fixture');
assert.equal(await page.locator('#home-results-list .home-result-role').first().innerText(),'Engineer');
const originalApplications=state.applications;
state.applications=[...originalApplications,
 {id:'new-result',company:'Newest company',title:'Saved role',status:'done',updated_at:'2026-10-14T10:00:00Z',answers:[{number:1,text:'Saved answer'}]},
 {id:'pending-result',company:'UNSAVED_RESULT_MUST_NOT_SHOW',status:'error',updated_at:'2026-10-15T10:00:00Z'},
 {id:'third-result',company:'Third',text:'Saved body',updated_at:'2026-10-13T10:00:00Z'},
 {id:'fourth-result',company:'Fourth',text:'Saved body',updated_at:'2026-10-12T10:00:00Z'}];
await page.waitForFunction(()=>document.querySelector('#home-results-list').textContent.includes('Newest company'));
assert.equal(await page.locator('#home-results-list .home-result').count(),3);
assert((await page.locator('#home-results-list .home-result').first().innerText()).includes('Newest company'));
assert(!(await page.locator('#home-results-list').innerText()).includes('UNSAVED_RESULT_MUST_NOT_SHOW'));
assert.match(await page.locator('#home-result-errors').innerText(),/작성 실패.*UNSAVED_RESULT_MUST_NOT_SHOW/);
await page.locator('#home-results-list .home-result').first().click();
await page.waitForFunction(()=>location.hash==='#applications?application=new-result');
await page.locator('#application-new-result .answer-body').waitFor({state:'visible'});
assert.equal(await page.locator('#view-applications').isVisible(),true);
state.applications=[];
await page.evaluate(()=>location.hash='home');
await page.waitForFunction(()=>document.querySelector('#home-results-list .home-results-empty'));
assert((await page.locator('#home-results-list').innerText()).includes('저장하면'));
state.applications=originalApplications;
const originalMaterials=state.materials;
state.materials={counts:{active:1,shared:0,personal:1,superseded:0},documents:[]};
await page.waitForFunction(()=>document.querySelector('#home-materials-note').textContent.includes('개인 보관 자료는'));
assert(!(await page.locator('#home-materials').getAttribute('class')).includes('is-ready'));
state.profile.resume='Original pasted resume';
await page.waitForFunction(()=>document.querySelector('#home-materials-summary').textContent.includes('직접 적은 자료'));
assert((await page.locator('#home-materials').getAttribute('class')).includes('is-ready'));
state.profile.resume='';state.memories=[{id:'m-home',kind:'experience',scope:'shared',status:'active',content:'Confirmed experience'}];
await page.waitForFunction(()=>document.querySelector('#home-materials-summary').textContent.includes('경험·근거 1개'));
state.memories=[];state.materials=null;
await page.waitForFunction(()=>document.querySelector('#home-materials-summary').textContent.includes('확인해 주세요'));
state.materials={counts:{active:0,shared:0,personal:0,superseded:0},documents:[]};
await page.waitForFunction(()=>document.querySelector('#home-materials-summary').textContent.includes('먼저 모아'));
state.materials=originalMaterials;
await page.waitForFunction(()=>document.querySelector('#home-materials-summary').textContent.includes('취업 자료 1개'));
for(const width of [1440,1024,390]) {
 await page.setViewportSize({width,height:900});
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 assert.equal(await page.locator('#workspace-open').isVisible(),true);
}
await page.setViewportSize({width:1440,height:1000});
await page.locator('#main-nav a[data-view=profile]').click();
await page.locator('#view-profile').waitFor({state:'visible'});
await page.getByRole('tab',{name:'원문 자료',exact:true}).click();
await page.locator('#materials-filter').selectOption('all');
await page.locator('#materials-list .material-item[open]').waitFor();
const metadata=page.locator('#material-preview .material-metadata');
await page.locator('#material-preview .material-preview-info > summary').click();
assert.equal(await metadata.isVisible(),true);assert((await metadata.innerText()).includes('d0'));
assert((await metadata.innerText()).includes('C:\\fixtures'));assert((await metadata.innerText()).includes('resume.md'));
assert.equal(await page.locator('#material-preview .material-source').textContent(),'Stored fixture source d1');
assert.equal(await page.locator('#material-preview .material-document').innerText(),'Stored fixture source d1');
// Multi-source scan keys stay internal; labels and copied paths use the original sources.
await page.locator('.legacy-import > summary').click();
const originalImport=state.import;
state.import={files:[
 {path:'opaque-selection-key-one',name:'resume.md',folder:'/fixture/resumes',source_path:'resume.md',status:'ready'},
 {path:'opaque-selection-key-two',folder:'C:\\fixture\\portfolio',source_path:'nested/project.md',status:'ready'}]};
await page.waitForFunction(()=>document.querySelector('#import-body .import-path')?.textContent==='resume.md');
assert(!(await page.locator('#import-body').innerText()).includes('opaque-selection-key'));
assert.equal(await page.locator('#import-body .import-path').first().getAttribute('title'),'/fixture/resumes/resume.md');
await page.getByRole('button',{name:'모두 선택',exact:true}).click();
await page.getByRole('button',{name:'선택한 파일 경로 복사',exact:true}).click();
assert.equal(copied,'/fixture/resumes/resume.md\nC:\\fixture\\portfolio\\nested\\project.md');
await page.getByRole('button',{name:'모두 해제',exact:true}).click();
state.import=originalImport;
await page.waitForFunction(()=>!document.querySelector('#import-body').textContent.includes('nested/project.md'));
await page.evaluate(()=>location.hash='memory');
await page.locator('#view-memory').waitFor({state:'visible'});
assert.equal(new URL(page.url()).hash,'#profile?tab=keywords&view=records');
assert.equal(await page.locator('#tab-keywords').getAttribute('aria-selected'),'true');
const recentDetails=page.locator('.experience-browser-extra');
if(!await recentDetails.evaluate(el=>el.open))await recentDetails.locator(':scope > summary').click();
assert.match(await page.locator('#memory-materials-explanation').innerText(),/원문.*경험.*정리/);
assert((await page.locator('#memory-materials-explanation').innerText()).includes('정정'));
assert.match(await page.locator('#home-memory-list').innerText(),/아직.*경험.*없/);
assert.match(await page.locator('#home-memory-list').innerText(),/원문.*정리/);
await page.evaluate(()=>location.hash='settings');
await page.locator('#view-settings').waitFor({state:'visible'});
assert.equal(await page.locator('#skill-only-guide').isVisible(),true);
await page.evaluate(()=>location.hash='assistant');
await page.waitForFunction(()=>location.hash==='#home');
assert.equal(state.conversations.length,1);
// Space mode retains the legacy entry and its saved conversation. Direct reload must preserve its hash.
state.product_mode='space';
await page.waitForFunction(()=>document.body.dataset.product==='space');
await page.evaluate(()=>location.hash='assistant');
await page.reload();
await page.locator('#view-assistant').waitFor({state:'visible'});
assert((await page.locator('#conversations-list').innerText()).includes('Saved input'));
assert.equal(await page.locator('a[data-view=assistant]').isVisible(),true);
assert.equal(await page.locator('.personal-space').getAttribute('hidden'),null);
state.product_mode='';
await page.waitForFunction(()=>document.body.dataset.product==='career'&&location.hash==='#home');
assert.equal(await page.locator('#view-assistant').isVisible(),false);
assert(!(await page.locator('#home-workspace-status').innerText()).includes('연결 확인됨'));
const beforeHandoff=posts.length;
await page.locator('#workspace-open').click();
await screen('codex');
assert.equal(posts.length,beforeHandoff,'Entering handoff must not open another app');
const setupHandoff=await page.locator('.onboarding-first-prompt').innerText();
await page.getByRole('button',{name:'첫 요청문 복사하기',exact:true}).click();
assert.equal(copied,setupHandoff);assert(copied.startsWith('$career-room\n'));
assert.equal(posts.length,beforeHandoff);
await page.getByRole('button',{name:'Codex에서 폴더 열기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.tutorial-open-result')?.textContent.includes('Manual Windows handoff'));
assert.equal(posts.length,beforeHandoff+1);
await page.locator('.tutorial-path').getByRole('button',{name:'프로젝트 경로 복사',exact:true}).click();
assert.equal(copied,state.workspace.path);
const writingPrompt=await page.evaluate(()=>window.CareerTutorial.writingPrompt);
assert.equal(state.workspace.confirmed,false);
failWorkspace=true;
await page.getByRole('button',{name:'Codex에서 폴더 열기',exact:true}).click();
await page.locator('.onboarding-error').waitFor();
assert((await page.locator('.onboarding-error').innerText()).includes('Synthetic Codex open failure'));
await page.getByRole('button',{name:'첫 요청문 복사하기',exact:true}).click();
assert.equal(copied,setupHandoff);failWorkspace=false;
await page.getByRole('button',{name:'나중에 하기',exact:true}).click();
for(const view of ['memory','profile','jobs','applications','settings','home']) {
await page.evaluate(v=>location.hash=v,view);
await page.locator('#view-'+(view==='memory'?'profile':view)).waitFor({state:'visible'});
}
await page.evaluate(()=>location.hash='applications');
// An existing workspace reuses its real materials before the Codex handoff.
await page.evaluate(()=>{for(const key of Object.keys(localStorage)) if(key.startsWith('careerroom.tutorial.'))localStorage.removeItem(key);});
await page.reload();
const beforeTutorialPosts=posts.length;
await page.getByRole('link',{name:'사용 안내',exact:true}).click();
await page.locator('#view-tutorial').waitFor({state:'visible'});
async function screen(name) {
await page.locator('.onboarding-panel[data-screen="'+name+'"]').waitFor({state:'visible'});
// Saving stays disabled until the user chooses a scope. Select shared explicitly
// for the following scenarios, preserving any scope already chosen on a return.
if(['edit','files'].includes(name)) {
const kind=name==='edit'?'text':'files';
if(!await page.locator(`[name=tutorial-${kind}-scope]:checked`).count()) {
assert.equal(await page.locator('.onboarding-footer button').first().isDisabled(),true,
`${kind} intake must not allow saving before an explicit scope choice`);
const focused=await page.evaluate(()=>document.activeElement.id);
await page.locator(`[name=tutorial-${kind}-scope][value=shared]`).check();
explicitScopeChoices[kind]++;
if(focused)await page.locator('[id='+focused+']').focus();
}
}
}
async function openApplicationQuestion(id,number) {
const row=page.locator(`a.application-list-link[href="#applications?application=${id}"]`);
await row.click();
if(page.viewportSize().width<=700) {
await page.locator('.answer-body').first().waitFor({state:'visible'});
assert.equal(new URL(page.url()).hash,`#applications?application=${id}`);
await page.locator(`[data-application-control="question-${id}-${number}"]`).click();
} else {
assert.equal(new URL(page.url()).hash,'#applications');
assert.equal(await row.getAttribute('aria-current'),'true');
assert.equal(await row.getAttribute('data-application-preview'),id);
const preview=page.locator('.application-preview');assert.equal(await preview.isVisible(),true);
const question=preview.locator(`a.application-preview-question[href="#applications?application=${id}&question=${number}"]`);
assert.equal(await question.count(),1);assert.equal(await page.locator('.answer-body').count(),0);
await question.click();
}
await page.locator('.answer-body').first().waitFor({state:'visible'});
assert.equal(new URL(page.url()).hash,`#applications?application=${id}&question=${number}`);
}
async function openReviews() {
const review=page.locator('[data-application-panel=reviews]');
if(!await review.evaluate(el=>el.open)) await review.locator('summary').click();
}
async function openManagement() {
const management=page.locator('[data-application-panel=management]');
if(!await management.evaluate(el=>el.open)) await management.locator(':scope > summary').click();
}
async function fits() {
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
}
const optionalSources=()=>page.locator('details').filter({has:page.getByText('다른 자료도 추가할래요',{exact:true})});
async function expandOptionalSources() {
if(await optionalSources().count() && !await optionalSources().evaluate(el=>el.open)) await optionalSources().locator('summary').click();
}
async function welcomeIdentity() {
assert.equal(await page.locator('#brand-name').innerText(),'CareerRoom');
assert.equal(await page.getByRole('heading',{name:'취업 자료, 한곳에 모아둘까요?',exact:true}).isVisible(),true);
assert((await page.locator('.onboarding-stage').innerText()).includes('초기 설정'));
}
async function sourceChoices(optionalOpen=false) {
// Returning visitors choose a task from the help hub; first setup keeps its own flow.
await page.locator('#view-tutorial').waitFor({state:'visible'});
if(await page.locator('.onboarding-panel[data-screen=guide]').isVisible()) await page.getByRole('button',{name:'자료 추가하기',exact:true}).click();
await screen('source');
assert.equal(await page.getByRole('heading',{name:'흩어진 취업 자료를 한곳에 모을게요.',exact:true}).isVisible(),true);
const lead=await page.locator('.onboarding-lead').innerText();
for(const kind of ['이력서','자소서','포트폴리오','프로젝트','증빙']) assert(lead.includes(kind));
const choices=await page.locator('.onboarding-choices .onboarding-choice').allTextContents();
assert.equal(choices.length,4);
assert(choices[0].includes('모아 둔 폴더에서 가져오기'));
assert(choices[1].includes('이력서·자소서 파일 고르기'));
assert(choices[2].includes('파일 없이 직접 적기'));
assert(choices[3].includes('이전 Codex 대화에서 가져오기'));
if(hasMaterials()) {
if(await optionalSources().count()) assert.equal(await optionalSources().evaluate(el=>el.open),optionalOpen);
assert.equal(await page.locator('.onboarding-choices').isVisible(),optionalOpen || !await optionalSources().count());
assert.equal(await page.getByRole('button',{name:'등록된 자료로 계속하기',exact:true}).isVisible(),true);
}
}
async function librarySummary() {
assert.equal(await page.getByRole('heading',{name:'내 자료로 준비를 시작했어요.',exact:true}).isVisible(),true);
const library=page.locator('.onboarding-library');
const docs=state.materials.documents.filter(d=>d.status==='active'&&d.scope==='shared');
const resume=!!state.profile.resume?.trim();
const memories=state.memories.filter(m=>m.status==='active'&&m.scope==='shared').length;
const heading=docs.length?`취업 자료 ${docs.length}개`:resume?'등록한 원문 1건':
  memories?`확인한 이력·경험 ${memories}건`:'자료 목록 확인';
assert.equal(await library.getByRole('heading',{name:heading,exact:true}).isVisible(),true);
assert.equal(await library.locator('.onboarding-material-row').count(),docs.length);
const details=library.locator('details');
if(docs.length) {
assert.equal(await details.locator('summary').innerText(),`파일명·원래 위치 확인 (${docs.length}개)`);
if(!await details.evaluate(el=>el.open)) await details.locator('summary').click();
}
const types={resume:'이력서',past_application:'이전 자소서',other:'경험·참고 자료'};
const rows=await library.locator('.onboarding-material-row').allTextContents();
for(const doc of docs) {
const filename=doc.source.title||doc.source.path.split(/[\\/]/).pop();
assert(rows.some(row=>row.includes(filename)&&row.includes(types[doc.doc_type]||'경험·참고 자료')&&
  row.includes(doc.source.folder)&&row.includes(doc.source.path)),
  'Saved library must show the current source name, type and original folder');
}
const text=await library.innerText();
if(state.materials.counts.personal) assert(text.includes(`개인 보관 ${state.materials.counts.personal}개`));
if(state.profile.resume?.trim()) assert(text.includes('원문도 함께 준비'));
if(resume&&!docs.length) assert(!text.includes('취업 자료 0개'));
for(const doc of state.materials.documents.filter(d=>d.scope==='personal'))
  assert(!rows.some(row=>row.includes(doc.source.path)), 'Personal-only material became usable');
assert.equal(await library.locator('img').count(),0);
const savedText=await page.locator('.onboarding-panel').innerText();
for(const body of ['SHARED_RAW_BODY_MUST_NOT_RENDER','PRIVATE_RAW_BODY_MUST_NOT_RENDER',state.profile.resume])
  if(body) assert(!savedText.includes(body),'Saved summary rendered raw source content');
await fits();
}
async function noPrivateStorage(...values) {
const storage=await page.evaluate(()=>({...localStorage}));
for(const [key,value] of Object.entries(storage)) {
for(const secret of ['fixture-token',state.workspace.path,...values]) {
const encoded=JSON.stringify(secret).slice(1,-1);
assert(![key,value].some(v=>v.includes(secret)||v.includes(encoded)),
  'Browser progress leaked fixture content/path');
}
if(key.startsWith('careerroom.tutorial.')) {
const progress=JSON.parse(value);
const {completed,...navigation}=progress;
assert.deepEqual(Object.keys(navigation).sort(),['dismissed','screen','seen','version']);
if(completed!==undefined)assert.equal(completed,true);
assert.equal(progress.version,3);
assert.equal(progress.seen,true);assert.equal(typeof progress.dismissed,'boolean');
assert(['guide','welcome','source','edit','files','history','saved','codex','prompt','done'].includes(progress.screen));
}
}
}
// Returning users enter the source task from Help without replaying the introduction.
await sourceChoices();
assert((await page.locator('.onboarding-existing').innerText()).includes('등록된 취업 자료'));
assert.equal(await page.locator('#tutorial-file').isVisible(),false);
await page.getByRole('button',{name:'등록된 자료로 계속하기',exact:true}).click();
await screen('saved');await librarySummary();
await page.locator('.onboarding-panel[data-screen=saved]').getByRole('button',{name:/^Codex에서 (?:작성 시작하기|이어가기)$/}).click();
await screen('codex');
await page.getByRole('button',{name:'Codex에서 폴더 열기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.tutorial-open-result')?.textContent.includes('Manual Windows handoff'));
assert.equal(await page.locator('.tutorial-path').getAttribute('open'),'');
assert((await page.locator('.onboarding-connection').innerText()).includes('완료 처리하지 않아요'));
await page.getByRole('button',{name:'프로젝트 경로 복사',exact:true}).click();
assert.equal(copied,state.workspace.path);
assert.equal(state.workspace.confirmed,false);
await page.getByRole('button',{name:'폴더를 열었어요 · 다음',exact:true}).click();
await screen('prompt');
const setupPrompt=await page.locator('.onboarding-first-prompt').innerText();
await page.getByRole('button',{name:'첫 요청문 복사하기',exact:true}).click();
assert.equal(copied,setupPrompt);
assert(copied.startsWith('$career-room\n'));
assert.equal(state.workspace.confirmed,false);
await page.getByRole('button',{name:'Codex에 보냈어요',exact:true}).click();
await screen('done');
assert((await page.locator('.onboarding-connection').innerText()).includes('확인하지 못했어요'));
await page.getByRole('button',{name:'지원서 작성 요청 복사',exact:true}).click();
assert.equal(copied,writingPrompt);
assert.equal(await page.getByRole('link',{name:'저장된 결과는 지원서에서 확인하기',exact:true}).getAttribute('href'),'#applications');
assert.equal(posts.length,beforeTutorialPosts+1,JSON.stringify(posts.slice(beforeTutorialPosts)));
assert.equal(posts.at(-1)[0],'/api/workspace/open');
await page.reload(); await screen('guide');
assert.equal(await page.getByRole('heading',{name:'무엇을 도와드릴까요?',exact:true}).isVisible(),true);
assert.equal(await page.locator('.tutorial-guide-task').count(),5);
assert.equal(await page.getByRole('button',{name:'이전',exact:true}).isVisible(),false);
const download=await Promise.all([page.waitForEvent('download'),page.getByRole('button',{name:'전체 사용법 MD 받기',exact:true}).click()]);
const md=fs.readFileSync(await download[0].path(),'utf8').replace(/\r\n/g,'\n');
const expectedGuide=fs.readFileSync('packaging/처음사용_튜토리얼.md','utf8').replace(/\r\n/g,'\n');
assert.equal((md.match(/^## \d\./gm)||[]).length,6);
assert.equal((md.match(/^## 처음 사용: 웹 없이 스킬만 사용하기$/gm)||[]).length,1);
assert(md.includes('Mac')); assert(md.includes('Windows'));
assert(!md.includes('fixture-token')); assert(!md.includes(state.workspace.path));
await noPrivateStorage();
await page.getByRole('button',{name:'홈으로',exact:true}).click();
await page.locator('#view-home').waitFor({state:'visible'});
assert.equal(new URL(page.url()).hash,'#home');
assert.equal(posts.length,beforeTutorialPosts+1,'Reloading Help, downloading the guide and returning Home must not start work');
await page.evaluate(()=>location.hash='applications');
await openApplicationQuestion('a1',1);
await page.locator('.answer-body').first().waitFor({state:'visible'});
assert.equal(await page.locator('.answer-body').isVisible(),true);
assert.equal(await page.locator('.answer-body').textContent(),exact);
await page.getByRole('button',{name:'답변 본문 복사',exact:true}).click();
assert.equal(copied,exact);
// Each control copies only its own exact body, preserving spaces and paragraph breaks.
const secondExact='  다른 문항의 첫 문단\n\n둘째 문단과 **원문 표기**  \n';
state.applications[0].answers.push({number:2,question:'Second question',text:secondExact});
await page.waitForFunction(()=>document.querySelectorAll('.application-question-nav .answer-jump-button').length===2);
assert.equal(await page.locator('.answer-item').count(),1,'The selected question stays the default when another answer is saved');
assert.equal(await page.getByRole('button',{name:'전체 문항 보기',exact:true}).getAttribute('aria-pressed'),'false');
await page.getByRole('button',{name:'전체 문항 보기',exact:true}).click();
await page.waitForFunction(()=>document.querySelectorAll('.answer-item').length===2);
for(const [index,body] of [[0,exact],[1,secondExact]]) {
const answer=page.locator('.answer-item').nth(index);
assert.equal(await answer.locator('.answer-body').isVisible(),true);
assert.equal(await answer.locator('.answer-body').textContent(),body);
await answer.getByRole('button',{name:'답변 본문 복사',exact:true}).click();
assert.equal(copied,body);
const beforeModify=posts.length;
await answer.getByRole('button',{name:'이 문항 수정 요청 복사',exact:true}).click();
assert(copied.startsWith('$career-room\n'));
for(const value of ['지원서 ID: a1','회사: Fixture','직무: Engineer',`수정할 문항: ${index+1}.`]) assert(copied.includes(value));
assert(!copied.includes(`수정할 문항: ${2-index}.`));
assert.equal(posts.length,beforeModify,'Preparing a modification prompt must not start AI');
}
state.applications[0].answers.pop();
await page.waitForFunction(()=>document.querySelectorAll('.answer-item').length===1);
// Empty or missing review records cannot claim all checks passed.
state.applications[0].review={};
await page.waitForFunction(()=>document.querySelector('.application-review-status')?.textContent.includes('검토 기록 없음'));
assert(!(await page.locator('.application-warnings').innerText()).includes('모두 통과'));
delete state.applications[0].review;
await page.waitForFunction(()=>document.querySelector('.application-review-status')?.textContent.includes('제출 전 점검 · 미검토'));
// Reader commentary remains read-only and never changes the body copy payload.
assert((await page.locator('.application-warnings > .application-review-status:not(.application-writing-status)').innerText()).includes('미검토'));
state.applications[0].reader_review={status:'needs_confirmation',mode:'independent',rounds:2,
  issues:[{number:1,quote:'First line',category:'unexplained_project',reason:'목적 설명 필요',suggestion:'확인된 서비스 목적만 보충'}],
  questions:[{number:1,status:'needs_confirmation',mode:'independent',rounds:2}],note:'AI 기록이며 채용 평가 아님'};
await page.waitForTimeout(500);
await openReviews();
assert((await page.locator('[data-application-panel=reviews]').innerText()).includes('프로젝트 설명'));
assert((await page.locator('[data-application-panel=reviews]').innerText()).includes('독립 문맥 검토'));
await page.getByRole('button',{name:'답변 본문 복사',exact:true}).click(); assert.equal(copied,exact);
state.applications[0].reader_review={status:'stale',mode:null,questions:[],issues:[]};
await page.waitForTimeout(500);
await openReviews();
assert((await page.locator('[data-application-panel=reviews]').innerText()).includes('재검토 필요'));
await page.getByRole('button',{name:'답변 본문 복사',exact:true}).click(); assert.equal(copied,exact);
state.applications[0].reader_review={status:'reviewed',mode:'self',rounds:1,questions:[],issues:[]};
await page.waitForTimeout(500);
await openReviews();
assert((await page.locator('[data-application-panel=reviews]').innerText()).includes('독립 문맥 검토는 수행하지 않았습니다'));
await openManagement();
await Promise.all([page.waitForResponse(r=>r.url().endsWith('/status')),page.locator('.application-pipeline-select select').selectOption('applied')]);
assert(posts.some(([p,d])=>p.endsWith('/status')&&d.status==='applied'));
assert.equal(await page.locator('.application-pipeline-select select option').count(),9);
await page.locator('.submitted-version summary').click();
await page.locator('.submitted-version textarea').fill('Submitted\n\nexact body');
await page.getByRole('button',{name:'제출본 등록',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('#notice').textContent.includes('제출본 등록 완료'));
const submitted=posts.find(([p])=>p.endsWith('/submitted-version'))[1];
assert.match(submitted.request_id,/^[0-9a-f-]{36}$/); assert.equal(submitted.markdown,'Submitted\n\nexact body');
await page.evaluate(()=>location.hash='profile?tab=files');
await page.locator('#view-profile').waitFor({state:'visible'});
if(!await page.locator('.legacy-import').evaluate(el=>el.open)) await page.locator('.legacy-import > summary').click();
await page.locator('#import-folder').fill('C:\\fixtures');
await page.locator('#import-folder-form button[type=submit]').click();
await page.getByRole('button',{name:'선택한 파일 경로 복사'}).click();
assert.equal(copied,'C:\\fixture.txt');
await page.locator('#import-document-scope').selectOption('personal');
await page.getByRole('button',{name:'선택 자료 불러오기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('#notice').textContent.includes('원문 1개 저장'));
assert.equal(state.memories.length,0);
await page.locator('#view-profile').waitFor({state:'visible'});
await page.getByRole('tab',{name:'원문 자료',exact:true}).click();
await page.locator('#materials-filter').selectOption('all');
await page.waitForFunction(()=>document.querySelectorAll('#materials-list .material-item').length===4);
await page.locator('.materials-summary-toggle > summary').click();
assert((await page.locator('#materials-counts').innerText()).includes('개인 보관\n2개'));
// The legacy resume editor is retained in Space mode; Career uses the profile summary.
state.product_mode='space';
await page.waitForFunction(()=>document.body.dataset.product==='space');
await page.evaluate(()=>location.hash='profile?tab=profile');
await page.locator('#resume-file').setInputFiles({name:'fixture.txt',mimeType:'text/plain',buffer:Buffer.from('Sample text')});
await page.waitForFunction(()=>document.querySelector('#profile-form [name=resume]').value==='Extracted fixture text');
await page.locator('#profile-form textarea[name=resume]').fill('Synthetic unsaved text');
await page.waitForTimeout(500);
assert.equal(await page.locator('#profile-form textarea[name=resume]').inputValue(),'Synthetic unsaved text');
state.product_mode='career';
await page.waitForFunction(()=>document.body.dataset.product==='career');
await page.evaluate(()=>location.hash='jobs');
await page.locator('#jobs-saved-tab').click();
await page.locator('#jobs-saved-panel [data-open="job-dialog"]').click();
await page.locator('#job-form [name=title]').fill('Manual role');
await page.locator('#job-form [name=company]').fill('Fixture company');
await page.locator('#job-form [name=description]').fill('Manual original');
await page.locator('#job-form button[type=submit]').click();
await page.waitForFunction(()=>!document.querySelector('#job-dialog').open);
assert(posts.some(([p,d])=>p==='/api/jobs'&&d.description==='Manual original'&&!d.model));
// Legacy fallback still excludes question headings and non-answer sections.
state.applications=[{id:'legacy',status:'done',text:'## 문항 2 질문 제목\nLegacy body\n# 검토\nDo not copy'}];
await page.waitForTimeout(500);
await page.evaluate(()=>location.hash='applications');
await openApplicationQuestion('legacy',2);
await page.getByRole('button',{name:'답변 본문 복사',exact:true}).click(); assert.equal(copied,'Legacy body');
submittedSupported=false;
await openManagement();
await page.locator('.submitted-version summary').click();
await page.getByRole('button',{name:'제출본 등록',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('#errors').textContent.includes('이 서버는 제출본 등록을 지원하지 않습니다'));
assert.equal(posts.filter(([p])=>p.endsWith('/submitted-version')).at(-1)[1].markdown,undefined);
await page.locator('#errors button').click();
// Close the retained submission form: polling intentionally preserves its draft.
await page.locator('.submitted-version summary').click();
await page.evaluate(()=>location.hash='home');
await page.screenshot({path:'/tmp/career-codex-desktop.png',fullPage:true});
await page.setViewportSize({width:390,height:844});
await page.screenshot({path:'/tmp/career-codex-mobile.png',fullPage:true});
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
state.workspace.confirmed=true; state.workspace.last_seen='2026-10-11T14:04:08Z';
state.applications=[{id:'mobile-fixture',company:'가상 라이트랩',title:'신입 Python 백엔드 개발자',status:'done',
  answers:[{number:1,question:'지원 동기와 직무 선택 이유를 작성해 주세요. (500자 이내)',text:exact}],
  reader_review:{status:'needs_confirmation',mode:'self',rounds:1,questions:[{number:1,status:'needs_confirmation',mode:'self',rounds:1}],
    issues:[{number:1,quote:'First line',category:'missing_context',reason:'프로젝트 목적이 불명확합니다.',suggestion:'확인된 서비스 목적만 보충하세요.'}]}}];
await page.evaluate(()=>location.hash='applications');
await page.waitForFunction(()=>document.querySelector('#applications-list').textContent.includes('가상 라이트랩'));
await openApplicationQuestion('mobile-fixture',1);
await page.locator('.answer-body').first().waitFor({state:'visible'});
assert.equal(await page.locator('.answer-body').isVisible(),true);
await openReviews();
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await page.getByRole('button',{name:'답변 본문 복사',exact:true}).click();
await page.waitForFunction(async expected=>await window.getCopyResult()===expected,exact);
assert.equal(copied,exact);
assert.deepEqual(errors,[]);
// Fresh first use and deliberate deep links run in isolated browser contexts.
async function emptyWorkspace(name) {
// Pause the prior fixture before switching its synthetic workspace under a live poll.
await page.evaluate(()=>window.fixturePausePolling=true);
state.product_mode='career'; delete state.demo;
state.workspace={path:'C:\\fixture-onboarding-'+name,confirmed:false,platform:'win32'};
state.profile={};state.jobs=[];state.applications=[];state.memories=[];
state.materials={counts:{active:1,shared:0,personal:1},documents:[
{id:'private-fixture',scope:'personal',status:'active',doc_type:'reference',
source:{folder:'C:\\fixture-folder',path:'private.md'},sha256:'f'.repeat(64),length:70}]};
state.materials.documents[0].text='PRIVATE_RAW_BODY_MUST_NOT_RENDER';
}
async function freshPage(url='/') {
await page.close();page=await browser.newPage({viewport:{width:390,height:844}});
page.setDefaultTimeout(5000);page.setDefaultNavigationTimeout(8000);
page.on('pageerror',e=>errors.push(e.message));
await page.exposeFunction('captureCopy',s=>copied=s);
await page.exposeFunction('getCopyResult',()=>copied);
await page.addInitScript(()=>{
Object.defineProperty(navigator,'clipboard',{value:{writeText:s=>window.captureCopy(s)}});
const interval=window.setInterval.bind(window);
window.setInterval=(fn,ms,...args)=>interval(ms===3000?()=>{if(!window.fixturePausePolling)fn(...args);}:fn,ms===3000?200:ms,...args);
});
await page.route('**/*',routeFixture);
await page.goto('http://localhost:4179'+url);
}
async function goHomeWithoutHash() {
await page.goto('http://localhost:4179/?fixture='+ ++workspaceVisit);
}
await emptyWorkspace('new');
await freshPage('/#applications');
await page.locator('#view-applications').waitFor({state:'visible'});
await page.waitForTimeout(150);
assert(page.url().endsWith('#applications'));
await freshPage();
await screen('welcome');await welcomeIdentity();await fits();
assert.equal(hasMaterials(),false);
await page.screenshot({path:'/tmp/career-onboarding-welcome-mobile.png',fullPage:true});
// Enter and Tab can complete the main choices, with focus moved to each screen title.
await page.getByRole('button',{name:'내 자료로 시작하기',exact:true}).focus();
await page.keyboard.press('Enter');await sourceChoices();await fits();
assert.equal(await page.evaluate(()=>document.activeElement.id),'tutorial-step-title');
for(let i=0;i<3;i++)await page.keyboard.press('Tab');
assert((await page.evaluate(()=>document.activeElement.textContent)).includes('파일 없이 직접 적기'));
await page.keyboard.press('Enter');await screen('edit');await fits();
assert.equal(await page.evaluate(()=>document.activeElement.id),'tutorial-step-title');
assert.equal(await page.locator('#tutorial-text').inputValue(),'');
assert.equal(await page.locator('[name=tutorial-text-scope][value=shared]').isChecked(),true);
assert.equal(await page.getByRole('button',{name:'이 내용 저장하기',exact:true}).isDisabled(),true);
const draft='  Synthetic unsaved experience\n\nExact role and result  \n';
await page.locator('#tutorial-text').fill(draft);
await page.locator('#tutorial-text').evaluate(el=>{
window.fixtureDraftNode=el;el.focus();el.setSelectionRange(8,15,'backward');
});
// A poll can contain newer persisted profile data without replacing the raw-document editor/cursor.
state.profile={resume:'Fixture prior source',role:'Fixture role'};
await page.waitForTimeout(500);
assert.deepEqual(await page.locator('#tutorial-text').evaluate(el=>({
same:el===window.fixtureDraftNode,value:el.value,start:el.selectionStart,
end:el.selectionEnd,direction:el.selectionDirection,focused:document.activeElement===el
})),{same:true,value:draft,start:8,end:15,direction:'backward',focused:true});
await noPrivateStorage(draft,'Fixture prior source');
await page.screenshot({path:'/tmp/career-onboarding-edit-mobile.png',fullPage:true});
// A failed save is not completion and retains the complete editable draft.
const beforeProfile=textPosts().length, beforeSuccesses=textSuccesses;
failText=true;
await page.getByRole('button',{name:'이 내용 저장하기',exact:true}).click();
await page.locator('.onboarding-error').waitFor();
assert((await page.locator('.onboarding-error').innerText()).includes('Synthetic raw material save failed'));
await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),draft);
assert.equal(await page.locator('#tutorial-text').isEnabled(),true);
assert.equal(await page.evaluate(()=>document.activeElement.className),'onboarding-error');
assert.equal(state.profile.resume,'Fixture prior source');
assert.equal(textPosts().length,beforeProfile+1);
assert.equal(textSuccesses,beforeSuccesses);
assert.equal(await page.locator('.onboarding-panel').getAttribute('aria-busy'),null);
// Hold the retry response to verify busy state blocks duplicate saves and navigation.
failText=false;textGate=new Promise(resolve=>releaseText=resolve);
const retryRequest=page.waitForRequest(r=>r.method()==='POST'&&r.url().endsWith('/api/materials/text'));
await page.getByRole('button',{name:'이 내용 저장하기',exact:true}).click();await retryRequest;
assert.equal(await page.locator('.onboarding-panel').getAttribute('aria-busy'),'true');
assert.equal(await page.getByRole('button',{name:'저장하고 있어요…',exact:true}).isDisabled(),true);
assert.equal(await page.getByRole('button',{name:'나중에 하기',exact:true}).isDisabled(),true);
assert.equal(await page.getByRole('button',{name:'이전',exact:true}).isDisabled(),true);
await page.getByRole('button',{name:'저장하고 있어요…',exact:true}).dispatchEvent('click');
await page.waitForTimeout(100);
assert.equal(textPosts().length,beforeProfile+2);
await noPrivateStorage(draft);
releaseText();textGate=null;await screen('saved');await fits();
assert.equal(textSuccesses,beforeSuccesses+1);
assert.equal(textPosts().length,beforeProfile+2);
assert.equal(textPosts().at(-1)[1].text,draft);
assert.equal(typeof textPosts().at(-1)[1].title,'string');
assert.equal(textPosts().at(-1)[1].scope,'shared');
assert.equal(state.materials.documents.at(-1).text,draft);
assert.equal(state.profile.resume,'Fixture prior source');
assert.equal(profilePosts().length,0);
assert.equal(state.profile.role,'Fixture role');assert.equal(state.readiness.has_materials,true);
assert((await page.locator('.onboarding-saved').innerText()).includes('원문'));
await librarySummary();
// Returning users choose their next task; saved sources remain available without reimporting.
const beforeSavedReload=posts.length;
await page.reload();await screen('guide');
await sourceChoices();
await page.getByRole('button',{name:'등록된 자료로 계속하기',exact:true}).click();
await screen('saved');await librarySummary();
assert.equal(posts.length,beforeSavedReload,'Revisiting saved sources must not save or analyze them again');
await page.locator('.onboarding-panel[data-screen=saved]').getByRole('button',{name:/^Codex에서 (?:작성 시작하기|이어가기)$/}).click();await screen('codex');await fits();
await page.reload();await screen('guide');
await page.getByRole('button',{name:'Codex 작성 안내',exact:true}).click();await screen('codex');
const beforeOpen=posts.length;
await page.getByRole('button',{name:'Codex에서 폴더 열기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.tutorial-open-result')?.textContent.includes('Manual Windows handoff'));
assert.equal(posts.length,beforeOpen+1);assert.equal(posts.at(-1)[0],'/api/workspace/open');
assert.equal(await page.locator('.tutorial-path').getAttribute('open'),'');
assert((await page.locator('.tutorial-project-path').innerText()).includes(state.workspace.path));
await page.getByRole('button',{name:'프로젝트 경로 복사',exact:true}).click();assert.equal(copied,state.workspace.path);
assert.equal(state.workspace.confirmed,false);
assert((await page.locator('.onboarding-connection').innerText()).includes('완료 처리하지 않아요'));
await page.getByRole('button',{name:'폴더를 열었어요 · 다음',exact:true}).click();await screen('prompt');await fits();
assert.equal(await page.getByRole('button',{name:'Codex에 보냈어요',exact:true}).isVisible(),false);
const firstPrompt=await page.locator('.onboarding-first-prompt').innerText();
await page.getByRole('button',{name:'첫 요청문 복사하기',exact:true}).click();
assert.equal(copied,firstPrompt);assert.equal(state.workspace.confirmed,false);
assert((await page.locator('.onboarding-copy-state').innerText()).includes('복사했어요'));
await page.screenshot({path:'/tmp/career-onboarding-prompt-mobile.png',fullPage:true});
await page.reload();await screen('guide');
await page.getByRole('button',{name:'Codex 작성 안내',exact:true}).click();await screen('codex');
await page.locator('.tutorial-path > summary').click();
await page.getByRole('button',{name:'직접 폴더를 열었어요',exact:true}).click();await screen('prompt');
assert.equal(await page.getByRole('button',{name:'Codex에 보냈어요',exact:true}).isVisible(),false);
await page.getByRole('button',{name:'첫 요청문 복사하기',exact:true}).focus();await page.keyboard.press('Enter');
await page.getByRole('button',{name:'Codex에 보냈어요',exact:true}).click();await screen('done');await fits();
assert((await page.locator('.onboarding-connection').innerText()).includes('확인하지 못했어요'));
assert.equal(state.workspace.confirmed,false);
await noPrivateStorage(draft,'Fixture prior source');
await page.getByRole('button',{name:'커리어룸 홈으로',exact:true}).click();
await page.reload();await page.locator('#view-home').waitFor({state:'visible'});
assert(page.url().endsWith('#home'));
// Adding sources after completing onboarding must open source choices, not resume the done screen.
await page.locator('#home-add-materials').focus();await page.keyboard.press('Enter');
await screen('source');
assert.equal(await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).isVisible(),true);
assert.equal(await page.getByRole('button',{name:/파일 없이 직접 적기/}).isVisible(),true);
await noPrivateStorage(draft,'Fixture prior source');
await page.getByRole('button',{name:'나중에 하기',exact:true}).click();

// An individual workspace remembers its opt-out; another empty workspace starts fresh.
await emptyWorkspace('skip');await goHomeWithoutHash();
await screen('welcome');
await page.locator('.onboarding-help summary').click();
const skillPrompt=await page.locator('.onboarding-code').innerText(), beforeSkill=posts.length;
await page.getByRole('button',{name:'스킬 시작 요청 복사',exact:true}).click();
assert.equal(copied,skillPrompt);assert(copied.startsWith('$career-room\n'));
assert(copied.includes('setup'));assert.equal(posts.length,beforeSkill);
await page.getByRole('button',{name:'나중에 하기',exact:true}).click();
await page.reload();await page.locator('#view-home').waitFor({state:'visible'});
assert(page.url().endsWith('#home'));
assert.equal(await page.locator('#tutorial-entry').isVisible(),false);
await page.locator('#nav-toggle').click();
await page.getByRole('link',{name:'사용 안내',exact:true}).click();await sourceChoices();
await page.getByRole('button',{name:'나중에 하기',exact:true}).click();
await emptyWorkspace('other');await goHomeWithoutHash();await screen('welcome');
await emptyWorkspace('skip');await goHomeWithoutHash();await page.locator('#view-home').waitFor({state:'visible'});
assert(page.url().endsWith('#home'));
await emptyWorkspace('space');state.product_mode='space';
await goHomeWithoutHash();await page.locator('#view-home').waitFor({state:'visible'});
assert.equal(await page.locator('#tutorial-entry').isVisible(),false);
await emptyWorkspace('demo');state.demo={synthetic:true};
await goHomeWithoutHash();await page.locator('#view-home').waitFor({state:'visible'});
assert(page.url().endsWith('#home'));

// A folder scan must use its ticket and checked paths, preserving actual saved scopes.
await emptyWorkspace('folder');await goHomeWithoutHash();await screen('welcome');
await page.getByRole('button',{name:'내 자료로 시작하기',exact:true}).click();await sourceChoices();
scanResponse={scan_id:'fixture-scan-wizard',files:[
{path:'private.md',status:'duplicate'},{path:'experience.md',status:'ready'},
{path:'excluded.md',status:'ready'},{path:'sensitive.md',status:'sensitive'}]};
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();
await page.locator('.onboarding-manual-folder[open]').waitFor();
assert.equal(await page.locator('.onboarding-folder-form input').evaluate(el=>document.activeElement===el),true);
await page.locator('.onboarding-folder-form input').fill('C:\\fixture-folder');
await page.getByRole('button',{name:'이 폴더 확인하기',exact:true}).click();await screen('files');await fits();
assert.deepEqual(posts.filter(([p])=>p==='/api/import/scan').at(-1)[1],{folder:'C:\\fixture-folder'});
const check=name=>page.locator('.onboarding-file-row').filter({has:page.locator('strong',{hasText:name})}).locator('input');
assert.equal(await page.locator('[name=tutorial-files-scope][value=shared]').isChecked(),true);
assert.equal(await check('experience.md').isChecked(),true);
assert.equal(await check('private.md').isChecked(),false);
assert.equal(await check('sensitive.md').isDisabled(),true);
await check('experience.md').uncheck();await check('excluded.md').uncheck();
assert.equal(await page.locator('.onboarding-footer button').isDisabled(),true);
await check('private.md').check();
const privateBefore=JSON.stringify(state.materials.documents[0]), beforeImports=documentPosts().length;
await check('private.md').evaluate(el=>{window.fixtureCheckbox=el;el.focus();});
await page.waitForTimeout(500);
assert.equal(await check('private.md').evaluate(el=>el===window.fixtureCheckbox&&document.activeElement===el&&el.checked),true);
assert.equal(await check('experience.md').isChecked(),false);
await noPrivateStorage('C:\\fixture-folder','private.md','fixture-scan-wizard');
await page.screenshot({path:'/tmp/career-onboarding-files-mobile.png',fullPage:true});
await page.getByRole('button',{name:'선택한 1개 저장하기',exact:true}).click();await screen('saved');
assert((await page.locator('.onboarding-saved').innerText()).includes('개인 보관 1개'));
assert.equal(await page.locator('.onboarding-panel[data-screen=saved]').getByRole('button',{name:/^Codex에서 (?:작성 시작하기|이어가기)$/}).count(),0);
assert.equal(state.materials.counts.shared,0);assert.equal(state.readiness.has_materials,false);
assert.equal(await page.evaluate(()=>window.CareerTutorial.hasMaterials({readiness:{has_materials:false},materials:{counts:{shared:0,personal:1}},profile:{}})),false);
assert.equal(JSON.stringify(state.materials.documents[0]),privateBefore);
assert.equal(documentPosts().length,beforeImports+1);
assert.deepEqual(documentPosts().at(-1)[1],{paths:['private.md'],scope:'shared',scan_id:'fixture-scan-wizard'});
// A duplicate-only receipt preserves private scope. Add a usable file separately.
await page.getByRole('button',{name:'자료 더 가져오기',exact:true}).click();await sourceChoices(true);
pickedFolder={folder:'C:\\fixture-folder'};
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await screen('files');
await check('private.md').check();await check('excluded.md').uncheck();
assert.equal(await check('experience.md').isChecked(),true);
await page.getByRole('button',{name:'선택한 2개 저장하기',exact:true}).click();await screen('saved');
assert.deepEqual(documentPosts().at(-1)[1],{paths:['experience.md','private.md'],scope:'shared',scan_id:'fixture-scan-wizard'});
assert.equal(state.materials.counts.shared,1);assert.equal(state.materials.counts.personal,1);
assert.equal(state.materials.documents.find(d=>d.source.path==='experience.md').scope,'shared');
assert(!state.materials.documents.some(d=>d.source.path==='excluded.md'||d.source.path==='sensitive.md'));
assert.equal(JSON.stringify(state.materials.documents[0]),privateBefore);
assert.equal(state.readiness.has_materials,true);assert.deepEqual(state.profile,{});assert.equal(state.memories.length,0);
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 1개'));
assert((await page.locator('.onboarding-saved').innerText()).includes('개인 보관 1개'));
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 1개 · 이미 보관 1개'));
await librarySummary();
await page.reload();await screen('guide');
await sourceChoices();
await page.getByRole('button',{name:'등록된 자료로 계속하기',exact:true}).click();
await screen('saved');await librarySummary();
await noPrivateStorage('C:\\fixture-folder','fixture-scan-wizard');

// Adding from saved opens the optional choices immediately and keeps a cancel exit.
const firstFolderDocument=JSON.stringify(state.materials.documents.find(d=>d.scope==='shared'));
await page.getByRole('button',{name:'자료 더 가져오기',exact:true}).click();await sourceChoices(true);
pickedFolder={};
const beforeCancel=posts.length;
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();
await page.waitForFunction(()=>document.querySelector('.onboarding-picker-status')?.textContent.includes('취소'));
await sourceChoices(true);
assert.equal(posts.length,beforeCancel+1);assert.equal(posts.at(-1)[0],'/api/pick-materials');
await page.getByRole('button',{name:'등록된 자료로 계속하기',exact:true}).click();
await screen('saved');await librarySummary();
assert.equal(posts.length,beforeCancel+1);

// Another folder is additive even when it contains the same relative filename.
const secondFolder='C:\\fixture-folder-two\\지원자료\\long-original-folder-name';
scanResponse={scan_id:'fixture-scan-wizard-second',files:[
{path:'experience.md',status:'ready',sha256:'1'.repeat(64)},
{path:'nested/resume.md',status:'ready',sha256:'2'.repeat(64)}]};
pickedFolder={folder:secondFolder};
await page.getByRole('button',{name:'자료 더 가져오기',exact:true}).click();await sourceChoices(true);
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await screen('files');await fits();
assert.deepEqual(posts.filter(([p])=>p==='/api/import/scan').at(-1)[1],{folder:secondFolder});
const beforeSecondImport=documentPosts().length;
afterImport=()=>{stateGate=new Promise(resolve=>releaseState=resolve);};
const blockedRefresh=page.waitForRequest(r=>!!stateGate&&r.method()==='GET'&&r.url().endsWith('/api/state'));
await page.getByRole('button',{name:'선택한 2개 저장하기',exact:true}).click();await blockedRefresh;
await page.waitForTimeout(100);
assert.equal(await page.locator('.onboarding-panel').getAttribute('data-screen'),'files');
assert.equal(await page.locator('.onboarding-panel').getAttribute('aria-busy'),'true');
assert.equal(documentPosts().length,beforeSecondImport+1);
releaseState();stateGate=null;await screen('saved');await librarySummary();
assert.equal(documentPosts().length,beforeSecondImport+1);
assert.deepEqual(documentPosts().at(-1)[1],{paths:['experience.md','nested/resume.md'],scope:'shared',scan_id:'fixture-scan-wizard-second'});
assert.equal(state.materials.counts.shared,3);assert.equal(state.materials.counts.personal,1);
assert.equal(JSON.stringify(state.materials.documents.find(d=>d.scope==='shared')),firstFolderDocument);
assert.equal(state.materials.documents.filter(d=>d.source.path==='experience.md').length,2);
assert.equal(JSON.stringify(state.materials.documents[0]),privateBefore);
// The receipt describes this import; the live library describes all collected sources.
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 2개'));
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 2개 · 이미 보관 0개'));
assert.equal(await page.locator('.onboarding-library h2').innerText(),'취업 자료 3개');

// Reimporting shared files and a personal duplicate never inflates counts or scope.
scanResponse={scan_id:'fixture-scan-wizard-dedup',files:[
{path:'experience.md',status:'duplicate',sha256:'1'.repeat(64)},
{path:'nested/resume.md',status:'duplicate',sha256:'2'.repeat(64)},
{path:'private-copy.md',status:'duplicate',sha256:'f'.repeat(64)}]};
await page.getByRole('button',{name:'자료 더 가져오기',exact:true}).click();await sourceChoices(true);
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await screen('files');
assert.equal(await page.locator('.onboarding-footer button').isDisabled(),true);
for(const name of ['experience.md','nested/resume.md','private-copy.md']) await check(name).check();
const beforeDedup=JSON.stringify(state.materials.documents), beforeDedupImports=documentPosts().length;
await page.getByRole('button',{name:'선택한 3개 저장하기',exact:true}).click();await screen('saved');await librarySummary();
assert.equal(documentPosts().length,beforeDedupImports+1);
assert.deepEqual(documentPosts().at(-1)[1],{paths:['experience.md','nested/resume.md','private-copy.md'],scope:'shared',scan_id:'fixture-scan-wizard-dedup'});
assert.equal(JSON.stringify(state.materials.documents),beforeDedup);
assert.equal(state.materials.counts.shared,3);assert.equal(state.materials.counts.personal,1);
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 0개'));
assert((await page.locator('.onboarding-saved').innerText()).includes('개인 보관 1개'));
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 0개 · 이미 보관 3개'));
assert.equal(await page.locator('.onboarding-library h2').innerText(),'취업 자료 3개');

// A committed folder import remains successful when only its metadata GET fails.
pickedFolder={folder:'C:\\fixture-folder-three'};
scanResponse={scan_id:'fixture-scan-wizard-refresh-failure',files:[
{path:'application.md',status:'ready',sha256:'3'.repeat(64)}]};
await page.getByRole('button',{name:'자료 더 가져오기',exact:true}).click();await sourceChoices(true);
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await screen('files');
const beforeRefreshFailure=documentPosts().length;
afterImport=()=>{failState=true;};
await page.getByRole('button',{name:'선택한 1개 저장하기',exact:true}).click();await screen('saved');
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 1개'));
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 1개 · 이미 보관 0개'));
assert((await page.locator('.onboarding-refresh-warning').innerText()).includes('저장은 완료'));
assert.equal(await page.locator('.onboarding-error').count(),0);
assert.equal(await page.getByRole('button',{name:'내 자료에서 확인하기',exact:true}).isEnabled(),true);
assert.equal(await page.getByRole('button',{name:'Codex에서 이어가기',exact:true}).isEnabled(),true);
assert.equal(await page.locator('.onboarding-library h2').innerText(),'전체 목록 다시 확인 필요');
assert((await page.locator('.onboarding-library').innerText()).includes('마지막으로 확인한 취업 자료 3개'));
assert.equal(state.materials.counts.shared,4);
await page.waitForTimeout(500);
assert.equal(documentPosts().length,beforeRefreshFailure+1);
// A failed list retry is read-only too; reconnecting updates metadata without another POST.
const beforeReadOnlyRetry=posts.length;
await page.getByRole('button',{name:'목록 다시 확인',exact:true}).click();
await page.locator('.onboarding-error').waitFor();
assert((await page.locator('.onboarding-error').innerText()).includes('Synthetic metadata refresh failed'));
assert.equal(posts.length,beforeReadOnlyRetry);
// Keep the explicit retry focused while polling observes reconnection.
await page.getByRole('button',{name:'목록 다시 확인',exact:true}).focus();
failState=false;
await page.getByRole('button',{name:'목록 다시 확인',exact:true}).click();
await page.locator('.onboarding-refresh-warning').waitFor({state:'detached'});
await librarySummary();
assert.equal(posts.length,beforeReadOnlyRetry);
assert.equal(documentPosts().length,beforeRefreshFailure+1);
assert.equal(JSON.stringify(state.materials.documents[0]),privateBefore);
// A poll refreshes an open metadata list without collapsing it or rendering raw bodies.
const updatedFolder='C:\\fixture-folder-three\\원본 위치 확인';
state.materials.documents.at(-1).source.folder=updatedFolder;
await page.waitForFunction(folder=>[...document.querySelectorAll('.onboarding-material-row')]
  .some(row=>row.textContent.includes(folder)),updatedFolder);
assert.equal(await page.locator('.onboarding-library details').evaluate(el=>el.open),true);
await librarySummary();
await page.screenshot({path:'/tmp/career-onboarding-library-mobile.png',fullPage:true});
await noPrivateStorage(secondFolder,'fixture-scan-wizard-second','fixture-scan-wizard-dedup',
  'fixture-scan-wizard-refresh-failure','PRIVATE_RAW_BODY_MUST_NOT_RENDER','SHARED_RAW_BODY_MUST_NOT_RENDER');

// File extraction stays an editable draft until raw document save; neither draft nor scans survive reload.
await page.getByRole('button',{name:'이전',exact:true}).click();await sourceChoices();
await expandOptionalSources();
const beforeFileProfile=textPosts().length;
await page.locator('#tutorial-file').setInputFiles({name:'wizard-fixture.txt',mimeType:'text/plain',buffer:Buffer.from('Sample wizard source')});
await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),'Extracted fixture text');
assert((await page.locator('.onboarding-file-name').innerText()).includes('wizard-fixture.txt'));
assert.equal(textPosts().length,beforeFileProfile);
await page.locator('#tutorial-text').fill('Edited synthetic file text');
await noPrivateStorage('Edited synthetic file text','wizard-fixture.txt');
page.once('dialog',dialog=>dialog.accept());
await page.reload();await sourceChoices();
assert.equal(await page.locator('#tutorial-text').count(),0);
assert.equal(textPosts().length,beforeFileProfile);
await expandOptionalSources();
await page.locator('#tutorial-file').setInputFiles({name:'wizard-fixture.txt',mimeType:'text/plain',buffer:Buffer.from('Sample wizard source')});
await screen('edit');
await page.locator('#tutorial-text').fill('Edited synthetic file text');
afterText=()=>{failState=true;};
await page.getByRole('button',{name:'이 내용 저장하기',exact:true}).click();await screen('saved');
assert.equal(state.profile.resume,undefined);
assert.equal(textPosts().at(-1)[1].text,'Edited synthetic file text');
assert.equal(textPosts().at(-1)[1].title,'wizard-fixture.txt');
assert.equal(textPosts().at(-1)[1].scope,'shared');
assert.equal(state.materials.documents.at(-1).text,'Edited synthetic file text');
assert.equal(profilePosts().length,0);
assert.equal(textPosts().length,beforeFileProfile+1);
assert((await page.locator('.onboarding-saved').innerText()).includes('원문'));
assert((await page.locator('.onboarding-refresh-warning').innerText()).includes('저장은 완료'));
assert.equal(await page.locator('.onboarding-error').count(),0);
assert.equal(await page.locator('#tutorial-text').count(),0);
await page.waitForTimeout(500);
assert.equal(textPosts().length,beforeFileProfile+1);
assert.equal(await page.locator('.onboarding-library h2').innerText(),'전체 목록 다시 확인 필요');
const beforeProfilePoll=posts.length;
failState=false;
await page.waitForFunction(()=>document.querySelector('.onboarding-library h2')?.textContent==='취업 자료 5개');
assert((await page.locator('.onboarding-refresh-warning').innerText()).includes('전체 목록을 다시 확인했어요'));
assert.equal(await page.getByRole('button',{name:'목록 다시 확인',exact:true}).isVisible(),false);
await librarySummary();
assert.equal(posts.length,beforeProfilePoll);assert.equal(textPosts().length,beforeFileProfile+1);
await page.getByRole('button',{name:'이전',exact:true}).click();await sourceChoices();
await expandOptionalSources();
pickedFolder={folder:'C:\\fixture-folder'};
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await screen('files');
const beforeScanReload=posts.length;
page.once('dialog',dialog=>dialog.accept());
await page.reload();await screen('guide');
assert.equal(await page.locator('.onboarding-files').count(),0);assert.equal(posts.length,beforeScanReload);
await noPrivateStorage('Edited synthetic file text','wizard-fixture.txt','C:\\fixture-folder','fixture-scan-wizard');
await sourceChoices();
// Returning from an unfinished experience preserves the draft and the open choices.
await expandOptionalSources();
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await screen('edit');
assert((await page.locator('.onboarding-lead').innerText()).includes('두루뭉술하게'));
assert((await page.locator('.onboarding-writing-hint').innerText()).includes('지금 다 갖출 필요'));
assert((await page.locator('.onboarding-writing-hint').innerText()).includes('조금씩 정리'));
const unfinished='  가상으로 쓰는 아직 정리하지 않은 경험\n\n역할과 날짜는 다음에 확인  ';
const beforeBackProfiles=textPosts().length;
await page.locator('#tutorial-text').fill(unfinished);
await page.getByRole('button',{name:'이전',exact:true}).click();await sourceChoices(true);
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),unfinished);
await page.goBack();await sourceChoices(true);
await page.goForward();await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),unfinished);
assert.equal(textPosts().length,beforeBackProfiles);
await noPrivateStorage(unfinished);
await page.getByRole('button',{name:'이전',exact:true}).click();await sourceChoices(true);
// Native folder selection may take time; it must not lock typing or navigation.
pickerGate=new Promise(resolve=>releasePicker=resolve);pickedFolder={folder:'/late-picker-folder'};
const beforeLateScans=posts.filter(([p])=>p==='/api/import/scan').length;
const pickerStarted=page.waitForRequest(r=>r.method()==='POST'&&r.url().endsWith('/api/pick-materials'));
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await pickerStarted;
assert.equal(await page.getByRole('button',{name:'이전',exact:true}).isEnabled(),true);
assert.equal(await page.getByRole('button',{name:/파일 없이 직접 적기/}).isEnabled(),true);
assert.equal(await page.locator('.onboarding-panel').getAttribute('aria-busy'),null);
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),unfinished);
const lateResponse=page.waitForResponse(r=>r.url().endsWith('/api/pick-materials'));
releasePicker();pickerGate=null;await lateResponse;
await page.waitForTimeout(100);await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),unfinished);
assert.equal(posts.filter(([p])=>p==='/api/import/scan').length,beforeLateScans);
await page.getByRole('button',{name:'이전',exact:true}).click();await sourceChoices(true);
pickedFolder={};
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();
await page.waitForFunction(()=>document.querySelector('.onboarding-picker-status')?.textContent.includes('취소'));
await sourceChoices(true);
assert.equal(textPosts().length,beforeBackProfiles);
assert.equal(await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).isEnabled(),true);
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),unfinished);
await page.locator('#tutorial-text').fill('');
// Native multi-select combines roots and individual files in one confirmation list.
await emptyWorkspace('multiple-selection');await freshPage();await screen('welcome');
await page.getByRole('button',{name:'내 자료로 시작하기',exact:true}).click();await sourceChoices();
const folderA='/fixture/folder-a',folderB='/fixture/folder-b';
const aggregate=[
{path:'key-a',name:'experience.md',source_path:'experience.md',folder:folderA,status:'ready',sha256:'1'.repeat(64)},
{path:'key-b',name:'experience.md',source_path:'experience.md',folder:folderB,status:'ready',sha256:'2'.repeat(64)},
{path:'key-copy',name:'copy.md',source_path:'copy.md',folder:folderB,status:'duplicate',sha256:'1'.repeat(64)}];
pickedFolder={kind:'folders',paths:[folderA,folderB]};
scanResponse={scan_id:'fixture-multiple-folders',files:aggregate};
const beforeMultiDocs=documentPosts().length,beforeMultiProfiles=textPosts().length;
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await screen('files');
assert.deepEqual(posts.filter(([p])=>p==='/api/pick-materials').at(-1)[1],{kind:'folders'});
assert.deepEqual(posts.filter(([p])=>p==='/api/import/scan').at(-1)[1],{folders:[folderA,folderB],files:[]});
assert.equal(await page.locator('.onboarding-file-row strong').allTextContents().then(names=>names.filter(n=>n==='experience.md').length),2);
assert((await page.locator('.onboarding-file-row').nth(0).innerText()).includes(folderA));
assert((await page.locator('.onboarding-file-row').nth(1).innerText()).includes(folderB));
await page.locator('.onboarding-file-row').nth(0).locator('input').uncheck();
assert.equal(await page.locator('.onboarding-file-row').nth(2).locator('input').isChecked(),false);
const external=['/fixture/loose/resume.md','/fixture/other/application.md'];
pickedFolder={kind:'files',paths:external};
scanResponse={scan_id:'fixture-multiple-mixed',files:[...aggregate,
{path:'key-x',name:'resume.md',source_path:'resume.md',folder:'/fixture/loose',status:'ready',sha256:'3'.repeat(64)},
{path:'key-y',name:'application.md',source_path:'application.md',folder:'/fixture/other',status:'ready',sha256:'4'.repeat(64)}]};
await page.getByRole('button',{name:'파일 더 고르기',exact:true}).click();await screen('files');
await page.getByRole('button',{name:'선택한 3개 저장하기',exact:true}).waitFor();
assert.deepEqual(posts.filter(([p])=>p==='/api/pick-materials').at(-1)[1],{kind:'files'});
assert.deepEqual(posts.filter(([p])=>p==='/api/import/scan').at(-1)[1],{folders:[folderA,folderB],files:external});
assert.equal(await page.locator('.onboarding-file-row').nth(0).locator('input').isChecked(),false);
assert.equal(documentPosts().length,beforeMultiDocs);
pickedFolder={kind:'files',paths:[]};
await page.getByRole('button',{name:'파일 더 고르기',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.onboarding-picker-status')?.textContent.includes('취소'));
await screen('files');assert.equal(await page.getByRole('button',{name:'선택한 3개 저장하기',exact:true}).isEnabled(),true);
await fits();await noPrivateStorage(folderA,folderB,...external,'key-x');
failDocuments=true;
await page.getByRole('button',{name:'선택한 3개 저장하기',exact:true}).click();await page.locator('.onboarding-error').waitFor();
await screen('files');assert.equal(await page.locator('.onboarding-files input[type=checkbox]:checked').count(),3);
failDocuments=false;
await page.getByRole('button',{name:'선택한 3개 저장하기',exact:true}).click();await screen('saved');await librarySummary();
assert.deepEqual(documentPosts().at(-1)[1],{paths:['key-b','key-x','key-y'],scope:'shared',scan_id:'fixture-multiple-mixed'});
assert.equal(textPosts().length,beforeMultiProfiles);
assert.equal(state.materials.counts.shared,3);
assert.deepEqual(state.materials.documents.filter(d=>d.scope==='shared').map(d=>d.source),[
{folder:folderB,path:'experience.md'},{folder:'/fixture/loose',path:'resume.md'},{folder:'/fixture/other',path:'application.md'}]);
// Personal direct input is an explicit choice and remains outside career readiness.
await emptyWorkspace('personal-text');await freshPage();await screen('welcome');
await page.getByRole('button',{name:'내 자료로 시작하기',exact:true}).click();await sourceChoices();
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await screen('edit');
assert.equal(await page.locator('[name=tutorial-text-scope][value=shared]').isChecked(),true);
const privateDraft='  Synthetic personal note\n\nPreserve privacy and paragraphs  \n';
await page.locator('#tutorial-text').fill(privateDraft);
await page.locator('[name=tutorial-text-scope][value=personal]').check();
failText=true;
await page.getByRole('button',{name:'이 내용 저장하기',exact:true}).click();
await page.locator('.onboarding-error').waitFor();
assert.equal(await page.locator('#tutorial-text').inputValue(),privateDraft);
assert.equal(await page.locator('[name=tutorial-text-scope][value=personal]').isChecked(),true);
assert.equal(state.materials.counts.shared,0);
failText=false;
await page.getByRole('button',{name:'이 내용 저장하기',exact:true}).click();await screen('saved');
assert.equal(textPosts().at(-1)[1].text,privateDraft);assert.equal(textPosts().at(-1)[1].scope,'personal');
assert.equal(state.materials.documents.at(-1).text,privateDraft);
assert.deepEqual(state.profile,{});assert.equal(profilePosts().length,0);
assert.equal(state.materials.counts.shared,0);assert.equal(state.materials.counts.personal,2);
assert.equal(state.readiness.has_materials,false);
assert.equal(await page.getByRole('heading',{name:'자료를 개인 보관했어요.',exact:true}).isVisible(),true);
assert.equal(await page.locator('.onboarding-panel[data-screen=saved]').getByRole('button',{name:/^Codex에서 (?:작성 시작하기|이어가기)$/}).count(),0);
await noPrivateStorage(privateDraft);

// Unified history uses injected callbacks: listing never reads a conversation body.
await page.getByRole('button',{name:'자료 더 가져오기',exact:true}).click();await sourceChoices();
const beforeHistory=historyPosts().length;
await page.getByRole('button',{name:'이전 Codex 대화에서 가져오기',exact:true}).click();await screen('history');
await page.locator('#tutorial-history-filter').waitFor();
assert.equal(historyPosts().length,beforeHistory+1);
assert.equal(historyPosts().at(-1)[1].action,'projects');
assert.equal(await page.locator('.tutorial-history-project-choice').count(),2);
assert.equal(await page.locator('.tutorial-history-projects img').count(),0);
await page.locator('#tutorial-history-filter').fill('/one/');
assert.equal(await page.locator('.tutorial-history-project-choice').count(),1);
await page.locator('.tutorial-history-project-choice').click();
assert.equal(historyPosts().length,beforeHistory+1);
await page.locator('#tutorial-history-query').fill('my role');
await page.getByRole('button',{name:'이 프로젝트에서 찾기',exact:true}).click();
await page.locator('.tutorial-history-candidate').waitFor();
assert.deepEqual(historyPosts().at(-1)[1],{action:'scan',project_id:'history-one',query:'my role',limit:30});
assert.equal(await page.locator('[name=tutorial-history-scope][value=personal]').isChecked(),true);
assert.equal(await page.locator('.tutorial-history-candidate input[type=checkbox]').isChecked(),false);
const beforeRead=historyPosts().length;
await page.getByRole('button',{name:'원문과 출처 확인',exact:true}).click();
await page.locator('.tutorial-history-raw pre').waitFor();
assert.equal(historyPosts().length,beforeRead+1);
assert.equal(await page.locator('.tutorial-history-raw pre').textContent(),'  Synthetic user story\n\nMy own role  \n');
await page.locator('.tutorial-history-candidate input[type=checkbox]').check();
failHistory=true;
await page.getByRole('button',{name:'선택한 이야기 가져오기',exact:true}).click();
await page.locator('.onboarding-error').waitFor();await screen('history');
assert.equal(await page.locator('.tutorial-history-candidate input[type=checkbox]').isChecked(),true);
assert.equal(await page.locator('#tutorial-history-query').inputValue(),'my role');
failHistory=false;
await page.getByRole('button',{name:'선택한 이야기 가져오기',exact:true}).click();await screen('saved');
assert.equal(state.materials.counts.shared,0);assert.equal(state.materials.counts.personal,3);
assert.equal(state.readiness.has_materials,false);assert.equal(profilePosts().length,0);
assert(!(await page.locator('.onboarding-library').innerText()).includes('HISTORY_RAW_BODY_MUST_NOT_RENDER'));
await noPrivateStorage(privateDraft,'history-ticket','history-candidate','my role','Synthetic user story');
assert.deepEqual(errors,[]);
assert(!posts.some(([p])=>/assistant|evaluate|propose|\/fit$|\/edit$|\/interview$|\/followup$|memory-retry/.test(p)));
assert(observations.some(([p])=>p==='/api/career-experiences'));
assert(observations.some(([p])=>p==='/api/career-keywords'));
assert(observations.some(([p])=>p==='/api/experience-catalog'));
assert(observations.some(([p])=>p==='/api/materials/read'));
assert(!posts.some(([p])=>['/api/experience-catalog','/api/materials/read'].includes(p)),
  'Observed catalog and source reads must not become mutations');
assert(!posts.some(([p,payload])=>['/api/career-experiences','/api/career-keywords'].includes(p)&&payload.action==='analyze'),
  'Opening or polling the existing native flows must not start AI analysis');
for(const kind of ['text','files'])assert(explicitScopeChoices[kind]>0,
`${kind} intake must exercise the disabled save state and an explicit scope choice`);
assert(md===expectedGuide,'Downloaded tutorial must match the packaged guide');
console.log('Native fixture: routes, exact copy, legacy copy, token, workspace, submitted UUID, folder scan, manual job, setup identity, additive folders/dedup/live metadata, read-only refresh retries, wizard saves/retries/scopes/persistence/focus/mobile all passed');
} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
'''
        # Windows limits the command line to 32 KiB; pass this large fixture via stdin.
        result = subprocess.run(['node', '-'], input=script, cwd=ROOT, capture_output=True,
                                text=True, encoding='utf-8', timeout=180)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout, end='')

    @unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER') == '1', 'opt-in browser fixture')
    def test_browser_home_preparation_states_and_explicit_actions(self):
        script = r'''
const {chromium}=require('playwright');
const fs=require('fs'),path=require('path'),assert=require('node:assert/strict');
(async()=>{
const browser=await chromium.launch({channel:'chrome',headless:true});
try {
const page=await browser.newPage({viewport:{width:1440,height:1000}});
page.setDefaultTimeout(5000);page.setDefaultNavigationTimeout(8000);
const origin='http://localhost:4180',errors=[],calls=[];
const copy=value=>JSON.parse(JSON.stringify(value));
const snapshot=(extra={})=>({documents:1,pending:1,completed:0,active:0,errors:0,memories:0,jobs:[],pipeline:null,...extra});
const done=(extra={})=>snapshot({pending:0,completed:1,memories:1,
  jobs:[{id:'home-job',document_id:'home-document',title:'가상 경험 자료',status:'done',chunk_count:1,completed_chunks:1,memory_count:1}],...extra});
const savedItems=[{term:'서비스 기획',priority:'high'},{term:'회계',priority:'normal'},{term:'영업',priority:'excluded'}];
let state,experience,keywords,experienceFailure=false,experienceGate=null,releaseExperience;
let stateReads=0,experienceReads=0,visit=0;
function scenario({result=snapshot(),personal=false,items=[],analysis=null}={}) {
  experience=copy(result);experienceFailure=false;experienceGate=null;
  keywords={revision:items.length?4:0,items:copy(items),last_analysis:analysis};
  const document={id:'home-document',scope:personal?'personal':'shared',status:'active',doc_type:'resume',
    source:{path:'synthetic-home.md'},sha256:'a'.repeat(64),length:80};
  state={product_mode:'career',profile:{resume:''},codex:{mode:'native',connected:false},
    workspace:{path:'/synthetic/home-workspace',confirmed:true,connection:'observed'},
    materials:{counts:{active:1,shared:personal?0:1,personal:personal?1:0,superseded:0},documents:[document]},
    memories:result.memories?[{id:'home-memory',kind:'experience',scope:'shared',status:'active',content:'가상 자료에서 정리한 역할'}]:[],
    jobs:[],applications:[],sources:[],tasks:[],conversations:[],settings:{},
    keyword_preferences:{revision:keywords.revision,items:copy(items)},material_pipeline:result.pipeline,
    readiness:{has_materials:!personal}};
}
const readActions={
  '/api/career-experiences':['status'],
  '/api/career-keywords':['get','analysis','save'],
  '/api/career-discovery':['get','preferences','status'],
  '/api/experience-catalog':['list']
};
const aiCalls=()=>calls.filter(([url,payload])=>Object.hasOwn(readActions,url)&&!readActions[url].includes(payload.action));
const keywordSaves=()=>calls.filter(([url,payload])=>url==='/api/career-keywords'&&payload.action==='save');
page.on('pageerror',e=>errors.push(e.message));
await page.exposeFunction('homeFixtureCounts',()=>({stateReads,experienceReads}));
await page.addInitScript(()=>{
  // Exercise several real controller polls without waiting for the production intervals.
  const interval=window.setInterval.bind(window),timeout=window.setTimeout.bind(window);
  window.setInterval=(fn,ms,...args)=>interval(fn,ms===3000?80:ms,...args);
  window.setTimeout=(fn,ms,...args)=>timeout(fn,ms===1500?80:ms,...args);
});
await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url());
  if(url.origin!==origin){errors.push('Unexpected external request: '+url.origin);return route.abort('blockedbyclient');}
  if(url.pathname==='/api/session')return route.fulfill({json:{token:'home-fixture-token'}});
  if(url.pathname==='/api/state'){stateReads++;return route.fulfill({json:state});}
  if(req.method()==='POST') {
    assert.equal(req.headers()['x-career-token'],'home-fixture-token');
    const payload=req.postDataJSON();calls.push([url.pathname,copy(payload)]);
    if(url.pathname==='/api/career-experiences') {
      if(payload.action==='status') {
        experienceReads++;
        if(experienceGate)await experienceGate;
        if(experienceFailure)return route.fulfill({status:503,json:{error:'Synthetic experience status unavailable'}});
        return route.fulfill({json:{...experience,pipeline:state.material_pipeline}});
      }
      assert.deepEqual(payload,{action:'analyze'});
      experience=snapshot({pending:0,active:1,jobs:[{id:'home-job',document_id:'home-document',
        title:'가상 경험 자료',status:'running',chunk_count:2,completed_chunks:0,memory_count:0}],
        pipeline:{status:'running',phase:'experiences',generation:1}});
      state.material_pipeline=experience.pipeline;
      return route.fulfill({status:202,json:experience});
    }
    if(url.pathname==='/api/career-keywords') {
      if(payload.action==='get')return route.fulfill({json:keywords});
      if(payload.action==='analysis') {
        assert.equal(payload.analysis_id,keywords.last_analysis?.analysis_id);
        return route.fulfill({json:{...keywords,...keywords.last_analysis}});
      }
      assert.equal(payload.action,'save','Home must not start keyword analysis');
      assert.equal(payload.revision,keywords.revision);
      assert.match(payload.request_id,/^[a-f0-9-]{36}$/i);
      keywords={...keywords,revision:keywords.revision+1,items:copy(payload.items)};
      state.keyword_preferences={revision:keywords.revision,items:copy(keywords.items)};
      return route.fulfill({json:{...keywords,saved:true}});
    }
    if(url.pathname==='/api/career-discovery') {
      if(payload.action==='get')return route.fulfill({json:{discovery:null}});
      assert.equal(payload.action,'preferences','Opening Home must not start a job search');
      return route.fulfill({json:{revision:0,confirmed:false,career_level:'unknown',experience_months:null,
        role:'',location:'',signature:'home-preferences'}});
    }
    if(url.pathname==='/api/experience-catalog') {
      assert.deepEqual(payload,{action:'list',include_personal:false,q:'',offset:0,limit:20},
        'Navigation may only observe the shared catalog list');
      const claims=state.memories.filter(m=>m.status==='active'&&m.scope==='shared').length;
      return route.fulfill({json:{revision:0,items:[],total:0,offset:0,limit:20,
        stats:{representatives:0,claims,unassigned:claims,review_count:0}}});
    }
    if(url.pathname==='/api/materials/map') {
      assert(['read','focus','search'].includes(payload.action),'Navigation must not write map settings');
      return route.fulfill({json:{revision:0,nodes:[],edges:[],stats:{},results:[]}});
    }
    assert.fail('Unexpected mutation in home fixture: '+url.pathname+' '+JSON.stringify(payload));
  }
  if(url.pathname.startsWith('/api/'))return route.fulfill({json:{}});
  const file=path.join(process.cwd(),'static',url.pathname==='/'?'index.html':url.pathname.slice(1));
  if(fs.existsSync(file)&&fs.statSync(file).isFile())return route.fulfill({path:file});
  return route.fulfill({status:404,body:''});
});
async function home(kind,action) {
  await page.waitForFunction(expected=>document.body.dataset.view==='home'&&
    document.querySelector('#home-next')?.dataset.state===expected.kind&&
    document.querySelector('#home-next-action')?.dataset.action===expected.action,{kind,action});
  assert((await page.locator('#home-title').innerText()).trim());
  assert((await page.locator('#home-next-title').innerText()).trim());
  assert((await page.locator('#home-next-description').innerText()).trim());
}
async function openHome(kind,action) {
  await page.goto(origin+'/?home-case='+ ++visit+'#home');await home(kind,action);
}
async function backHome() {
  await page.locator('#main-nav a[data-view=home]').click();
  await page.locator('#view-home').waitFor({state:'visible'});
}
async function destination(hash) {
  await page.waitForFunction(expected=>location.hash===expected,hash);
  await page.locator('#view-'+(hash.startsWith('#jobs')?'jobs':'profile')).waitFor({state:'visible'});
}
async function observePolls(includeExperiences=false) {
  const before={stateReads,experienceReads,includeExperiences},starts=aiCalls().length;
  await page.waitForFunction(async previous=>{
    const current=await window.homeFixtureCounts();
    return current.stateReads>=previous.stateReads+3&&
      (!previous.includeExperiences||current.experienceReads>=previous.experienceReads+3);
  },before);
  assert.equal(aiCalls().length,starts,'Repeated observations must not launch AI');
}

// Metadata can exist while the experience controller is still loading.
scenario();
experienceGate=new Promise(resolve=>releaseExperience=resolve);
await openHome('loading','refresh');
assert.equal(await page.locator('#home-next-action').isDisabled(),true);
await observePolls();assert.equal(aiCalls().length,0);
releaseExperience();experienceGate=null;
await home('organize','organize');
assert.match(await page.locator('#home-files-status').textContent(),/1/);
assert.match(await page.locator('#home-experiences-status').textContent(),/미정리/);
assert.equal(await page.locator('#home-step-experiences').evaluate(el=>el.classList.contains('is-prepared')),false,
  'Having source material does not mean its experiences are organized');
assert.match(await page.locator('#home-materials-note').innerText(),/필요한 자료와 경험만 확인/);
await observePolls();assert.equal(aiCalls().length,0,'Home and GET busy states are not AI execution');
await page.locator('#home-next-action').click();
await home('running','experiences');
assert.equal(aiCalls().length,1);assert.deepEqual(aiCalls()[0],['/api/career-experiences',{action:'analyze'}]);
await observePolls(true);
await page.locator('#home-next-action').click();await destination('#profile?tab=keywords');

// Native prepared work counts as active, but waits for an explicit direct-button click.
scenario({result:snapshot({pending:0,active:1,jobs:[{id:'prepared-job',document_id:'home-document',
  status:'prepared',chunk_count:1,completed_chunks:0}],pipeline:{status:'prepared',phase:'experiences',generation:2}})});
await openHome('organize','organize');await observePolls();
assert.equal(aiCalls().length,1);
assert.equal(await page.locator('#home-organize').getAttribute('data-action'),'organize');
assert.equal(await page.locator('#home-organize').isVisible(),false);
await page.locator('#home-next-action').click();await home('running','experiences');
assert.equal(aiCalls().length,2);
await observePolls(true);
await page.locator('#home-experience-details > summary').click();
await page.locator('#home-organize').click();await destination('#profile?tab=keywords');

// Personal storage stays outside career readiness, and Add opens source choices only.
scenario({personal:true,result:snapshot({documents:0,pending:0})});
await openHome('empty','add');
assert.match(await page.locator('#home-next-description').innerText(),/개인 보관/);
assert.match(await page.locator('#home-files-status').textContent(),/자료 없음/);
await observePolls();
await page.locator('#home-next-action').click();
await page.locator('.onboarding-panel[data-screen=source]').waitFor({state:'visible'});
assert.equal(aiCalls().length,2);

// A legacy processing receipt is real work; merely viewing its progress never retries it.
scenario({result:snapshot({pending:0,active:1,jobs:[{id:'processing-job',document_id:'home-document',
  status:'processing',chunk_count:2,completed_chunks:1}]})});
await openHome('running','experiences');await observePolls(true);
await page.locator('#home-next-action').click();await destination('#profile?tab=keywords');
assert.equal(aiCalls().length,2);

// Pipeline failures take precedence over saved keywords and route to the failed stage.
for(const [phase,action,hash] of [['experiences','experiences','#profile?tab=keywords'],
  ['keywords','keywords','#jobs?view=keywords'],['jobs','jobs','#jobs']]) {
  const pipeline={status:'error',phase,generation:3,error:'Synthetic '+phase+' failure'};
  scenario({result:phase==='experiences'?snapshot({errors:1,jobs:[{id:'failed-job',status:'error',
    error:pipeline.error}],pipeline}):done({pipeline}),items:savedItems});
  await openHome('error',action);await observePolls();
  await page.locator('#home-next-action').click();await destination(hash);
  assert.equal(aiCalls().length,2,'Opening an error must not silently retry it');
}

// Keyword-only analysis failures reach Home through the keyword subscription.
scenario({result:done(),items:savedItems,analysis:{analysis_id:'home-analysis-error',status:'error',
  progress:{completed:0,total:1},error:'Synthetic keyword analysis failure',candidates:[]}});
await openHome('error','keywords');
assert.match(await page.locator('#home-next-title').innerText(),/키워드.*마치지 못/);
await page.locator('#home-next-action').click();await destination('#jobs?view=keywords');
assert(await page.locator('#job-keyword-settings').isVisible());
assert((await page.locator('#profile-career-keywords').innerText()).includes('Synthetic keyword analysis failure'));

// A status outage retains sources; Refresh observes the saved state without reanalysis.
scenario({result:done(),items:savedItems});experienceFailure=true;
await openHome('unavailable','refresh');
assert.match(await page.locator('#home-next-description').innerText(),/저장.*자료.*사라진.*아니/);
assert.equal(state.materials.counts.shared,1);
const readsBeforeRefresh=experienceReads;
experienceFailure=false;await page.locator('#home-next-action').click();await home('ready','codex');
assert(experienceReads>readsBeforeRefresh);assert.equal(aiCalls().length,2);

// No saved usable keyword is an editing task, including an intentionally all-excluded list.
for(const items of [[],[{term:'영업',priority:'excluded'}]]) {
  scenario({result:done(),items});await openHome('keywords','experiences');
  await page.locator('#home-next-action').click();await destination('#profile?tab=keywords');
  assert(await page.locator('#experience-catalog').isVisible());
  await page.locator('a[data-view=jobs]').click();
  await page.locator('#job-keywords-entry:visible, #job-keywords-setup:visible').click();
  const labels=page.locator('#profile-career-keywords');
  await labels.getByRole('tab',{name:'우선 0',exact:true}).waitFor();
  assert.equal(await labels.getByRole('tab',{name:'보통 0',exact:true}).count(),1);
  assert.equal(await labels.getByRole('tab',{name:'제외 '+items.length,exact:true}).count(),1);
  assert.equal(await labels.getByRole('button',{name:'이 키워드로 공고 찾기',exact:true}).isDisabled(),true);
  assert.deepEqual(state.keyword_preferences.items,items);
  assert.equal(aiCalls().length,2);
}

// Ready means usable materials and saved keywords, never a claim of user verification.
scenario({result:done(),items:savedItems});await openHome('ready','codex');
assert.match(await page.locator('#home-experiences-status').textContent(),/1.*활용/);
assert(!/사용자\s*확인\s*완료|본인\s*확인\s*완료/.test(
  await page.locator('#home-next-title').innerText()+' '+await page.locator('#home-next-description').innerText()));
await page.locator('#home-experience-details > summary').click();
await page.locator('#home-keywords').click();await destination('#profile?tab=keywords');
await page.locator('a[data-view=jobs]').click();
await page.locator('#job-keywords-entry:visible, #job-keywords-setup:visible').click();
const editor=page.locator('#profile-career-keywords'),manual=editor.locator('.career-keywords-manual input');
for(const label of ['우선 1','보통 1','제외 1'])await editor.getByRole('tab',{name:label,exact:true}).waitFor();
assert.equal(state.keyword_preferences.items.filter(item=>item.priority!=='excluded').length,2);
await editor.getByRole('combobox',{name:'회계 우선순위',exact:true}).selectOption('high');
await manual.fill('품질 관리');
const savesBeforeDraft=keywordSaves().length;
await backHome();await home('keywords','keywords');
assert.match(await page.locator('#home-keywords-status').textContent(),/저장 전/);
await observePolls();
assert.equal(keywordSaves().length,savesBeforeDraft);
assert.deepEqual(state.keyword_preferences.items,savedItems,'Polling must not persist an editor draft');
await page.locator('#home-next-action').click();await destination('#jobs?view=keywords');
assert(await page.locator('#job-keyword-settings').isVisible());
assert.equal(await manual.inputValue(),'품질 관리');
await editor.getByRole('tab',{name:/^우선(?:\s|$)/}).click();
assert.equal(await editor.getByRole('combobox',{name:'회계 우선순위',exact:true}).inputValue(),'high');
await editor.locator('.career-keywords-manual').getByRole('button',{name:'추가',exact:true}).click();
await Promise.all([
  page.waitForResponse(response=>response.url().endsWith('/api/career-keywords')&&response.request().postDataJSON().action==='save'),
  editor.getByRole('button',{name:'키워드 저장',exact:true}).click()
]);
await backHome();await home('ready','codex');
assert.equal(keywordSaves().length,savesBeforeDraft+1);
assert.equal(state.keyword_preferences.items.length,4);
assert.deepEqual(Object.fromEntries(state.keyword_preferences.items.map(item=>[item.term,item.priority])),
  {'서비스 기획':'high','회계':'high','영업':'excluded','품질 관리':'normal'});
await observePolls();
// Ready users use the dominant Codex action, without a duplicate readiness button.
assert.equal(await page.locator('#home-next').isVisible(),false);
await page.locator('#workspace-open').click();
await page.locator('.onboarding-panel[data-screen=codex]').waitFor({state:'visible'});
assert(!calls.some(([url])=>url==='/api/workspace/open'),'The handoff itself does not launch another app');
assert.equal(aiCalls().length,2);

// A completed zero-result analysis asks for a note, never the same analysis again.
scenario({result:done({memories:0,jobs:[{id:'zero-job',document_id:'home-document',status:'done',
  chunk_count:1,completed_chunks:1,memory_count:0}]})});
await openHome('zero','note');await observePolls();
assert.notEqual(await page.locator('#home-organize').getAttribute('data-action'),'organize');
await page.locator('#home-next-action').click();
await page.locator('.onboarding-panel[data-screen=edit]').waitFor({state:'visible'});
assert.equal(await page.locator('#tutorial-text').inputValue(),'');
assert.equal(aiCalls().length,2);
assert(!calls.some(([url])=>url==='/api/materials/text'),'Opening the note editor must not save a source');

// Optional recommendation preferences are not a prerequisite for writing in Codex.
scenario({result:done({pipeline:{status:'waiting',phase:'preferences',generation:4}}),items:savedItems});
await openHome('ready','codex');await observePolls();
assert.deepEqual(aiCalls().map(([,payload])=>payload),[{action:'analyze'},{action:'analyze'}]);
assert.deepEqual(errors,[]);
console.log('Home fixture: preparation states, explicit actions, draft preservation and observation-only polling passed');
} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True,
                                text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout, end='')


if __name__ == '__main__':
    unittest.main()
