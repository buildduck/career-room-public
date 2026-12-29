// node --test tests/test_career_keywords_frontend.cjs
// CAREER_FRONTEND_BROWSER=1 adds a real-browser fixture (Playwright on NODE_PATH).
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'static/career-keywords.js'), 'utf8');

class Element {
  constructor(tag, document) {
    this.tagName = tag.toUpperCase(); this.document = document; this.children = [];
    this.attributes = {}; this.events = {}; this.className = ''; this._text = '';
    this.value = ''; this.disabled = false; this.hidden = false;
  }
  get isConnected() { return this === this.document.body || !!this.parent?.isConnected; }
  set textContent(value) { this._text = String(value); this.replaceChildren(); }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  append(...nodes) { for (const child of nodes) { child.parent = this; this.children.push(child); } }
  replaceChildren(...nodes) { for (const child of this.children) child.parent = null; this.children = []; this.append(...nodes); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  addEventListener(k, handler) { (this.events[k] ||= []).push(handler); }
  async fire(k, props = {}) { for (const handler of this.events[k] || []) await handler({target:this, preventDefault(){}, ...props}); }
  async click() { if (!this.disabled) { this.focus(); await this.fire('click'); } }
  focus() { this.document.activeElement = this; }
}
const walk = element => element.children.flatMap(child => [child, ...walk(child)]);
const byClass = (host, name) => walk(host).filter(n => n.className.split(' ').includes(name));
const control = (host, label) => walk(host).find(n => n.tagName === 'BUTTON' && n.textContent === label);
const items = host => byClass(host, 'career-keywords-term').map(n => n.textContent);
const totalItems = host => walk(host).filter(n => n.attributes.role === 'tab').reduce((sum,n) => sum + Number(n.textContent.match(/\d+$/)[0]), 0);
const settle = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => {resolve = a; reject = b;}); return {promise, resolve, reject}; };
const entry = (term, priority = 'normal') => ({term, priority});
const snapshot = (items = [], revision = 1) => ({revision, items, method:'codex_analysis_v1'});
const analysisResult = (terms, saved = [], revision = 1, extra = {}) => ({...snapshot(saved, revision), analysis_id:'analysis-1', status:'ready', progress:{completed:1,total:1},
  candidates:terms.map(term => ({term, category:'strength', reason:'가상 자료에서 확인한 역할을 바탕으로 제안했어요.', document_count:1, evidence:[{source_id:'doc1',title:'가상 자료',quote:term + ' 원문'}]})),
  stats:{sources:1, documents:1, memories:0}, note:'Codex 분석 제안', ...extra});
const sourceState = (saved, extra = {}) => ({keyword_preferences:snapshot(saved),
  materials:{documents:[{id:'doc1',scope:'shared',status:'active',sha256:'synthetic-sha',length:50}]},
  memories:[{id:'memory1',scope:'shared',status:'active',content:'합성 경험 원문',updated_at:'synthetic-time'}],
  profile:{role:'합성 직무',preferences:'합성 선호',resume:'합성 이력'}, ...extra});
function harness(saved = [], handler) {
  const document = {activeElement:null}; document.createElement = tag => new Element(tag, document);
  document.body = document.createElement('body');
  const calls = [], notices = [], events = {};
  const window = {location:{hash:''},addEventListener:(key, fn) => {(events[key] ||= []).push(fn);}};
  let sequence = 0, timerId = 0;
  const timers = new Map();
  const setTimeout = (fn,delay) => {const id = ++timerId; timers.set(id,{fn,delay}); return id;};
  const clearTimeout = id => timers.delete(id);
  vm.runInNewContext(source, {window, location:window.location, document, setTimeout, clearTimeout, crypto:{randomUUID:() => `request-${++sequence}`}}, {filename:'career-keywords.js'});
  const post = async (url, payload) => {
    assert.equal(url, '/api/career-keywords'); calls.push(JSON.parse(JSON.stringify(payload)));
    return handler ? handler(payload) : snapshot(saved);
  };
  function mount() {
    const host = document.createElement('div'); document.body.append(host);
    const instance = window.CareerKeywords.mount(host, {post, notify:value => notices.push(value)});
    return {host, instance};
  }
  const tick = async (count = 1) => {
    for (let i = 0; i < count; i++) {
      const next = timers.entries().next().value;
      if (!next) break;
      timers.delete(next[0]); await next[1].fn(); await settle();
    }
  };
  return {document, window, calls, notices, events, mount, timers, tick};
}
async function manual(host, value) {
  const input = walk(host).find(n => n.tagName === 'INPUT'); input.value = value; await input.fire('input');
  await walk(host).find(n => n.tagName === 'FORM').fire('submit');
}
async function priority(host, term, value) {
  const card = byClass(host, 'career-keywords-card').find(c => c.children[0].textContent === term);
  const select = walk(card).find(n => n.tagName === 'SELECT'); select.value = value; await select.fire('change');
}

test('mounts share drafts, manual input and one load; remount does not analyze or reset', async () => {
  const h = harness([entry('품질')]), a = h.mount(); await settle();
  await manual(a.host, '직접 추가');
  const b = h.mount(); await settle();
  assert.deepEqual(items(b.host), ['직접 추가', '품질']);
  const input = walk(a.host).find(n => n.tagName === 'INPUT'); input.value = '입력 중'; await input.fire('input');
  assert.equal(walk(b.host).find(n => n.tagName === 'INPUT').value, '입력 중');
  a.instance.unmount(); const c = h.mount();
  assert.deepEqual(items(c.host), ['직접 추가', '품질']);
  assert.equal(walk(c.host).find(n => n.tagName === 'INPUT').value, '입력 중');
  assert.deepEqual(h.calls, [{action:'get'}]);
  assert.equal(control(c.host, '키워드 저장').disabled, false);
});

test('analysis merges in-flight edits and manual terms, preserving saved exclusions', async () => {
  const gate = deferred(), saved = [entry('Python', 'excluded'), entry('영업')];
  const h = harness(saved, p => p.action === 'analyze' ? gate.promise : snapshot(saved));
  const {host} = h.mount(); await settle();
  const request = control(host, 'Codex로 강점·직무 분석').click();
  await priority(host, '영업', 'high'); await manual(host, '수작업');
  gate.resolve(analysisResult(['python', '영업', '품질'], saved)); await request;
  assert.deepEqual(items(host).sort(), ['Python','영업','수작업','품질'].sort());
  const tabs = walk(host).filter(n => n.attributes.role === 'tab');
  assert.deepEqual(tabs.map(n => n.textContent), ['우선 1', '보통 2', '제외 1']);
  assert.equal(control(host, '키워드 저장').disabled, false);
  assert(!h.calls.some(p => p.action === 'save'));
});

test('manual validation keeps 50 characters and uniqueness without limiting the total to 80', async () => {
  const h = harness([entry('Python', 'excluded')]); const {host} = h.mount(); await settle();
  await manual(host, ' python '); assert.equal(items(host).length, 1);
  assert.match(host.textContent, /제외한 키워드/);
  await control(host, '보통으로 되돌리기').click();
  assert.equal(walk(host).find(n => n.attributes.role === 'tab' && n.textContent === '보통 1').tabIndex, -1);
  await manual(host, '가'.repeat(51)); assert.equal(items(host).length, 1);
  assert.match(host.textContent, /50자 이내/);
  await manual(host, '가'.repeat(50)); assert.equal(items(host).length, 2);
  for (let i = 0; i < 78; i++) await manual(host, `항목 ${i}`);
  await manual(host, '81번째'); assert.equal(totalItems(host), 81);
  assert.equal(host.textContent.includes('최대 80개'),false);
});

