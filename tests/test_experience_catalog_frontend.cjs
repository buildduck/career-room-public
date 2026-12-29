// node --test tests/test_experience_catalog_frontend.cjs; all POSTs use synthetic fixtures.
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname,'..');
const source = fs.readFileSync(path.join(root,'static/experience-catalog.js'),'utf8');
const clone = value => JSON.parse(JSON.stringify(value));
const walk = host => host.children.flatMap(child => [child,...walk(child)]);
class Element {
  constructor(tag,document) {Object.assign(this,{tagName:tag.toUpperCase(),document,children:[],events:{},attributes:{},dataset:{},_text:'',className:'',disabled:false,value:'',checked:false,hidden:false,scrollTop:0});}
  get isConnected() {return this === this.document.body || !!this.parent?.isConnected;}
  get textContent() {return this._text + this.children.map(child => child.textContent).join('');}
  set textContent(value) {this.replaceChildren(); this._text = String(value);}
  set innerHTML(_) {assert.fail('Untrusted content must not be parsed as HTML');}
  append(...nodes) {for (const node of nodes) {node.remove(); node.parent = this; this.children.push(node);}}
  replaceChildren(...nodes) {for (const child of this.children) child.parent = null; this._text = ''; this.children = []; this.append(...nodes);}
  remove() {if (this.parent) this.parent.children = this.parent.children.filter(node => node !== this); this.parent = null;}
  contains(node) {return node === this || walk(this).includes(node);}
  setAttribute(name,value) {this.attributes[name] = String(value);}
  getAttribute(name) {return this.attributes[name] ?? null;}
  addEventListener(name,run) {(this.events[name] ||= []).push(run);}
  async fire(name,extra = {}) {const event = {target:this,currentTarget:this,preventDefault(){},...extra}; for (const run of this.events[name] || []) await run(event);}
  async click() {if (this.disabled) return; this.focus(); await this.fire('click');}
  focus() {this.document.activeElement = this;}
  showModal() {this.open = true;}
  close() {this.open = false; this.fire('close');}
  querySelectorAll(selector) {return walk(this).filter(node => selector.split(',').some(part => part.startsWith('.') ? node.className.split(' ').includes(part.slice(1)) : node.tagName === part.toUpperCase()));}
  querySelector(selector) {return this.querySelectorAll(selector)[0] || null;}
}
const control = (host,label) => {const value = walk(host).find(node => node.tagName === 'BUTTON' && node.textContent === label); assert(value,`Missing button: ${label}`); return value;};
const cls = (host,name) => walk(host).filter(node => node.className.split(' ').includes(name));
const visible = node => !!node && !node.hidden
  && !(node.parent?.tagName === 'DETAILS' && !node.parent.open && node.tagName !== 'SUMMARY')
  && (!node.parent || visible(node.parent));
const inlineText = (host,text) => {
  const node = [...walk(host)].reverse().find(candidate => candidate.textContent === text && visible(candidate));
  assert(node,`Missing visible text: ${text}`);
  for (let parent = node.parent; parent; parent = parent.parent)
    assert.notEqual(parent.tagName,'DETAILS',`${text} must not require a disclosure`);
  return node;
};
const flush = async () => {for (let i = 0; i < 4; i++) await new Promise(resolve => setImmediate(resolve));};
const deferred = () => {let resolve; const promise = new Promise(done => {resolve = done;}); return {promise,resolve};};
const item = (id = 'a',extra = {}) => ({id,title:`합성 경험 ${id}`,summary:'예약 문제를 재현하고 처리 순서를 고쳤다.',scope:'shared',importance:null,importance_source:'default',use_for_applications:true,claim_count:2,document_count:2,labels:[{term:'문제 해결',category:'strength'}],review_count:0,status:'active',parent_id:null,...extra});
const listing = (items = [item(),item('b')],revision = 7,extra = {}) => ({revision,items,total:items.length,offset:0,limit:20,stats:{representatives:items.length,claims:items.length*2,unassigned:0,review_count:0},...extra});
const details = (entry = item(),revision = 7,extra = {}) => ({revision,item:entry,claims:[
  {id:11,content:'오류를 재현했다.',aspect:'action',uncertainty:'',evidence:[{document_id:'doc-a',quote:'기록에 남아 있는 원문',title:'합성 원본'}]},
  {id:12,content:'처리 순서를 고쳤다.',aspect:'result',uncertainty:'개선 수치 확인 전',evidence:[]}
],history:[{id:'event-a',action:'update',created_at:'2026-10-18'}],...extra});
function harness(handler = payload => payload.action === 'detail' ? details(item(payload.id)) : listing(), options = {}) {
  const document = {activeElement:null,createElement:tag => new Element(tag,document)};
  document.body = document.createElement('body'); const host = document.createElement('div'); document.body.append(host);
  const events = {}, emitted = [], calls = [], notices = [], polls = [], timers = new Map(); let timerId = 0, additions = 0, analyses = 0;
  const evidenceCalls = [], mapCalls = [], selections = [];
  const mediaListeners = new Set(), media = {matches:!!options.mobile,addEventListener:(_,run)=>mediaListeners.add(run),removeEventListener:(_,run)=>mediaListeners.delete(run)};
  const window = {addEventListener:(name,run) => {(events[name] ||= new Set()).add(run);},removeEventListener:(name,run) => events[name]?.delete(run),
    dispatchEvent:event => {emitted.push(event); for (const run of events[event.type] || []) run(event);},
    matchMedia:query => {assert.equal(query,'(max-width: 760px)'); return media;},scrollY:0,scrollTo:({top})=>{window.scrollY=top;}};
  vm.runInNewContext(source,{window,document,crypto:{randomUUID},CustomEvent:class {constructor(type,options){this.type = type; this.detail = options.detail;}},
    setTimeout:run => {timers.set(++timerId,run); return timerId;},clearTimeout:id => timers.delete(id),
    setInterval:run => {polls.push(run); return polls.length;},clearInterval:id => {polls[id-1] = null;}},{filename:'experience-catalog.js'});
  const instance = window.CareerExperienceCatalog.mount(host,{post:async (url,payload) => {assert.equal(url,'/api/experience-catalog'); calls.push(clone(payload)); return handler(clone(payload));},
    notify:message => notices.push(message),addMaterials:() => {additions++;},analyze:() => {analyses++;},
    openEvidence:(id,context) => evidenceCalls.push([id,clone(context)]),showInMap:entry => mapCalls.push(clone(entry)),onSelection:id => selections.push(id),...options});
  instance.update(options.initialState || {materials:{counts:{shared:2}}});
  return {host,document,window,instance,calls,notices,polls,timers,emitted,events,evidenceCalls,mapCalls,selections,
    setMobile(value){media.matches=value;for(const run of mediaListeners)run();},
    loadGuidance(){vm.runInNewContext(fs.readFileSync(path.join(root,'static/experience-guidance.js'),'utf8'),{window,document});},
    get additions(){return additions;},get analyses(){return analyses;}};
}
const dialog = h => cls(h.document.body,'experience-catalog-dialog')[0];
const form = h => cls(dialog(h),'experience-catalog-edit')[0];
const input = (h,name) => walk(form(h)).find(node => node.name === name);
async function edit(h,name,value) {const node = input(h,name); node.value = value; await node.fire('input'); await form(h).fire('input',{target:node});}
async function choose(h,index = 0) {
  if (cls(h.host,'experience-catalog')[0].dataset.organizing !== 'true') await control(h.host,'여러 경험 선택').click();
  const row = cls(h.host,'experience-catalog-row')[index], check = row.querySelector('input');
  assert.equal(check.disabled,false); assert.equal(cls(row,'experience-catalog-check')[0].hidden,false);
  check.checked = true; await check.fire('change');
}
async function submit(h) {await form(h).fire('submit'); await flush();}

test('list is paged through POST, defaults to shared scope, and never starts analysis', async () => {
  const all = Array.from({length:41},(_,index) => item(String(index)));
  const h = harness(payload => listing(all.slice(payload.offset,payload.offset+20),7,{total:41,offset:payload.offset})); await flush();
  assert.deepEqual(h.calls,[{action:'list',include_personal:false,q:'',offset:0,limit:20}]);
  assert.equal(cls(h.host,'experience-catalog-row').length,20);
  await control(h.host,'다음 경험').click(); await flush(); assert.equal(h.calls.at(-1).offset,20);
  await control(h.host,'다음 경험').click(); await flush(); assert.equal(h.calls.at(-1).offset,40);
  assert.equal(cls(h.host,'experience-catalog-row').length,1); assert.equal(h.analyses,0);
});

test('unset, user and conflict importance stay distinct, including a default numeric size', async () => {
  const h = harness(() => listing([item('a',{importance:3}),item('b',{importance:3,importance_source:'user'}),item('c',{importance_source:'conflict'})])); await flush();
  assert.deepEqual(cls(h.host,'experience-catalog-importance').map(node => node.textContent),['중요도 미설정','중요도 3 · 직접 지정','중요도 확인 필요']);
});

test('detail, evidence, history and mutation names stay text-safe', async () => {
  const attack = '<img src=x onerror=alert(1)>';
  const entry = item('a',{title:attack,summary:attack,labels:[{term:attack}]});
  const h = harness(payload => payload.action === 'detail' ? details(entry,7,{claims:[{id:11,content:attack,aspect:'action',uncertainty:attack,evidence:[{document_id:attack,title:attack,quote:attack}]}]}) : listing([entry])); await flush();
  await control(h.host,attack).click(); await flush();
  assert.equal(dialog(h),undefined); assert(cls(h.host,'experience-catalog-detail')[0].textContent.includes(attack));
  assert.equal(h.host.querySelectorAll('img,script').length,0);
  await control(h.host,'내용 수정').click(); await flush();
  assert(dialog(h).textContent.includes(attack)); assert.equal(dialog(h).querySelectorAll('img,script').length,0);
  assert.equal(dialog(h).querySelector('blockquote').textContent,attack);
  assert.notEqual(cls(dialog(h),'experience-catalog-claims')[0].open,true);
  assert.equal(h.calls.at(-1).include_personal,false);
});

test('backend judgment and legacy decision both use the Korean judgment label', async () => {
  const h = harness(payload => payload.action === 'detail' ? details(item(),7,{claims:[
    {id:11,content:'처리 순서를 바꾼 이유를 확인했다.',aspect:'judgment',evidence:[]},
    {id:12,content:'이전 판단 기록도 보존했다.',aspect:'decision',evidence:[]}
  ]}) : listing());
  await flush(); await h.instance.openDetail('a');
  assert.deepEqual(cls(dialog(h),'experience-catalog-claim').map(row => row.querySelector('label').textContent),['판단 이유','판단 이유']);
});

