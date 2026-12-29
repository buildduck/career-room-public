// node --test tests/test_career_discovery_frontend.cjs
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname,'..');
const source = fs.readFileSync(path.join(root,'static/career-discovery.js'),'utf8');
const keywordSource = fs.readFileSync(path.join(root,'static/career-keywords.js'),'utf8');
class Element {
  constructor(tag,document) { this.tagName = tag.toUpperCase(); this.document = document; this.children = []; this.events = {}; this.attributes = {}; this.className = ''; this._text = ''; this.disabled = false; this.hidden = false; }
  get isConnected() { return this === this.document.body || !!this.parent?.isConnected; }
  set textContent(value) { this._text = String(value); this.replaceChildren(); }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  append(...nodes) { for (const child of nodes) { child.parent = this; this.children.push(child); } }
  replaceChildren(...nodes) { this.children.forEach(c => {c.parent = null;}); this.children = []; this.append(...nodes); }
  setAttribute(k,v) { this.attributes[k] = String(v); }
  addEventListener(k,fn) { (this.events[k] ||= []).push(fn); }
  async fire(k,props = {}) { for (const fn of this.events[k] || []) await fn({target:this,currentTarget:this,preventDefault(){},...props}); }
  async click() { if (!this.disabled) await this.fire('click'); }
  focus() { this.document.activeElement = this; }
}
const walk = host => host.children.flatMap(child => [child,...walk(child)]);
const cls = (host,name) => walk(host).filter(n => n.className.split(' ').includes(name));
const control = (host,label) => walk(host).find(n => n.tagName === 'BUTTON' && n.textContent === label);
const settle = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => { let resolve,reject; const promise = new Promise((a,b) => {resolve = a; reject = b;}); return {promise,resolve,reject}; };
const keywords = (extra = {}) => ({loaded:true,revision:4,items:[{term:'고객 지원',priority:'high'},{term:'판매',priority:'excluded'}],dirty:false,busy:false,...extra});
const result = (status = 'queued',extra = {}) => ({discovery_id:'search-1',status,stage:'공고 페이지를 확인하고 있어요',keywords:[{term:'고객 지원',priority:'high'}],job_ids:[],found_count:0,notes:[],error:'',created_at:'2026-10-16',keyword_revision:4,stale:false,...extra});
const preferenceResult = (extra = {}) => ({revision:2,career_level:'entry',experience_months:0,role:'고객 지원',location:'서울',career_source:'직접 확인',missing:[],signature:'criteria-1',...extra});
const field = (host,name) => walk(host).find(n => n.name === name);
async function editPreferences(host,values) {
  for (const [name,value] of Object.entries(values)) {const input = field(host,name); input.value = value; await input.fire(name === 'career_level' ? 'change' : 'input');}
}
const submitPreferences = host => cls(host,'career-preferences-form')[0].fire('submit');
function harness(handler, initial = keywords(), preferenceHandler, keywordHandler) {
  const document = {}; document.createElement = tag => new Element(tag,document); document.body = document.createElement('body');
  const events = {}, window = {location:{hash:''},addEventListener:(name,fn) => {(events[name] ||= []).push(fn);}}, calls = [], preferenceCalls = [], keywordCalls = [], notices = [], writes = [], hides = [], timers = new Map();
  let currentPreferences = preferenceResult();
  let nextId = 0, sequence = 0, keyListener, refreshes = 0;
  const context = vm.createContext({window,location:window.location,document,URL,crypto:{randomUUID:() => `request-${++sequence}`},
    setTimeout:(fn,delay) => {const id = ++nextId; timers.set(id,{fn,delay}); return id;},clearTimeout:id => timers.delete(id)});
  vm.runInContext(source,context,{filename:'career-discovery.js'});
  if (keywordHandler) vm.runInContext(keywordSource,context,{filename:'career-keywords.js'});
  const deps = {post:async (url,payload) => {
    if (url === '/api/career-keywords' && keywordHandler) {
      keywordCalls.push(JSON.parse(JSON.stringify(payload))); return keywordHandler(payload);
    }
    assert.equal(url,'/api/career-discovery');
    if (['preferences','save_preferences'].includes(payload.action)) {
      preferenceCalls.push(JSON.parse(JSON.stringify(payload)));
      if (preferenceHandler) return preferenceHandler(payload);
      if (payload.action === 'save_preferences') currentPreferences = preferenceResult({...payload,revision:payload.revision + 1,signature:`criteria-${payload.revision + 1}`});
      return currentPreferences;
    }
    calls.push(JSON.parse(JSON.stringify(payload)));
    return handler ? handler(payload) : payload.action === 'get' ? {discovery:null} : result();
  },notify:value => notices.push(value),refresh:() => {refreshes++;},writeJob:job => writes.push(job.id),hideJob:job => hides.push(job.id),
  subscribeKeywords:keywordHandler ? window.CareerKeywords.subscribe : fn => {keyListener = fn; fn(initial); return () => {keyListener = null;};}};
  const mount = () => {const host = document.createElement('div'); document.body.append(host); return {host,instance:window.CareerDiscovery.mount(host,deps)};};
  const mountSetup = (options = {}) => {const host = document.createElement('div'); document.body.append(host); return {host,instance:window.CareerDiscovery.mountSetup(host,{post:deps.post,...options})};};
  const mountKeywords = () => {const host = document.createElement('div'); document.body.append(host); return {host,instance:window.CareerKeywords.mount(host,deps)};};
  const emit = value => keyListener(value);
  const tick = async (count = 1) => {for (let i = 0; i < count; i++) {const next = timers.entries().next().value; if (!next) break; timers.delete(next[0]); await next[1].fn(); await settle();}};
  return {window,document,calls,preferenceCalls,keywordCalls,notices,writes,hides,timers,mount,mountSetup,mountKeywords,emit,tick,events,get refreshes(){return refreshes;}};
}

// Entirely synthetic API state: no server, database, credentials or network.
function discoveryFlowFixture() {
  let saved = [], revision = 1, analysis = null, search = null, sequence = 0;
  let preferences = preferenceResult({revision:0,confirmed:false,career_level:'unknown',experience_months:null,role:'',location:''});
  const replays = new Map(), fixture = {jobs:[],failKeywordSave:null,failStart:null,emptyNext:false};
  const snapshot = () => ({revision,items:saved,last_analysis:analysis});
  const current = () => search && {...search,stale:search.keyword_revision !== revision || search.criteria_signature !== preferences.signature};
  fixture.keywords = async p => {
    if (p.action === 'get') return snapshot();
    if (p.action === 'analyze') return analysis = {analysis_id:'synthetic-analysis',status:'queued',progress:{completed:0,total:2}};
    if (p.action === 'analysis') return analysis = {...snapshot(),analysis_id:'synthetic-analysis',status:'ready',progress:{completed:2,total:2},
      candidates:['고객 지원','서비스 운영','판매'].map((term,i) => ({term,category:['strength','role','skill'][i],reason:`합성 근거 ${term}`,document_count:1,evidence:[{source_id:`fixture-${i}`,title:'합성 자료',quote:`${term} 경험`}] })),stats:{sources:2,documents:2},note:'합성 분석 완료'};
    assert.equal(p.action,'save');
    if (replays.has(p.request_id)) return {...replays.get(p.request_id),replay:true};
    const failure = fixture.failKeywordSave; fixture.failKeywordSave = null;
    if (failure === 409) throw Object.assign(new Error('합성 키워드 버전 충돌'),{status:409});
    assert.equal(p.revision,revision); saved = p.items; revision++;
    const reply = {revision,items:saved,saved:true}; replays.set(p.request_id,reply);
    if (failure === 'transport') throw new Error('합성 저장 응답 끊김');
    return reply;
  };
  fixture.discovery = async p => {
    if (p.action === 'preferences') return preferences;
    if (p.action === 'save_preferences') {
      assert.equal(p.revision,preferences.revision);
      return preferences = preferenceResult({...p,revision:p.revision + 1,confirmed:true,signature:`flow-criteria-${p.revision + 1}`});
    }
    if (p.action === 'get') return {discovery:current()};
    if (p.action === 'start') {
      if (fixture.failStart) { const status = fixture.failStart; fixture.failStart = null; throw Object.assign(new Error('합성 검색 버전 충돌'),{status}); }
      assert.equal(p.keyword_revision,revision); assert.equal(preferences.confirmed,true);
      assert(saved.some(i => i.priority !== 'excluded'));
      search = result('queued',{discovery_id:`flow-search-${++sequence}`,keyword_revision:revision,keywords:saved.filter(i => i.priority !== 'excluded'),criteria:{...preferences},criteria_signature:preferences.signature});
      return current();
    }
    assert.equal(p.action,'status'); assert.equal(p.discovery_id,search.discovery_id);
    search = {...search,status:'ready',found_count:fixture.emptyNext ? 0 : 1}; fixture.emptyNext = false;
    if (search.found_count) fixture.jobs.push({id:`flow-job-${sequence}`,title:'합성 신입 공고',location:'서울',recommendation:{discovery_id:search.discovery_id,keyword_revision:search.keyword_revision,reason:'합성 추천 근거',availability:'unknown',eligibility:{status:'match',reasons:['신입 지원 가능'],unknowns:[]}}});
    return current();
  };
  return fixture;
}
async function keywordPriority(host,term,value) {
  const card = cls(host,'career-keywords-card').find(card => card.children[0].textContent === term);
  const select = walk(card).find(n => n.tagName === 'SELECT'); select.value = value; await select.fire('change');
}

test('idle mount never searches; dirty, empty, excluded and busy keyword states block search', async () => {
  const h = harness(), {host,instance} = h.mount(); await settle();
  const start = cls(host,'jobs-discovery-start')[0]; assert.equal(start.disabled,false);
  for (const patch of [{dirty:true},{busy:true},{conflict:true},{loaded:false},{items:[]},{items:[{term:'제외',priority:'excluded'}]}]) {
    h.emit(keywords(patch)); assert.equal(start.disabled,true); await h.window.CareerDiscovery.start(4);
  }
  assert.deepEqual(h.calls,[{action:'get'}]);
  h.emit(keywords()); instance.update({jobs:[]}); instance.update({jobs:[]}); assert.deepEqual(h.calls,[{action:'get'}]);
  await h.window.CareerDiscovery.start(3); assert.deepEqual(h.calls,[{action:'get'}]);
});