test('NFKC and server aliases prevent manual duplicates and merge analyzed aliases', async () => {
  const saved = [entry('Excel','excluded'),entry('Python','high')];
  const aliases = {'엑셀':'Excel','ms excel':'Excel','파이썬':'Python'};
  const h = harness(saved, p => p.action === 'get' ? {...snapshot(saved),aliases} : analysisResult(['엑셀','ＥＸＣＥＬ','파이썬','품질'],saved));
  const {host} = h.mount(); await settle();
  for (const term of ['엑셀','ＥＸＣＥＬ','  ＭＳ　ＥＸＣＥＬ  ','파이썬']) {
    await manual(host,term); assert.equal(totalItems(host),2); assert.match(host.textContent,/이미 있는|제외한 키워드/);
  }
  assert.equal(control(host,'키워드 저장').disabled,true);
  await control(host,'Codex로 강점·직무 분석').click();
  assert.equal(totalItems(host),3);
  assert.deepEqual(walk(host).filter(n => n.attributes.role === 'tab').map(n => n.textContent),['우선 1','보통 1','제외 1']);
  assert.deepEqual(items(host),['Python','품질','Excel']);
});

test('large candidate lists expand in batches while saving the complete draft', async () => {
  const terms = Array.from({length:1000},(_,i) => `후보 ${i}`);
  const h = harness([], p => p.action === 'get' ? snapshot() : p.action === 'analyze' ? analysisResult(terms) : {...snapshot(p.items,2),saved:true});
  const {host} = h.mount(); await settle(); await control(host,'Codex로 강점·직무 분석').click();
  assert.equal(totalItems(host),1000); assert.equal(items(host).length,12);
  await control(host,'키워드 12개 더 보기 (12 / 1000)').click(); assert.equal(items(host).length,24);
  assert.equal(h.document.activeElement.children[0].textContent,'후보 12');
  await priority(host,'후보 12','high'); await priority(host,'후보 23','excluded');
  await control(host,'키워드 저장').click();
  const saved = h.calls.find(p => p.action === 'save').items;
  assert.equal(saved.length,1000); assert.deepEqual(new Set(saved.map(row => row.term)),new Set(terms));
  assert.equal(saved.find(row => row.term === '후보 12').priority,'high'); assert.equal(saved.find(row => row.term === '후보 23').priority,'excluded');
  assert.equal(items(host).length,26);
});

test('empty candidates and truncation are explicit, keeping the existing draft', async () => {
  let result = analysisResult([]);
  const h = harness([], p => p.action === 'analyze' ? result : snapshot());
  const {host} = h.mount(); await settle(); await manual(host, '기존 초안');
  await control(host, 'Codex로 강점·직무 분석').click();
  assert.match(host.textContent, /분석 제안이 없어요/); assert.deepEqual(items(host), ['기존 초안']);
  result = analysisResult(['후보'], [], 1, {stats:{sources:2,documents:2,memories:0,candidate_count:65,additional_candidates:5}});
  await control(host, 'Codex로 강점·직무 분석').click();
  assert.match(host.textContent, /추가 후보 5개/); assert.deepEqual(items(host), ['기존 초안','후보']);
});

test('analysis adds every new candidate beyond 80 and preserves existing exclusions', async () => {
  const saved = Array.from({length:79}, (_,i) => entry(`기존 ${i}`, 'excluded'));
  const h = harness(saved, p => p.action === 'analyze' ? analysisResult(['새 후보','81번째 후보'], saved) : p.action === 'save' ? {...snapshot(p.items,2),saved:true} : snapshot(saved));
  const {host} = h.mount(); await settle(); await control(host, 'Codex로 강점·직무 분석').click();
  assert.equal(totalItems(host),81); assert.equal(items(host).includes('81번째 후보'),true);
  await control(host,'키워드 저장').click(); const stored = h.calls.find(p => p.action === 'save').items;
  assert.equal(stored.length,81); assert.deepEqual(stored.filter(row => row.priority === 'excluded'),saved);
});

test('large saved snapshots and manual additions retain all priorities across remount and save', async () => {
  const saved = Array.from({length:1002},(_,i) => entry(`보관 ${i}`,i === 1000 ? 'high' : i === 1001 ? 'excluded' : 'normal'));
  const h = harness(saved,p => p.action === 'save' ? {...snapshot(p.items,2),saved:true} : snapshot(saved));
  const first = h.mount(); await settle(); assert.equal(totalItems(first.host),1002);
  await manual(first.host,'1003번째 직접 추가'); await priority(first.host,'보관 1000','excluded'); first.instance.unmount();
  const {host} = h.mount(); assert.equal(totalItems(host),1003); await control(host,'키워드 저장').click();
  const stored = h.calls.find(p => p.action === 'save').items;
  assert.equal(stored.length,1003); assert.equal(new Set(stored.map(row => row.term)).size,1003);
  assert.deepEqual(stored.filter(row => row.priority === 'excluded').map(row => row.term),['보관 1000','보관 1001']);
  assert.equal(stored.find(row => row.term === '1003번째 직접 추가').priority,'normal');
});

test('direct exclusion stays a draft until saved and leaves other keyword priorities intact', async () => {
  const saved = [entry('Python','normal'),entry('Git','high')];
  const h = harness(saved, p => p.action === 'get' ? snapshot(saved) : {...snapshot(p.items,2),saved:true});
  const {host} = h.mount(); await settle();
  const exclude = walk(host).find(b => b.attributes['aria-label'] === 'Python 추천에서 제외');
  await exclude.click();
  assert.equal(h.calls.filter(p => p.action === 'save').length,0);
  assert.match(host.textContent,/저장하지 않은 변경/);
  await control(host,'키워드 저장').click();
  assert.deepEqual(h.calls.find(p => p.action === 'save').items,[entry('Python','excluded'),entry('Git','high')]);
});

test('network failure retains the exact save ID and payload until acknowledged retry', async () => {
  let attempts = 0;
  const h = harness([], p => {
    if (p.action === 'get') return snapshot();
    if (++attempts === 1) throw new Error('가상 통신 실패');
    return {...snapshot(p.items, 2), saved:true, replay:true};
  });
  const {host} = h.mount(); await settle(); await manual(host, '회계');
  await control(host, '키워드 저장').click();
  assert.equal(control(host, '키워드 저장').disabled, false); assert.match(host.textContent, /저장하지 않은 변경/);
  await control(host, '키워드 저장').click();
  const calls = h.calls.filter(p => p.action === 'save');
  assert.deepEqual(calls[0], calls[1]); assert.equal(calls[0].request_id, 'request-1');
  assert.equal(control(host, '키워드 저장').disabled, true); assert.match(host.textContent, /저장본과 같아요/);
});

test('a missing saved acknowledgement keeps the draft; changed payload gets a new ID', async () => {
  const h = harness([], p => snapshot(p.items || [], 1));
  const {host} = h.mount(); await settle(); await manual(host, '회계');
  await control(host, '키워드 저장').click(); assert.equal(control(host, '키워드 저장').disabled, false);
  assert.match(host.textContent, /저장 완료를 확인하지 못했어요/);
  await manual(host, '품질'); await control(host, '키워드 저장').click();
  const saves = h.calls.filter(p => p.action === 'save'); assert.notEqual(saves[0].request_id, saves[1].request_id);
});