test('opening an experience starts with readable facts and leaves editing and source management closed', async () => {
  const h = harness(); await flush(); await h.instance.select('a');
  const overview = cls(h.host,'experience-read-facts')[0];
  assert(overview.textContent.includes('오류를 재현했다.'));
  assert(overview.textContent.includes('처리 순서를 고쳤다.'));
  assert.equal(dialog(h),undefined);
  await h.instance.openDetail('a');
  assert.equal(cls(dialog(h),'experience-edit-section')[0].open,false);
  assert.notEqual(cls(dialog(h),'experience-catalog-claims')[0].open,true);
  assert.equal(h.calls.filter(call => call.action === 'update').length,0);
});

test('editing an opted-in personal experience retains the scope on the write', async () => {
  const entry = item('private',{scope:'personal'});
  const h = harness(payload => payload.action === 'update' ? {revision:8} : payload.action === 'detail' ? details(entry,8) : listing([entry],8));
  await flush(); const scope = cls(h.host,'experience-catalog-scope')[0].querySelector('input');
  scope.checked = true; await scope.fire('change'); await flush(); await h.instance.openDetail('private',{include_personal:true});
  await edit(h,'title','개인 경험 제목'); await submit(h);
  const write = h.calls.find(call => call.action === 'update');
  assert.equal(write.include_personal,true);
  assert.deepEqual(write.changes,{title:'개인 경험 제목'});
});

test('a title-only edit preserves unresolved importance; success relists and reopens fresh detail', async () => {
  let entry = item('a',{importance_source:'conflict'}), revision = 7;
  const h = harness(payload => {
    if (payload.action === 'update') {assert.deepEqual(payload.changes,{title:'직접 붙인 제목'}); entry = {...entry,...payload.changes}; return {revision:++revision,event_id:'new-event'};}
    return payload.action === 'detail' ? details(entry,revision) : listing([entry],revision);
  }); await flush(); await h.instance.openDetail('a'); await edit(h,'title','직접 붙인 제목'); await submit(h);
  const update = h.calls.find(payload => payload.action === 'update'); assert.equal(update.revision,7); assert.match(update.request_id,/^[\da-f-]{36}$/);
  assert.equal(input(h,'title').value,'직접 붙인 제목');
  assert.equal(h.calls.at(-2).action,'list'); assert.equal(h.calls.at(-1).action,'detail'); assert.equal(h.notices.length,1);
});

test('importance can be explicitly set and cleared without changing other fields', async () => {
  let entry = item(), revision = 7;
  const h = harness(payload => {
    if (payload.action === 'update') {entry = {...entry,...payload.changes,importance_source:payload.changes.importance == null ? 'default' : 'user'}; return {revision:++revision};}
    return payload.action === 'detail' ? details(entry,revision) : listing([entry],revision);
  }); await flush(); await h.instance.openDetail('a');
  let priority = input(h,'importance'); priority.value = '5'; await priority.fire('change'); await submit(h);
  assert.deepEqual(h.calls.find(payload => payload.action === 'update').changes,{importance:5});
  priority = input(h,'importance'); priority.value = ''; await priority.fire('change'); await submit(h);
  assert.deepEqual(h.calls.filter(payload => payload.action === 'update').at(-1).changes,{importance:null});
});

test('an ambiguous failure retries exactly the same ID and payload; a changed draft gets a fresh ID', async () => {
  const h = harness(payload => {if (payload.action === 'update') throw new Error('연결 끊김'); return payload.action === 'detail' ? details() : listing();});
  await flush(); await h.instance.openDetail('a'); await edit(h,'title','남길 제목'); await submit(h); await submit(h);
  let writes = h.calls.filter(payload => payload.action === 'update'); assert.deepEqual(writes[0],writes[1]);
  await edit(h,'title','수정한 다른 제목'); await submit(h); writes = h.calls.filter(payload => payload.action === 'update');
  assert.notEqual(writes[1].request_id,writes[2].request_id); assert.equal(input(h,'title').value,'수정한 다른 제목');
});

test('409 keeps fields and cursor, requires explicit latest read, then uses the new revision with a new ID', async () => {
  let revision = 7, writes = 0;
  const h = harness(payload => {
    if (payload.action === 'update') {writes++; if (writes === 1) {revision = 8; throw Object.assign(new Error('충돌'),{status:409});} return {revision:9};}
    return payload.action === 'detail' ? details(item('a',{title:'다른 화면 제목'}),revision) : listing([item()],revision);
  }); await flush(); await h.instance.openDetail('a'); await edit(h,'title','지킬 제목');
  const title = input(h,'title'); title.selectionStart = 1; title.selectionEnd = 3; title.focus(); await submit(h);
  assert.equal(title.value,'지킬 제목'); assert.equal(title.selectionStart,1); assert.equal(writes,1);
  await h.instance.refresh(); await submit(h); assert.equal(writes,1); assert.equal(input(h,'title'),title);
  await control(dialog(h),'작성 내용 유지하고 최신 상태 확인').click(); await flush();
  assert.equal(input(h,'title'),title); assert.equal(title.value,'지킬 제목'); assert.equal(writes,1);
  await submit(h); const changes = h.calls.filter(payload => payload.action === 'update');
  assert.deepEqual(changes.map(payload => payload.revision),[7,8]); assert.notEqual(changes[0].request_id,changes[1].request_id);
});

test('background list reads preserve the exact detail editor and external focus/cursor', async () => {
  let revision = 7;
  const h = harness(payload => payload.action === 'detail' ? details() : listing([item('a',{title:'외부 변경 '+revision})],revision));
  await flush(); h.instance.setActive(true); await flush(); await h.instance.openDetail('a'); await edit(h,'summary','계속 쓰는 내용');
  const draft = input(h,'summary'); draft.selectionStart = 2; draft.selectionEnd = 4; draft.focus(); revision++;
  await h.polls[0](); await flush();
  assert.equal(input(h,'summary'),draft); assert.equal(h.document.activeElement,draft); assert.equal(draft.value,'계속 쓰는 내용');
  assert.equal(draft.selectionStart,2); assert.equal(draft.selectionEnd,4); assert.equal(h.calls.filter(payload => payload.action === 'detail').length,1);
  let prevented = false; for (const handler of h.events.beforeunload) handler({preventDefault(){prevented = true;}}); assert(prevented);
});

test('merge keeps cross-page choices and writes only after the named confirmation', async () => {
  const items = [item('a'),...Array.from({length:19},(_,i) => item('middle-'+i)),item('b')];
  const h = harness(payload => payload.action === 'merge' ? {revision:8,event_id:'merge'} : listing(items.slice(payload.offset,payload.offset+20),7,{total:21,offset:payload.offset}));
  await flush(); await choose(h); await control(h.host,'다음 경험').click(); await flush(); await choose(h); await control(h.host,'선택한 경험 합치기').click();
  assert.equal(h.calls.filter(payload => payload.action === 'merge').length,0);
  await control(dialog(h),'이 경험들을 하나로 합치기').click(); await flush();
  assert.deepEqual(h.calls.find(payload => payload.action === 'merge').ids,['a','b']); assert.equal(dialog(h),undefined);
  assert.equal(cls(h.host,'experience-catalog-selection')[0].hidden,true);
});

test('mixed personal and shared selection cannot merge and scope defaults never leak into writes', async () => {
  const h = harness(() => listing([item(),item('b',{scope:'personal'})])); await flush(); await choose(h); await choose(h,1);
  await control(h.host,'선택한 경험 합치기').click(); assert.equal(dialog(h),undefined);
  assert(h.host.textContent.includes('개인 보관과 취업 자료는 따로 합쳐')); assert.equal(h.calls.length,1);
});

test('split sends original claim IDs only after explicit confirmation and keeps quotes read-only', async () => {
  const h = harness(payload => payload.action === 'split' ? {revision:8,event_id:'split'} : payload.action === 'detail' ? details() : listing()); await flush();
  await h.instance.openDetail('a'); const claim = cls(dialog(h),'experience-catalog-claim')[0].querySelector('input'); claim.checked = true; await claim.fire('change');
  const name = cls(dialog(h),'experience-catalog-extra').flatMap(node => node.querySelectorAll('input')).find(node => !node.name); name.value = '오류 개선';
  await control(dialog(h),'선택한 내용 나누기').click(); assert.equal(h.calls.filter(payload => payload.action === 'split').length,0);
  await control(dialog(h),'이 내용으로 나누기').click(); await flush();
  const payload = h.calls.find(payload => payload.action === 'split'); assert.deepEqual(payload.claim_ids,[11]); assert.equal(payload.title,'오류 개선');
  assert.equal(h.calls.at(-2).action,'list');
});

test('undo is confirmed, revisioned, relists, and never runs on opening history', async () => {
  const h = harness(payload => payload.action === 'undo' ? {revision:8,event_id:'undo'} : payload.action === 'detail' ? details() : listing()); await flush();
  await h.instance.openDetail('a'); await control(dialog(h),'이 변경 되돌리기').click(); assert.equal(h.calls.filter(payload => payload.action === 'undo').length,0);
  await control(dialog(h),'변경 되돌리기').click(); await flush();
  const payload = h.calls.find(payload => payload.action === 'undo'); assert.equal(payload.event_id,'event-a'); assert.equal(payload.revision,7);
  assert.equal(h.calls.at(-1).action,'list'); assert.equal(dialog(h),undefined);
});

test('split and undo recheck edits made after opening their confirmation', async () => {
  const h = harness(); await flush(); await h.instance.openDetail('a');
  const claim = cls(dialog(h),'experience-catalog-claim')[0].querySelector('input'); claim.checked = true;
  const name = cls(dialog(h),'experience-catalog-extra').flatMap(node => node.querySelectorAll('input')).find(node => !node.name); name.value = '확인한 제목';
  await control(dialog(h),'선택한 내용 나누기').click(); name.value = '나중에 바꾼 제목';
  await control(dialog(h),'이 내용으로 나누기').click(); assert(dialog(h).textContent.includes('나누기를 다시 확인'));
  await control(dialog(h),'이 변경 되돌리기').click(); await edit(h,'title','나중에 바꾼 원래 제목');
  await control(dialog(h),'변경 되돌리기').click();
  assert(h.calls.every(payload => ['list','detail'].includes(payload.action))); assert.equal(input(h,'title').value,'나중에 바꾼 원래 제목');
});

test('a saved database change also explains when a user-edited projection is kept separately', async () => {
  const h = harness(payload => payload.action === 'update'
    ? {revision:8,export_warnings:[{conflict:true,error:'직접 고친 정리본은 유지했고, 최신 정리본은 별도 파일로 저장했어요.'}]}
    : payload.action === 'detail' ? details() : listing());
  await flush(); await h.instance.openDetail('a'); await edit(h,'title','새 제목'); await submit(h);
  assert.equal(h.calls.filter(payload => payload.action === 'update').length,1);
  assert.match(h.notices[0],/경험은 저장했어요.*직접 고친 정리본은 유지/);
});