test('jobs view requires one initial confirmation but allows explicitly unknown conditions', async () => {
  let saved=preferenceResult({revision:0,confirmed:false,career_level:'unknown',experience_months:null,role:'',location:''});
  const h=harness(undefined,keywords(),p=>p.action==='preferences'?saved:(saved={...saved,...p,revision:1,confirmed:true,signature:'confirmed-unknown'}));
  const {host}=h.mount();await settle();
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  assert.equal(control(host,'추천 조건 저장').disabled,false);
  await h.window.CareerDiscovery.start(4);
  assert(h.calls.every(p=>p.action==='get'));
  await submitPreferences(host);await settle();
  const submitted=h.preferenceCalls.find(p=>p.action==='save_preferences');
  assert.equal(submitted.career_level,'unknown');
  assert.equal(submitted.experience_months,null);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
});

test('start sends only saved revision and UUID; running polls same job, then stops at ready zero', async () => {
  let polls = 0;
  const h = harness(p => p.action === 'get' ? {discovery:null} : p.action === 'start' ? result() : ++polls < 2 ? result('running') : result('ready'));
  const {host} = h.mount(); await settle(); await cls(host,'jobs-discovery-start')[0].click();
  assert.deepEqual(h.calls[1],{action:'start',request_id:'request-1',keyword_revision:4});
  assert.equal(h.timers.size,1); assert.equal([...h.timers.values()][0].delay,1500);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  h.emit(keywords({dirty:true})); await h.tick(2);
  assert.equal(h.timers.size,0); assert.equal(h.refreshes,1);
  assert.match(host.textContent,/이번 검색에서 확인한 새 공고가 없어요/);
  assert.deepEqual(h.calls.slice(2),[{action:'status',discovery_id:'search-1'},{action:'status',discovery_id:'search-1'}]);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
});

test('ambiguous start retries exact payload ID even after saved keywords change', async () => {
  let starts = 0;
  const h = harness(p => p.action === 'get' ? {discovery:null} : ++starts === 1 ? Promise.reject(new Error('연결 끊김')) : result());
  const {host} = h.mount(); await settle(); await h.window.CareerDiscovery.start(4);
  assert.match(host.textContent,/연결 끊김/); assert.equal(h.timers.size,0);
  h.emit(keywords({revision:5,dirty:true}));
  await control(host,'같은 검색 요청 재시도').click();
  assert.deepEqual(h.calls[1],h.calls[2]); assert.equal(h.calls[2].keyword_revision,4);
  assert.equal(h.timers.size,1); assert.match(host.textContent,/최신 저장본으로 이어서 찾아요/);
  assert.equal(cls(host,'career-discovery-stale')[0].hidden,false);
});

test('restore resumes queued or running jobs without starting a new search', async () => {
  for (const status of ['queued','running']) {
    const h = harness(p => p.action === 'get' ? {discovery:result(status)} : result('ready'));
    const {host} = h.mount(); await settle(); assert.equal(h.timers.size,1);
    await h.tick(); assert.equal(h.timers.size,0); assert.match(host.textContent,/검색 완료/);
    assert.deepEqual(h.calls,[{action:'get'},{action:'status',discovery_id:'search-1'}]);
  }
});

test('prepared and terminal errors are explanatory and never automatically poll or fall back', async () => {
  for (const status of ['prepared','error']) {
    const h = harness(() => ({discovery:result(status,{error:'실제 서버 오류'})}));
    const {host} = h.mount(); await settle(); assert.equal(h.timers.size,0);
    assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
    assert.match(host.textContent,status === 'prepared' ? /Codex에서 공고 찾기를 준비한/ : /실제 서버 오류/);
    assert.deepEqual(h.calls,[{action:'get'}]);
  }
});

test('network status errors pause after three failures; resume queries same ID and never calls start', async () => {
  let polls = 0;
  const h = harness(p => p.action === 'get' ? {discovery:result('running')} : ++polls <= 3 ? Promise.reject(new Error('일시 연결 오류')) : result('ready'));
  const {host} = h.mount(); await settle(); await h.tick(3);
  assert.equal(h.timers.size,0); assert.match(host.textContent,/자동 조회를 멈췄어요/);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await control(host,'같은 검색 상태 다시 확인').click(); await settle();
  assert.equal(h.timers.size,0); assert.match(host.textContent,/검색 완료/);
  assert.equal(h.calls.filter(p => p.action === 'start').length,0);
  assert(h.calls.slice(1).every(p => p.action === 'status' && p.discovery_id === 'search-1'));
});

test('long jobs eventually pause; explicit resume can retrieve completion', async () => {
  let complete = false;
  const h = harness(p => p.action === 'get' ? {discovery:result('running')} : result(complete ? 'ready' : 'running'));
  const {host} = h.mount(); await settle(); await h.tick(1201);
  assert.equal(h.timers.size,0); assert.equal(h.calls.length,1201);
  assert.match(host.textContent,/검색이 오래 걸려/);
  complete = true; await control(host,'같은 검색 상태 다시 확인').click(); await settle();
  assert.match(host.textContent,/검색 완료/); assert.equal(h.calls.length,1202);
});

test('unmount clears timers and ignores late status responses; remount resumes existing job', async () => {
  const gate = deferred(); let polls = 0;
  const h = harness(p => p.action === 'get' ? {discovery:result('running')} : ++polls === 1 ? gate.promise : result('ready'));
  const a = h.mount(); await settle(); const ticking = h.tick();
  a.instance.unmount(); assert.equal(h.timers.size,0);
  const b = h.mount(); gate.resolve(result('error',{error:'이전 응답'})); await ticking;
  assert(!b.host.textContent.includes('이전 응답')); await h.tick();
  assert.match(b.host.textContent,/검색 완료/); assert.equal(h.calls.filter(p => p.action === 'start').length,0);
});

test('failed initial get blocks new starts until successful explicit reload', async () => {
  let gets = 0;
  const h = harness(() => ++gets === 1 ? Promise.reject(new Error('서버 연결 오류')) : {discovery:result('prepared')});
  const {host} = h.mount(); await settle(); assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await control(host,'이전 검색 다시 불러오기').click();
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
  assert.equal(h.calls.filter(p => p.action === 'start').length,0);
});

test('recommendations render reasons, cautions, literal unsafe text and stale revisions without legacy scores; unchanged polling preserves DOM', async () => {
  const h = harness(() => ({discovery:result('ready',{found_count:2,notes:['범위 <script>문자</script>']})}));
  const {host,instance} = h.mount(); await settle();
  const job = {id:'public-1',company:'가상 기업',title:'고객 지원',location:'서울',url:'https://example.com/jobs/1',ai:{fit:'high',overall:99},reasons:['이전 표현'],
    recommendation:{reason:'고객 문의를 해결하는 역할 <img onerror=x>',matched_terms:['고객 지원','긴키워드'.repeat(10)],cautions:['교대 근무 확인'],availability:'open',checked_at:'2026-10-16',keyword_revision:4,discovery_id:'search-1',stale:false}};
  const other = {...job,id:'public-2',url:'javascript:alert(1)',recommendation:{...job.recommendation,availability:'unknown',keyword_revision:3}};
  instance.update({jobs:[job,other,{id:'manual',title:'기존 공고'}]});
  assert.equal(cls(host,'career-recommendation').length,2);
  assert.match(host.textContent,/공고 페이지 확인/); assert.match(host.textContent,/모집 상태 확인 필요/);
  assert.match(host.textContent,/이전 키워드·경력·희망 조건 기준/); assert.match(host.textContent,/교대 근무 확인/);
  assert(!host.textContent.includes('99점')); assert(!host.textContent.includes('이전 표현'));
  assert.equal(walk(host).filter(n => ['SCRIPT','IMG'].includes(n.tagName)).length,0);
  assert.equal(walk(host).filter(n => n.tagName === 'A' && n.textContent === '원본 공고').length,1);
  assert.match(host.textContent,/공고 ID · public-1/);
  const card = cls(host,'career-recommendation')[0], notes = cls(host,'career-keywords-analysis')[0]; notes.open = true;
  instance.update({jobs:JSON.parse(JSON.stringify([job,other]))}); assert.equal(cls(host,'career-recommendation')[0],card); assert.equal(notes.open,true);
  await settle(); assert.equal(h.refreshes,1,'state updates after ready must not recursively refresh');
  await control(card,'지원서 작성 요청 복사').click(); await control(card,'숨기기').click();
  assert.deepEqual(h.writes,['public-1']); assert.deepEqual(h.hides,['public-1']);
  h.emit(keywords({revision:5})); assert.equal(cls(host,'career-discovery-stale').filter(n => !n.hidden).length,3);
});

test('wrong poll IDs and malformed results retain current job for retry', async () => {
  let count = 0;
  const h = harness(p => p.action === 'get' ? {discovery:result('running')} : ++count === 1 ? result('ready',{discovery_id:'other'}) : count === 2 ? {} : result('ready'));
  const {host} = h.mount(); await settle(); await h.tick(); assert.match(host.textContent,/조회한 검색 ID가 달라요/);
  await h.tick(); assert.match(host.textContent,/조회한 검색 ID가 달라요/);
  await h.tick(); assert.match(host.textContent,/검색 완료/);
  assert(h.calls.slice(1).every(p => p.discovery_id === 'search-1'));
});

test('ready zero stays explicit even when previous recommended jobs remain saved', async () => {
  const h = harness(() => ({discovery:result('ready')})), {host,instance} = h.mount(); await settle();
  instance.update({jobs:[{id:'previous',title:'이전에 찾은 공고',recommendation:{reason:'이전 추천 이유',discovery_id:'previous-search',keyword_revision:4,availability:'unknown'}}]});
  const message = walk(host).find(n => n.textContent.startsWith('이번 검색에서 확인한 새 공고가 없어요.'));
  assert.equal(message.hidden,false); assert.match(message.textContent,/이전 검색의 추천은 아래/);
  assert.match(cls(host,'career-recommendation')[0].textContent,/이전 검색에서 보관한 추천/);
  assert(!cls(host,'career-recommendation')[0].textContent.includes('이전 키워드·경력·희망 조건 기준'));
});