test('edits during save stay dirty after the earlier payload succeeds', async () => {
  const gate = deferred(); let sent;
  const h = harness([], p => p.action === 'get' ? snapshot() : (sent = p, gate.promise));
  const {host} = h.mount(); await settle(); await manual(host, '품질');
  const pending = control(host, '키워드 저장').click();
  await priority(host, '품질', 'high'); await manual(host, '교육');
  gate.resolve({...snapshot(sent.items, 2), saved:true}); await pending;
  assert.deepEqual(items(host), ['품질','교육']); assert.equal(control(host, '키워드 저장').disabled, false);
  assert.match(host.textContent, /저장하지 않은 변경/); assert.match(h.notices.at(-1), /아직 초안/);
});

test('revision conflict blocks overwrite and reload is explicit; failed reload keeps draft', async () => {
  let getCount = 0;
  const h = harness([], p => {
    if (p.action === 'save') throw Object.assign(new Error('수정 충돌'), {status:409});
    if (++getCount === 2) throw new Error('재조회 실패');
    return getCount === 1 ? snapshot() : snapshot([entry('다른 화면 저장본')], 3);
  });
  const {host} = h.mount(); await settle(); await manual(host, '내 초안');
  await control(host, '키워드 저장').click();
  assert.deepEqual(items(host), ['내 초안']); assert.equal(control(host, '키워드 저장').disabled, true);
  const b = h.mount(); assert.deepEqual(items(b.host), ['내 초안']); assert.equal(h.calls.length, 2);
  await control(host, '초안 대신 저장본 불러오기').click(); assert.deepEqual(items(host), ['내 초안']);
  await control(host, '초안 대신 저장본 불러오기').click(); assert.deepEqual(items(host), ['다른 화면 저장본']);
  assert.equal(control(host, '키워드 저장').disabled, true);
});

test('a remote revision seen by analysis preserves dirty edits and signals conflict', async () => {
  const h = harness([], p => p.action === 'get' ? snapshot() : analysisResult(['후보'], [entry('원격')], 2));
  const {host} = h.mount(); await settle(); await manual(host, '내 초안');
  await control(host, 'Codex로 강점·직무 분석').click(); assert.deepEqual(items(host), ['내 초안','후보']);
  assert.equal(control(host, '키워드 저장').disabled, true); assert.match(host.textContent, /저장본이 바뀌었어요/);
});

test('tabs support keyboard navigation and unique IDs; source text stays literal and collapsible', async () => {
  const attack = '<img src=x onerror=alert(1)>';
  const data = analysisResult([attack]); data.candidates[0].evidence[0] = {title:attack,quote:'<script>alert(2)</script>'};
  const h = harness([], p => p.action === 'get' ? snapshot() : data);
  const a = h.mount(); await settle(); const b = h.mount();
  await control(a.host, 'Codex로 강점·직무 분석').click();
  const details = walk(a.host).find(n => n.tagName === 'DETAILS'); assert(!details.open);
  assert.equal(walk(a.host).find(n => n.tagName === 'BLOCKQUOTE').textContent, '<script>alert(2)</script>');
  assert(!walk(a.host).some(n => ['IMG','SCRIPT'].includes(n.tagName)));
  const tablist = walk(a.host).find(n => n.attributes.role === 'tablist');
  const tabs = walk(a.host).filter(n => n.attributes.role === 'tab'); tabs[1].focus();
  await tablist.fire('keydown', {key:'ArrowRight'}); assert.equal(h.document.activeElement, tabs[2]);
  assert.equal(tabs[2].attributes['aria-selected'], 'true');
  await tablist.fire('keydown', {key:'Home'}); assert.equal(h.document.activeElement, tabs[0]);
  await tablist.fire('keydown', {key:'End'}); assert.equal(h.document.activeElement, tabs[2]);
  const ids = [...walk(a.host), ...walk(b.host)].map(n => n.id).filter(Boolean);
  assert.equal(new Set(ids).size, ids.length);
  let prevented = false; h.events.beforeunload[0]({preventDefault(){prevented = true;}}); assert(prevented);
});

test('queued analysis polls progress, preserving edits and showing categories, reasons and evidence', async () => {
  const saved = [entry('Python','excluded'),entry('협업')]; let polls = 0;
  const running = {analysis_id:'analysis-1',status:'running',progress:{completed:1,total:3}};
  const result = analysisResult(['Python','협업','품질 직무','설비 관리'],saved);
  result.candidates[1].category = 'strength'; result.candidates[1].reason = '<script>제안 이유</script>';
  result.candidates[2].category = 'role'; result.candidates[3].category = 'skill';
  const h = harness(saved,p => p.action === 'get' ? snapshot(saved) : p.action === 'analyze' ? {...running,status:'queued'} : ++polls === 1 ? running : result);
  const {host} = h.mount(); await settle();
  await control(host,'Codex로 강점·직무 분석').click();
  assert.match(host.textContent,/Codex 분석 대기/); assert.equal(h.timers.size,1);
  assert.equal([...h.timers.values()][0].delay,1500);
  assert.equal(control(host,'Codex로 강점·직무 분석').disabled,true);
  await priority(host,'협업','high'); await manual(host,'직접 입력');
  const input = walk(host).find(n => n.tagName === 'INPUT'); input.value = '입력 중'; await input.fire('input');
  input.focus(); await h.tick(); assert.match(host.textContent,/1 \/ 3/);
  assert.equal(h.document.activeElement,input); assert.equal(walk(host).find(n => n.tagName === 'PROGRESS').value,1);
  await h.tick(); assert.equal(h.timers.size,0); assert.equal(totalItems(host),5);
  assert.equal(input.value,'입력 중'); assert.equal(h.document.activeElement,input);
  assert.deepEqual(walk(host).filter(n => n.attributes.role === 'tab').map(n => n.textContent),['우선 1','보통 3','제외 1']);
  assert.deepEqual(new Set(byClass(host,'career-keywords-category').map(n => n.textContent)),new Set(['강점','직무 제안','기술·분야']));
  assert(byClass(host,'career-keywords-reason').some(n => n.textContent === '<script>제안 이유</script>'));
  assert(!walk(host).some(n => n.tagName === 'SCRIPT'));
  assert(!h.calls.some(p => ['save','extract'].includes(p.action)));
  assert.match(host.textContent,/저장하지 않은 변경/);
});

test('reload restores a running analysis without creating another request', async () => {
  const job = {analysis_id:'restored-job',status:'running',progress:{completed:2,total:5}};
  const h = harness([],p => p.action === 'get' ? {...snapshot(),last_analysis:job} : analysisResult(['역할 분석'],[],1,{analysis_id:'restored-job'}));
  const a = h.mount(); await settle(); assert.match(a.host.textContent,/2 \/ 5/);
  await manual(a.host,'복원 중 초안'); a.instance.unmount(); assert.equal(h.timers.size,0);
  const b = h.mount(); await h.tick();
  assert.deepEqual(items(b.host),['복원 중 초안','역할 분석']);
  assert.deepEqual(h.calls.map(p => p.action),['get','analysis']);
  assert.equal(h.calls[1].analysis_id,'restored-job'); assert.equal(h.timers.size,0);
});