test('discarding a draft and closing requires a separate choice, and focus returns', async () => {
  const h = harness(); await flush(); await control(h.host,'합성 경험 a').click(); await flush();
  const origin = control(h.host,'내용 수정'); await origin.click(); await flush();
  await edit(h,'title','저장 전 제목'); await control(dialog(h),'닫기').click(); assert(dialog(h));
  await control(dialog(h),'계속 편집').click(); assert.equal(input(h,'title').value,'저장 전 제목');
  await control(dialog(h),'최신 내용으로 다시 불러오기').click(); assert.equal(input(h,'title').value,'저장 전 제목');
  await control(dialog(h),'내용 버리고 불러오기').click(); await flush(); assert.equal(input(h,'title').value,'합성 경험 a');
  await control(dialog(h),'닫기').click(); assert.equal(h.document.activeElement,origin);
});

test('read-only mode blocks all mutations, while empty onboarding only directs to existing flows', async () => {
  const h = harness(); await flush(); h.instance.update({demo:{enabled:true}}); await flush(); await h.instance.openDetail('a');
  assert.equal(control(dialog(h),'경험 저장').disabled,true); await edit(h,'title','시도'); await submit(h);
  assert(h.calls.every(payload => ['list','detail'].includes(payload.action)));
  const empty = harness(() => listing([]),{initialState:{materials:{counts:{shared:0}}}}); await flush();
  await control(empty.host,'자료 추가').click(); assert.equal(empty.additions,1); assert.equal(empty.analyses,0);
  empty.instance.update({materials:{counts:{shared:2}}}); await flush(); await control(empty.host,'경험 정리 시작').click();
  assert.equal(empty.additions,1); assert.equal(empty.analyses,1); assert(empty.calls.every(payload => payload.action === 'list'));
});

test('late private list and closed detail responses are ignored; unmount removes its polling', async () => {
  const delayed = deferred(); let reads = 0;
  const h = harness(payload => payload.action === 'detail' ? delayed.promise : ++reads === 1 ? listing() : delayed.promise); await flush();
  const work = h.instance.openDetail('a'); await control(dialog(h),'닫기').click(); delayed.resolve(details()); await work; assert.equal(dialog(h),undefined);
  h.instance.unmount(); assert.equal(h.polls[0],null); assert.equal(h.events.beforeunload.size,0);
});

test('switching private scope back off rejects a late private response and clears merge choices', async () => {
  const privateRead = deferred();
  const h = harness(payload => payload.include_personal ? privateRead.promise : listing([item('a')],8)); await flush(); await choose(h);
  const toggle = cls(h.host,'experience-catalog-scope')[0].querySelector('input');
  toggle.checked = true; await toggle.fire('change'); toggle.checked = false; await toggle.fire('change'); await flush();
  privateRead.resolve(listing([item('private',{title:'표시하면 안 되는 개인 경험',scope:'personal'})],9)); await flush();
  assert(!h.host.textContent.includes('표시하면 안 되는 개인 경험')); assert.equal(cls(h.host,'experience-catalog-selection')[0].hidden,true);
  assert.deepEqual(h.calls.map(payload => payload.include_personal),[false,true,false]);
});

test('the small state summary revision invalidates only list reads, without rebuilding a draft', async () => {
  const h = harness(); await flush(); h.instance.setActive(true); await flush(); await h.instance.openDetail('a'); await edit(h,'title','계속 작성');
  const draft = input(h,'title'), before = h.calls.length;
  const state = {materials:{counts:{shared:2}},experience_catalog:{revision:8,representatives:2,claims:4,pending:0}};
  h.instance.update(state); await flush(); h.instance.update(state); await flush();
  assert.equal(h.calls.length,before+1); assert.equal(h.calls.at(-1).action,'list'); assert.equal(input(h,'title'),draft);
});

test('a save keeps the editor locked through relisting; another operation cannot discard an unsaved edit', async () => {
  const relist = deferred(); let reads = 0;
  const h = harness(payload => payload.action === 'update' ? {revision:8} : payload.action === 'detail' ? details(item(),reads ? 8 : 7) : ++reads > 1 ? relist.promise : listing());
  await flush(); await h.instance.openDetail('a'); await edit(h,'title','먼저 저장할 제목');
  await control(dialog(h),'이 변경 되돌리기').click(); assert.equal(h.calls.filter(payload => payload.action === 'undo').length,0);
  assert(dialog(h).textContent.includes('변경을 먼저 저장'));
  const work = submit(h); await flush(); assert.equal(control(dialog(h),'경험 저장').disabled,true);
  relist.resolve(listing([item()],8)); await work; assert.equal(control(dialog(h),'경험 저장').disabled,false);
});

test('list selection opens one inline read pane with adjacent original evidence and uncertainty', async () => {
  const h = harness(payload => payload.action === 'detail' ? details(item(payload.id),7,{claims:[
    {id:1,aspect:'role',content:'예약 안내를 맡았다.',evidence:[{document_id:'real-doc',title:'활동 기록.pdf',quote:'저장된 원문'}]},
    {id:2,aspect:'action',content:'안내 흐름을 정리했다.',source_quote:'출처 ID 없는 인용',evidence:[]},
    {id:3,aspect:'result',content:'개선안을 작성했다.',uncertainty:'실제 적용 여부 확인 전',evidence:[{document_id:'result-doc',document_title:'개선안',quote:'개선안 원문'}]}
  ]}) : listing());
  await flush(); await control(h.host,'합성 경험 a').click(); await flush();
  const pane = cls(h.host,'experience-catalog-detail')[0], facts = cls(pane,'experience-read-facts')[0];
  assert.equal(dialog(h),undefined); assert.equal(cls(h.host,'experience-catalog-detail').length,1);
  assert.deepEqual(cls(facts,'experience-fact-section').map(node => node.querySelector('h3').textContent),['맡은 일','행동','결과']);
  inlineText(pane,'예약 문제를 재현하고 처리 순서를 고쳤다.');
  inlineText(pane,'문제 해결');
  for (const [claim,quote] of [['예약 안내를 맡았다.','저장된 원문'],['안내 흐름을 정리했다.','출처 ID 없는 인용'],['개선안을 작성했다.','개선안 원문']]) {
    const section = cls(facts,'experience-fact-section').find(node => node.textContent.includes(claim));
    assert(section,`Missing section for ${claim}`);
    const row = cls(section,'experience-read-claim').find(node => node.textContent.includes(claim));
    assert(row,`Missing claim row for ${claim}`); inlineText(row,claim); inlineText(row,quote);
  }
  const result = cls(facts,'experience-read-claim')[2];
  assert(result.textContent.includes('개선안을 작성했다.')); assert(result.textContent.includes('실제 적용 여부 확인 전'));
  assert.equal(cls(facts,'experience-read-evidence').length,0);
  assert.equal(cls(facts,'experience-source-open').length,2,'Only actual evidence document IDs are navigable');
  assert.equal(cls(facts,'experience-source-open')[0].getAttribute('aria-label'),'활동 기록.pdf 원문 보기');
  await cls(facts,'experience-source-open')[0].click();
  assert.deepEqual(h.evidenceCalls,[['real-doc',{includePersonal:false,experienceId:'a'}]]);
  assert(!facts.textContent.includes('쪽'),'Do not invent source page numbers');
  await control(pane,'지도에서 보기').click(); assert.equal(h.mapCalls[0].id,'a');
  assert.deepEqual(h.selections,['a']); assert(h.calls.every(call => ['list','detail'].includes(call.action)));
});

test('URL selection is idempotent and polling preserves selected detail, inline evidence and editor DOM', async () => {
  let revision = 7;
  const h = harness(payload => payload.action === 'detail' ? details(item(payload.id),revision) : listing([item()],revision));
  await flush(); const result = await h.instance.select('a');
  assert.equal(result.item.id,'a'); const pane = cls(h.host,'experience-catalog-detail')[0], body = cls(pane,'experience-catalog-detail-body')[0];
  const first = body.children[0], evidence = inlineText(body,'기록에 남아 있는 원문');
  const reads = h.calls.filter(call => call.action === 'detail').length;
  await h.instance.select('a'); await h.instance.refresh();
  assert.equal(h.calls.filter(call => call.action === 'detail').length,reads); assert.equal(body.children[0],first); assert.equal(inlineText(body,'기록에 남아 있는 원문'),evidence);
  revision++; await h.instance.refresh(); await flush();
  assert.equal(body.children[0],first,'An unrelated global revision must not rebuild equal detail content'); assert.equal(inlineText(body,'기록에 남아 있는 원문'),evidence);
  await control(pane,'내용 수정').click(); await flush(); await edit(h,'summary','입력 중인 설명');
  const draft = input(h,'summary'); draft.focus(); draft.selectionStart = 2; draft.selectionEnd = 4;
  h.instance.setActive(true); await flush(); revision++; await h.polls[0](); await flush();
  assert.equal(input(h,'summary'),draft); assert.equal(draft.value,'입력 중인 설명'); assert.equal(h.document.activeElement,draft);
  assert.equal(draft.selectionStart,2); assert.equal(draft.selectionEnd,4); assert.equal(body.children[0],first);
  assert.deepEqual(h.selections,['a']);
});

test('untitled source references show a short name while preserving actual IDs in the callback', async () => {
  const actualId = '1234567890abcdef1234567890abcdef';
  const h = harness(payload => payload.action === 'detail' ? details(item(),7,{claims:[
    {id:1,aspect:'action',content:'실제 근거를 확인했다.',evidence:[{document_id:actualId,quote:'원문 인용'},{document_id:'another-id',title:'  ',document_title:'저장된 자료 제목'}]}
  ]}) : listing()); await flush(); await h.instance.select('a');
  const pane = cls(h.host,'experience-catalog-detail')[0]; assert(pane.textContent.includes('연결된 원문 1')); assert(pane.textContent.includes('저장된 자료 제목'));
  assert(!pane.textContent.includes(actualId)); await cls(pane,'experience-source-open')[0].click();
  assert.deepEqual(h.evidenceCalls,[[actualId,{includePersonal:false,experienceId:'a'}]]);
});