test('preferences preload once, keep unknown months empty and protect edits across state updates and remount', async () => {
  const prefs = preferenceResult({career_level:'unknown',experience_months:null,role:'서비스 운영',location:'',career_source:'미확인',missing:['직무 경력','희망지역'],resume:'NOT_FOR_RENDER'});
  const h = harness(undefined,keywords(),() => prefs), a = h.mount(); await settle();
  assert.deepEqual(h.preferenceCalls,[{action:'preferences'}]);
  assert.equal(field(a.host,'years').value,''); assert.equal(field(a.host,'months').value,'');
  assert.equal(field(a.host,'role').value,'서비스 운영'); assert.equal(field(a.host,'location').value,'');
  assert.match(cls(a.host,'career-preferences-summary')[0].textContent,/경력 구분 미확인.*희망지역 미확인/);
  assert(!cls(a.host,'career-preferences-summary')[0].textContent.includes('0개월')); assert(!a.host.textContent.includes('NOT_FOR_RENDER'));
  await editPreferences(a.host,{role:'입력 중인 직무',location:'원격'});
  const input = field(a.host,'role'); a.instance.update({jobs:[]}); h.emit(keywords());
  assert.equal(field(a.host,'role'),input); assert.equal(input.value,'입력 중인 직무');
  assert.equal(cls(a.host,'jobs-discovery-start')[0].disabled,true);
  assert.equal(h.window.CareerDiscovery.isBusy(),false,'dirty preferences must allow the keyword CTA to navigate to jobs');
  await h.window.CareerDiscovery.start(4);
  assert.deepEqual(h.calls,[{action:'get'}]); assert.match(h.notices.at(-1),/추천 조건을 먼저 저장/);
  assert.equal(cls(a.host,'career-preferences-editor')[0].open,true);
  a.instance.unmount(); const b = h.mount();
  assert.equal(field(b.host,'role').value,'입력 중인 직무'); assert.equal(field(b.host,'location').value,'원격');
  assert.deepEqual(h.preferenceCalls,[{action:'preferences'}]);
});

test('loading and failed preferences block search; explicit retry loads flat defaults without launching AI', async () => {
  const gate = deferred(); let loads = 0;
  const h = harness(undefined,keywords(),() => ++loads === 1 ? gate.promise : preferenceResult());
  const {host} = h.mount(); await settle(); assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await h.window.CareerDiscovery.start(4); assert.deepEqual(h.calls,[{action:'get'}]);
  gate.reject(new Error('조건 조회 연결 오류')); await settle();
  assert.match(host.textContent,/조건 조회 연결 오류/); assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await h.window.CareerDiscovery.start(4); assert.match(h.notices.at(-1),/추천 조건을 먼저 불러와/);
  await control(host,'추천 조건 다시 불러오기').click();
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
  assert.deepEqual(h.preferenceCalls,[{action:'preferences'},{action:'preferences'}]); assert.deepEqual(h.calls,[{action:'get'}]);
});

test('saving converts years and months, sends flat CAS preferences, and only explicit start launches search', async () => {
  const h = harness(), {host} = h.mount(); await settle();
  await editPreferences(host,{career_level:'experienced',years:'2',months:'3',role:' 운영 기획 ',location:' 전국 '});
  await submitPreferences(host);
  assert.deepEqual(h.preferenceCalls[1],{action:'save_preferences',request_id:'request-1',revision:2,career_level:'experienced',experience_months:27,role:'운영 기획',location:'전국'});
  assert.deepEqual(h.calls,[{action:'get'}]); assert.equal(field(host,'years').value,'2'); assert.equal(field(host,'months').value,'3');
  assert.match(cls(host,'career-preferences-summary')[0].textContent,/경력 · 2년 3개월.*운영 기획.*전국/);
  assert.equal(control(host,'추천 조건 저장').disabled,true); assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
  await h.window.CareerDiscovery.start(4); assert.deepEqual(h.calls[1],{action:'start',request_id:'request-2',keyword_revision:4});
});

test('unknown duration remains null, entry explicitly normalizes to zero, and 600 months is accepted', async () => {
  const h = harness(), {host} = h.mount(); await settle();
  await editPreferences(host,{career_level:'unknown',location:'원격'}); await submitPreferences(host);
  assert.equal(h.preferenceCalls.at(-1).experience_months,null); assert.equal(field(host,'years').value,'');
  await editPreferences(host,{career_level:'experienced',years:'50',months:'0'}); await submitPreferences(host);
  assert.equal(h.preferenceCalls.at(-1).experience_months,600);
  await editPreferences(host,{career_level:'entry'}); await submitPreferences(host);
  assert.equal(h.preferenceCalls.at(-1).experience_months,0); assert.equal(field(host,'years').disabled,true);
  await editPreferences(host,{career_level:'unknown'}); assert.equal(field(host,'years').disabled,true); assert.equal(field(host,'years').value,''); assert.equal(field(host,'months').value,'');
});

test('preference validation refuses conflicting zero, invalid durations and overlong roles/locations before posting', async () => {
  for (const [patch,pattern] of [
    [{career_level:'experienced',years:'0',months:'0'},/0개월/],
    [{career_level:'unknown',years:'2',months:'0'},/경력 기간/],
    [{career_level:'experienced',years:'50',months:'1'},/600개월/],
    [{career_level:'experienced',years:'1',months:'12'},/0~11/],
    [{career_level:'experienced',years:'1.5'},/정수/],
    [{career_level:'experienced',years:'-1'},/정수/],
    [{role:'가'.repeat(201)},/200자/], [{location:'가'.repeat(201)},/200자/]
  ]) {
    const h = harness(), {host} = h.mount(); await settle(); await editPreferences(host,patch); await submitPreferences(host);
    assert.match(host.textContent,pattern); assert.equal(h.preferenceCalls.filter(p => p.action === 'save_preferences').length,0);
    assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true); assert.equal(h.calls.filter(p => p.action === 'start').length,0);
  }
});

test('preference CAS conflict preserves dirty fields; only successful explicit reload replaces draft', async () => {
  let loads = 0;
  const h = harness(undefined,keywords(),p => {
    if (p.action === 'save_preferences') throw Object.assign(new Error('추천 조건 버전 충돌'),{status:409});
    if (++loads === 2) throw new Error('저장본 조회 실패');
    return preferenceResult(loads > 2 ? {revision:8,role:'서버 저장 직무',location:'부산',signature:'criteria-8'} : {});
  });
  const {host} = h.mount(); await settle(); await editPreferences(host,{role:'내 조건 초안'}); await submitPreferences(host);
  assert.equal(field(host,'role').value,'내 조건 초안'); assert.equal(control(host,'추천 조건 저장').disabled,true);
  assert.match(host.textContent,/추천 조건 버전 충돌/); await h.window.CareerDiscovery.start(4); assert.equal(h.calls.length,1);
  await control(host,'현재 조건 초안 대신 저장본 불러오기').click(); assert.equal(field(host,'role').value,'내 조건 초안');
  assert.match(host.textContent,/저장본 조회 실패/);
  await control(host,'현재 조건 초안 대신 저장본 불러오기').click(); assert.equal(field(host,'role').value,'서버 저장 직무');
  assert.equal(field(host,'location').value,'부산'); assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
});

test('ambiguous preference save keeps exact UUID/payload and draft until acknowledged retry', async () => {
  let saves = 0;
  const h = harness(undefined,keywords(),p => p.action === 'preferences' ? preferenceResult() : ++saves === 1 ? Promise.reject(new Error('저장 응답 끊김')) : {...preferenceResult({...p,revision:3,signature:'criteria-3'}),replay:true});
  const {host} = h.mount(); await settle(); await editPreferences(host,{location:'원격'}); await submitPreferences(host);
  assert.match(host.textContent,/저장 응답 끊김/); assert.equal(field(host,'location').value,'원격'); assert.equal(control(host,'추천 조건 저장').disabled,false);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await submitPreferences(host); assert.deepEqual(h.preferenceCalls[1],h.preferenceCalls[2]);
  assert.equal(control(host,'추천 조건 저장').disabled,true); assert.equal(h.calls.length,1);
});

test('edits while saving remain dirty and next payload uses the acknowledged revision and a fresh ID', async () => {
  const gate = deferred(); let first = true;
  const h = harness(undefined,keywords(),p => p.action === 'preferences' ? preferenceResult() : first ? (first = false,gate.promise) : preferenceResult({...p,revision:4,signature:'criteria-4'}));
  const {host} = h.mount(); await settle(); await editPreferences(host,{role:'첫 조건'});
  const saving = submitPreferences(host); await editPreferences(host,{role:'후속 초안'});
  gate.resolve(preferenceResult({...h.preferenceCalls[1],revision:3,signature:'criteria-3'})); await saving;
  assert.equal(field(host,'role').value,'후속 초안'); assert.equal(control(host,'추천 조건 저장').disabled,false);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await submitPreferences(host);
  const saves = h.preferenceCalls.filter(p => p.action === 'save_preferences');
  assert.equal(saves[1].revision,3); assert.notEqual(saves[0].request_id,saves[1].request_id); assert.equal(saves[1].role,'후속 초안');
});

test('search polling and ready refresh preserve preference input nodes, draft and frozen search criteria', async () => {
  const frozen = {...preferenceResult(),role:'저장 시점 직무'}, h = harness(p => p.action === 'get' ? {discovery:result('running',{criteria:frozen,criteria_signature:'criteria-1'})} : result('ready',{criteria:frozen,criteria_signature:'criteria-1'}));
  const {host,instance} = h.mount(); await settle(); const input = field(host,'role');
  await editPreferences(host,{role:'분석 중 편집'}); instance.update({jobs:[]}); await h.tick(); await settle();
  assert.equal(field(host,'role'),input); assert.equal(input.value,'분석 중 편집'); assert.match(host.textContent,/이번 검색 기준.*저장 시점 직무/);
  assert.deepEqual(h.preferenceCalls,[{action:'preferences'}]); assert.equal(h.refreshes,1);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
});

