// node --test tests/test_career_experiences_frontend.cjs (no browser or model calls).
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname,'../static/career-experiences.js'),'utf8');

class Element {
  constructor(tag,document) {
    this.tagName = tag.toUpperCase(); this.document = document; this.children = []; this.events = {};
    this.attributes = {}; this.className = ''; this._text = ''; this.disabled = false; this.hidden = false;
  }
  get isConnected() {return this === this.document.body || !!this.parent?.isConnected;}
  set textContent(value) {this._text = String(value); this.replaceChildren();}
  get textContent() {return this._text + this.children.map(n => n.textContent).join('');}
  set innerHTML(_) {throw new Error('HTML interpolation is forbidden');}
  append(...nodes) {for (const node of nodes) {node.parent = this; this.children.push(node);}}
  replaceChildren(...nodes) {this.children.forEach(n => {n.parent = null;}); this.children = []; this.append(...nodes);}
  setAttribute(key,value) {this.attributes[key] = String(value);}
  addEventListener(name,fn) {(this.events[name] ||= []).push(fn);}
  async fire(name,properties = {}) {for (const fn of this.events[name] || []) await fn({target:this,preventDefault(){},...properties});}
  async click() {if (!this.disabled) {this.focus(); await this.fire('click');}}
  focus() {this.document.activeElement = this;}
  showModal() {this.open = true; this.focus();}
  close() {if (!this.open) return; this.open = false; return this.fire('close');}
  remove() {if (this.parent) this.parent.children = this.parent.children.filter(n => n !== this); this.parent = null;}
}
const walk = host => host.children.flatMap(n => [n,...walk(n)]);
const classes = (host,name) => walk(host).filter(n => n.className.split(' ').includes(name));
const control = (host,label) => walk(host).find(n => n.tagName === 'BUTTON' && n.textContent === label);
const settle = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => {let resolve,reject; const promise = new Promise((a,b) => {resolve = a; reject = b;}); return {promise,resolve,reject};};
const snapshot = (extra = {}) => ({documents:2,pending:2,completed:0,active:0,errors:0,memories:0,jobs:[],note:'원문과 범위를 유지합니다.',...extra});
const active = (extra = {}) => snapshot({active:1,jobs:[{id:'work-1',document_id:'doc-1',title:'경험 기록',status:'running',completed_chunks:1,chunk_count:3,memory_count:1}],...extra});
const ready = (extra = {}) => snapshot({pending:0,completed:2,memories:3,...extra});
const memory = (extra = {}) => ({id:10,status:'active',scope:'shared',kind:'experience',origin:'document',verification:'source_derived',
  title:'프로젝트',content:'실제 경험 내용',source_document_id:'doc-1',source_sha256:'sha-1',source_chunk:1,source_quote:'실제 원문 인용',
  evidence:[{document_id:'doc-1',sha256:'sha-1',quote:'실제 원문 인용',chunk_index:1,title:'원본 문서'}],...extra});
const page = (index = 1, extra = {}) => ({id:'doc-1',text:`원문 ${index}`,chunk_index:index,chunk_count:3,scope:'shared',status:'active',sha256:'sha-1',...extra});
function freeze(value) {if (value && typeof value === 'object') {Object.values(value).forEach(freeze); Object.freeze(value);} return value;}

function harness(handler = () => snapshot(), read = payload => page(payload.chunk_index)) {
  const document = {activeElement:null}; document.createElement = tag => new Element(tag,document); document.body = document.createElement('body');
  const host = document.createElement('div'); document.body.append(host);
  const window = {}, timers = new Map(), calls = [], notices = []; let timerId = 0, refreshes = 0;
  vm.runInNewContext(source,{window,document,
    setTimeout:(fn,delay) => {const id = ++timerId; timers.set(id,{fn,delay}); return id;},
    clearTimeout:id => timers.delete(id)}, {filename:'career-experiences.js'});
  const instance = window.CareerExperiences.mount(host,{post:async (url,payload) => {
    calls.push({url,...JSON.parse(JSON.stringify(payload))});
    if (url === '/api/materials/read') return read(payload);
    assert.equal(url,'/api/career-experiences'); return handler(payload);
  },notify:value => notices.push(value),refresh:async () => {refreshes++;}});
  const tick = async (times = 1) => {for (let i = 0; i < times; i++) {
    const next = timers.entries().next().value; if (!next) break;
    timers.delete(next[0]); await next[1].fn(); await settle();
  }};
  const attachEvidence = row => {const box = instance.evidence(row); document.body.append(box); return box;};
  return {document,window,host,instance,timers,calls,notices,tick,attachEvidence,get refreshes(){return refreshes;}};
}