test('out-of-order inline detail and editor responses have independent epochs', async () => {
  const slow = deferred(); let aReads = 0;
  const h = harness(payload => payload.action === 'detail' ? payload.id === 'a' && ++aReads === 1 ? slow.promise : details(item(payload.id)) : listing());
  await flush(); const late = h.instance.select('a'); await h.instance.select('b');
  await h.instance.openDetail('a',{edit:true}); assert.equal(input(h,'title').value,'합성 경험 a');
  await control(dialog(h),'닫기').click();
  slow.resolve(details(item('a'))); await late;
  const pane = cls(h.host,'experience-catalog-detail')[0]; assert(pane.textContent.includes('합성 경험 b')); assert(!pane.textContent.includes('합성 경험 a'));
  assert.deepEqual(h.selections,['a','b']);
  const rows = cls(h.host,'experience-catalog-row'); assert.equal(rows[1].querySelector('button').getAttribute('aria-current'),'true');
});

test('missing selections show their unavailable state without selecting another experience', async () => {
  let removed = false;
  const h = harness(payload => {
    if (payload.action === 'detail') {if (removed) throw Object.assign(new Error('경험이 없어요.'),{status:404}); return details(item(payload.id));}
    return listing(removed ? [item('b')] : [item()],removed ? 8 : 7);
  }); await flush(); await h.instance.select('a'); removed = true;
  await h.instance.refresh(); await flush();
  const pane = cls(h.host,'experience-catalog-detail')[0];
  assert(pane.textContent.includes('현재 범위에서 볼 수 없어요')); assert(!pane.textContent.includes('합성 경험 b')); assert(!pane.textContent.includes('오류를 재현했다.'));
  assert.deepEqual(h.selections,['a']); assert.equal(cls(h.host,'experience-catalog-row')[0].querySelector('button').getAttribute('aria-current'),'false');
});

test('search and pagination retain the selected detail and never choose a replacement', async () => {
  const all = Array.from({length:21},(_,index) => item(String(index)));
  const h = harness(payload => payload.action === 'detail' ? details(item(payload.id))
    : listing(payload.q ? [] : all.slice(payload.offset,payload.offset+20),7,{total:payload.q ? 0 : 21,offset:payload.offset}));
  await flush(); await h.instance.select('0'); const pane = cls(h.host,'experience-catalog-detail')[0], before = pane.children[1].children[0];
  await control(h.host,'다음 경험').click(); await flush();
  assert.equal(pane.children[1].children[0],before); assert(pane.textContent.includes('합성 경험 0'));
  const search = h.host.querySelectorAll('input').find(node => node.type === 'search'); search.value = '없는 경험';
  await cls(h.host,'experience-catalog-tools')[0].fire('submit'); await flush();
  assert.equal(pane.children[1].children[0],before); assert(h.host.textContent.includes('찾는 경험이 없어요')); assert.deepEqual(h.selections,['0']);
});

test('merge selection is explicit, accessible, and clearing that mode leaves the read selection intact', async () => {
  const h = harness(); await flush(); await h.instance.select('a');
  for (const row of cls(h.host,'experience-catalog-row')) {
    assert.equal(cls(row,'experience-catalog-check')[0].hidden,true); assert.equal(row.querySelector('input').disabled,true);
  }
  assert.equal(control(h.host,'여러 경험 선택').getAttribute('aria-pressed'),'false');
  await choose(h); assert.equal(cls(h.host,'experience-catalog-selection')[0].hidden,false);
  assert.match(cls(h.host,'experience-catalog-row')[0].querySelector('input').getAttribute('aria-label'),/합성 경험 a 합칠 경험으로 선택/);
  await control(h.host,'선택 모드 끝내기').click();
  assert.equal(cls(h.host,'experience-catalog-selection')[0].hidden,true); assert.equal(cls(h.host,'experience-catalog-row')[0].querySelector('input').checked,false);
  assert(cls(h.host,'experience-catalog-detail')[0].textContent.includes('합성 경험 a')); assert.deepEqual(h.selections,['a']);
});

test('URL and legacy detail options cannot opt into personal visibility', async () => {
  const privateEntry = item('private',{title:'비공개 경험 본문',scope:'personal'});
  const h = harness(payload => {
    if (payload.action === 'detail') {
      if (!payload.include_personal) throw Object.assign(new Error('현재 범위 밖'),{status:404});
      return details(privateEntry);
    }
    return listing(payload.include_personal ? [privateEntry] : [item()]);
  }); await flush(); await h.instance.select('private',{includePersonal:true});
  assert.equal(h.calls.at(-1).include_personal,false); assert(!h.host.textContent.includes('비공개 경험 본문'));
  const scope = cls(h.host,'experience-catalog-scope')[0].querySelector('input'); assert.equal(scope.checked,false);
  await h.instance.openDetail('private',{include_personal:true}); assert.equal(h.calls.at(-1).include_personal,false);
  assert(!dialog(h).textContent.includes('비공개 경험 본문')); await control(dialog(h),'닫기').click();
  scope.checked = true; await scope.fire('change'); await flush();
  assert(cls(h.host,'experience-catalog-detail')[0].textContent.includes('비공개 경험 본문'));
  await cls(h.host,'experience-source-open')[0].click(); assert.deepEqual(h.evidenceCalls,[['doc-a',{includePersonal:true,experienceId:'private'}]]);
  scope.checked = false; await scope.fire('change');
  assert(!h.host.textContent.includes('비공개 경험 본문'),'Scope revocation hides content synchronously'); await flush();
  assert(!h.host.textContent.includes('비공개 경험 본문')); assert.equal(h.calls.at(-1).include_personal,false);
});

test('a late personal detail cannot reappear after the visible scope is turned off', async () => {
  const slow = deferred(), secret = item('private',{title:'늦게 도착한 비공개 제목',scope:'personal'});
  const h = harness(payload => payload.action === 'detail' ? payload.include_personal ? slow.promise
    : Promise.reject(Object.assign(new Error('범위 밖'),{status:404})) : listing(payload.include_personal ? [secret] : [item()]));
  await flush(); const scope = cls(h.host,'experience-catalog-scope')[0].querySelector('input');
  scope.checked = true; await scope.fire('change'); await flush(); const read = h.instance.select('private');
  scope.checked = false; await scope.fire('change'); await flush(); slow.resolve(details(secret)); await read; await flush();
  assert(!h.host.textContent.includes(secret.title)); assert.equal(scope.checked,false); assert.equal(h.calls.at(-1).include_personal,false);
});

test('importance and application usage save independently while personal usage stays disabled', async () => {
  let entry = item('a',{importance:5,importance_source:'user',use_for_applications:false}), revision = 7;
  const h = harness(payload => {
    if (payload.action === 'update') {entry = {...entry,...payload.changes}; return {revision:++revision};}
    return payload.action === 'detail' ? details(entry,revision) : listing([entry],revision);
  }); await flush(); await h.instance.select('a'); await control(h.host,'내용 수정').click(); await flush();
  const usage = input(h,'use_for_applications'); usage.checked = true; await usage.fire('change'); await form(h).fire('change',{target:usage}); await submit(h);
  assert.deepEqual(h.calls.find(call => call.action === 'update').changes,{use_for_applications:true}); assert.equal(input(h,'importance').value,'5');
  const priority = input(h,'importance'); priority.value = ''; await priority.fire('change'); await submit(h);
  assert.deepEqual(h.calls.filter(call => call.action === 'update').at(-1).changes,{importance:null});
  assert.equal(input(h,'use_for_applications').checked,true);
  const privateHarness = harness(payload => payload.action === 'detail' ? details(item('private',{scope:'personal',use_for_applications:false})) : listing()); await flush();
  const scope = cls(privateHarness.host,'experience-catalog-scope')[0].querySelector('input'); scope.checked = true; await scope.fire('change'); await flush();
  await privateHarness.instance.openDetail('private',{edit:true}); assert.equal(input(privateHarness,'use_for_applications').disabled,true);
  await edit(privateHarness,'title','개인 제목만 수정'); input(privateHarness,'use_for_applications').checked = true;
  // A disabled checkbox is also excluded from the mutation payload if changed programmatically.
  await submit(privateHarness); assert.deepEqual(privateHarness.calls.find(call => call.action === 'update').changes,{title:'개인 제목만 수정'});
});

test('all claims, split controls, and history remain reachable from the inline pane', async () => {
  const h = harness(); await flush(); await h.instance.select('a');
  await control(h.host,'전체 근거·경험 나누기 (2)').click(); await flush();
  assert.equal(cls(dialog(h),'experience-catalog-claims')[0].open,true); assert.equal(cls(dialog(h),'experience-catalog-claim').length,2);
  assert(control(dialog(h),'선택한 내용 나누기')); await control(dialog(h),'닫기').click();
  await control(h.host,'변경 이력·되돌리기 (1)').click(); await flush();
  assert.equal(cls(dialog(h),'experience-catalog-history')[0].parent.open,true); assert(control(dialog(h),'이 변경 되돌리기'));
  assert(h.calls.every(call => ['list','detail'].includes(call.action)));
});

test('changing the read selection cannot retarget or rebuild an editor or its retry receipt', async () => {
  const h = harness(payload => {if (payload.action === 'update') throw new Error('응답 미확인'); return payload.action === 'detail' ? details(item(payload.id)) : listing();});
  await flush(); await h.instance.select('a'); await control(h.host,'내용 수정').click(); await flush(); await edit(h,'title','a에 저장할 제목');
  const draft = input(h,'title'); await submit(h); const first = h.calls.find(call => call.action === 'update');
  await h.instance.select('b'); assert.equal(input(h,'title'),draft); assert.equal(draft.value,'a에 저장할 제목');
  await submit(h); assert.deepEqual(h.calls.filter(call => call.action === 'update').at(-1),first); assert.equal(first.id,'a');
  assert(cls(h.host,'experience-catalog-detail')[0].textContent.includes('합성 경험 b'));
});

test('a stale detail cannot overwrite a newer list snapshot and the unchanged revision can retry', async () => {
  let revision = 7, slow = null;
  const h = harness(payload => payload.action === 'detail' ? slow ? slow.promise : details(item(payload.id),revision) : listing([item()],revision));
  await flush(); await h.instance.select('a'); slow = deferred(); revision = 8;
  await h.instance.refresh(); await flush(); revision = 9; await h.instance.refresh();
  slow.resolve(details(item('a',{title:'늦게 온 이전 제목'}),8)); await flush();
  const pane = cls(h.host,'experience-catalog-detail')[0]; assert(!pane.textContent.includes('늦게 온 이전 제목')); assert(pane.textContent.includes('목록이 더 최근에 바뀌었어요'));
  slow = null; await h.instance.refresh(); await flush();
  assert(!pane.textContent.includes('목록이 더 최근에 바뀌었어요')); assert(pane.textContent.includes('합성 경험 a'));
});