test('fresh fits are grouped before checks; mismatch and legacy are collapsed with separate availability and working copy/hide flows', async () => {
  const h = harness(() => ({discovery:result('ready',{found_count:4,criteria:preferenceResult(),criteria_signature:'criteria-1',fit_counts:{match:1,check:1,mismatch:1}})}));
  const {host,instance} = h.mount(); await settle();
  const job = (id,status,extra = {}) => ({id,title:`가상 ${id}`,url:'https://example.com/job',recommendation:{reason:'직무 키워드 관련',matched_terms:['서울','고객 지원'],availability:'open',discovery_id:'search-1',keyword_revision:4,
    ...(status ? {eligibility:{status,label:'서버가 임의로 쓴 적합도 100%',reasons:[`${id} 조건 검토`],unknowns:status === 'check' ? ['지역 미확인'] : []}} : {}),...extra}});
  instance.update({jobs:[job('legacy'),job('mismatch','mismatch'),job('check','check'),job('match','match'),job('stale','match',{stale:true})]});
  assert.deepEqual(cls(host,'career-recommendation').map(card => walk(card).find(n => n.tagName === 'H3').textContent),['가상 match','가상 check','가상 mismatch','가상 legacy','가상 stale']);
  const mismatch = cls(host,'group-mismatch')[0], prior = cls(host,'group-prior')[0];
  assert.equal(mismatch.tagName,'DETAILS'); assert(!mismatch.open); assert.match(mismatch.children[0].textContent,/\(1\)/);
  assert.equal(prior.tagName,'DETAILS'); assert(!prior.open); assert.match(prior.children[0].textContent,/\(2\)/);
  assert.match(prior.textContent,/경력·희망 조건 미검토/); assert.match(prior.textContent,/이전 조건 검토 · 재확인 필요/);
  assert.equal(cls(host,'eligibility-match').length,1); assert.equal(cls(host,'eligibility-check').length,1);
  assert.match(cls(host,'group-check')[0].textContent,/지역 미확인/); assert(!host.textContent.includes('100%'));
  const mismatchCard = cls(mismatch,'career-recommendation')[0];
  assert.match(mismatchCard.textContent,/조건이 다른 공고/); assert.match(mismatchCard.textContent,/공고 페이지 확인/);
  await control(mismatchCard,'지원서 작성 요청 복사').click(); await control(mismatchCard,'숨기기').click();
  assert.deepEqual(h.writes,['mismatch']); assert.deepEqual(h.hides,['mismatch']);
  mismatch.open = true; instance.update({jobs:[job('legacy'),job('mismatch','mismatch'),job('check','check'),job('match','match'),job('stale','match',{stale:true})]});
  assert.equal(mismatch.open,true);
});

test('a changed saved criteria signature immediately demotes old match cards without changing keyword revision', async () => {
  const h = harness(() => ({discovery:result('ready',{criteria:preferenceResult(),criteria_signature:'criteria-1',found_count:1})}));
  const {host,instance} = h.mount(); await settle();
  instance.update({jobs:[{id:'match',title:'이전 조건 일치',recommendation:{reason:'저장 시점 추천',keyword_revision:4,discovery_id:'search-1',eligibility:{status:'match',reasons:['서울 근무'],unknowns:[]}}}]});
  assert.equal(cls(host,'eligibility-match').length,1);
  await editPreferences(host,{location:'원격'}); assert.equal(cls(host,'eligibility-match').length,1,'unsaved edits do not silently change saved criteria');
  await submitPreferences(host); await settle();
  assert.equal(cls(host,'eligibility-match').length,0); assert.equal(cls(host,'eligibility-prior').length,1);
  assert.match(host.textContent,/키워드·경력·희망 조건 기준/); assert.equal(h.calls.length,1);
});

test('eligibility explanations are bounded literal text and unknown conditions never get a client-side match', async () => {
  const h = harness(undefined,keywords(),() => preferenceResult({career_level:'unknown',experience_months:null,location:'',missing:['경력','지역']}));
  const {host,instance} = h.mount(); await settle();
  instance.update({jobs:[{id:'check',recommendation:{reason:'키워드는 일치',matched_terms:['서울'],keyword_revision:4,availability:'open',eligibility:{status:'check',reasons:Array(10).fill('<img onerror=x>' + '가'.repeat(1500)),unknowns:['지역 미확인 <script>x</script>']}}}]});
  assert.equal(cls(host,'eligibility-match').length,0); assert.equal(cls(host,'eligibility-check').length,1);
  const block = cls(host,'career-eligibility-reasons')[0], lists = walk(block).filter(n => n.tagName === 'UL');
  assert.equal(lists[0].children.length,6); assert(lists[0].children.every(n => Array.from(n.textContent).length <= 1000));
  assert.equal(walk(host).filter(n => ['IMG','SCRIPT'].includes(n.tagName)).length,0);
  assert.match(block.textContent,/지역 미확인 <script>x<\/script>/);
});

test('fresh server criteria supersede cached profile defaults without falsely marking the new result stale', async () => {
  const h = harness(() => ({discovery:result('ready',{criteria:preferenceResult({location:'부산',signature:'updated-profile'}),criteria_signature:'updated-profile',found_count:1,stale:false})}));
  const {host,instance} = h.mount(); await settle();
  instance.update({jobs:[{id:'new',recommendation:{discovery_id:'search-1',keyword_revision:4,stale:false,eligibility:{status:'match',reasons:['부산 근무'],unknowns:[]}}}]});
  assert.equal(cls(host,'eligibility-match').length,1); assert.equal(cls(host,'eligibility-prior').length,0);
  assert.equal(cls(host,'career-discovery-stale').filter(n => !n.hidden).length,0);
  assert.match(host.textContent,/이번 검색 기준.*부산/);
});

test('unmount ignores late preference loads and saves; remount retains unsaved edits for idempotent retry', async () => {
  const loadGate = deferred(); let loads = 0;
  const h = harness(undefined,keywords(),() => ++loads === 1 ? loadGate.promise : preferenceResult({role:'새 조회'}));
  const a = h.mount(); a.instance.unmount(); const b = h.mount(); await settle();
  loadGate.resolve(preferenceResult({role:'버릴 이전 응답'})); await settle(); assert.equal(field(b.host,'role').value,'새 조회');
  const saveGate = deferred(); let saves = 0;
  const k = harness(undefined,keywords(),p => p.action === 'preferences' ? preferenceResult() : ++saves === 1 ? saveGate.promise : preferenceResult({...p,revision:3,signature:'criteria-3'}));
  const c = k.mount(); await settle(); await editPreferences(c.host,{role:'보존할 초안'});
  const saving = submitPreferences(c.host); c.instance.unmount(); const d = k.mount();
  saveGate.resolve(preferenceResult({role:'이미 저장된 응답',revision:3,signature:'criteria-3'})); await saving;
  assert.equal(field(d.host,'role').value,'보존할 초안'); await submitPreferences(d.host);
  assert.deepEqual(k.preferenceCalls[1],k.preferenceCalls[2]); assert.equal(k.calls.filter(p => p.action === 'start').length,0);
});