test('organize is a distinct observable stage before keywords, with existing analysis polling intact', async () => {
  const h = harness(() => snapshot({pending:0,pipeline:{phase:'organize',status:'running',generation:2}})); await settle();
  const stages = classes(h.host,'experience-pipeline-stages')[0];
  assert.deepEqual(stages.children.map(node => node.textContent),['경험 정리','대표경험으로 묶기','키워드 추출','맞춤 공고 찾기']);
  assert.equal(stages.children[1].attributes['aria-current'],'step');
  assert.equal(stages.children[0].className,'is-complete'); assert.equal(stages.children[2].className,'');
  assert.equal(h.timers.size,1); assert(h.calls.every(payload => payload.action === 'status'));
});

test('mount and collection updates only query status; idle old materials require an explicit click', async () => {
  const h = harness(); await settle();
  assert.deepEqual(h.calls,[{url:'/api/career-experiences',action:'status'}]);
  assert.equal(h.timers.size,0); assert.equal(control(h.host,'기존 자료 정리').disabled,false);
  h.instance.update({materials:{documents:[{id:'doc-1'}]}}); await settle();
  h.instance.update({materials:{documents:[{id:'doc-1'}]}}); await settle();
  assert.equal(h.calls.length,2); assert(h.calls.every(p => p.action === 'status'));
});

test('common pipeline updates clear stale errors even without a collection change', async () => {
  const h=harness(()=>ready({pipeline:{status:'error',phase:'jobs',error:'이전 검색 오류'}}));await settle();
  assert.match(h.host.textContent,/이전 검색 오류/);
  h.instance.update({material_pipeline:{status:'waiting',phase:'preferences',note:'추천 조건을 확인해 주세요.'}});
  assert(!h.host.textContent.includes('이전 검색 오류'));
  const link=walk(h.host).find(n=>n.tagName==='A'&&n.textContent==='추천 조건 확인하기');
  assert(link);assert.equal(link.hidden,false);assert.equal(link.href,'#jobs');
  h.instance.update({material_pipeline:{status:'ready',phase:'done',found_count:3,note:'공고 3개 준비'}});
  assert.equal(link.hidden,true);assert.match(h.host.textContent,/공고 3개 준비/);assert.equal(h.timers.size,0);
});

test('read-only demo shows its note and blocks analysis even with unfinished, failed or prepared jobs', async () => {
  const note = '가상 데모에서는 AI 정리를 실행하지 않아요. 실제 앱에서 자료를 등록하면 자동으로 정리돼요.';
  const h = harness(() => snapshot({read_only:true,note,errors:1,active:1,jobs:[{title:'준비 자료',status:'prepared'}]}));
  await settle();
  const analyze = control(h.host,'오류 작업 재시도 · 미완료 자료 정리');
  assert.equal(analyze.disabled,true); assert(h.host.textContent.includes(note));
  await analyze.click();
  await analyze.fire('click'); // The handler also rejects programmatic activation.
  await h.instance.refresh();
  assert.equal(analyze.disabled,true); assert.equal(h.timers.size,0);
  assert.equal(h.calls.length,2); assert(h.calls.every(p => p.action === 'status'));
  assert.equal(h.notices.length,0);
});

test('click starts analysis once; polls report chunks and refresh memories only on completion', async () => {
  let checks = 0;
  const h = harness(p => p.action === 'analyze' ? active() : ++checks === 1 ? snapshot() : ready());
  await settle(); await control(h.host,'기존 자료 정리').click();
  assert.equal(h.calls.filter(p => p.action === 'analyze').length,1);
  assert.equal(control(h.host,'기존 자료 정리').disabled,true);
  assert.match(h.host.textContent,/1\/3부분/); assert.equal([...h.timers.values()][0].delay,1500);
  await control(h.host,'기존 자료 정리').click(); await h.tick();
  assert.equal(h.calls.length,3); assert.equal(h.calls[2].action,'status');
  assert.equal(h.timers.size,0); assert.equal(h.refreshes,1);
  assert.match(h.host.textContent,/완료 2개.*정리한 경험 3개/);
});