test('get caches complete ready reasons, and a ready summary retrieves its result', async () => {
  const saved = [entry('운영 기획')], ready = analysisResult(['운영 기획'],saved);
  ready.candidates[0].category = 'role'; ready.candidates[0].reason = '운영 흐름을 개선한 기록이 있어요.';
  const full = harness(saved,() => ({...snapshot(saved),last_analysis:ready}));
  const a = full.mount(); await settle();
  assert.equal(byClass(a.host,'career-keywords-reason')[0].textContent,'운영 흐름을 개선한 기록이 있어요.');
  assert.equal(control(a.host,'키워드 저장').disabled,true); assert.equal(full.timers.size,0);
  const summary = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:{analysis_id:'analysis-1',status:'ready'}} : ready);
  const b = summary.mount(); await settle(); assert.equal(summary.timers.size,1);
  await summary.tick(); assert.equal(byClass(b.host,'career-keywords-reason')[0].textContent,'운영 흐름을 개선한 기록이 있어요.');
  assert.deepEqual(summary.calls.map(p => p.action),['get','analysis']);
});

test('poll network failures pause after bounded retries and resume the same job without fallback', async () => {
  let recover = false;
  const job = {analysis_id:'analysis-1',status:'running'};
  const h = harness([],p => {
    if (p.action === 'get') return snapshot();
    if (p.action === 'analyze') return job;
    if (!recover) throw new Error('가상 서버 연결 실패');
    return analysisResult(['기획 제안']);
  });
  const {host} = h.mount(); await settle(); await manual(host,'초안');
  await control(host,'Codex로 강점·직무 분석').click();
  await h.tick(3); assert.equal(h.timers.size,0); assert.match(host.textContent,/가상 서버 연결 실패/);
  assert.equal(control(host,'분석 상태 다시 확인').hidden,false); assert.deepEqual(items(host),['초안']);
  const count = h.calls.length; await h.tick(10); assert.equal(h.calls.length,count);
  recover = true; await control(host,'분석 상태 다시 확인').click();
  assert.deepEqual(items(host),['초안','기획 제안']); assert.equal(control(host,'분석 상태 다시 확인').hidden,true);
  assert.equal(h.calls.filter(p => p.action === 'analyze').length,1);
  assert(h.calls.filter(p => p.action === 'analysis').every(p => p.analysis_id === job.analysis_id));
  assert(!h.calls.some(p => p.action === 'extract'));
});

test('ambiguous analysis start retries its ID, while a reported server error permits a fresh analysis', async () => {
  let attempts = 0;
  const h = harness([],p => {
    if (p.action === 'get') return snapshot();
    attempts++;
    if (attempts === 1) throw new Error('요청 응답 유실');
    if (attempts === 2) return {analysis_id:'failed-job',status:'error',error:'Codex 연결 실패'};
    return analysisResult(['새 제안']);
  });
  const {host} = h.mount(); await settle(); await manual(host,'기존 초안');
  await control(host,'Codex로 강점·직무 분석').click(); assert.match(host.textContent,/요청 응답 유실/);
  await control(host,'Codex로 강점·직무 분석').click(); assert.match(host.textContent,/Codex 연결 실패/);
  assert.deepEqual(items(host),['기존 초안']); assert.equal(h.timers.size,0);
  await control(host,'Codex로 강점·직무 분석').click(); assert.deepEqual(items(host),['기존 초안','새 제안']);
  const starts = h.calls.filter(p => p.action === 'analyze');
  assert.equal(starts[0].request_id,starts[1].request_id); assert.notEqual(starts[1].request_id,starts[2].request_id);
});

test('a terminal poll error keeps previous reasons and drafts without synthesizing replacement results', async () => {
  const saved = [entry('이전 제안')], ready = analysisResult(['이전 제안'],saved);
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} : p.action === 'analyze' ? {analysis_id:'next-job',status:'queued'} :
    p.analysis_id === ready.analysis_id ? ready : {analysis_id:'next-job',status:'error',error:'실제 분석 실패'});
  const {host} = h.mount(); await settle(); const reason = byClass(host,'career-keywords-reason')[0].textContent;
  await manual(host,'수동 초안'); await control(host,'Codex로 강점·직무 분석').click(); await h.tick();
  assert.match(host.textContent,/실제 분석 실패/); assert.equal(h.timers.size,0);
  assert.deepEqual(items(host),['수동 초안','이전 제안']); assert.equal(byClass(host,'career-keywords-reason')[0].textContent,reason);
  assert.equal(control(host,'Codex로 강점·직무 분석').disabled,false);
  assert.equal(h.calls.filter(p => p.action === 'analysis' && p.analysis_id === ready.analysis_id).length,1);
});

test('unmount clears timers and ignores a late poll; remount resumes the current job', async () => {
  const gate = deferred(); let polls = 0;
  const h = harness([],p => p.action === 'get' ? snapshot() : p.action === 'analyze' ? {analysis_id:'analysis-1',status:'running'} : ++polls === 1 ? gate.promise : analysisResult(['다시 연결한 제안']));
  const a = h.mount(); await settle(); await control(a.host,'Codex로 강점·직무 분석').click();
  const inFlight = h.tick(); a.instance.unmount(); assert.equal(h.timers.size,0);
  gate.resolve(analysisResult(['늦게 도착한 제안'])); await inFlight; assert.equal(h.timers.size,0);
  const b = h.mount(); assert.equal(totalItems(b.host),0); await h.tick();
  assert.deepEqual(items(b.host),['다시 연결한 제안']); assert.equal(h.calls.filter(p => p.action === 'get').length,1);
  b.instance.unmount(); await h.tick(5); assert.equal(h.timers.size,0);
});

test('detached hosts stop polling even when their controller was not explicitly unmounted', async () => {
  const h = harness([],p => p.action === 'get' ? snapshot() : {analysis_id:'analysis-1',status:'running'});
  const {host} = h.mount(); await settle(); await control(host,'Codex로 강점·직무 분석').click();
  h.document.body.replaceChildren(); const count = h.calls.length; await h.tick();
  assert.equal(h.calls.length,count); assert.equal(h.timers.size,0);
});

test('long running jobs eventually pause, and explicit resume can retrieve completion', async () => {
  let finished = false;
  const h = harness([],p => p.action === 'get' ? snapshot() : finished ? analysisResult(['장기 분석 제안']) : {analysis_id:'analysis-1',status:'running',progress:{completed:1,total:2}});
  const {host} = h.mount(); await settle(); await control(host,'Codex로 강점·직무 분석').click();
  await h.tick(1200); assert.equal(h.timers.size,0); assert.match(host.textContent,/오래 걸려 자동 조회를 멈췄어요/);
  assert.match(host.textContent,/서버의 분석은 계속될 수 있어요/);
  finished = true; await control(host,'분석 상태 다시 확인').click(); assert.deepEqual(items(host),['장기 분석 제안']);
});

test('saving during analysis retains the newer revision and in-flight priority edits', async () => {
  const saved = [entry('품질')];
  const h = harness(saved,p => p.action === 'get' ? snapshot(saved) : p.action === 'analyze' ? {analysis_id:'analysis-1',status:'queued'} : p.action === 'save' ? {...snapshot(p.items,2),saved:true} : analysisResult(['품질','역할 제안'],saved,1));
  const {host} = h.mount(); await settle(); await control(host,'Codex로 강점·직무 분석').click();
  await priority(host,'품질','high'); await control(host,'키워드 저장').click(); await manual(host,'편집 초안'); await h.tick();
  assert.deepEqual(items(host),['품질','편집 초안','역할 제안']);
  assert.equal(control(host,'키워드 저장').disabled,false); assert.equal(control(host,'초안 대신 저장본 불러오기').hidden,true);
  await control(host,'키워드 저장').click(); assert.equal(h.calls.filter(p => p.action === 'save')[1].revision,2);
});