test('browser: saved keywords lead to discovery and recommendations, preserving manual forms and reload state on desktop/mobile',
  {skip:process.env.CAREER_FRONTEND_BROWSER !== '1'}, async () => {
    const {chromium} = require('playwright'), browser = await chromium.launch({channel:'chrome',headless:true});
    try {
      const page = await browser.newPage({viewport:{width:1280,height:900}}), calls = [], errors = [];
      page.on('pageerror',e => errors.push(e.message)); page.on('dialog',d => d.accept());
      await page.addInitScript(() => Object.defineProperty(navigator,'clipboard',{value:{writeText:async value => {window.copiedJobRequest = value;}}}));
      let saved = [{term:'고객 지원',priority:'high'},{term:'판매',priority:'excluded'}], revision = 4, discovery = null, polls = 0;
      const oldJob = {id:'old-recommendation',company:'이전 기업',title:'이전 추천',location:'서울',url:'https://example.com/old',
        recommendation:{reason:'이전 키워드에 따른 추천',matched_terms:['고객 지원'],cautions:['원본 확인'],availability:'unknown',checked_at:'2026-10-15',keyword_revision:3,discovery_id:'old-search',stale:true}};
      const newJob = {id:'new-public-1',company:'공개 채용 기업',title:'신입 고객 지원',location:'서울',url:'https://example.com/jobs/1',deadline:'원문 확인',
        ai:{fit:'high',overall:99},recommendation:{reason:'저장한 고객 지원·서비스 운영과 업무 내용이 맞닿아요. <img src=x onerror=alert(1)>',matched_terms:['고객 지원','서비스 운영', '긴표현'.repeat(16)],
          cautions:['교대 근무와 지원 조건을 확인하세요.'],availability:'open',checked_at:'2026-10-16',keyword_revision:5,discovery_id:'search-1',stale:false,
          eligibility:{status:'match',label:'기본 조건 일치',reasons:['신입 지원 가능, 서울 근무'],unknowns:[]}}};
      const manualJob = {id:'manual-1',company:'기존 보관 기업',title:'직접 등록한 공고',location:'부산',description:'기존 원문',ai:{fit:'high',overall:87},parse_status:'manual'};
      const state = {product_mode:'career',profile:{resume:'합성 취업 자료'},codex:{},jobs:[oldJob,manualJob],applications:[],sources:[],tasks:[],memories:[],settings:{},workspace:{path:'/synthetic/discovery',confirmed:false},materials:{counts:{shared:1,personal:0},documents:[]}};
      await page.route('**/*',async route => {
        const pathname = new URL(route.request().url()).pathname;
        if (pathname === '/api/session') return route.fulfill({json:{token:'synthetic-token'}});
        if (pathname === '/api/state') return route.fulfill({json:state});
        if (pathname === '/api/career-keywords') {
          const p = route.request().postDataJSON();
          if (p.action === 'save') {saved = p.items; revision++; return route.fulfill({json:{revision,items:saved,saved:true}});}
          return route.fulfill({json:{revision,items:saved,last_analysis:null}});
        }
        if (pathname === '/api/career-discovery') {
          const p = route.request().postDataJSON(); calls.push(p);
          if (p.action === 'preferences') return route.fulfill({json:preferenceResult()});
          if (p.action === 'get') return route.fulfill({json:{discovery}});
          if (p.action === 'start') discovery = result('queued',{keyword_revision:revision,keywords:saved.filter(i => i.priority !== 'excluded')});
          if (p.action === 'status') {
            discovery = result(++polls < 2 ? 'running' : 'ready',{keyword_revision:revision,keywords:saved.filter(i => i.priority !== 'excluded'),found_count:polls < 2 ? 0 : 1,notes:['일부 공개 채용 페이지를 확인했어요. 전체 사이트를 확인한 결과는 아니에요.']});
            if (polls >= 2) state.jobs = [newJob,oldJob,manualJob];
          }
          return route.fulfill({json:discovery});
        }
        const file = path.resolve(root,'static',pathname === '/' ? 'index.html' : pathname.slice(1));
        if (file.startsWith(path.join(root,'static') + path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) return route.fulfill({body:fs.readFileSync(file),contentType:{'.html':'text/html','.css':'text/css','.js':'application/javascript','.webp':'image/webp'}[path.extname(file)] || 'application/octet-stream'});
        return route.abort();
      });
      // The hidden profile editor still initializes its saved-state subscription on a fresh jobs route.
      await page.goto('http://127.0.0.1:18976/#jobs');
      await page.waitForFunction(() => [...document.querySelectorAll('#career-discovery button')]
        .some(button => button.classList.contains('jobs-discovery-start') && !button.disabled));
      await page.evaluate(() => {location.hash = 'profile?tab=keywords&labels=1';});
      const editor = page.locator('#profile-career-keywords'), cta = editor.getByRole('button',{name:'이 키워드로 공고 찾기',exact:true});
      await editor.getByLabel('키워드 직접 추가',{exact:true}).fill('서비스 운영');
      await editor.getByRole('button',{name:'추가',exact:true}).click(); assert.equal(await cta.isDisabled(),true);
      await editor.getByRole('button',{name:'키워드 저장',exact:true}).click();
      await cta.click(); await page.waitForURL('**/#jobs');
      const panel = page.locator('#career-discovery');
      await page.locator('#jobs-saved-tab').click();
      await page.locator('#jobs-saved-panel [data-open="job-dialog"]').click();
      const form = page.locator('#job-form'); await form.locator('[name=title]').fill('작성 중인 직접 공고'); await form.locator('[name=description]').fill('입력 중인 원문');
      await page.waitForFunction(() => document.querySelector('#career-discovery .career-discovery-status')?.textContent.includes('공고 검색 완료'));
      await page.waitForTimeout(3200);
      assert.equal(await form.locator('[name=title]').inputValue(),'작성 중인 직접 공고'); assert.equal(await form.locator('[name=description]').inputValue(),'입력 중인 원문');
      await form.getByRole('button',{name:'닫기',exact:true}).click();
      const savedChoices = page.locator('#jobs-list .job-browser-choices');
      assert.equal(await savedChoices.getByRole('button',{name:/직접 등록한 공고/}).count(),1);
      assert.equal(await savedChoices.getByRole('button',{name:/신입 고객 지원/}).count(),0);
      await page.locator('#jobs-recommended-tab').click();
      await panel.waitFor();
      assert.equal(await panel.locator('.career-recommendation').count(),2);
      assert.equal(await panel.getByText('공고 페이지 확인',{exact:true}).count(),1);
      assert.equal(await panel.getByText('모집 상태 확인 필요',{exact:true}).count(),1);
      assert.equal(await panel.locator('.career-recommendation img, .career-recommendation script').count(),0);
      assert.equal(await panel.locator('.career-recommendation').filter({hasText:'99점'}).count(),0);
      assert.equal(calls.filter(p => p.action === 'start').length,1); assert.equal(calls.filter(p => p.action === 'status').length,2);
      assert.equal(calls.find(p => p.action === 'start').keyword_revision,5);
      assert.deepEqual(Object.keys(calls.find(p => p.action === 'start')).sort(),['action','keyword_revision','request_id']);
      const card = panel.locator('.career-recommendation').filter({hasText:'공고 ID · new-public-1'});
      await card.getByRole('button',{name:'지원서 작성 요청 복사',exact:true}).click();
      assert.match(await page.evaluate(() => window.copiedJobRequest),/지원할 공고 ID: new-public-1/);
      assert.equal(new URL(page.url()).hash,'#jobs');
      const savedLink = card.getByRole('link',{name:'작성한 지원서 열기',exact:true});
      assert.equal(await savedLink.count(),0);
      state.applications = [{id:'saved-first',job_id:newJob.id,status:'done',text:'저장한 답변',updated_at:'2026-10-17T11:00Z'}];
      await savedLink.waitFor({state:'visible'});
      assert.equal(await savedLink.getAttribute('href'),'#applications?application=saved-first');
      state.applications.push({id:'saved-latest',job_id:newJob.id,status:'done',text:'직접 고친 답변',updated_at:'2026-10-17T12:00Z'});
      await page.waitForFunction(()=>document.querySelector('.career-recommendation a[href="#applications?application=saved-latest"]'));
      state.applications[1].hidden = true;
      await page.waitForFunction(()=>document.querySelector('.career-recommendation a[href="#applications?application=saved-first"]'));
      for (const width of [1280,390,320]) {
        await page.setViewportSize({width,height:1000});
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1),false,`discovery overflow at ${width}`);
        if (process.env.CAREER_DISCOVERY_SCREENSHOT_DIR && width !== 320) await panel.screenshot({path:path.join(process.env.CAREER_DISCOVERY_SCREENSHOT_DIR,`discovery-${width}.png`)});
      }
      const starts = calls.filter(p => p.action === 'start').length, statuses = calls.filter(p => p.action === 'status').length;
      await page.reload(); await panel.getByText('공고 페이지 확인',{exact:true}).waitFor();
      assert.equal(await panel.locator('.jobs-discovery-start').isDisabled(),false);
      assert.equal(calls.filter(p => p.action === 'start').length,starts); assert.equal(calls.filter(p => p.action === 'status').length,statuses);
      assert.deepEqual(errors,[]);
    } finally { await browser.close(); }
  });

test('server pipeline search is observed once and never starts a duplicate or reloads preference drafts', async () => {
  let gets=0;
  const h = harness(p => p.action === 'get' ? {discovery:++gets === 1 ? null : result('running')} : result('ready'));
  const {host,instance} = h.mount(); await settle();
  await editPreferences(host,{role:'편집하던 직무'});
  const before = h.preferenceCalls.length;
  instance.update({jobs:[],material_pipeline:{discovery_id:'search-1',status:'running'}}); await settle();
  instance.update({jobs:[],material_pipeline:{discovery_id:'search-1',status:'running'}}); await settle();
  assert.equal(h.calls.filter(p => p.action === 'get').length,2);
  assert(h.calls.every(p => p.action !== 'start'));
  assert.equal(field(host,'role').value,'편집하던 직무'); assert.equal(h.preferenceCalls.length,before);
});

test('cancel restores the cached preference draft without requests and keeps the input nodes', async () => {
  const h = harness(), {host} = h.mount(); await settle();
  const role = field(host,'role'), calls = JSON.stringify([h.calls,h.preferenceCalls]);
  await editPreferences(host,{career_level:'experienced',years:'4',months:'3',role:'변경 직무',location:'부산'});
  const cancel = control(host,'변경 취소'); assert.equal(cancel.hidden,false); assert.equal(cancel.disabled,false);
  await cancel.click();
  assert.equal(field(host,'role'),role); assert.equal(role.value,'고객 지원');
  assert.equal(field(host,'career_level').value,'entry'); assert.equal(field(host,'years').value,'0');
  assert.equal(field(host,'months').value,'0'); assert.equal(field(host,'location').value,'서울');
  assert.equal(control(host,'추천 조건 저장').disabled,true); assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
  assert.equal(cancel.hidden,true); assert.equal(JSON.stringify([h.calls,h.preferenceCalls]),calls);
});

test('cancel never unlocks an unacknowledged save or a conflicting server revision', async () => {
  const gate = deferred(); let saves = 0;
  const h = harness(undefined,keywords(),p => p.action === 'preferences' ? preferenceResult() : ++saves === 1 ? gate.promise : preferenceResult({...p,revision:3,signature:'criteria-3'}));
  const {host,instance} = h.mount(); await settle(); await editPreferences(host,{role:'저장 요청 직무'});
  const saving = submitPreferences(host); await editPreferences(host,{role:'후속 초안'});
  assert.equal(control(host,'변경 취소').disabled,true);
  gate.reject(new Error('결과 미확인')); await saving;
  await control(host,'변경 취소').click(); assert.equal(field(host,'role').value,'후속 초안');
  // Even reverting by hand cannot turn an uncertain write into a clean search baseline.
  await editPreferences(host,{role:'고객 지원'});
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await h.window.CareerDiscovery.start(); assert.equal(h.calls.length,1);
  await submitPreferences(host); assert.deepEqual(h.preferenceCalls[1],h.preferenceCalls[2]);
  assert.equal(field(host,'role').value,'고객 지원');
  instance.update({jobs:[],discovery_preferences:preferenceResult({revision:4,role:'서버 새 직무',signature:'criteria-4'})});
  assert.equal(field(host,'role').value,'고객 지원');
  await control(host,'변경 취소').click();
  assert.equal(field(host,'role').value,'저장 요청 직무');
  assert.equal(control(host,'추천 조건 저장').disabled,true); assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  assert.equal(h.preferenceCalls.length,3);
});