test('server auto-start is observed after a new import without resetting a sibling form or its cursor', async () => {
  let checks = 0;
  const h = harness(() => ++checks === 1 ? snapshot() : checks === 2 ? active() : ready()); await settle();
  const form = h.document.createElement('form'), draft = h.document.createElement('textarea');
  draft.value = '정정 중인 내용'; draft.selectionStart = 4; draft.selectionEnd = 6;
  form.append(draft); h.document.body.append(form); draft.focus();
  const summary = classes(h.host,'experience-analysis-summary')[0];
  h.instance.update({materials:{documents:[{id:'new-document',scope:'personal'}]}}); await settle(); await h.tick();
  assert.equal(h.document.activeElement,draft); assert.equal(draft.value,'정정 중인 내용');
  assert.equal(draft.selectionStart,4); assert.equal(draft.selectionEnd,6);
  assert.equal(classes(h.host,'experience-analysis-summary')[0],summary);
  assert(h.calls.every(p => p.action === 'status'));
});

test('an import during an older status request triggers one fresh read instead of missing the new job', async () => {
  const gate = deferred(); let checks = 0;
  const h = harness(() => ++checks === 1 ? gate.promise : active());
  h.instance.update({materials:{documents:[{id:'new-document'}]}});
  h.instance.update({materials:{documents:[{id:'new-document'}]}});
  assert.equal(h.calls.length,1);
  gate.resolve(snapshot()); await settle();
  assert.equal(h.calls.length,2); assert.equal(h.timers.size,1); assert.match(h.host.textContent,/진행·준비 1개/);
  assert(h.calls.every(p => p.action === 'status'));
});

test('failed jobs never restart automatically; explicit retry sends analyze with no private document text', async () => {
  const failed = snapshot({pending:0,errors:1,jobs:[{id:'bad',title:'자료',status:'error',error:'모델 분석 실패',private_text:'DO NOT RENDER'}]});
  const h = harness(p => p.action === 'analyze' ? active() : failed); await settle();
  assert.equal(h.timers.size,0); assert.match(h.host.textContent,/모델 분석 실패/); assert(!h.host.textContent.includes('DO NOT RENDER'));
  await control(h.host,'오류 작업 재시도 · 미완료 자료 정리').click();
  assert.deepEqual(h.calls[1],{url:'/api/career-experiences',action:'analyze'}); assert.equal(h.timers.size,1);
});

test('analysis request failures distinguish document storage and require an explicit status or retry action', async () => {
  const h = harness(p => p.action === 'analyze' ? Promise.reject(new Error('분석 연결 실패')) : snapshot()); await settle();
  await control(h.host,'기존 자료 정리').click();
  assert.match(h.host.textContent,/원문 보관과 별개로 경험 정리 요청에 실패/);
  assert.equal(h.timers.size,0); assert.equal(control(h.host,'경험 정리 요청 재시도').disabled,false);
  h.instance.update({materials:{documents:[{id:'later'}]}}); await settle(); assert.equal(h.calls.length,2);
  await control(h.host,'정리 상태 다시 확인').click();
  assert.equal(h.calls[2].action,'status'); assert.equal(classes(h.host,'inline-error')[0].hidden,true);
  assert.equal(h.calls.filter(p => p.action === 'analyze').length,1);
});

test('three failed status polls pause; explicit status retry can resume existing work without analyzing', async () => {
  let checks = 0;
  const h = harness(() => ++checks === 1 ? active() : checks <= 4 ? Promise.reject(new Error('네트워크 오류')) : ready());
  await settle(); await h.tick(3);
  assert.equal(h.timers.size,0); assert.match(h.host.textContent,/자동 조회를 멈췄어요/);
  await control(h.host,'정리 상태 다시 확인').click();
  assert.match(h.host.textContent,/완료 2개/); assert.equal(h.timers.size,0);
  assert(h.calls.every(p => p.action === 'status'));
});