test('explicit conflict reload caches reasons without reintroducing discarded suggestions', async () => {
  let reads = 0; const saved = [entry('저장한 선택')], ready = analysisResult(['저장한 선택','미저장 제안'],saved,3);
  const h = harness([],p => {
    if (p.action === 'save') throw Object.assign(new Error('충돌'),{status:409});
    return ++reads === 1 ? snapshot() : {...snapshot(saved,3),last_analysis:ready};
  });
  const {host} = h.mount(); await settle(); await manual(host,'버릴 초안'); await control(host,'키워드 저장').click();
  await control(host,'초안 대신 저장본 불러오기').click();
  assert.deepEqual(items(host),['저장한 선택']); assert.equal(byClass(host,'career-keywords-reason').length,1);
  assert.equal(control(host,'키워드 저장').disabled,true);
});

test('native prepared analysis is explained without web polling and permits a new analysis', async () => {
  const h = harness([],p => p.action === 'get' ? {...snapshot(),last_analysis:{analysis_id:'native-job',status:'prepared',progress:{completed:1,total:3}}} : analysisResult(['웹 분석 제안']));
  const {host} = h.mount(); await settle();
  assert.match(host.textContent,/Codex에서 분석 중인 자료예요/);
  assert.equal(h.timers.size,0); assert.equal(control(host,'Codex로 강점·직무 분석').disabled,false);
  await h.tick(10); assert.equal(h.calls.length,1);
  await control(host,'Codex로 강점·직무 분석').click(); assert.deepEqual(items(host),['웹 분석 제안']);
  assert.deepEqual(h.calls.map(p => p.action),['get','analyze']);
});

test('server scope invalidation removes cached evidence while retaining drafts and exclusions', async () => {
  const saved = [entry('이전 제안'),entry('제외한 선택','excluded')], ready = analysisResult(['이전 제안','제외한 선택'],saved);
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} : p.action === 'analyze' ? {analysis_id:'scoped-job',status:'running'} :
    {analysis_id:'scoped-job',status:'error',candidates:[],error:'자료의 활용 범위가 바뀌었어요.'});
  const {host} = h.mount(); await settle(); assert.equal(byClass(host,'career-keywords-reason').length,2);
  await manual(host,'현재 초안'); await control(host,'Codex로 강점·직무 분석').click(); await h.tick();
  assert.match(host.textContent,/자료의 활용 범위가 바뀌었어요/);
  assert.deepEqual(items(host),['현재 초안','이전 제안','제외한 선택']);
  assert.equal(byClass(host,'career-keywords-reason').length,0);
  assert.equal(byClass(host,'career-keywords-evidence').length,0);
  assert.equal(walk(host).find(n => n.attributes.role === 'tab' && n.textContent === '제외 1').textContent,'제외 1');
  assert.equal(h.timers.size,0); assert.equal(control(host,'키워드 저장').disabled,false);
});

test('reanalyzing 11 cached suggestions replaces untouched candidates instead of accumulating 21', async () => {
  const previous = ['공통 직무',...Array.from({length:10},(_,i) => `이전 직무 ${i}`)];
  const next = ['공통 직무',...Array.from({length:10},(_,i) => `새 직무 ${i}`)];
  const ready = analysisResult(next); ready.candidates.forEach(c => {c.reason = '새 분석의 추천 이유';});
  const h = harness([],p => p.action === 'get' ? {...snapshot(),last_analysis:analysisResult(previous)} : ready);
  const a = h.mount(); await settle(); assert.equal(totalItems(a.host),11);
  const b = h.mount(); await control(a.host,'Codex로 강점·직무 분석').click();
  assert.equal(totalItems(a.host),11); assert.deepEqual(items(a.host),next); assert.deepEqual(items(b.host),next);
  assert.equal(byClass(a.host,'career-keywords-reason').length,11);
  assert(byClass(a.host,'career-keywords-reason').every(n => n.textContent === '새 분석의 추천 이유'));
  assert.equal(control(a.host,'키워드 저장').disabled,false);
});

test('replacement preserves saved normal and excluded terms, manual entries and in-flight priority choices', async () => {
  const saved = [entry('저장한 보통'),entry('저장한 제외','excluded')];
  const previous = ['미편집 후보','우선 선택','제외 선택','보통으로 되돌린 선택','저장한 보통','저장한 제외'];
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:analysisResult(previous,saved)} :
    p.action === 'analyze' ? {analysis_id:'analysis-1',status:'running'} : analysisResult(['새 제안'],saved));
  const {host} = h.mount(); await settle(); await control(host,'Codex로 강점·직무 분석').click();
  await priority(host,'우선 선택','high'); await priority(host,'제외 선택','excluded');
  await priority(host,'보통으로 되돌린 선택','high');
  await control(host,'우선 2').click(); await priority(host,'보통으로 되돌린 선택','normal');
  await manual(host,'직접 추가'); await h.tick();
  assert.equal(totalItems(host),7); assert(!items(host).includes('미편집 후보'));
  assert.deepEqual(new Set(items(host)),new Set(['저장한 보통','저장한 제외','우선 선택','제외 선택','보통으로 되돌린 선택','직접 추가','새 제안']));
  assert.deepEqual(walk(host).filter(n => n.attributes.role === 'tab').map(n => n.textContent),['우선 1','보통 4','제외 2']);
});

test('successfully saved automatic suggestions become explicit choices retained on reanalysis', async () => {
  let saved = [], revision = 1;
  const h = harness([],p => p.action === 'get' ? {...snapshot(),last_analysis:analysisResult(['저장할 보통'])} :
    p.action === 'save' ? (saved = p.items, revision++, {...snapshot(saved,revision),saved:true}) : analysisResult(['새 직무'],saved,revision));
  const {host} = h.mount(); await settle(); await control(host,'키워드 저장').click();
  assert.equal(control(host,'키워드 저장').disabled,true);
  await control(host,'Codex로 강점·직무 분석').click();
  assert.deepEqual(items(host),['저장할 보통','새 직무']); assert.equal(totalItems(host),2);
});

test('a failed save still preserves explicitly chosen suggestions and its retry payload ID', async () => {
  let saves = 0;
  const h = harness([],p => {
    if (p.action === 'get') return {...snapshot(),last_analysis:analysisResult(['저장하려 한 선택'])};
    if (p.action === 'analyze') return analysisResult([]);
    if (++saves === 1) throw new Error('응답 유실');
    return {...snapshot(p.items,2),saved:true};
  });
  const {host} = h.mount(); await settle(); await control(host,'키워드 저장').click();
  await control(host,'Codex로 강점·직무 분석').click(); assert.deepEqual(items(host),['저장하려 한 선택']);
  await control(host,'키워드 저장').click();
  const payloads = h.calls.filter(p => p.action === 'save'); assert.deepEqual(payloads[0],payloads[1]);
});

test('an empty new analysis removes only unchosen proposals, freeing capacity for later results', async () => {
  let next = analysisResult([]);
  const previous = Array.from({length:60},(_,i) => `이전 ${i}`);
  const h = harness([],p => p.action === 'get' ? {...snapshot(),last_analysis:analysisResult(previous)} : next);
  const {host} = h.mount(); await settle(); await manual(host,'수동 선택');
  await control(host,'Codex로 강점·직무 분석').click(); assert.deepEqual(items(host),['수동 선택']);
  next = analysisResult(Array.from({length:60},(_,i) => `다음 ${i}`));
  await control(host,'Codex로 강점·직무 분석').click(); assert.equal(totalItems(host),61);
  assert.equal(items(host)[0],'수동 선택');
});