test('search status is read-only, explains busy search, and start error responses never toast success', async () => {
  let starts = 0, subscriptions = 0;
  const h = harness(p => p.action === 'get' ? {discovery:null} : ++starts === 1 ? Promise.reject(new Error('접수 응답 끊김')) : result('error',{error:'공고 검색 실행 실패'}));
  const unsubscribe = h.window.CareerDiscovery.subscribe(() => subscriptions++);
  const {host} = h.mount(); await settle();
  assert.equal(await h.window.CareerDiscovery.start(),false);
  assert.equal(await h.window.CareerDiscovery.start(),false);
  assert.deepEqual(h.calls[1],h.calls[2]); assert.equal(h.notices.at(-1),'공고 검색 실행 실패');
  assert(!h.notices.some(value => /요청했어요|검색을 마쳤어요/.test(value)));
  const before = JSON.stringify([h.calls,h.preferenceCalls]), published = subscriptions;
  assert.equal(h.window.CareerDiscovery.searchStatus(),'공고 검색 실행 실패');
  assert.equal(h.window.CareerDiscovery.searchStatus(),'공고 검색 실행 실패');
  assert.equal(subscriptions,published); assert.equal(JSON.stringify([h.calls,h.preferenceCalls]),before);
  assert.equal(h.timers.size,0); unsubscribe();
  const activeHarness = harness(() => ({discovery:result('running')})), activeView = activeHarness.mount(); await settle();
  await editPreferences(activeView.host,{location:'원격'});
  const explanation = '맞춤 공고를 찾고 있어요. 저장한 변경은 최신 조건으로 이어서 반영해요.';
  assert.equal(activeHarness.window.CareerDiscovery.searchStatus(),explanation);
  assert.equal(cls(activeView.host,'jobs-discovery-start')[0].disabled,true);
  assert(walk(activeView.host).some(n => n.className === 'help' && n.textContent === explanation));
  assert.equal(control(activeView.host,'추천 조건 저장').disabled,false,'search does not block preference updates');
  assert.equal(control(activeView.host,'변경 취소').disabled,false);
});

test('setup loads via POST, preserves server suggestions and explicitly saves unchanged first confirmation', async () => {
  const callback = deferred(), saved = [];
  const suggestion = preferenceResult({revision:0,confirmed:false,career_level:'experienced',experience_months:26,role:'자료 기반 직무',location:'전국'});
  const h = harness(undefined,keywords(),p => p.action === 'preferences' ? suggestion : {...suggestion,...p,confirmed:true,revision:1,signature:'criteria-confirmed'});
  const {host} = h.mountSetup({onSaved:async data => {saved.push(data); await callback.promise;}}); await settle();
  assert.deepEqual(h.preferenceCalls,[{action:'preferences'}]); assert.deepEqual(h.calls,[]); assert.equal(h.timers.size,0);
  assert.equal(field(host,'career_level').value,'experienced'); assert.equal(field(host,'years').value,'2'); assert.equal(field(host,'months').value,'2');
  assert.equal(field(host,'role').value,'자료 기반 직무'); assert.equal(field(host,'location').value,'전국');
  assert.match(host.textContent,/자료에서 제안한 조건/); assert.equal(control(host,'이 조건으로 추천받기').disabled,false); assert.equal(saved.length,0);
  const submitting = submitPreferences(host); await settle();
  assert.deepEqual(h.preferenceCalls[1],{action:'save_preferences',request_id:'request-1',revision:0,career_level:'experienced',experience_months:26,role:'자료 기반 직무',location:'전국'});
  assert.equal(saved.length,1); assert.equal(saved[0].confirmed,true);
  assert.equal(control(host,'추천 조건 저장 중…').disabled,true,'submit must await the parent refresh');
  assert.equal(field(host,'role').disabled,true,'navigation callback cannot discard edits made during its refresh');
  callback.resolve(); await submitting; assert.equal(control(host,'이 조건으로 추천받기').disabled,false);
  assert.deepEqual(h.calls,[]); assert.equal(h.preferenceCalls.length,2);
});

test('setup respects explicit confirmed false and only falls back to revision for older servers', async () => {
  for (const [extra,pattern] of [
    [{revision:7,confirmed:false},/자료에서 제안한 조건/],
    [{revision:0,confirmed:true},/저장한 조건/],
    [{revision:0},/자료에서 제안한 조건/],
    [{revision:3},/저장한 조건/]
  ]) {
    const h = harness(undefined,keywords(),() => preferenceResult(extra));
    const {host} = h.mountSetup(); await settle();
    assert.match(host.textContent,pattern); assert.equal(control(host,'이 조건으로 추천받기').disabled,false);
    assert.deepEqual(h.preferenceCalls,[{action:'preferences'}]); assert.deepEqual(h.calls,[]);
  }
});

test('setup keeps unknown empty values as null, entry as zero and shows duration only for experienced', async () => {
  for (const level of ['unknown','entry','experienced']) {
    const h = harness(undefined,keywords(),p => p.action === 'preferences' ? preferenceResult({revision:0,confirmed:false,career_level:'unknown',experience_months:null,role:'',location:''}) : preferenceResult({...p,revision:1,confirmed:true}));
    const {host} = h.mountSetup(); await settle();
    assert.equal(field(host,'years').value,''); assert.equal(cls(host,'career-preferences-duration')[0].hidden,true);
    await editPreferences(host,{career_level:level});
    if (level === 'experienced') { await editPreferences(host,{years:'2',months:'3'}); assert.equal(cls(host,'career-preferences-duration')[0].hidden,false); }
    await submitPreferences(host);
    const payload = h.preferenceCalls[1]; assert.equal(payload.experience_months,level === 'unknown' ? null : level === 'entry' ? 0 : 27);
    assert.equal(payload.career_level,level); assert.equal(payload.role,''); assert.equal(payload.location,'');
    assert.match(host.textContent,/나중에 수정/); assert.deepEqual(h.calls,[]);
  }
});

test('setup shares duration validation and never posts invalid experience', async () => {
  const h = harness(), {host} = h.mountSetup(); await settle();
  await editPreferences(host,{career_level:'experienced',years:'0',months:'0'}); await submitPreferences(host);
  assert.match(host.textContent,/0개월/); assert.equal(h.preferenceCalls.length,1);
  await editPreferences(host,{years:'1',months:'12'}); await submitPreferences(host);
  assert.match(host.textContent,/0~11/); assert.equal(field(host,'months').value,'12'); assert.equal(h.preferenceCalls.length,1);
});

test('setup transport retry replays the original request, preserves later edits, then saves against acknowledged revision', async () => {
  let saves = 0; const callbacks = [];
  const h = harness(undefined,keywords(),p => p.action === 'preferences' ? preferenceResult({revision:0,confirmed:false}) : ++saves === 1 ? Promise.reject(new Error('저장 연결 끊김')) : preferenceResult({...p,revision:p.revision + 1,confirmed:true,signature:`criteria-${saves}`}));
  const {host} = h.mountSetup({onSaved:async data => callbacks.push(data)}); await settle();
  await editPreferences(host,{role:'첫 초안'}); await submitPreferences(host);
  assert.match(host.textContent,/저장 연결 끊김/); assert.equal(field(host,'role').value,'첫 초안');
  assert.equal(control(host,'변경 취소').disabled,true); assert.equal(callbacks.length,0);
  await editPreferences(host,{role:'후속 초안'}); await submitPreferences(host);
  assert.deepEqual(h.preferenceCalls[1],h.preferenceCalls[2]); assert.equal(field(host,'role').value,'후속 초안');
  assert.equal(callbacks.length,0,'parent navigation must not discard additional edits');
  await submitPreferences(host);
  assert.equal(h.preferenceCalls[3].revision,1); assert.equal(h.preferenceCalls[3].role,'후속 초안');
  assert.notEqual(h.preferenceCalls[3].request_id,h.preferenceCalls[2].request_id); assert.equal(callbacks.length,1);
  assert.deepEqual(h.calls,[]); assert.equal(h.timers.size,0);
});

test('setup load failures and conflicts preserve inputs until a successful explicit reload; cancel uses only cache', async () => {
  let loads = 0;
  const h = harness(undefined,keywords(),p => {
    if (p.action === 'save_preferences') throw Object.assign(new Error('버전 충돌'),{status:409});
    if (++loads === 1 || loads === 3) throw new Error('조회 연결 끊김');
    return preferenceResult(loads > 3 ? {revision:8,role:'서버 저장 직무',signature:'criteria-8'} : {revision:0,confirmed:false});
  });
  const {host} = h.mountSetup(); await settle();
  assert.match(host.textContent,/조회 연결 끊김/); assert.equal(control(host,'이 조건으로 추천받기').disabled,true);
  await control(host,'추천 조건 다시 불러오기').click();
  const input = field(host,'role'); await editPreferences(host,{role:'첫 초안'});
  const beforeCancel = h.preferenceCalls.length; await control(host,'변경 취소').click();
  assert.equal(input.value,'고객 지원'); assert.equal(h.preferenceCalls.length,beforeCancel);
  await editPreferences(host,{role:'보존할 초안'}); await submitPreferences(host);
  assert.equal(input.value,'보존할 초안'); assert.equal(control(host,'이 조건으로 추천받기').disabled,true);
  await control(host,'현재 조건 초안 대신 저장본 불러오기').click();
  assert.equal(field(host,'role'),input); assert.equal(input.value,'보존할 초안'); assert.match(host.textContent,/조회 연결 끊김/);
  await control(host,'변경 취소').click(); assert.equal(input.value,'고객 지원');
  assert.equal(control(host,'이 조건으로 추천받기').disabled,true,'cancel cannot resolve a server conflict');
  await control(host,'현재 조건 초안 대신 저장본 불러오기').click();
  assert.equal(input.value,'서버 저장 직무'); assert.equal(control(host,'이 조건으로 추천받기').disabled,false);
  assert.deepEqual(h.calls,[]);
});