test('long work stops polling after thirty minutes and can be explicitly checked later', async () => {
  let complete = false;
  const h = harness(() => complete ? ready() : active()); await settle(); await h.tick(1201);
  assert.equal(h.timers.size,0); assert.equal(h.calls.length,1201); assert.match(h.host.textContent,/정리가 오래 걸려/);
  complete = true; await control(h.host,'정리 상태 다시 확인').click();
  assert.equal(h.timers.size,0); assert.match(h.host.textContent,/완료 2개/);
});

test('unmount clears scheduled polling and ignores an in-flight completion', async () => {
  const gate = deferred(); let checks = 0;
  const h = harness(() => ++checks === 1 ? active() : gate.promise); await settle();
  const ticking = h.tick(); h.instance.unmount(); gate.resolve(ready()); await ticking;
  assert.equal(h.timers.size,0); assert.equal(h.refreshes,0); assert.match(h.host.textContent,/진행·준비 1개/);
  h.instance.update({materials:{documents:[{id:'new'}]}}); await h.instance.refresh(); assert.equal(h.calls.length,2);
});

test('invalid or unavailable initial status never enables analysis or invents completion', async () => {
  for (const result of [null,{}, {documents:2,jobs:null}]) {
    const h = harness(() => result); await settle();
    assert.equal(control(h.host,'기존 자료 정리').disabled,true); assert.equal(h.timers.size,0);
    assert.match(h.host.textContent,/원문 저장 실패를 뜻하지 않아요/);
    assert.equal(h.calls.length,1);
  }
});

test('stable completed results do not repeatedly refresh app state or launch timers', async () => {
  const h = harness(() => ready()); await settle();
  await h.instance.refresh(); await h.instance.refresh();
  assert.equal(h.refreshes,0); assert.equal(h.timers.size,0); assert(h.calls.every(p => p.action === 'status'));
});

test('prepared and unstarted pending jobs are explanatory without automatic polling', async () => {
  const h = harness(() => snapshot({jobs:[{title:'자료',status:'prepared'},{title:'기존 자료',status:'pending'}]}));
  await settle(); assert.equal(h.timers.size,0); assert.match(h.host.textContent,/Codex에서 정리 준비 중/); assert.match(h.host.textContent,/Codex에서 계속하거나 ‘기존 자료 정리’를 눌러 GUI에서 이어가세요/);
  assert.equal(control(h.host,'기존 자료 정리').disabled,false);
});

test('native prepared jobs included in active can explicitly start even with no pending documents', async () => {
  const h = harness(p => p.action === 'analyze' ? active() : snapshot({pending:0,active:1,jobs:[{title:'준비 자료',status:'prepared'}]}));
  await settle(); assert.equal(h.timers.size,0); assert.equal(control(h.host,'기존 자료 정리').disabled,false);
  assert.match(h.host.textContent,/Codex에서 계속하거나 ‘기존 자료 정리’를 눌러 GUI에서 이어가세요/);
  await control(h.host,'기존 자료 정리').click();
  assert.deepEqual(h.calls[1],{url:'/api/career-experiences',action:'analyze'}); assert.equal(h.timers.size,1);
});

test('running work still blocks another analysis when a prepared job exists alongside it', async () => {
  const h = harness(() => active({active:2,jobs:[{title:'준비 자료',status:'prepared'},{title:'진행 자료',status:'running'}]}));
  await settle(); assert.equal(control(h.host,'기존 자료 정리').disabled,true); assert.equal(h.timers.size,1);
});

test('source-derived and user-corrected evidence stays visible and text-safe without mutating the record', async () => {
  const attack = '<img src=x onerror=alert(1)>\n실제 인용';
  const row = freeze(memory({origin:'user',verification:'user_corrected',source_quote:attack,
    evidence:[{document_id:'doc-1',quote:attack,sha256:'sha-1',chunk_index:1,title:'<script>원문</script>'}]}));
  const h = harness(); await settle(); const box = h.attachEvidence(row);
  assert.equal(classes(box,'memory-quote').length,1); assert.equal(classes(box,'memory-quote')[0].textContent,attack);
  assert(box.textContent.includes('<script>원문</script>')); assert.equal(control(box,'원문 보기').tagName,'BUTTON');
  assert.equal(walk(box).filter(n => ['IMG','SCRIPT'].includes(n.tagName)).length,0);
  assert.match(h.window.CareerExperiences.originLabel(row),/직접 정정.*근거 보존/);
  assert.equal(row.evidence[0].quote,attack);
});

