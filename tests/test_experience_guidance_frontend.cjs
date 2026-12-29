'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
class Element {
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.events={};this.dataset={};this.attributes={};this.hidden=false;this.disabled=false;this._text='';this.className='';this.classList={toggle:(c,on)=>{const s=new Set(this.className.split(' ').filter(Boolean));if(on)s.add(c);else s.delete(c);this.className=[...s].join(' ');}};}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
  set textContent(value){this._text=String(value);this.children=[];}
  get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
  setAttribute(k,v){this.attributes[k]=String(v);}
  addEventListener(k,fn){this.events[k]=fn;}
  click(){if(!this.disabled)return this.events.click?.();}
}
const all=n=>[n,...n.children.flatMap(all)];
const button=(host,name)=>all(host).find(n=>n.tagName==='BUTTON'&&n.textContent===name);
const links=host=>all(host).filter(n=>n.tagName==='A'&&!n.hidden);
const initial=()=>({product_mode:'career',workspace:{path:'/synthetic/old-user'},materials:{counts:{shared:2,personal:0},documents:[{id:'a',sha256:'one',scope:'shared',status:'active'},{id:'b',sha256:'two',scope:'shared',status:'active'}]}});
const pending=extra=>({documents:2,pending:2,completed:0,memories:0,active:0,errors:0,jobs:[],...extra});
function setup(data=pending(),memory=new Map()) {
  const window={},document={createElement:t=>new Element(t)};
  vm.runInNewContext(fs.readFileSync('static/experience-guidance.js','utf8'),{window,document});
  let listener,analyses=0,reads=0,notes=0,imports=0,notices=[];
  const experiences={subscribe(fn){listener=fn;fn(data);return()=>listener=null;},analyze(){analyses++;listener({...data,busy:true});},refresh(){reads++;}};
  const storage={getItem:k=>memory.get(k),setItem:(k,v)=>memory.set(k,v),removeItem:k=>memory.delete(k)};
  const hosts=[new Element('div'),new Element('div')];
  const instance=window.CareerExperienceGuidance.mount(hosts,{experiences,storage,addNote:()=>notes++,addMaterials:()=>imports++,notify:n=>notices.push(n)});
  instance.update(initial());
  return {hosts,instance,memory,describe:window.CareerExperienceGuidance.describe,emit(next){data=next;listener?.(data);},get analyses(){return analyses;},get reads(){return reads;},get notes(){return notes;},get notices(){return notices;}};
}