test('focused inline evidence waits for explicit refresh, while the editor retains source quotations', async () => {
  let revision = 7, title = '처음 제목';
  const h = harness(payload => payload.action === 'detail' ? details(item(payload.id,{title}),revision) : listing([item('a',{title})],revision));
  await flush(); await h.instance.select('a'); const pane = cls(h.host,'experience-catalog-detail')[0], source = cls(pane,'experience-source-open')[0];
  source.focus(); title = '외부에서 바뀐 제목'; revision++;
  await h.instance.refresh(); await flush(); assert.equal(h.document.activeElement,source); assert.equal(cls(pane,'experience-source-open')[0],source);
  assert.equal(cls(pane,'experience-catalog-detail-title')[0].textContent,'처음 제목');
  await control(pane,'최신 상세 보기').click(); assert.equal(cls(pane,'experience-catalog-detail-title')[0].textContent,title);
  await control(pane,'내용 수정').click(); await flush();
  assert(dialog(h).textContent.includes('기록에 남아 있는 원문')); assert.equal(cls(dialog(h),'experience-source-open').length,0,'The editing modal cannot navigate away over an unsaved draft');
});

const preparation = (extra = {}) => ({documents:4,pending:4,completed:0,active:0,errors:0,memories:0,jobs:[],pipeline:null,busy:false,read_only:false,request_error:'',...extra});

test('saved documents without experiences show one full-width invitation, never an import primary or blank pane', async () => {
  let opened = 0;
  const h = harness(() => listing([]),{openMaterials:()=>opened++}); await flush();
  h.instance.setPreparation(preparation());
  const card = cls(h.host,'experience-catalog-preparation')[0];
  assert.equal(card.dataset.state,'invite'); assert.equal(card.dataset.presentation,'hero');
  assert(card.textContent.includes('자료는 잘 저장됐어요.')); assert(card.textContent.includes('취업 자료 4개'));
  assert.equal(visible(cls(h.host,'experience-catalog-sidebar')[0]),false);
  assert.equal(visible(cls(h.host,'experience-catalog-detail')[0]),false);
  assert.equal(visible(cls(h.host,'experience-catalog-stats')[0]),false);
  assert.equal(visible(cls(h.host,'experience-catalog-tools')[0]),false);
  assert(!card.textContent.includes('자료 가져오기'));
  await control(card,'원문 자료 보기').click(); assert.equal(opened,1); assert.equal(h.additions,0);
  await control(card,'경험 정리 시작').click(); assert.equal(h.analyses,1);
  assert(h.calls.every(call=>call.action==='list'));
});

test('private-only experiences remain reachable through explicit collapsed hero settings without URL consent', async () => {
  const secret=item('private',{scope:'personal',title:'직접 선택한 개인 보관 경험'});
  const h=harness(payload=>{
    if(payload.action==='detail'){
      if(!payload.include_personal)throw Object.assign(new Error('현재 범위 밖'),{status:403});
      return details(secret);
    }
    return listing(payload.include_personal?[secret]:[]);
  },{initialState:{materials:{counts:{shared:43,personal:1}}}});await flush();
  h.instance.setPreparation(preparation({documents:43,pending:43}));
  const card=cls(h.host,'experience-catalog-preparation')[0],settings=cls(h.host,'experience-catalog-options')[0];
  const scope=settings.querySelector('input');
  assert(card.contains(settings));assert(visible(settings));assert.notEqual(settings.open,true);assert.equal(scope.checked,false);
  assert.equal(visible(cls(h.host,'experience-catalog-sidebar')[0]),false);assert.equal(visible(cls(h.host,'experience-catalog-detail')[0]),false);
  await h.instance.select('private',{includePersonal:true});assert.equal(scope.checked,false);assert(h.calls.every(call=>call.include_personal===false));
  assert(!h.host.textContent.includes(secret.title));
  settings.open=true;assert(visible(scope));assert(visible(control(settings,'목록 새로고침')));
  await control(settings,'목록 새로고침').click();assert.equal(h.calls.at(-1).include_personal,false);
  scope.focus();scope.checked=true;await scope.fire('change');await flush();
  assert.equal(cls(h.host,'experience-catalog-options')[0],settings);assert.equal(settings.open,true);
  assert.equal(cls(h.host,'experience-catalog-scope')[0].querySelector('input'),scope);assert.equal(h.document.activeElement,scope);
  assert(cls(h.host,'experience-catalog-tools')[0].contains(settings));assert.equal(scope.checked,true);
  assert(h.host.textContent.includes(secret.title));assert(h.calls.some(call=>call.action==='detail'&&call.include_personal===true));
  scope.checked=false;await scope.fire('change');assert(!h.host.textContent.includes(secret.title));await flush();
  assert(card.contains(settings));assert.equal(settings.open,true);assert(visible(scope));assert.equal(scope.checked,false);
  assert.equal(h.calls.at(-1).include_personal,false);assert.equal(h.analyses,0);
});

test('no documents, analyzed-zero and request read errors each have a distinct safe action', async () => {
  let notes = 0, refreshes = 0;
  const h = harness(() => listing([]),{addNote:()=>notes++,refreshPreparation:()=>refreshes++}); await flush();
  h.instance.setPreparation(preparation({documents:0,pending:0}));
  await control(h.host,'자료 추가').click(); assert.equal(h.additions,1);
  h.instance.setPreparation(preparation({pending:0,completed:4}));
  const card = cls(h.host,'experience-catalog-preparation')[0]; assert.equal(card.dataset.state,'zero');
  await control(card,'기억나는 활동 적기').click(); assert.equal(notes,1); assert.equal(h.analyses,0);
  assert.equal(walk(card).filter(n=>n.tagName==='BUTTON'&&visible(n)&&/정리 시작|이어서 정리/.test(n.textContent)).length,0);
  h.instance.setPreparation(preparation({request_error:'상태 조회 실패'}));
  assert.equal(card.dataset.state,'unavailable'); await control(card,'정리 상태 다시 확인').click();
  assert.equal(refreshes,1); assert.equal(h.analyses,0); assert(card.textContent.includes('원문 저장 실패를 뜻하지 않아요'));
});

test('running reports real document counts and Korean phases; prepared is stopped; read-only never starts AI', async () => {
  const h = harness(() => listing([])); await flush();
  h.loadGuidance();
  h.instance.setPreparation(preparation({pending:1,completed:1,active:2,pipeline:{status:'running',phase:'organize'}}));
  const card = cls(h.host,'experience-catalog-preparation')[0];
  assert.equal(card.dataset.state,'running'); assert(card.textContent.includes('자료 4개 · 읽기 완료 1개 · 진행·준비 2개 · 미분석 1개 · 오류 0개'));
  assert(card.textContent.includes('경험별로 묶는 중')); assert(!card.textContent.includes('%'));
  assert.equal(walk(card).filter(n=>n.tagName==='BUTTON'&&visible(n)).length,1,'Only source navigation is offered while work runs');
  h.instance.setPreparation(preparation({active:2,jobs:[{status:'prepared'},{status:'prepared'}],pipeline:{status:'prepared',phase:'experiences'}}));
  assert.equal(card.dataset.state,'prepared'); assert(card.textContent.includes('자동 진행은 멈춰 있어요')); assert(card.textContent.includes('Codex에서 계속'));
  h.instance.setPreparation(preparation({read_only:true}));
  assert.equal(control(card,'경험 정리 시작').disabled,true); await control(card,'경험 정리 시작').click(); assert.equal(h.analyses,0);
  h.instance.setPreparation(preparation({busy:true})); assert.equal(control(card,'경험 정리 시작').disabled,true);
});

test('guidance describe is looked up at render time, including errors after the experience phase', async () => {
  const h = harness(() => listing([])); await flush(); let seen;
  h.window.CareerExperienceGuidance={describe(data){seen=data;return {kind:'prepared'};}};
  h.instance.setPreparation(preparation()); assert.equal(seen.documents,4);
  assert.equal(cls(h.host,'experience-catalog-preparation')[0].dataset.state,'prepared');
  h.loadGuidance();
  h.instance.setPreparation(preparation({pending:0,completed:4,memories:4,pipeline:{phase:'keywords',status:'error',error:'키워드 단계 오류'}}));
  const card = cls(h.host,'experience-catalog-preparation')[0]; assert.equal(card.dataset.state,'error');
  assert(card.textContent.includes('키워드 단계 오류')); assert(visible(control(card,'이어서 정리')));
});

test('initial preparation reads and catalog read failures stay visible without starting AI', async () => {
  let fail=true;
  const h=harness(()=>{if(fail)throw new Error('목록 연결 실패');return listing([]);});await flush();
  const failure=cls(h.host,'experience-catalog-read-failure')[0];assert(visible(failure));assert(failure.textContent.includes('목록 연결 실패'));
  fail=false;await control(failure,'목록 다시 확인').click();assert.equal(failure.hidden,true);assert.equal(h.analyses,0);
  h.instance.setPreparation({busy:true});const card=cls(h.host,'experience-catalog-preparation')[0];assert.equal(card.dataset.state,'loading');
  assert.equal(walk(card).filter(node=>node.tagName==='BUTTON'&&visible(node)).length,1);
});

test('partial and failed work leave completed experiences, selected detail and focused drafts usable', async () => {
  let fail = false;
  const h = harness(payload=>{if(fail)throw new Error('일시적인 읽기 오류');return payload.action==='detail'?details():listing();});
  await flush(); await h.instance.select('a');
  const pane = cls(h.host,'experience-catalog-detail')[0], title = cls(pane,'experience-catalog-detail-title')[0], rows = cls(h.host,'experience-catalog-row');
  h.instance.setPreparation(preparation({completed:1,memories:2,pending:3}));
  const card=cls(h.host,'experience-catalog-preparation')[0]; assert.equal(card.dataset.presentation,'compact'); assert.equal(card.dataset.state,'partial');
  assert(visible(cls(h.host,'experience-catalog-sidebar')[0])); await control(card,'새 자료 반영').click(); assert.equal(h.analyses,1);
  await control(pane,'내용 수정').click(); await flush(); await edit(h,'title','보존할 작성 내용');
  const draft=input(h,'title');draft.focus();draft.selectionStart=1;draft.selectionEnd=4;
  h.instance.setPreparation(preparation({errors:1,completed:1,memories:2}));
  assert.equal(card.dataset.state,'error'); assert.equal(input(h,'title'),draft);assert.equal(h.document.activeElement,draft);
  assert.equal(draft.selectionStart,1);assert.equal(draft.selectionEnd,4);
  fail=true;await h.instance.refresh();await flush();
  assert.equal(cls(pane,'experience-catalog-detail-title')[0],title); assert.deepEqual(cls(h.host,'experience-catalog-row'),rows);
  assert.equal(input(h,'title'),draft);assert.equal(draft.value,'보존할 작성 내용');
  h.instance.setPreparation(preparation({pending:0,completed:4,memories:2})); assert.equal(card.hidden,true);
});