test('all evidence quotes remain readable, including a direct quotation not present in the evidence array', async () => {
  const h = harness(); await settle(); const box = h.attachEvidence(memory({evidence:[
    {document_id:'doc-2',quote:'추가 문서 근거',chunk_index:0,title:'두 번째 문서'}]}));
  assert.equal(classes(box,'memory-quote').length,2); assert(box.textContent.includes('실제 원문 인용'));
  assert(box.textContent.includes('추가 문서 근거')); assert.equal(walk(box).filter(n => n.tagName === 'BUTTON').length,2);
});

test('uncertainty is visible on source-derived and corrected cards and stays safe even without a quote', async () => {
  const h = harness(); await settle();
  for (const row of [memory(), memory({origin:'user',verification:'user_corrected'}), {evidence:[]}]) {
    row.uncertainty = '<img src=x> 완료 여부는 원문만으로 확인되지 않아요.\n역할 범위를 확인하세요.';
    const box = h.attachEvidence(freeze(row));
    assert.equal(box.hidden,false); assert.equal(classes(box,'memory-uncertainty')[0].textContent,`확인 필요 · ${row.uncertainty}`);
    assert.equal(walk(box).filter(n => n.tagName === 'IMG').length,0);
  }
});

test('source viewer requests the exact document and chunk, preserves personal scope and paginates safely', async () => {
  const h = harness(undefined,p => page(p.chunk_index,{scope:'personal',text:'<script>원문 그대로</script>'}));
  await settle(); const box = h.attachEvidence(memory({scope:'personal'}));
  const opener = control(box,'원문 보기'); await opener.click(); await settle();
  assert.deepEqual(h.calls[1],{url:'/api/materials/read',document_id:'doc-1',chunk_index:1,include_personal:true});
  const modal = classes(h.document.body,'experience-source-dialog')[0];
  assert.equal(modal.open,true); assert.equal(modal.attributes['aria-labelledby'],'experience-source-title');
  assert.match(modal.textContent,/저장 원문 2\/3 · 개인 보관/);
  assert.equal(classes(modal,'material-source')[0].textContent,'<script>원문 그대로</script>');
  await control(modal,'다음 부분').click(); assert.equal(h.calls.at(-1).chunk_index,2);
  assert.equal(control(modal,'다음 부분').disabled,true);
  await control(modal,'이전 부분').click(); assert.equal(h.calls.at(-1).chunk_index,1);
  await control(modal,'닫기').click(); assert.equal(h.document.activeElement,opener); assert.equal(modal.isConnected,false);
});

test('legacy source fields open the stored chunk even when read responses omit chunk_index', async () => {
  const h = harness(undefined,() => {const result = page(); delete result.chunk_index; return result;}); await settle();
  const box = h.attachEvidence(memory({evidence:[]})); await control(box,'원문 보기').click(); await settle();
  assert.equal(h.calls.at(-1).chunk_index,1); assert.match(h.document.body.textContent,/저장 원문 2\/3/);
  assert.equal(h.calls.at(-1).include_personal,false);
});

test('a changed source hash or server stale state is labelled without claiming current validity', async () => {
  for (const row of [memory(), memory({status:'source_stale',source_stale:true,source_note:'원문이 새 버전으로 바뀌었어요.'})]) {
    const h = harness(undefined,p => page(p.chunk_index,{sha256:'changed'})); await settle();
    const box = h.attachEvidence(row); await control(box,'원문 보기').click(); await settle();
    const modal = classes(h.document.body,'experience-source-dialog')[0];
    assert.equal(classes(modal,'experience-source-warning')[0].hidden,false);
    assert.match(modal.textContent,/원문 상태가 달라요|새 버전/);
  }
});