test('job discovery requires a saved non-excluded draft, passes its revision, and tracks discovery busy state', async () => {
  let saved = [entry('품질')], revision = 1, busy = false, changed;
  const h = harness(saved,p => p.action === 'save' ? (saved = p.items, revision++, {...snapshot(saved,revision),saved:true}) : snapshot(saved,revision));
  const requests = [], changes = [];
  h.window.CareerDiscovery = {isBusy:() => busy, subscribe:fn => {changed = fn; return () => {};}, start:async rev => {requests.push(rev);}};
  h.window.CareerKeywords.subscribe(state => changes.push(state));
  const {host} = h.mount(); await settle();
  const cta = control(host,'이 키워드로 공고 찾기'); assert.equal(cta.disabled,false);
  await manual(host,'직접 추가'); assert.equal(cta.disabled,true); await cta.click(); assert.deepEqual(requests,[]);
  assert.match(host.textContent,/변경을 먼저 저장/);
  await control(host,'키워드 저장').click(); assert.equal(cta.disabled,false);
  await cta.click(); assert.deepEqual(requests,[2]); assert.equal(h.window.location.hash,'jobs');
  assert.equal(changes.at(-1).revision,2); assert.equal(changes.at(-1).dirty,false);
  busy = true; changed(); assert.equal(cta.disabled,true);
  busy = false; changed(); assert.equal(cta.disabled,false);
  const input = walk(host).find(n => n.tagName === 'INPUT'); input.value = '아직 입력 중'; await input.fire('input');
  assert.equal(cta.disabled,true); assert.equal(changes.at(-1).dirty,true);
  input.value = ''; await input.fire('input');
  await priority(host,'품질','excluded'); await priority(host,'직접 추가','excluded'); await control(host,'키워드 저장').click();
  assert.equal(cta.disabled,true); assert.match(host.textContent,/우선 또는 보통 키워드를 하나 이상/);
});

test('browser: tutorial links to the keyword editor which preserves drafts through polling/navigation and fits mobile',
  {skip:process.env.CAREER_FRONTEND_BROWSER !== '1'}, async () => {
    const {chromium} = require('playwright');
    const browser = await chromium.launch({channel:'chrome', headless:true});
    try {
      const page = await browser.newPage({viewport:{width:1280,height:900}}), errors = [], calls = [];
      page.on('pageerror', e => errors.push(e.message)); page.on('dialog', d => d.accept());
      let saved = [], revision = 1, analysisPolls = 0;
      const state = {product_mode:'career', profile:{resume:'가상 취업 자료'}, codex:{}, jobs:[], applications:[], sources:[], tasks:[], memories:[],
        workspace:{path:'/synthetic/keywords',confirmed:false}, settings:{}, materials:{counts:{shared:1,personal:0},documents:[]}};
      await page.route('**/*', async route => {
        const pathname = new URL(route.request().url()).pathname;
        if (pathname === '/api/session') return route.fulfill({json:{token:'synthetic-token'}});
        if (pathname === '/api/state') return route.fulfill({json:state});
        if (pathname === '/api/career-discovery') return route.fulfill({json:{discovery:null}});
        if (pathname === '/api/career-keywords') {
          const payload = route.request().postDataJSON(); calls.push(payload);
          if (payload.action === 'analyze') return route.fulfill({json:{analysis_id:'analysis-1',status:'queued',progress:{completed:0,total:2}}});
          if (payload.action === 'analysis') return route.fulfill({json:++analysisPolls < 2 ?
            {analysis_id:'analysis-1',status:'running',progress:{completed:1,total:2}} : analysisResult(['품질 관리','<img src=x onerror=alert(1)>'],saved,revision)});
          if (payload.action === 'save') { saved = payload.items; revision++; return route.fulfill({json:{...snapshot(saved,revision),saved:true}}); }
          return route.fulfill({json:snapshot(saved,revision)});
        }
        const file = path.resolve(root, 'static', pathname === '/' ? 'index.html' : pathname.slice(1));
        if (file.startsWith(path.join(root,'static') + path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) {
          const type = {'.html':'text/html','.css':'text/css','.js':'application/javascript','.webp':'image/webp'}[path.extname(file)] || 'application/octet-stream';
          return route.fulfill({body:fs.readFileSync(file),contentType:type});
        }
        return route.abort();
      });
      await page.goto('http://127.0.0.1:18975/#jobs?view=keywords');
      const profile = page.locator('#profile-career-keywords');
      await profile.getByRole('button',{name:'Codex로 강점·직무 분석',exact:true}).click();
      await profile.getByLabel('키워드 직접 추가',{exact:true}).fill('직접 입력'); await profile.getByRole('button',{name:'추가',exact:true}).click();
      await profile.getByLabel('품질 관리 우선순위',{exact:true}).selectOption('high');
      await page.locator('#job-keywords-back').click(); await profile.waitFor({state:'hidden'});
      await page.locator('a[data-view=tutorial]').click();
      await page.getByRole('button',{name:'초기 설정 다시 보기',exact:true}).click();
      await page.getByRole('button',{name:'내 자료로 시작하기',exact:true}).click();
      await page.getByRole('button',{name:'등록된 자료로 계속하기',exact:true}).click();
      const tutorial = page.locator('.onboarding-panel');
      await tutorial.getByRole('heading',{name:'내 자료로 준비를 시작했어요.',exact:true}).waitFor();
      await tutorial.getByRole('link',{name:'중요한 경험 고르기',exact:true}).click();
      await page.locator('#experience-catalog').waitFor();
      await page.locator('a[data-view=jobs]').click();
      await page.locator('#job-keywords-entry:visible, #job-keywords-setup:visible').click();
      await profile.waitFor();
      assert.equal(await profile.locator('.career-keywords-term').count(), 3);
      await profile.getByLabel('키워드 직접 추가',{exact:true}).fill('아직 입력 중');
      // Two state polls cannot reconstruct either editor or start another analysis.
      const input = profile.getByLabel('키워드 직접 추가',{exact:true});
      await input.evaluate(el => {window.keywordInput = el; el.focus(); el.setSelectionRange(1,3);});
      await page.waitForTimeout(6500);
      assert.deepEqual(await input.evaluate(el => ({same:el === window.keywordInput,start:el.selectionStart,end:el.selectionEnd})), {same:true,start:1,end:3});
      assert.equal(calls.filter(c => c.action === 'analyze').length, 1); assert.equal(calls.filter(c => c.action === 'get').length, 1);
      assert.equal(calls.filter(c => c.action === 'analysis').length,2);
      assert.equal(await profile.locator('.career-keywords-category').count(),2);
      assert.equal(await profile.locator('.career-keywords-reason').count(),2);
      assert.equal(await profile.locator('img,script').count(),0);
      assert.equal(await profile.locator('.career-keywords-evidence').first().evaluate(el => el.open),false);
      for (const width of [1280,768,390,320]) {
        await page.setViewportSize({width,height:900});
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1),false,`keyword editor overflow at ${width}`);
        if (process.env.CAREER_KEYWORDS_SCREENSHOT_DIR && [1280,390].includes(width)) {
          await profile.screenshot({path:path.join(process.env.CAREER_KEYWORDS_SCREENSHOT_DIR,`keyword-editor-${width}.png`)});
        }
      }
      await profile.getByRole('button',{name:'키워드 저장',exact:true}).click();
      await page.waitForFunction(() => document.querySelector('#profile-career-keywords [role=status]')?.textContent === '저장본과 같아요.');
      assert.equal(saved.find(i => i.term === '품질 관리').priority,'high'); assert.equal(saved.length,3);
      // Keyword editing remains optional: the original handoff is still available.
      await page.setViewportSize({width:1280,height:900});
      await page.locator('a[data-view=tutorial]').click();
      for (const width of [1280,390,320]) {
        await page.setViewportSize({width,height:900});
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1),false,`tutorial overflow at ${width}`);
        if (process.env.CAREER_KEYWORDS_SCREENSHOT_DIR && [1280,390].includes(width)) {
          await tutorial.screenshot({path:path.join(process.env.CAREER_KEYWORDS_SCREENSHOT_DIR,`tutorial-${width}.png`)});
        }
      }
      await page.getByRole('button',{name:'Codex 작성 안내',exact:true}).click();
      await page.getByRole('heading',{name:'요청문을 복사하고 Codex를 여세요.',exact:true}).waitFor();
      await page.evaluate(() => {location.hash = 'jobs?view=keywords';});
      await profile.waitFor(); assert.equal(await profile.getByLabel('키워드 직접 추가',{exact:true}).inputValue(),'아직 입력 중');
      for (const width of [1280,390,320]) {
        await page.setViewportSize({width,height:900});
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1),false,`profile overflow at ${width}`);
        if (process.env.CAREER_KEYWORDS_SCREENSHOT_DIR && [1280,390].includes(width)) {
          await profile.screenshot({path:path.join(process.env.CAREER_KEYWORDS_SCREENSHOT_DIR,`profile-${width}.png`)});
        }
      }
      assert.deepEqual(errors,[]);
    } finally { await browser.close(); }
  });