test('an upgraded user discovers existing unorganized materials in home and library without opening tutorial or calling AI',()=>{
  const h=setup();for(const host of h.hosts){assert.equal(host.children[0].hidden,false);assert.match(host.textContent,/자료를 경험별로 모아볼까요/);assert(button(host,'자료에서 경험 정리하기'));}
  assert.equal(h.analyses,0);assert.equal(h.reads,0);
});
test('one click shares busy state across both cards and prevents a duplicate request',()=>{
  const h=setup();button(h.hosts[0],'자료에서 경험 정리하기').click();
  assert.equal(h.analyses,1);const second=button(h.hosts[1],'상태 확인 중…');assert(second.disabled);second.click();assert.equal(h.analyses,1);
  h.emit(pending({pending:1,active:1,jobs:[{status:'running'}],pipeline:{status:'running',phase:'experiences'}}));
  assert.equal(h.hosts[0].children[0].dataset.state,'running');assert.match(h.hosts[0].textContent,/경험과 근거 정리 중/);assert.equal(h.analyses,1);
});
test('new automatic work shows status rather than requiring another start',()=>{
  const h=setup(pending({active:1,jobs:[{status:'queued'}],pipeline:{status:'queued',phase:'experiences'}}));
  assert.equal(h.hosts[0].children[0].dataset.state,'running');assert.equal(h.analyses,0);
});
test('partial organization is discoverable even when there already are experiences',()=>{
  const h=setup(pending({pending:1,completed:1,memories:3}));assert.match(h.hosts[0].textContent,/새 자료.*미정리 자료 1개/);button(h.hosts[0],'새 자료 반영하기').click();assert.equal(h.analyses,1);
});
test('a genuine zero-result analysis offers a rough note and never repeats the same AI request',()=>{
  const h=setup(pending({pending:0,completed:2}));assert.equal(h.hosts[0].children[0].dataset.state,'zero');
  assert.match(h.hosts[0].textContent,/대략 몇 줄/);button(h.hosts[0],'기억나는 활동 적기').click();assert.equal(h.notes,1);assert.equal(h.analyses,0);
});
test('failed experience work retries while a failed later search does not restart experience analysis',()=>{
  const h=setup(pending({errors:1,jobs:[{status:'error',error:'Synthetic interrupted'}]}));button(h.hosts[0],'이어서 정리하기').click();assert.equal(h.analyses,1);
  h.emit(pending({pending:0,completed:2,memories:3,pipeline:{status:'error',phase:'jobs'}}));
  assert.equal(h.hosts[0].children[0].dataset.state,'ready');assert(!button(h.hosts[0],'이어서 정리하기'));assert.equal(h.analyses,1);
});
test('dismissal collapses both cards, survives reopening, and a new document revives the offer',()=>{
  const h=setup();button(h.hosts[0],'나중에').click();assert(h.hosts.every(n=>n.children[0].className.includes('is-collapsed')));
  const reopened=setup(pending(),h.memory);assert(reopened.hosts[0].children[0].className.includes('is-collapsed'));
  const state=initial();state.materials.documents.push({id:'new',sha256:'new',scope:'shared',status:'active'});reopened.instance.update(state);
  assert(!reopened.hosts[0].children[0].className.includes('is-collapsed'));assert.equal(reopened.analyses,0);
});
test('dismissal never carries to another workspace and reopening performs no model calls',()=>{
  const h=setup();button(h.hosts[0],'나중에').click();const state=initial();state.workspace.path='/synthetic/another-user';h.instance.update(state);
  assert(!h.hosts[0].children[0].className.includes('is-collapsed'));assert.equal(h.analyses,0);assert([...h.memory.keys()].every(k=>!k.includes('/synthetic')));
});
test('personal-only archives do not create a bulk private analysis invitation; space mode stays untouched',()=>{
  const h=setup(pending({documents:0,pending:0}));const state=initial();state.materials.counts={shared:0,personal:40};h.instance.update(state);assert(h.hosts[0].children[0].hidden);assert.equal(h.analyses,0);
  h.emit(pending());h.instance.update({...initial(),product_mode:'space'});assert(h.hosts[0].children[0].hidden);
});
test('read-only demo cannot start analysis',()=>{
  const h=setup(pending({read_only:true,note:'Synthetic read-only demo'}));const b=button(h.hosts[0],'자료에서 경험 정리하기');assert(b.disabled);b.click();assert.equal(h.analyses,0);assert.match(h.hosts[0].textContent,/Synthetic read-only demo/);
});
test('completed work links to source-backed experiences and the missing recommendation conditions',()=>{
  const h=setup(pending({pending:0,completed:2,memories:3,pipeline:{status:'waiting',phase:'preferences'}}));
  assert(links(h.hosts[0]).some(a=>a.href==='#profile?tab=keywords'));assert(links(h.hosts[0]).some(a=>a.href==='#jobs'&&a.textContent==='추천 조건 확인하기'));
  h.emit(pending({pending:0,completed:2,memories:3,pipeline:{status:'ready',phase:'done'}}));assert(links(h.hosts[0]).some(a=>a.href==='#profile?tab=keywords'&&a.textContent==='중요한 경험 고르기'));
  assert.equal(all(h.hosts[0]).find(n=>n.tagName==='H3').textContent,'경험 3개가 원문 근거와 연결됐어요');
});
test('completed guidance separates representatives and claims using the catalog state summary in both locations',()=>{
  const h=setup(pending({pending:0,completed:2,memories:5,pipeline:{status:'ready',phase:'done'}}));
  const state={...initial(),experience_catalog:{revision:7,representatives:2,claims:5,pending:0}};h.instance.update(state);
  for(const host of h.hosts){
    assert.equal(all(host).find(n=>n.tagName==='H3').textContent,'경험 2개 · 세부 내용 5개');
    assert(links(host).some(a=>a.href==='#profile?tab=keywords'&&a.textContent==='중요한 경험 고르기'));
    assert(links(host).some(a=>a.href==='#profile?tab=keywords'&&a.textContent==='경험·근거 보기'));
  }
  h.instance.update({...state,experience_catalog:{revision:8,representatives:3,claims:6,pending:0}});
  assert(h.hosts.every(host=>all(host).find(n=>n.tagName==='H3').textContent==='경험 3개 · 세부 내용 6개'));
  h.emit(pending({pending:0,completed:2,memories:5,pipeline:{status:'waiting',phase:'preferences'}}));
  assert(links(h.hosts[0]).some(a=>a.href==='#jobs'&&a.textContent==='추천 조건 확인하기'));
  assert.equal(h.analyses,0);assert.equal(h.reads,0);assert.equal(h.notices.length,0);
});
test('missing or invalid catalog counts retain legacy completed guidance instead of inventing zero counts',()=>{
  const h=setup(pending({pending:0,completed:2,memories:5}));
  for(const catalog of [undefined,null,{}, {representatives:2}, {representatives:'2',claims:5}, {representatives:2,claims:-1}]){
    h.instance.update({...initial(),experience_catalog:catalog});
    assert(h.hosts.every(host=>all(host).find(n=>n.tagName==='H3').textContent==='경험 5개가 원문 근거와 연결됐어요'));
  }
  h.instance.update({...initial(),experience_catalog:{revision:0,representatives:0,claims:0,pending:0}});
  assert.equal(all(h.hosts[0]).find(n=>n.tagName==='H3').textContent,'경험 0개 · 세부 내용 0개');
});
test('catalog summary preserves the existing setup, running and error entry flows without new actions',()=>{
  for(const data of [pending(),pending({pending:1,completed:1,memories:3}),pending({jobs:[{status:'prepared'}]}),
    pending({active:1,jobs:[{status:'running'}],pipeline:{status:'running',phase:'experiences'}}),
    pending({errors:1,jobs:[{status:'error',error:'Synthetic interrupted'}]}),pending({request_error:'Synthetic unavailable'})]){
    const h=setup(data),before=h.hosts.map(host=>host.textContent),controls=h.hosts.map(host=>all(host).filter(n=>n.tagName==='BUTTON'));
    h.instance.update({...initial(),experience_catalog:{revision:7,representatives:2,claims:5,pending:0}});
    assert.deepEqual(h.hosts.map(host=>host.textContent),before);
    h.hosts.forEach((host,i)=>assert.deepEqual(all(host).filter(n=>n.tagName==='BUTTON'),controls[i]));
    assert.equal(h.analyses,0);assert.equal(h.reads,0);
  }
});
test('status lookup failure can only request status again, not start an uncertain duplicate analysis',()=>{
  const h=setup(pending({request_error:'Synthetic network loss'}));button(h.hosts[0],'정리 상태 다시 확인').click();assert.equal(h.reads,1);assert.equal(h.analyses,0);
});
test('one completion notice across both cards and repeated polling, with no completion notice on initial old results',()=>{
  const ready=pending({pending:0,completed:2,memories:3,pipeline:{status:'ready',phase:'done',generation:1}});
  const old=setup(ready);assert.equal(old.notices.length,0);
  const h=setup(pending({active:1,jobs:[{status:'running'}]}));h.emit(ready);h.emit(ready);h.instance.update(initial());assert.equal(h.notices.length,1);
});
test('unmount unsubscribes, and repeated status updates keep existing controls mounted',()=>{
  const h=setup();const b=button(h.hosts[0],'자료에서 경험 정리하기');h.emit(pending());assert.strictEqual(button(h.hosts[0],'자료에서 경험 정리하기'),b);
  h.instance.unmount();h.emit(pending({completed:2,pending:0,memories:3}));assert.equal(h.notices.length,0);
});