test('a failed next-page read preserves evidence and retries the requested chunk, not the old page', async () => {
  let failed = false;
  const h = harness(undefined,p => p.chunk_index === 2 && !failed ? (failed = true,Promise.reject(new Error('읽기 실패'))) : page(p.chunk_index));
  await settle(); const box = h.attachEvidence(memory()); await control(box,'원문 보기').click(); await settle();
  const modal = classes(h.document.body,'experience-source-dialog')[0];
  await control(modal,'다음 부분').click(); assert.match(modal.textContent,/읽기 실패/);
  assert.equal(classes(modal,'material-source')[0].textContent,'원문 1'); assert(box.textContent.includes('실제 원문 인용'));
  await control(modal,'원문 다시 읽기').click();
  assert.deepEqual(h.calls.slice(-2).map(p => p.chunk_index),[2,2]); assert.match(modal.textContent,/저장 원문 3\/3/);
});

test('closing a source viewer ignores a late response and restores focus', async () => {
  const gate = deferred(), h = harness(undefined,() => gate.promise); await settle();
  const box = h.attachEvidence(memory()), opener = control(box,'원문 보기'); await opener.click();
  const modal = classes(h.document.body,'experience-source-dialog')[0]; await control(modal,'닫기').click();
  gate.resolve(page(1,{text:'LATE RESPONSE'})); await settle();
  assert.equal(h.document.activeElement,opener); assert.equal(modal.isConnected,false);
  assert(!modal.textContent.includes('LATE RESPONSE')); assert(!h.document.body.textContent.includes('LATE RESPONSE'));
});

test('opening another source invalidates an earlier request and unmount also removes the modal', async () => {
  const gate = deferred(); let reads = 0;
  const h = harness(undefined,() => ++reads === 1 ? gate.promise : page(0,{text:'CURRENT DOCUMENT'})); await settle();
  const a = h.attachEvidence(memory()), b = h.attachEvidence(memory({source_document_id:'doc-2',source_chunk:0,evidence:[]}));
  await control(a,'원문 보기').click(); await control(b,'원문 보기').click(); await settle();
  gate.resolve(page(1,{text:'OLD DOCUMENT'})); await settle();
  assert.equal(classes(h.document.body,'experience-source-dialog').length,1);
  assert(h.document.body.textContent.includes('CURRENT DOCUMENT')); assert(!h.document.body.textContent.includes('OLD DOCUMENT'));
  h.instance.unmount(); assert.equal(classes(h.document.body,'experience-source-dialog').length,0);
});

test('source-stale records never count as active; corrected source-derived labels stay distinct', async () => {
  const h = harness(); await settle(); const api = h.window.CareerExperiences;
  const rows = [memory(),memory({status:'source_stale'}),memory({source_stale:true}),memory({status:'superseded'}),memory({status:'unknown'})];
  assert.equal(rows.filter(api.isActive).length,1); assert.match(api.statusLabel(rows[1]),/원문 변경/);
  assert.equal(api.statusLabel(rows[3]),'정정된 이전 기록'); assert.equal(api.statusLabel(rows[4]),'상태 미확인');
  assert.match(api.originLabel(rows[0]),/자동 정리.*본인 확인 전/);
  assert.match(api.originLabel(memory({origin:'user',verification:'user_corrected'})),/직접 정정/);
});

test('conversation quotes remain visible without inventing a material ID or a source request', async () => {
  const h = harness(); await settle();
  const box = h.attachEvidence({origin:'conversation',status:'active',source_quote:'내가 말한 원문'});
  assert.equal(classes(box,'memory-quote')[0].textContent,'내가 말한 원문'); assert.equal(walk(box).filter(n => n.tagName === 'BUTTON').length,0);
  assert.equal(h.calls.length,1);
});

test('document job lists prioritize errors and keep a bounded disclosure without hiding counts', async () => {
  const jobs = Array.from({length:40},(_,i) => ({id:`job-${i}`,title:`자료 ${i}`,status:'completed'}));
  jobs.push({id:'error',title:'오류 자료',status:'error',error:'재시도 필요'});
  const h = harness(() => snapshot({documents:41,jobs,errors:1})); await settle();
  const rows = classes(h.host,'experience-analysis-job');
  assert.equal(rows.length,30); assert.match(rows[0].textContent,/오류 자료.*재시도 필요/);
  assert.match(h.host.textContent,/전체 41개/); assert.equal(classes(h.host,'experience-analysis-details')[0].open,undefined);
});