test('server pipeline update adopts saved keywords once without starting analysis', async () => {
  const saved = [entry('기존 관심','high')], current = [...saved,entry('새 강점')];
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(current,2)} : assert.fail('no mutation'));
  const {host} = h.mount(); await settle();
  h.window.CareerKeywords.update({keyword_preferences:snapshot([...current,entry('추가 직무')],3)}); await settle();
  assert.deepEqual(items(host),['기존 관심','새 강점','추가 직무']);
  assert(h.calls.every(p => p.action === 'get'));
});

test('pipeline updates keep unsaved priority and input cursor; late evidence cannot erase edits', async () => {
  const response = deferred(); let gets = 0;
  const h = harness([entry('기존 관심')],p => ++gets === 1 ? snapshot([entry('기존 관심')],1) : response.promise);
  const {host} = h.mount(); await settle();
  h.window.CareerKeywords.update({keyword_preferences:snapshot([entry('기존 관심'),entry('새 강점')],2)});
  await priority(host,'기존 관심','high');
  const input = walk(host).find(n => n.tagName === 'INPUT'); input.value='편집 중'; input.focus(); await input.fire('input');
  response.resolve({...snapshot([entry('기존 관심'),entry('새 강점')],2),last_analysis:analysisResult(['후보'])}); await settle();
  h.window.CareerKeywords.update({keyword_preferences:snapshot([entry('서버 새 저장본')],3)});
  assert.equal(input.value,'편집 중'); assert.equal(h.document.activeElement,input);
  await control(host,'우선 1').click();
  assert.deepEqual(items(host),['기존 관심','새 강점']);
  const card = byClass(host,'career-keywords-card').find(c => c.children[0].textContent === '기존 관심');
  assert.equal(walk(card).find(n => n.tagName === 'SELECT').value,'high');
  assert.equal(h.calls.filter(p => p.action === 'get').length,2);
});

test('removed native keywords stay removed when the latest analysis is restored', async () => {
  const result = analysisResult(['되살리지 않기','새 제안'],[],2);
  const h = harness([],() => ({...snapshot([],2),dismissed_terms:['되살리지 않기'],last_analysis:result}));
  const {host} = h.mount(); await settle();
  assert.deepEqual(items(host),['새 제안']);
});

test('same-revision scope changes clear evidence only, preserving dirty priorities, input and save payload', async () => {
  const saved = [entry('기존 선택'),entry('제외 선택','excluded')], ready = analysisResult(['기존 선택','제외 선택'],saved);
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} :
    p.action === 'save' ? {...snapshot(p.items,2),saved:true} : ready);
  const {host} = h.mount(); await settle();
  h.window.CareerKeywords.update(sourceState(saved)); await settle();
  await priority(host,'기존 선택','high'); await manual(host,'직접 고른 초안');
  const input = walk(host).find(n => n.tagName === 'INPUT'); input.value='입력 중'; input.focus();
  input.selectionStart=1; input.selectionEnd=3; await input.fire('input');
  const calls = h.calls.length;
  const revoked = sourceState(saved,{materials:{documents:[{id:'doc1',scope:'personal',status:'active',sha256:'synthetic-sha',length:50}]}});
  h.window.CareerKeywords.update(revoked); await settle();
  assert.equal(byClass(host,'career-keywords-reason').length,0); assert.equal(byClass(host,'career-keywords-evidence').length,0);
  assert.deepEqual(new Set(items(host)),new Set(['기존 선택','제외 선택','직접 고른 초안']));
  assert.deepEqual(walk(host).filter(n => n.attributes.role === 'tab').map(n => n.textContent),['우선 1','보통 1','제외 1']);
  assert.equal(h.document.activeElement,input); assert.equal(input.value,'입력 중');
  assert.equal(input.selectionStart,1); assert.equal(input.selectionEnd,3);
  for (let i=0;i<100;i++) h.window.CareerKeywords.update(revoked);
  assert.equal(h.calls.length,calls); assert.equal(h.timers.size,0);
  await control(host,'키워드 저장').click();
  const payload = h.calls.find(p => p.action === 'save');
  assert.equal(payload.revision,1); assert(payload.items.some(i => i.term === '기존 선택' && i.priority === 'high'));
  assert(payload.items.some(i => i.term === '제외 선택' && i.priority === 'excluded'));
});

test('memory corrections and profile source edits invalidate quotes without another source fetch', async () => {
  for (const change of [{memories:[{id:'memory2',scope:'shared',status:'active',content:'정정한 합성 경험',supersedes:'memory1'}]},
    {profile:{role:'수정한 합성 직무',preferences:'합성 선호',resume:'합성 이력'}}]) {
    const saved = [entry('선택')], ready = analysisResult(['선택'],saved);
    const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} : ready);
    const {host} = h.mount(); await settle(); h.window.CareerKeywords.update(sourceState(saved)); await settle();
    await manual(host,'수동 초안'); const count = h.calls.length;
    h.window.CareerKeywords.update(sourceState(saved,change)); await settle();
    assert.equal(byClass(host,'career-keywords-evidence').length,0); assert.equal(byClass(host,'career-keywords-reason').length,0);
    assert.deepEqual(items(host),['수동 초안','선택']); assert.equal(h.calls.length,count);
  }
});

