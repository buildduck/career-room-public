"""Focused tutorial callback tests; all browser data is synthetic.

Run browser coverage with CAREER_FRONTEND_BROWSER=1 and Playwright on NODE_PATH.
The fixture mounts tutorial.js directly, independently of the parent's layout.
"""
from pathlib import Path
import os
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TutorialImportFlowTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node unavailable')
    def test_returning_help_hub_history_preview_and_explicit_setup(self):
        """Exercise module callbacks with a small DOM and no external data."""
        subprocess.run(['node', '-e', r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('static/tutorial.js','utf8');
const walk=n=>n.children.flatMap(c=>[c,...walk(c)]);
class Element {
  constructor(tag,doc){this.tagName=tag.toUpperCase();this.doc=doc;this.children=[];this.dataset={};this.attributes={};this.events={};this.className='';this._text='';this.hidden=false;this.disabled=false;this.value='';this.checked=false;this.open=false;
    this.classList={add:c=>{if(!this.className.split(' ').includes(c))this.className+=' '+c;},remove:c=>{this.className=this.className.split(' ').filter(v=>v!==c).join(' ');},toggle:(c,on)=>{if(on)this.classList.add(c);else this.classList.remove(c);}};}
  set textContent(v){this._text=String(v);this.replaceChildren();}get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
  set innerHTML(_){throw Error('No HTML parsing');}get childNodes(){return this.children;}get parentElement(){return this.parent;}
  append(...nodes){for(const n of nodes){n.parent=this;this.children.push(n);}}prepend(...nodes){this.children.unshift(...nodes);nodes.forEach(n=>n.parent=this);}
  replaceChildren(...nodes){this.children.forEach(n=>n.parent=null);this.children=[];this.append(...nodes);}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);this.parent=null;}
  setAttribute(k,v){this.attributes[k]=String(v);}removeAttribute(k){delete this.attributes[k];}
  addEventListener(k,fn){(this.events[k] ||= []).push(fn);}focus(){this.doc.activeElement=this;}
  async fire(k,props={}){for(const fn of this.events[k]||[])await fn({target:this,preventDefault(){},...props});}
  async click(){if(!this.disabled)await this.fire('click');}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
  querySelectorAll(s){return [...new Set(s.split(',').flatMap(part=>{
    const bits=part.trim().split(/\s+/);let current=[this];
    for(const bit of bits){current=current.flatMap(n=>walk(n).filter(c=>bit[0]==='.'?c.className.split(' ').includes(bit.slice(1)):bit[0]==='#'?c.id===bit.slice(1):bit==='[data-folder-picker]'?'folderPicker' in c.dataset:c.tagName===bit.toUpperCase()));}return current;
  }))];}
}
function harness({existing=false,first=false,home=false,confirmed=false}={}){
  const document={activeElement:null};document.createElement=tag=>new Element(tag,document);document.body=document.createElement('body');
  const root=document.createElement('div'),entry=document.createElement('div');document.body.append(root,entry);
  const events={},stored=new Map(),calls=[];let controller;
  const location={hash:home?'#home':'#tutorial',search:first?'?onboarding=first':'',pathname:'/'};
  Object.defineProperty(location,'href',{get(){return 'http://fixture.test/'+this.search+this.hash;}});
  const entries=[{state:null,hash:location.hash}];let index=0;
  const history={get state(){return entries[index].state;},
    replaceState(data,_,url){entries[index]={state:data,hash:location.hash};if(url){const u=new URL(url,location.href);location.search=u.search;location.hash=u.hash;entries[index].hash=u.hash;}},
    pushState(data){entries.splice(++index);entries[index]={state:data,hash:location.hash};},
    back(){if(index){index--;location.hash=entries[index].hash;for(const fn of events.popstate||[])fn({state:this.state});controller.routeChanged();}}};
  const window={addEventListener:(name,fn)=>(events[name] ||= []).push(fn),scrollTo(){}};
  const sandbox={window,document,location,history,URL,URLSearchParams,localStorage:{getItem:k=>stored.get(k)||null,setItem:(k,v)=>stored.set(k,v)},requestAnimationFrame:fn=>fn(),fetch:()=>{throw Error('No fetch allowed');}};
  vm.runInNewContext(source,sandbox);
  const state={workspace:{path:'/synthetic/hub',confirmed},profile:{resume:existing?'Synthetic shared resume':''},materials:{counts:{shared:existing?1:0,personal:0},documents:[]},jobs:[],applications:[]};
  const navigate=view=>{const hash='#'+view;if(hash!==location.hash){location.hash=hash;entries.splice(++index);entries[index]={state:null,hash};controller.routeChanged();}};
  controller=window.CareerTutorial.mount(root,{entry,navigate,copyText:async value=>calls.push(['copy',value]),notify:()=>{},openProject:async()=>{calls.push(['open']);return {opened:false};},
    saveText:async function(content,filename,scope){calls.push(['save',content,scope]);return {saved:1,characters:content.length,documents:[{scope}]};},
    pickFolder:async()=>{calls.push(['pick']);return {};},listHistoryProjects:async()=>{calls.push(['projects']);return {projects:[]};}});
  controller.update(state);
  const panel=()=>root.querySelector('.onboarding-panel');
  const button=label=>walk(root).find(n=>n.tagName==='BUTTON'&&n.textContent===label);
  const screen=name=>assert.equal(panel().dataset.screen,name);
  return {controller,state,root,document,window,events,stored,calls,history,location,navigate,panel,button,screen};
}
(async()=>{
  const h=harness({existing:true});h.screen('guide');assert.equal(h.location.hash,'#tutorial');
  assert.equal(h.root.querySelector('.onboarding-progress').hidden,true);
  assert.deepEqual(walk(h.root).filter(n=>n.className==='tutorial-guide-task').map(n=>n.dataset.task),['materials','write','copy','errors','skill']);
  assert.equal(h.calls.length,0);assert(walk(h.root).some(n=>n.href==='#applications'));assert(walk(h.root).some(n=>n.href==='#settings'));
  assert.equal(walk(h.root).filter(n=>n.tagName==='IMG').length,0);
  await h.button('자료 추가하기').click();h.screen('source');
  await walk(h.root).find(n=>n.tagName==='BUTTON'&&n.textContent.includes('파일 없이 직접 적기')).click();h.screen('edit');
  const area=h.root.querySelector('#tutorial-text');area.value='Synthetic unsaved draft';await area.fire('input');
  h.controller.showGuide();h.screen('guide');await h.button('자료 추가하기').click();
  await walk(h.root).find(n=>n.tagName==='BUTTON'&&n.textContent.includes('파일 없이 직접 적기')).click();
  assert.equal(h.root.querySelector('#tutorial-text').value,'Synthetic unsaved draft');
  h.controller.showGuide();await h.button('초기 설정 다시 보기').click();h.screen('welcome');
  await h.button('내 자료로 시작하기').click();h.screen('source');h.history.back();h.screen('welcome');
  assert.equal(h.state.workspace.confirmed,false);assert.equal(h.calls.length,0);
  h.controller.showGuide();await h.button('Codex 작성 안내').click();h.screen('codex');
  const prompt=h.root.querySelector('.onboarding-first-prompt').textContent;
  await h.button('첫 요청문 복사하기').click();assert.deepEqual(h.calls,[['copy',prompt]]);
  h.navigate('applications');h.navigate('tutorial');h.screen('guide');
  h.navigate('home');h.controller.addMaterials();h.screen('source');
  h.navigate('home');h.controller.startHandoff();h.screen('codex');
  const first=harness({existing:true,first:true});first.screen('welcome');assert.equal(first.location.search,'');
  const fresh=harness({home:true});assert.equal(fresh.location.hash,'#tutorial');fresh.screen('welcome');
  const confirmed=harness({confirmed:true});confirmed.screen('guide');
  const p=harness({existing:true});p.controller.replaySetup();await p.button('내 자료로 시작하기').click();
  p.state.experience_catalog={representatives:2,items:[
    {id:'shared/?1',title:'<img src=x> Shared title',scope:'shared',status:'active',text:'RAW MUST NOT SHOW'},
    {id:'private',title:'PRIVATE TITLE',scope:'personal',status:'active'},
    {id:'hidden',title:'HIDDEN TITLE',scope:'shared',status:'hidden'}]};
  p.controller.update(p.state);await p.button('등록된 자료로 계속하기').click();p.screen('saved');
  const preview=p.root.querySelector('.onboarding-experience-preview');assert.equal(preview.hidden,false);
  assert(preview.textContent.includes('정리된 경험 2개'));assert(preview.textContent.includes('<img src=x> Shared title'));
  for(const secret of ['PRIVATE TITLE','HIDDEN TITLE','RAW MUST NOT SHOW'])assert(!preview.textContent.includes(secret));
  assert.equal(walk(preview).filter(n=>n.tagName==='IMG').length,0);
  assert(walk(preview).some(n=>n.href==='#profile?tab=keywords&experience=shared%2F%3F1'));
  const primary=p.root.querySelector('.onboarding-codex-primary');assert.equal(primary.textContent,'Codex에서 작성 시작하기');assert.equal(primary.disabled,false);
  p.state.experience_catalog={representatives:3};p.state.material_pipeline={status:'error',phase:'experiences',error:'Synthetic recovery'};p.controller.update(p.state);
  assert(preview.textContent.includes('정리된 경험 3개'));assert.equal(walk(preview).filter(n=>n.tagName==='LI').length,0);
  assert.equal(p.root.querySelector('.onboarding-recovery').hidden,false);assert.equal(primary.textContent,'Codex에서 작성 시작하기');
  p.state.experience_catalog={representatives:0};p.controller.update(p.state);assert.equal(preview.hidden,true);assert.equal(preview.textContent,'');
  await primary.click();p.screen('codex');assert.equal(p.calls.length,0);
  const stored=[...h.stored.values(),...p.stored.values()].join(' ');
  for(const secret of ['Synthetic unsaved draft','synthetic/hub','PRIVATE TITLE','RAW MUST NOT SHOW'])assert(!stored.includes(secret));
  assert.equal(typeof h.controller.showGuide,'function');assert.equal(typeof h.controller.replaySetup,'function');
  console.log('Help hub: returning/fresh/first routes, task navigation, explicit replay, Back, unsaved draft, metadata-only shared preview, Codex primary and recovery passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
'''], cwd=ROOT, check=True)

    @unittest.skipUnless(shutil.which('node'), 'Node unavailable')
    def test_syntax_and_sample_prompts_stay_compatible(self):
        subprocess.run(['node', '--check', 'static/tutorial.js'], cwd=ROOT, check=True)
        subprocess.run(['node', '-e', r'''
const fs=require('fs'), vm=require('vm'), assert=require('assert/strict');
const ctx={window:{}};vm.runInNewContext(fs.readFileSync('static/tutorial.js','utf8'),ctx);
const t=ctx.window.CareerTutorial;
assert(t.markdown().includes('첫 요청문 복사하기'));
assert(!t.markdown().includes('작성함'));
assert(t.writingPrompt.includes('없는 경험이나 성과는 만들지 마.'));
assert(!t.hasMaterials({materials:{counts:{personal:1}},profile:{}}));
'''], cwd=ROOT, check=True)

    @unittest.skipUnless(os.environ.get('CAREER_FRONTEND_BROWSER') == '1', 'opt-in browser fixture')
    def test_scopes_recovery_selected_history_and_handoff(self):
        script = r'''
const {chromium}=require('playwright'),fs=require('fs'),assert=require('assert/strict');
(async()=>{
const browser=await chromium.launch({channel:'chrome',headless:true});
try {
const page=await browser.newPage({viewport:{width:1280,height:900}});
page.setDefaultTimeout(4000);const errors=[],requests=[];
page.on('pageerror',e=>errors.push(e.message));
page.on('dialog',d=>d.accept());
await page.route('**/*',route=>{
  const url=new URL(route.request().url());
  assert.equal(url.origin,'http://tutorial.test','Tutorial must not contact another origin');
  assert.equal(route.request().method(),'GET','Tutorial callbacks must not issue HTTP mutations');
  const path=url.pathname;requests.push(path);
  if(path==='/art/career-archive-v1.webp')return route.fulfill({path:'static/art/career-archive-v1.webp'});
  if(path==='/tutorial.js')return route.fulfill({contentType:'application/javascript',body:fs.readFileSync('static/tutorial.js','utf8')});
  if(path==='/')return route.fulfill({contentType:'text/html',body:`<!doctype html><meta charset="utf-8"><style>${fs.readFileSync('static/style.css','utf8')}\n${fs.readFileSync('static/tutorial-guide.css','utf8')}</style><main><a href="#tutorial" id="help">도움말</a><section id="entry"></section><aside id="return"></aside><div id="tutorial-root"></div></main><script src="/tutorial.js"></script>`});
  return route.abort();
});
let identity=0;
async function mount(legacy=false,first=false) {
  await page.goto('http://tutorial.test/'+(first?'?onboarding=first':'')+'#tutorial');
  await page.evaluate(({identity,legacy,first})=>{
    localStorage.clear();window.calls=[];
    window.f={failText:false,failScan:false,failDocs:false,failHistory:false,pick:{},scanCount:0,gatePick:false,
      state:{workspace:{path:'/synthetic/workspace-'+identity,confirmed:false},profile:{resume:''},materials:{counts:{shared:0,personal:0},documents:[]},jobs:[],applications:[]}};
    if(first){f.state.profile.resume='Synthetic existing data';f.state.workspace.confirmed=true;localStorage.setItem(CareerTutorial.progressKey(f.state.workspace.path),JSON.stringify({version:3,seen:true,screen:'done',completed:true}));}
    const log=(type,payload)=>calls.push({type,payload});
    const add=scope=>{
      const doc={id:'doc-'+calls.length,scope,status:'active',source:{path:'request:fixture',title:'Synthetic direct note'},doc_type:'other'};
      f.state.materials.documents.push(doc);f.state.materials.counts[scope]++;
      window.t.update(f.state);return doc;
    };
    const saveText=async function(content,filename,scope){
      log('text',{content,filename,scope});if(f.failText)throw new Error('Synthetic text error');
      if(f.zeroText)return {saved:0,already:0,documents:[],characters:content.length};
      if(f.retainPersonal)return {saved:0,already:1,documents:[],already_documents:[add('personal')],characters:content.length};
      return {saved:1,already:0,documents:[add(scope)],characters:content.length};
    };
    window.t=CareerTutorial.mount(document.getElementById('tutorial-root'),{
      copyText:async content=>{log('copy',content);if(f.failCopy)throw new Error('Synthetic copy error');},
      notify:()=>{},entry:document.getElementById('entry'),returnBar:document.getElementById('return'),
      navigate:view=>{location.hash=view;},openProject:async()=>{log('open');if(f.failOpen)throw new Error('Synthetic open error');return {opened:f.opened===true,message:'Synthetic manual open'};},
      pickFolder:async kind=>{log('pick',kind);if(f.gatePick)await new Promise(r=>window.releasePick=r);return f.pick;},
      scanFolder:async source=>{
        log('scan',source);if(f.failScan)throw new Error('Synthetic scan error');f.scanCount++;
        const s=typeof source==='string'?{folders:[source],files:[]}:source;
        return {scan_id:'scan-'+f.scanCount,files:[...s.folders.map(folder=>({folder,source_path:'source.md',name:folder.split('/').pop()+'.md',path:f.scanCount+':'+folder,status:'ready'})),...s.files.map(path=>({folder:'/synthetic/files',source_path:path,name:path.split('/').pop(),path:f.scanCount+':'+path,status:'ready'}))]};
      },
      previewDocument:async payload=>{log('preview',payload);if(f.gatePreview)await new Promise(r=>window.releasePreview=r);if(f.failPreview)throw new Error('Synthetic preview error');return {text:'<img src=x> Synthetic selected original',truncated:true,limit:4000};},
      readFile:async()=>{log('file');return 'Synthetic extracted text';},
      saveText:legacy?async function(content,filename){log('legacy',{content,filename});return {characters:content.length};}:saveText,
      saveDocuments:async payload=>{
        log('documents',payload);if(f.failDocs)throw new Error('Synthetic document error');
        return {saved:payload.paths.length,already:0,documents:payload.paths.map(()=>add(payload.scope))};
      },refreshMaterials:async()=>{},
      listHistoryProjects:async()=>{log('projects');return {projects:[
        {project_id:'old',label:'Work',project:'/synthetic/old/Work',last_updated:'2025-01-01T01:00:00Z',sessions:1},
        {project_id:'recent',label:'Work',project:'/synthetic/recent/Work',last_updated:'2026-10-13T01:00:00Z',sessions:2},
        {project_id:'other',label:'Other',project:'/synthetic/Other',last_updated:'2026-09-01T01:00:00Z',sessions:1}
      ],warnings:[]};},
      scanHistory:async payload=>{log('historyScan',payload);if(f.failScan)throw new Error('Synthetic history scan error');return {scan_id:'history-'+payload.project_id,candidates:Array.from({length:42},(_,i)=>({id:'c'+i,title:i===0?'<img src=x>':'Synthetic story '+i,preview:'Synthetic preview '+i,timestamp:'2026-10-13',length:12,project:'/synthetic/recent/Work'}))};},
      readHistory:async payload=>{log('historyRead',payload);return {text:'Only selected synthetic body',source:{project:'/synthetic/recent/Work',title:'Synthetic story'},limitations:'Synthetic source limitations'};},
      importHistory:async payload=>{log('historyImport',payload);if(f.failHistory)throw new Error('Synthetic history import error');return {count:1,already:['duplicate-id'],documents:[add(payload.scope)]};}
    });
    window.addEventListener('hashchange',()=>t.routeChanged());t.update(f.state);
  },{identity:++identity,legacy,first});
}
const button=name=>page.getByRole('button',{name,exact:true});
const screen=name=>page.locator('.onboarding-panel[data-screen="'+name+'"]').waitFor({state:'visible'});
const scope=(kind,value)=>page.locator(`input[name="tutorial-${kind}-scope"][value="${value}"]`);
const calls=type=>page.evaluate(type=>window.calls.filter(c=>c.type===type),type);
async function back(){await button('이전').click();}
async function historySource(){
  await screen('source');await button('이전 Codex 대화에서 가져오기').click();await screen('history');
}
async function assertNoPrivateStorage(){
  const stored=await page.evaluate(()=>JSON.stringify({...localStorage}));
  for(const secret of ['Synthetic draft','synthetic/workspace','synthetic/recent','Only selected','Synthetic preview'])assert(!stored.includes(secret));
}
// Initial setup remains available; reusable add skips the introduction.
await mount();await screen('welcome');
await page.evaluate(()=>t.addMaterials());await screen('source');
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await screen('edit');
const draft='  Synthetic draft\n\nRole and result  \n';
await page.locator('#tutorial-text').fill(draft);
assert(await button('이 내용 저장하기').isDisabled());await scope('text','personal').check();
await back();await screen('source');await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();
assert.equal(await page.locator('#tutorial-text').inputValue(),draft);assert(await scope('text','personal').isChecked());
await page.locator('#tutorial-text').evaluate(el=>{window.editor=el;el.focus();el.setSelectionRange(4,11,'backward');});
await page.evaluate(()=>t.update(f.state));
assert.deepEqual(await page.locator('#tutorial-text').evaluate(el=>({same:el===window.editor,start:el.selectionStart,end:el.selectionEnd})),{same:true,start:4,end:11});
await page.evaluate(()=>f.failText=true);await button('이 내용 저장하기').click();
await page.getByText('Synthetic text error',{exact:true}).waitFor();assert.equal(await page.locator('#tutorial-text').inputValue(),draft);
await page.evaluate(()=>f.failText=false);await button('이 내용 저장하기').click();await screen('saved');
assert.deepEqual((await calls('text')).at(-1).payload,{content:draft,filename:'',scope:'personal'});
assert.equal(await page.evaluate(()=>f.state.profile.resume),'');assert(await page.getByRole('heading',{name:'자료를 개인 보관했어요.',exact:true}).isVisible());
assert.equal(await page.locator('.onboarding-footer button').first().innerText(),'내 자료에서 확인하기');
await button('내 자료에서 확인하기').click();await page.waitForFunction(()=>location.hash==='#profile');
await page.evaluate(()=>t.addMaterials());await screen('source');await back();await screen('saved');
await button('자료 더 가져오기').click();await screen('source');await back();await screen('saved');
await assertNoPrivateStorage();
// Old integrations cannot silently append private text into profile.resume.
await mount(true);await page.evaluate(()=>t.addMaterials());
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await page.locator('#tutorial-text').fill(draft);await scope('text','personal').check();
await button('이 내용 저장하기').click();await page.locator('.onboarding-error').waitFor();
assert.equal((await calls('legacy')).length,0);assert.equal(await page.locator('#tutorial-text').inputValue(),draft);
// Server-retained personal scope takes precedence over a shared request.
await mount();await page.evaluate(()=>{t.addMaterials();f.retainPersonal=true;});
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await page.locator('#tutorial-text').fill(draft);await scope('text','shared').check();
await button('이 내용 저장하기').click();await screen('saved');
assert((await page.locator('.onboarding-saved strong').innerText()).endsWith('개인 보관'));
assert((await page.locator('.onboarding-saved').innerText()).includes('이미 개인 보관한 원문'));
assert.equal(await button('이제 Codex 열기').count(),0);
await button('자료 더 가져오기').click();await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();
await page.locator('#tutorial-text').fill(draft);await page.evaluate(()=>{f.retainPersonal=false;f.zeroText=true;});
await button('이 내용 저장하기').click();await page.locator('.onboarding-error').waitFor();await screen('edit');
assert.equal(await page.locator('#tutorial-text').inputValue(),draft);
await page.evaluate(()=>f.zeroText=false);await button('이 내용 저장하기').click();await screen('saved');
assert.equal(await page.locator('.onboarding-material-row strong').last().textContent(),'Synthetic direct note');
// Failed preparation remains recoverable while Codex writing stays available.
await mount();await button('내 자료로 시작하기').click();await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();
await page.locator('#tutorial-text').fill(draft);await scope('text','shared').check();await button('이 내용 저장하기').click();await screen('saved');
await page.evaluate(()=>{f.state.material_pipeline={status:'error',phase:'experiences',error:'Codex 로그인 확인'};f.state.discovery_preferences={confirmed:false};t.update(f.state);});
assert((await page.locator('.onboarding-footer-status').innerText()).includes('원문은 보관'));
assert.equal(await button('Codex에서 작성 시작하기').isEnabled(),true);
await button('정리 오류 확인·다시 시도').click();await page.waitForFunction(()=>location.hash==='#profile?tab=keywords');
// Folders and files share scans, explicit scope and additive preserved selections.
await mount();await page.evaluate(()=>{t.addMaterials();f.pick={paths:['/synthetic/folder-a','/synthetic/folder-b']};});
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();await screen('files');
assert.equal((await calls('preview')).length,0);
assert((await page.locator('.tutorial-import-summary').innerText()).includes('선택 2개 · 활용 범위 미선택'));
assert(await page.locator('.onboarding-footer button').isDisabled());await scope('files','personal').check();
assert((await page.locator('.tutorial-import-summary').innerText()).includes('선택 2개 · 개인 보관'));
await page.locator('.onboarding-files input').first().uncheck();
assert((await page.locator('.tutorial-import-summary').innerText()).includes('선택 1개 · 개인 보관'));
await page.locator('.tutorial-import-preview-button').first().click();
assert.deepEqual((await calls('preview')).at(-1).payload,{scan_id:'scan-1',path:'1:/synthetic/folder-a'});
assert.equal((await calls('documents')).length,0);
assert((await page.locator('.tutorial-import-preview').first().innerText()).includes('<img src=x> Synthetic selected original'));
assert((await page.locator('.tutorial-import-preview').first().innerText()).includes('앞부분만'));
assert.equal(await page.locator('.tutorial-import-preview img').count(),0);
await page.locator('.tutorial-import-preview-button').first().click();
assert.equal(await page.locator('.tutorial-import-preview').first().isVisible(),false);
await page.evaluate(()=>f.failPreview=true);await page.locator('.tutorial-import-preview-button').first().click();
await page.getByText('Synthetic preview error',{exact:true}).waitFor();await page.evaluate(()=>f.failPreview=false);
assert.equal(await page.locator('.onboarding-files input:checked').count(),1);
await page.evaluate(()=>f.pick={});await button('파일 더 고르기').click();
await page.waitForFunction(()=>document.querySelector('.onboarding-picker-status').textContent.includes('취소'));
assert.equal(await page.locator('.onboarding-files input:checked').count(),1);
await page.evaluate(()=>{f.failScan=true;f.pick={paths:['/synthetic/extra.md']};});await button('파일 더 고르기').click();await page.getByText('Synthetic scan error',{exact:true}).waitFor();
assert.equal(await page.locator('.onboarding-files input:checked').count(),1);
await page.evaluate(()=>f.failScan=false);await button('파일 더 고르기').click();
await page.waitForFunction(()=>document.querySelectorAll('.onboarding-files input').length===3);
assert.equal(await page.locator('.onboarding-files input:checked').count(),2);assert(await scope('files','personal').isChecked());
assert((await page.locator('.tutorial-import-summary').innerText()).includes('선택 2개 · 개인 보관'));
await scope('files','shared').check();assert((await page.locator('.tutorial-import-summary').innerText()).includes('선택 2개 · 지원서에 활용'));
await scope('files','personal').check();
await back();await screen('source');await button('고른 자료 목록으로 돌아가기').click();await screen('files');
assert.equal(await page.locator('.onboarding-files input:checked').count(),2);
await page.evaluate(()=>f.failDocs=true);await page.locator('.onboarding-footer button').click();await page.getByText('Synthetic document error',{exact:true}).waitFor();
assert.equal(await page.locator('.onboarding-files input:checked').count(),2);
await page.evaluate(()=>f.failDocs=false);await page.locator('.onboarding-footer button').click();await screen('saved');
const docPayload=(await calls('documents')).at(-1).payload;
assert.equal(docPayload.scope,'personal');assert.equal(docPayload.paths.length,2);assert.equal(docPayload.scan_id,'scan-2');
// A late native selection cannot replace another source's unfinished draft.
await button('자료 더 가져오기').click();await page.evaluate(()=>{f.gatePick=true;f.pick={paths:['/synthetic/late']};});
await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).click();
await page.getByRole('button',{name:/파일 없이 직접 적기/}).click();await page.locator('#tutorial-text').fill(draft);
await page.evaluate(()=>releasePick());await page.waitForTimeout(50);await screen('edit');assert.equal(await page.locator('#tutorial-text').inputValue(),draft);
assert.equal((await calls('scan')).length,3);
// History metadata and project search never read bodies. Read and import are explicit.
await mount();await page.evaluate(()=>t.addMaterials());await historySource();
await page.locator('#tutorial-history-filter').waitFor();assert.equal((await calls('historyScan')).length,0);assert.equal((await calls('historyRead')).length,0);
const projectRows=page.locator('.tutorial-history-project');assert((await projectRows.first().innerText()).includes('recent'));
assert.equal(await projectRows.first().locator('.tutorial-project-path').isVisible(),false);
await page.locator('#tutorial-history-filter').fill('recent');assert.equal(await projectRows.count(),1);
await page.locator('.tutorial-history-project-choice').click();assert.equal((await calls('historyScan')).length,0);
await page.locator('#tutorial-history-query').fill('role');await button('이 프로젝트에서 찾기').click();
await page.locator('.tutorial-history-candidate').first().waitFor();
assert.deepEqual((await calls('historyScan'))[0].payload,{project_id:'recent',query:'role',limit:30});
assert(await scope('history','personal').isChecked());assert.equal(await page.locator('.tutorial-history-results img').count(),0);
assert(await button('선택한 이야기 가져오기').isDisabled());
await page.locator('.tutorial-history-candidate input').first().check();await page.locator('.tutorial-history-candidate button').first().click();
assert.deepEqual((await calls('historyRead'))[0].payload,{scan_id:'history-recent',candidate_id:'c0'});
await back();await screen('source');await historySource();assert.equal((await calls('projects')).length,1);
assert.equal(await page.locator('#tutorial-history-query').inputValue(),'role');assert.equal(await page.locator('#tutorial-history-filter').inputValue(),'recent');
assert(await page.locator('.tutorial-history-candidate input').first().isChecked());assert.equal((await calls('historyRead')).length,1);
await page.locator('.tutorial-history-candidate input').evaluateAll(inputs=>inputs.forEach(el=>{el.checked=true;el.dispatchEvent(new Event('change',{bubbles:true}));}));
assert.equal(await page.locator('.tutorial-history-candidate input:checked').count(),40);
await page.locator('.tutorial-history-candidate input').evaluateAll(inputs=>inputs.slice(1).forEach(el=>{el.checked=false;el.dispatchEvent(new Event('change',{bubbles:true}));}));
await page.evaluate(()=>f.failHistory=true);await button('선택한 이야기 가져오기').click();await page.getByText('Synthetic history import error',{exact:true}).waitFor();
assert(await page.locator('.tutorial-history-candidate input').first().isChecked());assert(await scope('history','personal').isChecked());
await scope('history','shared').check();await page.evaluate(()=>f.failHistory=false);await button('선택한 이야기 가져오기').click();await screen('saved');
assert.deepEqual((await calls('historyImport')).at(-1).payload,{scan_id:'history-recent',candidate_ids:['c0'],scope:'shared',confirmed:true});
assert((await page.locator('.onboarding-saved').innerText()).includes('새로 저장 1개 · 이미 보관 1개'));
await button('자료 더 가져오기').click();await back();await screen('saved');await assertNoPrivateStorage();
// One handoff screen orders copying before opening; user actions never confirm MCP.
await page.evaluate(()=>t.startHandoff());await screen('codex');
const text=await page.locator('.onboarding-panel').innerText();assert(text.indexOf('첫 요청문 복사하기')<text.indexOf('Codex에서 폴더 열기'));
const firstPrompt=await page.locator('.onboarding-first-prompt').innerText();
await page.evaluate(()=>f.failCopy=true);await button('첫 요청문 복사하기').click();await page.getByText('Synthetic copy error',{exact:true}).waitFor();
assert.equal((await calls('open')).length,0);await page.evaluate(()=>f.failCopy=false);await button('첫 요청문 복사하기').click();
assert.equal((await calls('copy')).at(-1).payload,firstPrompt);
await page.evaluate(()=>f.failOpen=true);await button('Codex에서 폴더 열기').click();await page.getByText('Synthetic open error',{exact:true}).waitFor();
assert.equal(await page.locator('.onboarding-first-prompt').innerText(),firstPrompt);
await page.evaluate(()=>f.failOpen=false);await button('Codex에서 폴더 열기').click();
await page.getByText(/직접 폴더를 열어 주세요. Synthetic manual open/).waitFor();assert.equal(await page.locator('.tutorial-path').getAttribute('open'),'');
assert.equal(await page.evaluate(()=>f.state.workspace.confirmed),false);assert((await page.locator('.onboarding-connection').innerText()).includes('완료 처리하지 않아요'));
await page.setViewportSize({width:390,height:844});
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await page.screenshot({path:'/tmp/career-unified-handoff-mobile.png',fullPage:true});
await page.evaluate(()=>{f.state.workspace.confirmed=true;t.update(f.state);});
assert.equal(await page.locator('#entry').isVisible(),false);assert.equal(await page.locator('#help').isVisible(),true);
assert((await page.locator('.onboarding-connection').innerText()).includes('Codex 도구 호출이 확인'));
await page.evaluate(()=>t.startHandoff());await screen('codex');
assert.equal(await page.locator('.onboarding-first-prompt').innerText(),await page.evaluate(()=>CareerTutorial.writingPrompt));
await page.evaluate(()=>t.addMaterials());await screen('source');await historySource();
await page.locator('#tutorial-history-filter').fill('recent');await page.locator('.tutorial-history-project-choice').click();await button('이 프로젝트에서 찾기').click();
await page.locator('.tutorial-history-candidate').first().waitFor();
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await page.screenshot({path:'/tmp/career-unified-history-mobile.png',fullPage:true});
await page.setViewportSize({width:1280,height:900});await page.screenshot({path:'/tmp/career-unified-history-desktop.png',fullPage:true});
// The public demo offers its sample import, without unavailable text/history requests.
await mount();await page.evaluate(()=>{f.state.demo={synthetic:true};t.update(f.state);t.addMaterials();});await screen('source');
assert(await page.getByRole('button',{name:/파일 없이 직접 적기/}).isDisabled());
assert(await button('이전 Codex 대화에서 가져오기').isDisabled());
assert(await page.getByText('가상 데모에서는 준비된 샘플 파일·폴더로 체험해 주세요.',{exact:true}).isVisible());
assert.equal((await calls('projects')).length,0);assert.equal((await calls('text')).length,0);
assert(await page.getByRole('button',{name:/모아 둔 폴더에서 가져오기/}).isEnabled());
assert.deepEqual(errors,[]);assert(requests.every(p=>p==='/'||p==='/tutorial.js'||p==='/art/career-archive-v1.webp'));
assert(requests.includes('/art/career-archive-v1.webp'),'Welcome must load its approved local artwork');
assert(!requests.some(p=>p.startsWith('/api/')),'Tutorial fixture must use callbacks without HTTP API calls');
await mount(false,true);await screen('welcome');
assert.equal(new URL(page.url()).searchParams.has('onboarding'),false);
await button('내 자료로 시작하기').click();await screen('source');
assert(await page.getByText('이미 등록된 취업 자료가 있어요.',{exact:true}).isVisible());
// Returning help is compact and read-only; replay is an explicit separate action.
await page.evaluate(()=>t.showGuide());await screen('guide');
assert.equal(await page.locator('.tutorial-guide-task').count(),5);
for(const name of ['자료 추가','Codex 작성','결과 복사','오류 해결','스킬 사용'])assert(await page.getByRole('heading',{name,exact:true}).isVisible());
assert.equal(await page.locator('.onboarding-progress').isVisible(),false);
await page.setViewportSize({width:390,height:844});
assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await button('초기 설정 다시 보기').click();await screen('welcome');
await button('내 자료로 시작하기').click();await screen('source');await back();await screen('welcome');
await page.evaluate(()=>t.showGuide());await button('Codex 작성 안내').click();await screen('codex');
console.log('Tutorial: explicit scopes, private legacy guard, Back/cancel/errors, additive scans, late picker, metadata-only history, 40-item cap, receipts, prompt-first handoff, MCP truth, mobile and privacy passed');
} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
'''
        result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True,
                                text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout, end='')


if __name__ == '__main__':
    unittest.main()