test('pipeline polls across all stages when experience jobs are inactive and refreshes changed discovery state', async () => {
  const snapshots = [
    snapshot({pipeline:{status:'queued',phase:'experiences',generation:1,note:'시작 대기'}}),
    snapshot({pipeline:{status:'running',phase:'keywords',generation:1,keyword_revision:2,note:'키워드 추출 중'}}),
    snapshot({pipeline:{status:'running',phase:'jobs',generation:1,keyword_revision:3,found_count:4,note:'맞춤 공고 추천 중'}}),
    snapshot({pipeline:{status:'ready',phase:'done',generation:1,keyword_revision:3,found_count:4}})
  ];
  const h = harness(() => snapshots.shift()); await settle();
  assert.equal(h.timers.size,1);
  for (const phase of ['keywords','jobs','done']) {
    await h.tick();
    assert.match(h.host.textContent,phase === 'done' ? /맞춤 공고 찾기/ : phase === 'jobs' ? /맞춤 공고 추천 중|맞춤 공고 찾기 중/ : /키워드 추출 중/);
  }
  assert.equal(h.calls.filter(call => call.action === 'status').length,4);
  assert.equal(h.calls.some(call => call.action === 'analyze'),false);
  assert.equal(h.refreshes,3);
  assert.equal(h.timers.size,0);
});

test('pipeline error without document errors offers an explicit retry and preserves read-only lock', async () => {
  const failed = snapshot({pending:0,errors:0,pipeline:{status:'error',phase:'jobs',generation:5,error:'직무 탐색 연결 오류'}});
  const h = harness(p => p.action === 'analyze' ? snapshot({pipeline:{status:'running',phase:'experiences',generation:6}}) : failed);
  await settle();
  assert.match(h.host.textContent,/직무 탐색 연결 오류/);
  const retry = control(h.host,'자동 정리 다시 시도'); assert.equal(retry.disabled,false);
  await retry.click(); assert.equal(h.calls.at(-1).action,'analyze');
  const demo = harness(() => snapshot({read_only:true,pending:0,pipeline:failed.pipeline})); await settle();
  assert.equal(control(demo.host,'자동 정리 다시 시도').disabled,true);
  await control(demo.host,'자동 정리 다시 시도').click();
  assert.equal(demo.calls.length,1);
});

test('ready pipeline with zero discovered jobs completes and does not keep polling', async () => {
  const h = harness(() => snapshot({pending:0,pipeline:{status:'ready',phase:'done',generation:2,found_count:0,note:'직무 탐색이 완료됐어요.'}}));
  await settle();
  assert.equal(h.timers.size,0); assert.match(h.host.textContent,/직무 탐색이 완료됐어요/);
  assert.equal(classes(h.host,'experience-pipeline-stages')[0].hidden,false);
  assert.equal(control(h.host,'기존 자료 정리').disabled,true);
});


test('prepared import pipeline can be explicitly continued in GUI without automatic polling', async () => {
  const prepared = snapshot({pending:0,errors:0,pipeline:{status:'prepared',phase:'keywords',generation:12,note:''}});
  const h = harness(p => p.action === 'analyze' ? snapshot({pipeline:{status:'running',phase:'keywords',generation:13}}) : prepared);
  await settle();
  const resume = control(h.host,'Codex 준비 작업 이어서 실행');
  assert.equal(resume.disabled,false); assert.equal(h.timers.size,0);
  assert.match(h.host.textContent,/자동 진행은 여기서 멈췄어요/);
  await resume.click();
  assert.deepEqual(h.calls.at(-1),{url:'/api/career-experiences',action:'analyze'});
  assert.equal(h.timers.size,1);
});

test('home and library subscribe to the same receipt and one shared analyze call', async () => {
  const gate=deferred();const h=harness(p=>p.action==='analyze'?gate.promise:snapshot());await settle();
  const seen=[];const unsubscribe=h.instance.subscribe(value=>seen.push(value));
  const first=h.instance.analyze(),second=h.instance.analyze();
  assert.equal(h.calls.filter(p=>p.action==='analyze').length,1);assert(seen.at(-1).busy);
  gate.resolve(active());await Promise.all([first,second]);assert.equal(seen.at(-1).active,1);assert.equal(seen.at(-1).busy,false);
  const n=seen.length;unsubscribe();await h.instance.refresh();assert.equal(seen.length,n);h.instance.unmount();
});