test('an interrupted analysis without candidates revalidates the displayed analysis and clears revoked quotes', async () => {
  const saved = [entry('이전 선택')], ready = analysisResult(['이전 선택'],saved);
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} :
    p.action === 'analyze' ? {analysis_id:'new-job',status:'running'} :
      {analysis_id:p.analysis_id,status:'error',error:p.analysis_id === ready.analysis_id ? '자료가 변경됐어요.' : '중단된 분석'});
  const {host} = h.mount(); await settle(); await priority(host,'이전 선택','high'); await manual(host,'현재 초안');
  await control(host,'Codex로 강점·직무 분석').click(); await h.tick(); await settle();
  assert.equal(byClass(host,'career-keywords-reason').length,0); assert.equal(byClass(host,'career-keywords-evidence').length,0);
  assert.deepEqual(new Set(items(host)),new Set(['현재 초안','이전 선택']));
  assert.equal(walk(host).find(n => n.attributes.role === 'tab' && n.textContent === '우선 1').textContent,'우선 1');
  assert.match(host.textContent,/중단된 분석/); assert.equal(h.timers.size,0);
  assert.equal(h.calls.filter(p => p.action === 'analysis' && p.analysis_id === ready.analysis_id).length,1);
  assert.equal(h.calls.filter(p => p.action === 'analyze').length,1);
});

test('late pipeline invalidation is applied while dirty, including an error without candidates', async () => {
  for (const explicit of [true,false]) {
    const saved = [entry('이전 선택')], ready = analysisResult(['이전 선택'],saved), response = deferred(); let gets=0;
    const h = harness(saved,p => p.action === 'get' ? (++gets === 1 ? {...snapshot(saved),last_analysis:ready} : response.promise) :
      {analysis_id:p.analysis_id,status:'error',candidates:[],error:'자료 철회'});
    const {host} = h.mount(); await settle();
    h.window.CareerKeywords.update({keyword_preferences:snapshot(saved,2)});
    await priority(host,'이전 선택','high'); await manual(host,'수동 선택');
    response.resolve({...snapshot(saved,2),last_analysis:{analysis_id:'failed-job',status:'error',error:'자료 변경',...(explicit ? {candidates:[]} : {})}});
    await settle();
    assert.equal(byClass(host,'career-keywords-reason').length,0); assert.equal(byClass(host,'career-keywords-evidence').length,0);
    assert.deepEqual(new Set(items(host)),new Set(['이전 선택','수동 선택']));
    assert.equal(walk(host).find(n => n.attributes.role === 'tab' && n.textContent === '우선 1').textContent,'우선 1');
    assert.equal(h.timers.size,0);
  }
});

test('a material change during an analysis request cannot restore late quotes or erase choices', async () => {
  const saved = [entry('보존할 선택')], ready = analysisResult(['보존할 선택'],saved), response=deferred();
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} : p.action === 'analyze' ? response.promise :
    p.analysis_id === ready.analysis_id ? ready : {analysis_id:p.analysis_id,status:'error',candidates:[],error:'자료 변경'});
  const {host} = h.mount(); await settle(); h.window.CareerKeywords.update(sourceState(saved)); await settle();
  const request = control(host,'Codex로 강점·직무 분석').click(); await manual(host,'분석 중 선택');
  h.window.CareerKeywords.update(sourceState(saved,{materials:{documents:[]}}));
  assert.equal(byClass(host,'career-keywords-evidence').length,0);
  response.resolve(analysisResult(['늦은 원문 제안'],saved,1,{analysis_id:'late-job'})); await request;
  assert.equal(byClass(host,'career-keywords-evidence').length,0); assert(!items(host).includes('늦은 원문 제안'));
  await h.tick();
  assert.deepEqual(items(host),['분석 중 선택','보존할 선택']); assert.equal(h.timers.size,0);
  assert.equal(h.calls.filter(p => p.action === 'analysis' && p.analysis_id === 'late-job').length,1);
});

test('an old pipeline get cannot replace an analysis started while it was in flight', async () => {
  const saved = [entry('기존 선택')], ready = analysisResult(['기존 선택'],saved), response=deferred(); let gets=0;
  const h = harness(saved,p => p.action === 'get' ? (++gets === 1 ? {...snapshot(saved),last_analysis:ready} : response.promise) :
    p.action === 'analyze' ? {analysis_id:'active-job',status:'running'} : analysisResult(['현재 분석 제안'],saved,2,{analysis_id:'active-job'}));
  const {host} = h.mount(); await settle(); h.window.CareerKeywords.update({keyword_preferences:snapshot(saved,2)});
  await control(host,'Codex로 강점·직무 분석').click();
  response.resolve({...snapshot(saved,2),last_analysis:ready}); await settle(); await h.tick();
  assert(items(host).includes('현재 분석 제안'));
  assert(h.calls.some(p => p.action === 'analysis' && p.analysis_id === 'active-job'));
});

test('evidence revalidation coalesces repeated state polls and cannot clear a newer result', async () => {
  const saved = [entry('기존 선택')], ready = analysisResult(['기존 선택'],saved), response=deferred();
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} : p.action === 'analyze' ?
    analysisResult(['새 분석 선택'],saved,1,{analysis_id:'new-ready'}) : response.promise);
  const {host} = h.mount(); await settle();
  const state = sourceState(saved); h.window.CareerKeywords.update(state);
  for (let i=0;i<100;i++) h.window.CareerKeywords.update(state);
  assert.equal(h.calls.filter(p => p.action === 'analysis').length,1);
  await control(host,'Codex로 강점·직무 분석').click();
  response.resolve({analysis_id:ready.analysis_id,status:'error',candidates:[],error:'이전 자료 철회'}); await settle();
  assert(items(host).includes('새 분석 선택')); assert.equal(byClass(host,'career-keywords-reason').length,1);
  assert.equal(h.calls.filter(p => p.action === 'analysis').length,1); assert.equal(h.timers.size,0);
});

test('source metadata ordering and search preference changes do not revoke valid evidence', async () => {
  const saved = [entry('기존 선택')], ready = analysisResult(['기존 선택'],saved);
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} : ready);
  const {host} = h.mount(); await settle();
  const state = sourceState(saved); state.materials.documents.push({id:'doc2',scope:'shared',status:'active',sha256:'other',length:20});
  h.window.CareerKeywords.update(state); await settle(); const count=h.calls.length;
  h.window.CareerKeywords.update({...state,materials:{documents:[...state.materials.documents].reverse()},
    discovery_preferences:{revision:5,role:'바뀐 검색 조건'},material_pipeline:{generation:2,status:'running',phase:'jobs'}});
  await settle(); assert.equal(byClass(host,'career-keywords-evidence').length,1); assert.equal(h.calls.length,count);
});

test('a queued evidence check waits for a connected view without adding idle polling', async () => {
  const saved = [entry('기존 선택')], ready = analysisResult(['기존 선택'],saved), response=deferred(); let checks=0;
  const h = harness(saved,p => p.action === 'get' ? {...snapshot(saved),last_analysis:ready} : ++checks === 1 ? response.promise :
    {analysis_id:p.analysis_id,status:'error',candidates:[],error:'자료 철회'});
  const a = h.mount(); await settle(); h.window.CareerKeywords.update(sourceState(saved));
  h.window.CareerKeywords.update(sourceState(saved,{material_pipeline:{generation:2,status:'error',phase:'keywords',error:'분석 중단'}}));
  assert.equal(checks,1); a.instance.unmount(); response.resolve(ready); await settle();
  assert.equal(checks,1); assert.equal(h.timers.size,0);
  const b = h.mount(); await settle();
  assert.equal(checks,2); assert.equal(byClass(b.host,'career-keywords-evidence').length,0);
  assert.deepEqual(items(b.host),['기존 선택']); assert.equal(h.timers.size,0);
});