test('analysis invocation is explicit and duplicate clicks are blocked until its callback completes', async () => {
  const gate=deferred();let starts=0;
  const h=harness(()=>listing([]),{analyze:()=>{starts++;return gate.promise;}});await flush();h.instance.setPreparation(preparation());
  const primary=control(h.host,'경험 정리 시작'), work=primary.click();
  assert.equal(primary.disabled,true);await primary.click();assert.equal(starts,1);
  h.instance.setPreparation(preparation({pipeline:{status:'running',phase:'experiences'}}));
  gate.resolve();await work;assert.equal(starts,1);assert.equal(primary.hidden,true);
});

test('filtered-no-match keeps search and selection distinct from empty onboarding', async () => {
  const h=harness(payload=>payload.action==='detail'?details():listing(payload.q?[]:[item()],7,{stats:{representatives:1}}));await flush();await h.instance.select('a');
  const search=h.host.querySelectorAll('input').find(n=>n.type==='search');search.value='일치하지 않음';
  await cls(h.host,'experience-catalog-tools')[0].fire('submit');await flush();
  assert.equal(cls(h.host,'experience-catalog')[0].dataset.empty,'false');assert(visible(search));
  assert(visible(cls(h.host,'experience-catalog-empty')[0]));assert(cls(h.host,'experience-catalog-empty')[0].textContent.includes('찾는 경험이 없어요'));
  assert(!cls(h.host,'experience-catalog-empty')[0].textContent.includes('자료 추가'));
  assert(cls(h.host,'experience-catalog-detail')[0].textContent.includes('합성 경험 a'));assert.equal(h.analyses,0);
});

test('mobile opens list first and back preserves query, page, selected ID and both scroll positions across polls', async () => {
  const all=Array.from({length:41},(_,i)=>item(String(i)));
  const h=harness(payload=>payload.action==='detail'?details(item(payload.id)):listing(all.slice(payload.offset,payload.offset+20),7,{total:41,offset:payload.offset}),{mobile:true});await flush();
  const sidebar=cls(h.host,'experience-catalog-sidebar')[0],pane=cls(h.host,'experience-catalog-detail')[0],rows=cls(h.host,'experience-catalog-list')[0];
  assert.equal(sidebar.hidden,false);assert.equal(pane.hidden,true);assert.equal(h.calls.filter(c=>c.action==='detail').length,0);
  const search=h.host.querySelectorAll('input').find(n=>n.type==='search');search.value='합성';await cls(h.host,'experience-catalog-tools')[0].fire('submit');await flush();
  await control(h.host,'다음 경험').click();await flush();rows.scrollTop=245;h.window.scrollY=310;
  await control(h.host,'합성 경험 25').click();await flush();assert.equal(sidebar.hidden,true);assert.equal(pane.hidden,false);
  const first=cls(pane,'experience-catalog-detail-title')[0];
  h.instance.setPreparation(preparation({completed:1,memories:41}));await h.instance.refresh();await flush();
  assert.equal(sidebar.hidden,true);await control(pane,'경험 목록으로').click();
  assert.equal(sidebar.hidden,false);assert.equal(pane.hidden,true);assert.equal(rows.scrollTop,245);assert.equal(h.window.scrollY,310);assert.equal(search.value,'합성');
  await h.instance.select('25');assert.equal(sidebar.hidden,false);assert.equal(pane.hidden,true,'Reapplying the current URL cannot undo mobile Back');
  assert.deepEqual(h.selections,['25']);assert.equal(h.calls.filter(c=>c.action==='list').at(-1).offset,20);assert.equal(h.calls.at(-1).q,'합성');
  const selected=cls(h.host,'experience-catalog-row').find(row=>row.dataset.experienceId==='25');assert.equal(selected.dataset.selected,'true');
  await control(h.host,'합성 경험 25').click();assert.equal(cls(pane,'experience-catalog-detail-title')[0],first);assert.equal(sidebar.hidden,true);
  h.setMobile(false);assert.equal(sidebar.hidden,false);assert.equal(pane.hidden,false);h.setMobile(true);assert.equal(sidebar.hidden,true);
});

test('long read detail keeps full values inline and every claim has a correction deep link', async () => {
  const summary='보존할 전체 요약입니다. '.repeat(35),content='줄이지 않고 보존할 세부 행동입니다. '.repeat(40);
  const claims=[{id:'record/101?&',aspect:'action',content,evidence:[{document_id:'doc-a',quote:'긴 원문 '.repeat(200)}]},
    {id:'record-202',aspect:'action',content:'같은 경험의 두 번째 행동',evidence:[]}];
  const h=harness(payload=>payload.action==='detail'?details(item('a',{summary}),7,{claims}):listing());await flush();await h.instance.select('a');
  const pane=cls(h.host,'experience-catalog-detail')[0];
  inlineText(pane,summary);inlineText(pane,content);inlineText(pane,'긴 원문 '.repeat(200));
  assert.equal(cls(pane,'experience-read-evidence').length,0);
  const links=cls(pane,'experience-record-open');assert(links.some(link=>link.href==='#profile?tab=keywords&view=records&record=record%2F101%3F%26'));
  assert(links.some(link=>link.href.endsWith('record=record-202')));assert(links.every(link=>!link.href.includes('personal')));
  await control(pane,'내용 수정').click();await flush();assert.equal(input(h,'summary').value,summary);assert.equal(cls(dialog(h),'experience-record-open').length,0);
});