test('setup and jobs can coexist with distinct field IDs, dependencies and lifetimes; polls keep cursor and draft', async () => {
  const h = harness(p => p.action === 'get' ? {discovery:result('running')} : result('ready'));
  const jobs = h.mount(); const localCalls = [], saved = [];
  const setup = h.mountSetup({post:async (url,p) => {
    assert.equal(url,'/api/career-discovery'); localCalls.push(p);
    return preferenceResult(p.action === 'preferences' ? {revision:0,confirmed:false,role:'최초 제안'} : {...p,revision:1,confirmed:true});
  },onSaved:async data => saved.push(data)}); await settle();
  await editPreferences(jobs.host,{role:'공고 화면 초안'}); await editPreferences(setup.host,{role:'최초 설정 초안'});
  const input = field(setup.host,'role'); input.selectionStart = 3; input.selectionEnd = 5;
  const ids = walk(h.document.body).map(n => n.id).filter(Boolean); assert.equal(new Set(ids).size,ids.length);
  const initialCalls = localCalls.length;
  setup.instance.update({jobs:[],discovery_preferences:preferenceResult({revision:0,confirmed:false,role:'최초 제안'})});
  jobs.instance.update({jobs:[]}); await h.tick();
  assert.equal(field(setup.host,'role'),input); assert.equal(input.value,'최초 설정 초안'); assert.equal(input.selectionStart,3); assert.equal(input.selectionEnd,5);
  assert.equal(field(jobs.host,'role').value,'공고 화면 초안'); assert.equal(localCalls.length,initialCalls);
  jobs.instance.unmount(); await submitPreferences(setup.host); assert.equal(saved.length,1); assert.equal(localCalls.length,2);
  assert.equal(h.preferenceCalls.length,1,'setup must never use jobs dependencies'); assert.equal(h.timers.size,0);
  setup.instance.unmount(); assert.equal(setup.host.children.length,0);
});

test('clean snapshots update in place; dirty setup and jobs drafts require explicit conflict resolution', async () => {
  const h = harness(), jobs = h.mount(), setup = h.mountSetup(); await settle();
  const newer = preferenceResult({revision:3,role:'새 저장 직무',signature:'criteria-3'});
  for (const current of [jobs,setup]) {
    const input = field(current.host,'role'); current.instance.update({jobs:[],discovery_preferences:newer});
    assert.equal(field(current.host,'role'),input); assert.equal(input.value,'새 저장 직무');
    await editPreferences(current.host,{role:'편집 중인 초안'}); input.selectionStart = 2;
    const incoming = preferenceResult({revision:4,role:'다른 화면의 저장',signature:'criteria-4'});
    current.instance.update({jobs:[],discovery_preferences:incoming}); current.instance.update({jobs:[],discovery_preferences:incoming});
    assert.equal(input.value,'편집 중인 초안'); assert.equal(input.selectionStart,2);
    const submit = walk(current.host).find(n => n.tagName === 'BUTTON' && n.type === 'submit'); assert.equal(submit.disabled,true);
    assert(walk(current.host).some(n => !n.hidden && n.textContent.includes('다른 화면에서')));
    await submitPreferences(current.host);
    await control(current.host,'변경 취소').click(); assert.equal(input.value,'새 저장 직무'); assert.equal(submit.disabled,true);
  }
  assert.deepEqual(h.preferenceCalls,[{action:'preferences'},{action:'preferences'}]); assert.equal(h.calls.length,1);
});

test('setup unmount ignores late load/save responses and never calls onSaved after disposal', async () => {
  for (const during of ['load','save']) {
    const gate = deferred(), saved = [];
    const h = harness(undefined,keywords(),p => p.action === 'preferences' && during === 'save' ? preferenceResult({revision:0,confirmed:false}) : gate.promise);
    const first = h.mountSetup({onSaved:async data => saved.push(data)}); await settle();
    const saving = during === 'save' ? submitPreferences(first.host) : Promise.resolve();
    first.instance.unmount(); first.instance.unmount();
    first.instance.update({discovery_preferences:preferenceResult()});
    gate.resolve(preferenceResult({revision:1,confirmed:true,role:'이전 응답'})); await saving; await settle();
    assert.equal(first.host.children.length,0); assert.equal(saved.length,0); assert.deepEqual(h.calls,[]);
    const second = h.mountSetup({post:async () => preferenceResult({revision:0,confirmed:false,role:'새 폼'})}); await settle();
    assert.equal(field(second.host,'role').value,during === 'save' ? '고객 지원' : '새 폼'); assert.equal(saved.length,0);
  }
});

test('a failed parent refresh retries only onSaved after the preference save was acknowledged', async () => {
  let callbacks = 0;
  const h = harness(), {host} = h.mountSetup({onSaved:async () => {if (++callbacks === 1) throw new Error('부모 갱신 실패');}}); await settle();
  await submitPreferences(host);
  assert.match(host.textContent,/조건은 저장됐어요.*부모 갱신 실패/); assert.equal(callbacks,1);
  const requests = h.preferenceCalls.length; assert.equal(control(host,'저장한 조건으로 계속하기').disabled,false);
  await submitPreferences(host); assert.equal(callbacks,2); assert.equal(h.preferenceCalls.length,requests);
  assert.equal(control(host,'이 조건으로 추천받기').disabled,false); assert.deepEqual(h.calls,[]);
});

test('setup back and reentry retain session draft without another load; cancel restores the cached saved baseline', async () => {
  const h = harness(), first = h.mountSetup(); await settle();
  await editPreferences(first.host,{career_level:'experienced',years:'3',months:'4',role:'돌아와서 쓸 직무',location:'원격'});
  first.instance.unmount();
  let prevented = false;
  for (const fn of h.events.beforeunload) fn({preventDefault(){prevented = true;}});
  assert.equal(prevented,true,'cached drafts still protect closing or reloading the tab');
  const second = h.mountSetup(); await settle();
  assert.equal(field(second.host,'career_level').value,'experienced'); assert.equal(field(second.host,'years').value,'3');
  assert.equal(field(second.host,'months').value,'4'); assert.equal(field(second.host,'role').value,'돌아와서 쓸 직무');
  assert.equal(field(second.host,'location').value,'원격'); assert.equal(control(second.host,'이 조건으로 추천받기').disabled,false);
  assert.deepEqual(h.preferenceCalls,[{action:'preferences'}]);
  second.instance.update({discovery_preferences:preferenceResult()});
  assert.equal(field(second.host,'role').value,'돌아와서 쓸 직무');
  await control(second.host,'변경 취소').click();
  assert.equal(field(second.host,'role').value,'고객 지원'); assert.equal(field(second.host,'career_level').value,'entry');
  assert.equal(field(second.host,'location').value,'서울'); assert.equal(h.preferenceCalls.length,1);
  second.instance.unmount(); const third = h.mountSetup(); await settle();
  assert.equal(field(third.host,'role').value,'고객 지원');
  prevented = false; for (const fn of h.events.beforeunload) fn({preventDefault(){prevented = true;}});
  assert.equal(prevented,false); assert.deepEqual(h.calls,[]);
});

test('setup reentry retains the uncertain UUID, ignores old response, and polls cannot auto-confirm it', async () => {
  const gate = deferred(), callbacks = []; let saves = 0;
  const initial = preferenceResult({revision:0,confirmed:false});
  const ack = p => preferenceResult({...p,revision:1,confirmed:true,signature:'criteria-confirmed'});
  const h = harness(undefined,keywords(),p => p.action === 'preferences' ? initial : ++saves === 1 ? gate.promise : ack(p));
  const first = h.mountSetup({onSaved:async () => callbacks.push('old')}); await settle();
  await editPreferences(first.host,{role:'저장하던 초안'}); const sending = submitPreferences(first.host);
  first.instance.unmount(); const second = h.mountSetup({onSaved:async data => callbacks.push(data)}); await settle();
  assert.equal(field(second.host,'role').value,'저장하던 초안'); assert.equal(h.preferenceCalls.length,2);
  second.instance.update({discovery_preferences:ack(h.preferenceCalls[1])});
  assert.equal(control(second.host,'이 조건으로 추천받기').disabled,false); assert.equal(control(second.host,'변경 취소').disabled,true);
  assert.equal(callbacks.length,0,'state polls never acknowledge a write or navigate');
  gate.resolve(ack(h.preferenceCalls[1])); await sending;
  assert.equal(field(second.host,'role').value,'저장하던 초안'); assert.equal(callbacks.length,0);
  await submitPreferences(second.host);
  assert.deepEqual(h.preferenceCalls[1],h.preferenceCalls[2]); assert.equal(callbacks.length,1); assert.equal(callbacks[0].revision,1);
  assert.deepEqual(h.calls,[]);
});

test('an older in-flight preferences load cannot replace a newer same-revision state snapshot', async () => {
  for (const kind of ['mount','mountSetup']) {
    const gate = deferred(), h = harness(undefined,keywords(),() => gate.promise);
    const {host,instance} = h[kind]();
    instance.update({jobs:[],discovery_preferences:preferenceResult({revision:0,confirmed:false,role:'새 서버 제안',signature:'new-profile'})});
    gate.resolve(preferenceResult({revision:0,confirmed:false,role:'이전 제안',signature:'old-profile'})); await settle();
    assert.equal(field(host,'role').value,'새 서버 제안');
    assert.equal(h.preferenceCalls.length,1);
  }
});

test('a late status response for the replaced pipeline search cannot overwrite the latest search', async () => {
  const gate = deferred(); let gets = 0;
  const h = harness(p => p.action === 'get' ? {discovery:result('running',{discovery_id:++gets === 1 ? 'search-1' : 'search-2'})} : p.discovery_id === 'search-1' ? gate.promise : result('ready',{discovery_id:'search-2'}));
  const {host,instance} = h.mount(); await settle(); const ticking = h.tick();
  instance.update({jobs:[],material_pipeline:{discovery_id:'search-2',status:'running'}}); await settle();
  gate.resolve(result('error',{error:'교체 전 검색 오류'})); await ticking;
  assert(!host.textContent.includes('교체 전 검색 오류')); assert.equal(h.timers.size,1);
  await h.tick(); assert.match(cls(host,'career-discovery-status')[0].textContent,/공고 검색 완료/);
  assert.deepEqual(h.calls.filter(p => p.action === 'status').map(p => p.discovery_id),['search-1','search-2']);
  assert.equal(h.calls.filter(p => p.action === 'start').length,0); assert.equal(h.preferenceCalls.length,1);
});