test('browser: app layout, legacy choices, map link, memory search/correction and safe new experience transition',
  {skip:process.env.CAREER_CATALOG_BROWSER !== '1'}, async () => {
    const {chromium} = require('playwright');
    const browser = await chromium.launch({channel:'chrome',headless:true});
    try {
      const context = await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce',serviceWorkers:'block'});
      const page = await context.newPage(), errors = [], calls = [], memoryCalls = [], correctionCalls = [], creationCalls = [];
      page.setDefaultTimeout(10000);
      const createGate = deferred(); let failCreate = true;
      page.on('pageerror',error => errors.push(error.message));
      let entry = item('a',{title:'도서관 좌석 예약 서비스 개선',importance:3}), revision = 7;
      let records = Array.from({length:125},(_,index) => ({id:index+1,kind:'experience',scope:'shared',status:'active',
        title:`합성 기록 ${index+1}`,content:`합성 기록 본문 ${index+1}`,source:'합성 자료',origin:'material',created_at:'2026-10-18'}));
      Object.assign(records[0],{kind:'preference',title:'선호',content:'  직접 고친 표현과 입력 순서를 그대로 보존해 주세요.\n<img src=x onerror=alert(1)> 작업 전에 실제 근거를 확인하는 방식을 선호해요.'});
      Object.assign(records[1],{kind:'preference',title:'',content:'다른 선호 원문이에요. 🗂️ 작은 화면에서도 두 기록을 구분할 수 있도록 원문의 처음 부분을 그대로 보여 주세요. 내용은 바꾸지 않아요.'});
      Object.assign(records[2],{kind:'preference',title:'직접 정한 선호 제목',content:'이 기록은 직접 붙인 제목을 유지해요.'});
      Object.assign(records[3],{kind:'context',title:'맥락',content:''});
      const originalLabels = records.slice(0,4).map(clone);
      Object.assign(records[114],{title:'오래된 계약 점검',content:'과거 계약 검토 기록 <img src=x onerror=alert(1)>',
        source_document_id:'doc-old',source_quote:'계약을 검토한 당시 원문 <script>unsafe()</script>',source_sha256:'synthetic-hash',source_chunk:0});
      const slowMemory = deferred();
      let failMemory = true;
      const keyword = {term:'문제 해결',category:'strength',priority:'excluded'};
      const state = {product_mode:'career',profile:{resume:'합성 취업 자료'},codex:{},jobs:[],applications:[],sources:[],tasks:[],memories:[],settings:{},
        workspace:{path:'/synthetic/catalog',confirmed:true},materials:{counts:{shared:2,personal:0},documents:[]},keyword_preferences:{revision:1,items:[keyword]},
        material_pipeline:{phase:'organize',status:'running'}};
      await context.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url()), pathname = url.pathname;
        assert.equal(url.hostname,'careerroom.test','No real server or external requests are permitted');
        if (pathname === '/api/session') return route.fulfill({json:{token:'synthetic-token'}});
        if (pathname === '/api/state') return route.fulfill({json:{...state,memories:records.slice(0,100),
          memory_page:{total:records.length,offset:0,limit:100,has_more:records.length>100}}});
        if (pathname === '/api/career-keywords') return route.fulfill({json:{revision:1,items:[keyword]}});
        if (pathname === '/api/career-discovery') return route.fulfill({json:{discovery:null}});
        if (pathname === '/api/career-experiences') return route.fulfill({json:{documents:2,pending:0,completed:2,active:0,errors:0,memories:2,jobs:[],pipeline:state.material_pipeline}});
        if (pathname === '/api/experience-catalog') {
          assert.equal(request.method(),'POST'); assert.equal(request.headers()['x-career-token'],'synthetic-token');
          const payload = request.postDataJSON(); calls.push(payload);
          if (payload.action === 'update') {entry = {...entry,...payload.changes,importance_source:payload.changes.importance == null ? 'default' : 'user'}; return route.fulfill({json:{revision:++revision,event_id:'saved'}});}
          return route.fulfill({json:payload.action === 'detail' ? details(entry,revision) : listing([entry,item('b',{title:'행사 안내 절차 정리',importance:5,importance_source:'user'})],revision)});
        }
        if (pathname === '/api/materials/map') return route.fulfill({json:{revision,nodes:[{id:'root',kind:'root',label:'내 경험',scope:'shared'},
          {id:'experience:a',representative_id:'a',kind:'experience',label:entry.title,scope:'shared',importance:entry.importance || 3,importance_source:entry.importance_source,description:entry.summary,document_count:0}],
          edges:[{source:'root',target:'experience:a',label:'경험',origin:'stored'}],stats:{experiences:1,documents:2},truncated:false}});
        if (pathname === '/api/memories/read') {
          assert.equal(request.method(),'POST'); assert.equal(request.headers()['x-career-token'],'synthetic-token');
          const payload = request.postDataJSON(); memoryCalls.push(payload);
          assert.equal(payload.limit,100); assert(payload.query.length <= 300);
          if (payload.query === '실패 검색' && failMemory) return route.fulfill({status:500,json:{error:'합성 조회 실패'}});
          if (payload.query === '느린 검색') {await slowMemory.promise; return route.fulfill({json:{memories:[records.find(row => row.id === 124)],total:1,offset:0,limit:100,has_more:false}});}
          const found = records.filter(row => JSON.stringify(row).includes(payload.query) && (payload.include_personal !== false || row.scope === 'shared') && (!payload.record_id || String(row.id) === payload.record_id));
          return route.fulfill({json:{memories:found.slice(payload.offset,payload.offset+payload.limit),total:found.length,
            offset:payload.offset,limit:payload.limit,has_more:payload.offset+payload.limit<found.length}});
        }
        if (pathname === '/api/memories') {
          const payload = request.postDataJSON();
          if (!Object.hasOwn(payload,'supersedes')) {
            creationCalls.push(payload);
            if (failCreate) {failCreate = false; return route.fulfill({status:500,json:{error:'합성 새 경험 저장 일시 실패'}});}
            await createGate.promise;
            records.unshift({...payload,id:127,status:'active'});
            return route.fulfill({json:{id:127}});
          }
          correctionCalls.push(payload);
          const original = records.find(row => row.id === payload.supersedes); assert(original);
          original.status = 'superseded'; records.unshift({...original,...payload,id:126,status:'active'});
          return route.fulfill({json:{id:126}});
        }
        if (pathname === '/api/materials/read') return route.fulfill({json:{text:'계약 원문 전체 <img src=x onerror=alert(1)>',
          chunk_count:1,chunk_index:0,scope:'shared',status:'active',sha256:'synthetic-hash'}});
        if (pathname.startsWith('/api/')) return route.fulfill({json:{status:'idle'}});
        const file = path.resolve(root,'static',pathname === '/' ? 'index.html' : pathname.slice(1));
        if (file.startsWith(path.join(root,'static')+path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) return route.fulfill({body:fs.readFileSync(file),
          contentType:{'.html':'text/html','.js':'application/javascript','.css':'text/css','.webp':'image/webp'}[path.extname(file)] || 'application/octet-stream'});
        return route.fulfill({status:404,body:''});
      });
      await page.goto('https://careerroom.test/#profile?tab=keywords');
      const catalog = page.locator('#experience-catalog'); await catalog.getByRole('button',{name:entry.title,exact:true}).waitFor();
      assert.equal(await page.locator('#experience-label-preferences').count(),0);
      assert.equal(await page.locator('#experience-records-entry').getByRole('link',{name:'아직 묶이지 않은 메모',exact:true}).isVisible(),true);
      async function assertExperienceNavigation() {
        assert.equal(await page.locator('#library-map-link').isVisible(),true);
        assert.equal(await page.locator('#map-back-link').isVisible(),true);
        const controls = await page.evaluate(() => {
          const map = document.querySelector('#library-map-link'), list = document.querySelector('#map-back-link');
          let group = map?.parentElement; while (group && !group.contains(list)) group = group.parentElement;
          if (!group) return null;
          return [...group.querySelectorAll('a[href],button,[role=button]')]
            .filter(node => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden')
            .map(node => node.id).sort();
        });
        assert.deepEqual(controls,['library-map-link','map-back-link'],'List and map share a visible two-control navigation');
      }
      await assertExperienceNavigation();
      for (const width of [1440,1024,390]) {
        await page.setViewportSize({width,height:1000}); assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1),false,`${width} list overflow`);
        if (process.env.CAREER_CATALOG_SCREENSHOT_DIR) await catalog.screenshot({path:path.join(process.env.CAREER_CATALOG_SCREENSHOT_DIR,`catalog-${width}.png`)});
      }
      await catalog.getByRole('button',{name:entry.title,exact:true}).click();
      await assertExperienceNavigation();
      const readPane = catalog.locator('.experience-catalog-detail'); await readPane.getByRole('button',{name:'내용 수정',exact:true}).click();
      const modal = page.locator('.experience-catalog-dialog');
      assert.equal(await modal.locator('.experience-edit-section').evaluate(node => node.open),true);
      await modal.getByLabel('경험 제목 · 나를 설명하는 키워드',{exact:true}).fill('예약 오류 개선');
      const draft = modal.getByLabel('경험 제목 · 나를 설명하는 키워드',{exact:true});
      await draft.evaluate(node => {window.catalogDraft = node; node.focus(); node.setSelectionRange(1,3);});
      await page.waitForTimeout(3200);
      assert.deepEqual(await draft.evaluate(node => ({same:node === window.catalogDraft,start:node.selectionStart,end:node.selectionEnd})),{same:true,start:1,end:3});
      for (const width of [1440,1024,390]) {
        await page.setViewportSize({width,height:1000}); assert.equal(await modal.evaluate(node => node.scrollWidth > node.clientWidth + 1),false,`${width} detail overflow`);
        if (process.env.CAREER_CATALOG_SCREENSHOT_DIR) await modal.screenshot({path:path.join(process.env.CAREER_CATALOG_SCREENSHOT_DIR,`catalog-detail-${width}.png`)});
      }
      await modal.getByLabel('내가 정한 중요도',{exact:true}).selectOption('5'); await modal.getByRole('button',{name:'경험 저장',exact:true}).click();
      await page.waitForFunction(() => document.querySelector('.experience-catalog-detail-title')?.textContent === '예약 오류 개선');
      await modal.getByRole('button',{name:'닫기',exact:true}).click();
      await readPane.getByRole('button',{name:'지도에서 보기',exact:true}).click();
      assert.equal(new URLSearchParams(page.url().split('?')[1]).get('view'),'map');
      assert.equal(new URLSearchParams(page.url().split('?')[1]).get('experience'),'a');
      await assertExperienceNavigation();
      await page.locator('#map-back-link').click();
      await page.waitForFunction(() => {const p=new URLSearchParams(location.hash.split('?')[1]);return p.get('experience')==='a'&&!p.has('view');});
      await readPane.getByRole('heading',{name:'예약 오류 개선',exact:true}).waitFor();
      await page.locator('#library-map-link').click();
      await page.waitForFunction(() => {const p=new URLSearchParams(location.hash.split('?')[1]);return p.get('experience')==='a'&&p.get('view')==='map';});
      await assertExperienceNavigation();
      await page.locator('[data-node-id="experience:a"]').click();
      const inspector = page.locator('.map-inspector'); await inspector.getByRole('button',{name:'경험 상세 열기',exact:true}).waitFor();
      assert.equal(await inspector.getByRole('button',{name:'자료 연결하기',exact:true}).count(),0);
      await inspector.getByRole('button',{name:'경험 상세 열기',exact:true}).click();
      await readPane.getByRole('heading',{name:'예약 오류 개선',exact:true}).waitFor();
      assert.equal(new URLSearchParams(page.url().split('?')[1]).get('experience'),'a');
      assert.equal(new URLSearchParams(page.url().split('?')[1]).has('view'),false);
      assert.equal(await modal.count(),0,'Map navigation returns to the inline detail');
      await page.setViewportSize({width:390,height:1000});
      await readPane.getByRole('button',{name:'경험 목록으로',exact:true}).click();
      await assertExperienceNavigation();
      await page.locator('#library-map-link').click();
      await page.waitForFunction(() => {const p=new URLSearchParams(location.hash.split('?')[1]);return p.get('experience')==='a'&&p.get('view')==='map';});
      await assertExperienceNavigation();
      await page.locator('[data-node-id="experience:a"]').click();
      await inspector.getByRole('button',{name:'경험 상세 열기',exact:true}).click();
      await readPane.waitFor({state:'visible'});
      await page.setViewportSize({width:1440,height:1000});
      const editReturn = readPane.getByRole('button',{name:'내용 수정',exact:true}); await editReturn.click();
      await modal.getByRole('button',{name:'닫기',exact:true}).waitFor(); await page.keyboard.press('Escape'); await modal.waitFor({state:'detached'});
      assert.equal(await editReturn.evaluate(node => node === document.activeElement),true);
      const tab = page.locator('#tab-keywords'); await tab.focus(); await page.keyboard.press('ArrowRight');
      await page.waitForFunction(() => document.querySelector('#tab-files')?.getAttribute('aria-selected') === 'true');
      assert.equal(await page.locator('#tab-files').getAttribute('aria-selected'),'true');
      await page.locator('#tab-keywords').click();
      await page.locator('#map-back-link').click();
      await page.locator('#experience-records-entry a').click();
      const memoryList = page.locator('#memories-list'), search = page.locator('#memory-search'), memoryForm = page.locator('#memory-form');
      await page.waitForFunction(()=>document.querySelectorAll('#memories-list .memory-card').length===100); assert.equal(memoryCalls.length,1);
      assert.deepEqual(memoryCalls[0],{query:'',offset:0,limit:100,assignment:'unassigned',include_personal:false});
      assert.match(await page.locator('#memory-search-result').textContent(),/125개 · 100개 표시/);
      assert.equal(await search.getAttribute('maxlength'),'300');
      const choices = page.locator('.experience-browser-choices');
      for (const record of originalLabels.slice(0,2)) {
        const choice = choices.locator(`[data-memory-id="memory-${record.id}"]`);
        const label = await choice.locator('strong').textContent();
        assert.equal(Array.from(label).length,45);
        assert.equal(record.content.startsWith(label),true,'Use an exact original prefix, including whitespace and Unicode');
        assert.equal(await choice.locator('.experience-browser-label > span').textContent(),'선호 · 사용 중');
        assert.equal(await choice.locator('strong').getAttribute('title'),label);
        assert.equal(await choice.locator('img,script').count(),0);
        await choice.click(); assert.equal(await choice.getAttribute('aria-current'),'true');
        assert.equal(await page.locator(`#memory-${record.id} h3`).textContent(),'선호');
        assert.equal(await page.locator(`#memory-${record.id} .memory-content`).textContent(),record.content);
      }
      assert.notEqual(await choices.locator('[data-memory-id="memory-1"] strong').textContent(),await choices.locator('[data-memory-id="memory-2"] strong').textContent());
      assert.equal(await choices.locator('[data-memory-id="memory-3"] strong').textContent(),'직접 정한 선호 제목');
      assert.equal(await choices.locator('[data-memory-id="memory-4"] strong').textContent(),'맥락','An empty body keeps its kind label');
      for (const width of [1440,1024,390]) {
        await page.setViewportSize({width,height:1000});
        const metrics = await choices.locator('[data-memory-id="memory-1"] strong').evaluate(node => ({
          ellipsis:getComputedStyle(node).textOverflow,whiteSpace:getComputedStyle(node).whiteSpace,clipped:node.scrollWidth>node.clientWidth
        }));
        // The approved reader uses wrapping on narrow record labels. Preserve the
        // exact prefix and title checked above, and verify the visible boundary.
        const visibleBounds=await choices.locator('[data-memory-id="memory-1"] strong').boundingBox();
        assert(visibleBounds.width>0&&visibleBounds.width<=await choices.evaluate(n=>n.clientWidth));
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth>innerWidth+1),false,`${width} experience label overflow`);
        if (process.env.CAREER_CATALOG_SCREENSHOT_DIR) await page.locator('.experience-browser-sidebar').screenshot({path:path.join(process.env.CAREER_CATALOG_SCREENSHOT_DIR,`experience-labels-${width}.png`)});
      }
      await page.setViewportSize({width:1440,height:1000});
      assert.deepEqual(records.slice(0,4),originalLabels,'Choosing a label must not change source records');
      assert.equal(memoryCalls.length,1); assert.equal(correctionCalls.length,0); assert.equal(creationCalls.length,0);
      await page.getByRole('button',{name:'기록 더 보기',exact:true}).click();
      await page.waitForFunction(() => document.querySelectorAll('#memories-list .memory-card').length === 125);
      assert.deepEqual(memoryCalls[1],{query:'',offset:100,limit:100,assignment:'unassigned',include_personal:false});
      assert.equal(await page.getByRole('button',{name:'기록 더 보기',exact:true}).isVisible(),false);
      await choices.locator('[data-memory-id="memory-115"]').click();
      const old = page.locator('#memory-115'); assert.equal(await old.locator('img,script').count(),0);
      await old.evaluate(node => {window.oldMemoryCard = node;});
      await old.getByRole('button',{name:'원문 보기',exact:true}).click();
      const sourceDialog = page.locator('.experience-source-dialog');
      await page.waitForFunction(() => document.querySelector('.experience-source-dialog .material-source')?.textContent.includes('계약 원문 전체'));
      assert.equal(await sourceDialog.locator('img,script').count(),0);
      await sourceDialog.getByRole('button',{name:'닫기',exact:true}).click();
      await old.getByRole('button',{name:'내용·범위 수정',exact:true}).click();
      const correction = memoryForm.locator('[name=content]');
      await correction.fill('과거 계약 검토 기록을 직접 정정했어요.');
      assert.equal(await memoryForm.locator('[name=source]').inputValue(),'합성 자료');
      await correction.evaluate(node => {window.memoryDraft = node; node.focus(); node.setSelectionRange(2,4);});
      records[0].updated_at = 'new-synthetic-state'; await page.waitForTimeout(3200);
      assert.deepEqual(await correction.evaluate(node => ({same:node === window.memoryDraft,start:node.selectionStart,end:node.selectionEnd,focus:node === document.activeElement})),
        {same:true,start:2,end:4,focus:true});
      assert.equal(await memoryList.locator('.memory-card').count(),125,'State polling must preserve loaded pages');
      assert.equal(await old.evaluate(node => node === window.oldMemoryCard),true,'Unchanged loaded records keep the same DOM through polling');
      await search.fill('계약 검토');
      await page.waitForFunction(() => document.querySelectorAll('#memories-list .memory-card').length === 1);
      assert.deepEqual(memoryCalls.at(-1),{query:'계약 검토',offset:0,limit:100,assignment:'unassigned',include_personal:false});
      assert.equal(await correction.inputValue(),'과거 계약 검토 기록을 직접 정정했어요.');
      await page.locator('#memory-submit').click();
      await page.waitForFunction(() => document.querySelectorAll('#memories-list .memory-card').length === 2);
      assert.equal(correctionCalls[0].supersedes,115); assert.equal(correctionCalls[0].content,'과거 계약 검토 기록을 직접 정정했어요.');
      assert.equal(await page.locator('#memory-115').evaluate(node => node.classList.contains('superseded')),true);
      assert.match(await page.locator('#memory-115 .memory-content').textContent(),/과거 계약 검토 기록 <img/);
      assert.match(await page.locator('#memory-126 .memory-quote').textContent(),/계약을 검토한 당시 원문/);
      await search.fill('실패 검색'); await page.locator('#memory-pagination + [role=alert]').waitFor();
      assert.equal(await memoryList.locator('.memory-card').count(),2,'A failed read must preserve the previous results');
      failMemory = false; await page.getByRole('button',{name:'검색 결과 다시 확인',exact:true}).click();
      await memoryList.getByRole('heading',{name:'검색 결과가 없어요',exact:true}).waitFor();
      const lateRequest = page.waitForRequest(request => request.url().endsWith('/api/memories/read') && request.postDataJSON().query === '느린 검색');
      await search.fill('느린 검색'); await lateRequest; await search.fill('계약 검토');
      await page.waitForFunction(() => document.querySelectorAll('#memories-list .memory-card').length === 2);
      slowMemory.resolve(); await page.waitForTimeout(100);
      assert.equal(await page.locator('#memory-124').count(),0,'A late query cannot replace the current search');
      await search.fill('');
      await page.waitForFunction(() => document.querySelectorAll('#memories-list .memory-card').length === 100);
      assert.deepEqual(memoryCalls.at(-1),{query:'',offset:0,limit:100,assignment:'unassigned',include_personal:false});
      await page.getByRole('button',{name:'기록 더 보기',exact:true}).click();
      await page.waitForFunction(() => document.querySelectorAll('#memories-list .memory-card').length === 126);
      records = records.slice(0,4); const beforeSmall = memoryCalls.length;
      await page.reload(); await page.locator('#memory-126').waitFor();
      assert.equal(await memoryList.locator('.memory-card').count(),4); assert.equal(memoryCalls.length,beforeSmall+1,'Reload rereads the current scope rather than using an unfiltered state snapshot');
      assert.equal(await page.getByRole('button',{name:'기록 더 보기',exact:true}).isVisible(),false);
      assert.equal(await page.getByRole('button',{name:'검색 결과 다시 확인',exact:true}).isVisible(),true);
      const keywordHost = page.locator('#profile-career-keywords'); assert.equal(await keywordHost.count(),1);
      await keywordHost.evaluate(node => {window.keywordComponent = node;});
      await page.setViewportSize({width:1440,height:1000}); await page.locator('a[data-view=jobs]').click();
      await page.locator('#view-jobs a[href="#jobs?view=keywords"]:visible').click();
      const legacy = page.locator('#profile-career-keywords'); await legacy.waitFor({state:'visible'});
      assert.equal(new URL(page.url()).hash,'#jobs?view=keywords'); assert.equal(await legacy.count(),1);
      assert.equal(await legacy.evaluate(node => node === window.keywordComponent),true,'Opening jobs keeps the mounted keyword component');
      await legacy.getByRole('tab',{name:/^제외 /}).click();
      assert.equal(await legacy.getByLabel('문제 해결 우선순위',{exact:true}).inputValue(),'excluded');
      const jobsBack = page.locator('main a[href="#jobs"]:visible'); assert.equal(await jobsBack.count(),1);
      await jobsBack.click(); await page.locator('#view-jobs a[href="#jobs?view=keywords"]:visible').waitFor();
      assert.equal(new URL(page.url()).hash,'#jobs');
      await page.evaluate(() => {location.hash='#profile?tab=keywords&labels=1';});
      await page.waitForFunction(() => location.hash==='#jobs?view=keywords'); await legacy.waitFor({state:'visible'});
      assert.equal(await legacy.evaluate(node => node === window.keywordComponent),true,'Legacy bookmarks reuse the same keyword component');
      await legacy.getByRole('tab',{name:/^제외 /}).click();
      assert.equal(await legacy.getByLabel('문제 해결 우선순위',{exact:true}).inputValue(),'excluded');
      assert.equal(calls.filter(payload => payload.action === 'update').length,1); assert(calls.every(payload => payload.action !== 'analyze'));
      // The new-experience control must clear the real app's correction ID,
      // while keeping the draft. A DOM-only mode change cannot satisfy this POST check.
      await page.locator('a[data-view=profile]').click();
      await page.locator('#tab-keywords').click();
      await page.locator('#map-back-link').click();
      await page.locator('#experience-records-entry a').click();
      const originalContent = await page.locator('#memory-126 .memory-content').textContent();
      await page.locator('#memory-126').getByRole('button',{name:'내용·범위 수정',exact:true}).click();
      await memoryForm.locator('[name=kind]').selectOption('goal');
      await memoryForm.locator('[name=scope]').selectOption('personal');
      const draftContent = '정정 중 적은 내용을 새 경험으로 보관해요.';
      await correction.fill(draftContent);
      await memoryForm.locator('[name=source]').fill('직접 적은 새 경험 출처');
      await correction.evaluate(node => {window.newExperienceDraft = node; node.focus(); node.setSelectionRange(2,6,'backward');});
      const addExperience = page.locator('[data-add-experience]');
      await addExperience.click();
      async function assertNewDraft() {
        assert.equal(await page.locator('#memory-form-title').textContent(),'경험 기록하기');
        assert.equal(await page.locator('#memory-submit').textContent(),'기록 저장');
        assert.equal(await page.locator('#memory-cancel').isVisible(),false);
        assert.equal(await page.locator('#memory-correction').isVisible(),false);
        assert.equal(await memoryForm.locator('[name=kind]').inputValue(),'goal');
        assert.equal(await memoryForm.locator('[name=scope]').inputValue(),'personal');
        assert.equal(await correction.inputValue(),draftContent);
        assert.equal(await memoryForm.locator('[name=source]').inputValue(),'직접 적은 새 경험 출처');
        assert.deepEqual(await correction.evaluate(node => ({same:node===window.newExperienceDraft,start:node.selectionStart,end:node.selectionEnd,direction:node.selectionDirection,focused:node===document.activeElement})),
          {same:true,start:2,end:6,direction:'backward',focused:true});
      }
      await assertNewDraft(); await addExperience.click(); await assertNewDraft();
      await page.locator('#memory-submit').click();
      await page.waitForFunction(() => !document.querySelector('#memory-form').dataset.busy);
      await addExperience.click(); await assertNewDraft();
      assert.equal(creationCalls.length,1); assert.equal(correctionCalls.length,1);
      const creationRequest = page.waitForRequest(request => new URL(request.url()).pathname === '/api/memories');
      await page.locator('#memory-submit').click(); await creationRequest;
      assert.equal(await memoryForm.getAttribute('data-busy'),'true');
      await addExperience.click();
      assert.equal(await memoryForm.getAttribute('data-busy'),'true');
      assert.equal(await correction.inputValue(),draftContent);
      createGate.resolve(); await page.locator('#memory-127').waitFor();
      assert.equal(creationCalls.length,2); assert.deepEqual(creationCalls[0],creationCalls[1]);
      assert.equal(Object.hasOwn(creationCalls[1],'supersedes'),false);
      assert.equal(creationCalls[1].content,draftContent); assert.equal(creationCalls[1].scope,'personal');
      assert.equal(correctionCalls.length,1,'Adding an experience must not send another correction');
      assert.equal(records.find(row => row.id === 126).status,'active');
      assert.equal(records.find(row => row.id === 126).content,originalContent);
      assert.equal(await page.locator('link[rel=stylesheet][href^="/experience-design.css"]').count(),1);
      assert.deepEqual(errors,[]);
    } finally {await browser.close();}
  });