test('a new pipeline search resumes polling after the previous search paused on transport errors', async () => {
  let gets = 0;
  const h = harness(p => p.action === 'get' ? {discovery:result('running',{discovery_id:++gets === 1 ? 'search-1' : 'search-2'})} : p.discovery_id === 'search-1' ? Promise.reject(new Error('이전 검색 연결 오류')) : result('ready',{discovery_id:'search-2'}));
  const {host,instance} = h.mount(); await settle(); await h.tick(3);
  assert.equal(h.timers.size,0); assert.match(host.textContent,/자동 조회를 멈췄어요/);
  instance.update({jobs:[],material_pipeline:{discovery_id:'search-2',status:'running'}}); await settle();
  assert.equal(h.timers.size,1); await h.tick();
  assert.match(cls(host,'career-discovery-status')[0].textContent,/공고 검색 완료/);
  assert.equal(h.calls.filter(p => p.action === 'start').length,0);
});

test('interrupted pipeline reload is retried on reentry instead of leaving the cached terminal search', async () => {
  const gate = deferred(); let gets = 0;
  const h = harness(p => p.action === 'get' ? ++gets === 1 ? {discovery:result('ready',{found_count:1})} :
    gets === 2 ? gate.promise : {discovery:result('running',{discovery_id:'search-2'})} : result('ready',{discovery_id:'search-2'}));
  const first = h.mount(); await settle();
  first.instance.update({jobs:[],material_pipeline:{discovery_id:'search-2',status:'running'}});
  first.instance.unmount(); const second = h.mount(); await settle();
  gate.resolve({discovery:result('error',{error:'떠난 화면의 늦은 응답'})}); await settle();
  assert.equal(gets,3,'reentry must finish the interrupted lookup of the latest server search');
  assert(!second.host.textContent.includes('떠난 화면의 늦은 응답'));
  assert.equal(h.timers.size,1); await h.tick();
  assert.deepEqual(h.calls.filter(p => p.action === 'status'),[{action:'status',discovery_id:'search-2'}]);
  assert.match(cls(second.host,'career-discovery-status')[0].textContent,/공고 검색 완료/);
  assert.equal(cls(second.host,'jobs-discovery-start')[0].disabled,false);
  assert.equal(h.calls.filter(p => p.action === 'start').length,0);
});

test('failed pipeline reload exposes an explicit retry and blocks new starts until the latest search is known', async () => {
  let gets = 0;
  const h = harness(p => p.action === 'get' ? ++gets === 1 ? {discovery:result('ready')} :
    gets === 2 ? Promise.reject(new Error('새 검색 조회 실패')) : {discovery:result('running',{discovery_id:'search-2'})} : result('ready',{discovery_id:'search-2'}));
  const {host,instance} = h.mount(); await settle();
  instance.update({jobs:[],material_pipeline:{discovery_id:'search-2',status:'running'}}); await settle();
  assert.match(host.textContent,/새 검색 조회 실패/);
  assert.equal(control(host,'이전 검색 다시 불러오기').hidden,false);
  assert.equal(control(host,'이전 검색 다시 불러오기').disabled,false);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,true);
  await h.window.CareerDiscovery.start(); assert.equal(h.calls.filter(p => p.action === 'start').length,0);
  await control(host,'이전 검색 다시 불러오기').click(); await h.tick();
  assert.equal(control(host,'이전 검색 다시 불러오기').hidden,true);
  assert.equal(cls(host,'jobs-discovery-start')[0].disabled,false);
  assert.deepEqual(h.calls.filter(p => p.action === 'status'),[{action:'status',discovery_id:'search-2'}]);
});

test('real keyword editor and discovery complete analysis, save recovery, entry search, reprioritization, exclusion, zero and reentry', async () => {
  const fixture = discoveryFlowFixture(), h = harness(fixture.discovery,keywords(),fixture.discovery,fixture.keywords);
  const editor = h.mountKeywords(), jobs = h.mount(); await settle();
  await control(editor.host,'Codex로 강점·직무 분석').click(); await h.tick();
  assert.equal(cls(editor.host,'career-keywords-card').length,3);
  assert.match(editor.host.textContent,/분석 제안 3개/);
  await keywordPriority(editor.host,'고객 지원','high'); await keywordPriority(editor.host,'판매','excluded');
  fixture.failKeywordSave = 'transport'; await control(editor.host,'키워드 저장').click();
  assert.match(editor.host.textContent,/합성 저장 응답 끊김/);
  assert.equal(control(editor.host,'키워드 저장').disabled,false);
  assert.equal(control(editor.host,'이 키워드로 공고 찾기').disabled,true);
  await control(editor.host,'키워드 저장').click();
  const saves = h.keywordCalls.filter(p => p.action === 'save'); assert.deepEqual(saves[0],saves[1]);
  assert.deepEqual(Object.fromEntries(saves[1].items.map(i => [i.term,i.priority])),{'고객 지원':'high','서비스 운영':'normal','판매':'excluded'});
  assert.equal(cls(jobs.host,'jobs-discovery-start')[0].disabled,true,'first confirmation is still required');
  await control(editor.host,'이 키워드로 공고 찾기').click();
  assert.equal(cls(jobs.host,'career-preferences-editor')[0].open,true);
  assert.equal(h.calls.filter(p => p.action === 'start').length,0,'the keyword CTA opens initial conditions before searching');
  await editPreferences(jobs.host,{career_level:'entry',role:'고객 지원',location:'서울'}); await submitPreferences(jobs.host);
  assert.equal(h.preferenceCalls.at(-1).experience_months,0);
  assert.equal(control(editor.host,'이 키워드로 공고 찾기').disabled,false);
  await control(editor.host,'이 키워드로 공고 찾기').click(); assert.equal(h.window.location.hash,'jobs');
  await h.tick(); jobs.instance.update({jobs:fixture.jobs});
  assert.equal(cls(jobs.host,'eligibility-match').length,1);
  assert.match(jobs.host.textContent,/이번 검색 기준.*신입.*고객 지원.*서울/);
  await keywordPriority(editor.host,'고객 지원','normal'); await keywordPriority(editor.host,'판매','high');
  assert.equal(cls(jobs.host,'jobs-discovery-start')[0].disabled,true);
  await control(editor.host,'키워드 저장').click();
  assert.equal(cls(jobs.host,'eligibility-match').length,0);
  assert.equal(cls(jobs.host,'eligibility-prior').length,1);
  await control(editor.host,'이 키워드로 공고 찾기').click();
  for (const term of ['고객 지원','서비스 운영','판매']) await keywordPriority(editor.host,term,'excluded');
  await control(editor.host,'키워드 저장').click(); await h.tick(); jobs.instance.update({jobs:fixture.jobs});
  assert.equal(cls(jobs.host,'eligibility-match').length,0);
  assert.equal(control(editor.host,'이 키워드로 공고 찾기').disabled,true);
  assert.equal(cls(jobs.host,'jobs-discovery-start')[0].disabled,true);
  assert.match(jobs.host.textContent,/우선·보통 키워드를 하나 이상/);
  await keywordPriority(editor.host,'서비스 운영','normal'); await control(editor.host,'키워드 저장').click();
  fixture.emptyNext = true; await control(editor.host,'이 키워드로 공고 찾기').click(); await h.tick(); jobs.instance.update({jobs:fixture.jobs});
  assert.deepEqual(h.calls.filter(p => p.action === 'start').map(p => p.keyword_revision),[2,3,5]);
  assert(walk(jobs.host).some(n => !n.hidden && n.textContent.startsWith('이번 검색에서 확인한 새 공고가 없어요. 이전 검색의 추천은 아래')));
  assert.equal(cls(jobs.host,'eligibility-match').length,0);
  const calls = h.calls.length; jobs.instance.unmount(); const returned = h.mount();
  assert.equal(cls(returned.host,'jobs-discovery-start')[0].disabled,false);
  assert.equal(control(editor.host,'이 키워드로 공고 찾기').disabled,false);
  assert.equal(h.calls.length,calls); assert.equal(h.timers.size,0);
});

test('keyword and search 409 responses preserve drafts and recover through their explicit controls without duplicate starts', async () => {
  const fixture = discoveryFlowFixture(), h = harness(fixture.discovery,keywords(),fixture.discovery,fixture.keywords);
  const editor = h.mountKeywords(), jobs = h.mount(); await settle();
  await control(editor.host,'Codex로 강점·직무 분석').click(); await h.tick(); await control(editor.host,'키워드 저장').click();
  await editPreferences(jobs.host,{career_level:'entry'}); await submitPreferences(jobs.host);
  await keywordPriority(editor.host,'고객 지원','high'); fixture.failKeywordSave = 409;
  await control(editor.host,'키워드 저장').click();
  assert.match(editor.host.textContent,/합성 키워드 버전 충돌/);
  assert.equal(walk(cls(editor.host,'career-keywords-card').find(c => c.children[0].textContent === '고객 지원')).find(n => n.tagName === 'SELECT').value,'high');
  assert.equal(control(editor.host,'키워드 저장').disabled,true);
  assert.equal(control(editor.host,'이 키워드로 공고 찾기').disabled,true);
  assert.equal(cls(jobs.host,'jobs-discovery-start')[0].disabled,true);
  await control(editor.host,'초안 대신 저장본 불러오기').click();
  assert.equal(control(editor.host,'이 키워드로 공고 찾기').disabled,false);
  fixture.failStart = 409; await control(editor.host,'이 키워드로 공고 찾기').click();
  assert.match(jobs.host.textContent,/합성 검색 버전 충돌/);
  assert.equal(cls(jobs.host,'jobs-discovery-start')[0].disabled,false);
  await cls(jobs.host,'jobs-discovery-start')[0].click(); await h.tick();
  const starts = h.calls.filter(p => p.action === 'start');
  assert.equal(starts.length,2); assert.notEqual(starts[0].request_id,starts[1].request_id);
  assert.equal(starts[0].keyword_revision,starts[1].keyword_revision);
  assert.equal(control(editor.host,'이 키워드로 공고 찾기').disabled,false);
  assert.equal(h.timers.size,0);
});
