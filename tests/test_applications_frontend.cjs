// Run: node --test tests/test_applications_frontend.cjs (no external dependencies).
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');
const source = fs.readFileSync(path.join(__dirname, '../static/applications.js'), 'utf8');

// A small DOM adapter keeps these behavioral tests runnable without browser packages.
class Node {
  constructor(tag, document) {
    this.tagName = tag.toUpperCase(); this.document = document; this.children = [];
    this.dataset = {}; this.events = {}; this.attributes = {}; this.className = '';
    this.disabled = false; this.open = false; this._text = '';
    this.classList = {add:(...names) => { this.className += ' ' + names.join(' '); }};
  }
  set disabled(value) {
    this._disabled = value;
    if (value && this.document.activeElement === this) this.document.activeElement = this.document.body;
  }
  get disabled() { return this._disabled; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(n => n.textContent).join(''); }
  append(...nodes) { for (const n of nodes) { n.remove(); n.parent = this; this.children.push(n); } }
  replaceChildren(...nodes) { this.children.forEach(n => { n.parent = null; }); this.children = []; this._text = ''; this.append(...nodes); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, handler) { (this.events[name] ||= []).push(handler); }
  async dispatch(name, fields = {}) { for (const f of this.events[name] || []) await f({target:this, preventDefault(){}, ...fields}); }
  async click() { if (!this.disabled) { this.focus(); await this.dispatch('click'); } }
  focus() { this.document.activeElement = this; }
  select() { this.focus(); }
  scrollIntoView() { this.scrolled = true; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(n => n !== this); this.parent = null; }
  contains(node) { return node === this || this.children.some(n => n.contains(node)); }
  querySelectorAll(selector) {
    const match = selector.match(/^(\w+)?(?:\[data-([\w-]+)\])?$/);
    assert(match, 'Unexpected selector in test adapter: ' + selector);
    const key = match[2]?.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
    return new NodeList(walk(this).filter(n => (!match[1] || n.tagName === match[1].toUpperCase()) && (!key || key in n.dataset)));
  }
}
class NodeList {
  constructor(nodes) { nodes.forEach((node,index)=>{this[index]=node;}); this.length=nodes.length; }
  *[Symbol.iterator]() { for(let i=0;i<this.length;i++) yield this[i]; }
  item(index) { return this[index] || null; }
  forEach(callback) { for(let i=0;i<this.length;i++) callback(this[i],i,this); }
}
function walk(node) { return node.children.flatMap(n => [n, ...walk(n)]); }
function byClass(node, cls) { return walk(node).filter(n => n.className.split(/\s+/).includes(cls)); }
function byText(node, label, tag = 'BUTTON') { return walk(node).find(n => n.tagName === tag && n.textContent === label); }
function visible(node) {
  if (node.hidden) return '';
  const children = node.tagName === 'DETAILS' && !node.open ? node.children.filter(n => n.tagName === 'SUMMARY') : node.children;
  return node._text + children.map(visible).join('');
}
function freeze(value) { if (value && typeof value === 'object') { Object.values(value).forEach(freeze); Object.freeze(value); } return value; }

function harness(applications = [], hash = '#applications', overrides = {}) {
  const document = {activeElement:null, execCommand:() => true};
  const el = (tag, cls = '', value) => { const n = new Node(tag, document); n.className = cls; if (value != null) n.textContent = value; return n; };
  document.body = el('body'); const host = el('div'); document.body.append(host);
  const calls = {copies:[], posts:[], notices:[], errors:[], submitted:[], fetch:[], downloads:[], refresh:0};
  const hashes=[hash]; let cursor=0;
  const window = {location:{
    get hash() { return hashes[cursor]; },
    set hash(value) { if(String(value)===hashes[cursor]) return; hashes.splice(cursor+1); hashes.push(String(value)); cursor++; }
  }, history:{back(){if(cursor>0) cursor--;}, forward(){if(cursor+1<hashes.length) cursor++;}}};
  const navigator = {clipboard:{writeText:async value => { calls.copies.push(value); }}};
  const sandbox = {window, document, navigator, URLSearchParams, TextEncoder, Blob, crypto,
    URL:{createObjectURL:blob => { calls.downloads.push(blob); return 'blob:fixture'; }, revokeObjectURL(){}},
    setTimeout:fn => fn(), fetch:async (...args) => { calls.fetch.push(args); return {ok:true, blob:async () => 'UNMODIFIED STORED MARKDOWN'}; }};
  vm.runInNewContext(source, sandbox, {filename:'applications.js'});
  const ctx = {state:{applications, jobs:[{id:'j1',company:'가상 회사',title:'개발자'}]}, host, el,
    button:(label, run, cls) => { const b = el('button', cls, label); b.addEventListener('click', () => run(b)); return b; },
    text:value => value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value),
    arr:value => Array.isArray(value) ? value : [], formatDate:value => 'DATE:' + value,
    post:async (...args) => { calls.posts.push(args); }, notify:message => calls.notices.push(message),
    draftMarkdown:value => el('div', 'fixture-markdown', value), statuses:{done:'완료',error:'오류'},
    submittedVersion:a => {
      calls.submitted.push(a); const n = el('details', 'submitted-version');
      const input = el('textarea', 'fixture-submitted-input'); input.value = '';
      n.append(el('summary', '', '실제 제출본 등록 · 선택'), input); return n;
    },
    empty:(title, description, actions = []) => { const n = el('div', 'empty'); n.append(el('h3', '', title), el('p', '', description), ...actions); return n; }};
  ctx.action = async (key, control, run) => {
    if (control.disabled) return;
    control.disabled = true;
    try { await run(); calls.refresh++; sandbox.window.CareerApplications.render(ctx); }
    catch (e) { calls.errors.push(e.message); }
    finally { control.disabled = false; }
  };
  Object.assign(ctx, overrides);
  const render = () => window.CareerApplications.render(ctx);
  render();
  return {ctx, host, window, document, navigator, calls, render};
}
const exact = '  첫 줄😀\r\n\r\n**강조 기호도 본문**\t<img src=x onerror=alert(1)>  \n';
function application(overrides = {}) {
  return {id:'a/? 한글',job_id:'j1',status:'done',revision:3,pipeline_view:{status:'drafted'},
    text:'# 문항 1\nWRONG LEGACY BODY\n# 근거\nPRIVATE EVIDENCE',
    answers:[{number:1,question:'지원 동기',text:exact}],
    versions:[{id:'v1',markdown:'ARCHIVE MUST NOT CHANGE'}], ...overrides};
}
const selectedHash = '#applications?application=' + encodeURIComponent('a/? 한글');

test('partial draft names unanswered questions and keeps only actual answer copy controls', () => {
  const h = harness([freeze(application({missing_questions:[{number:2},{number:3}],
    writing_quality:{status:'unreviewed',reader_status:'reviewed',ready_to_use:false,
      missing_questions:[{number:2},{number:3}]}}))], selectedHash);
  const status = byClass(h.host, 'application-writing-status')[0].textContent;
  assert.match(status, /미작성 · 2·3번/);
  assert.match(status, /확인·검토 필요/);
  assert.equal(walk(h.host).filter(n => n.tagName === 'BUTTON' && n.textContent === '답변 본문 복사').length, 1);
  assert.equal(byClass(h.host, 'answer-body').length, 1);
  assert.equal(byClass(h.host, 'answer-body')[0].textContent, exact);
});

test('missing questions override an inconsistent ready flag without hiding saved text', () => {
  const h = harness([freeze(application({writing_quality:{status:'ready',reader_status:'reviewed',ready_to_use:true,
    missing_questions:[{number:2}]}}))], selectedHash);
  const status = byClass(h.host, 'application-writing-status')[0].textContent;
  assert.match(status, /미작성 · 2번/);
  assert(!status.includes('두 검토 완료'));
  assert.equal(byClass(h.host, 'answer-body')[0].textContent, exact);
});

test('completed review of saved questions is separate from unanswered form items', () => {
  for (const legacy of [false, true]) {
    const quality = {status:'unreviewed', reader_status:'reviewed', ready_to_use:false,
      questions:[{number:1,status:'ready'}], missing_questions:[{number:2},{number:3}]};
    if (!legacy) quality.answered_status = 'ready';
    const h = harness([freeze(application({writing_quality:quality}))], selectedHash);
    const status = byClass(h.host, 'application-writing-status')[0].textContent;
    assert.match(status, /작성한 1문항의 내용·근거 검토 · AI 내용 점검 완료/);
    assert.match(status, /미작성 · 2·3번/);
    assert.match(status, /나머지 문항 작성 필요/);
    assert(!status.includes('미검토'));
    assert(!status.includes('두 검토 완료'));
    assert(!status.includes('확인·검토 필요'));
    assert(!visible(byClass(h.host, 'application-warnings')[0]).includes('미검토'));
    assert.equal(byClass(h.host, 'answer-body')[0].textContent, exact);
  }
});

test('existing checklist warnings keep their own scope beside current writing reviews', () => {
  const a = application({writing_quality:{status:'ready',answered_status:'ready',
    reader_status:'reviewed',ready_to_use:true,questions:[{number:1,status:'ready'}]},
    reader_review:{status:'reviewed'},
    review:{checklist:{scope:{status:'check',note:'제출 전 사용자가 확인할 사항'}}}});
  const h = harness([freeze(a)], selectedHash), shown = visible(h.host);
  assert.match(shown, /이전 방식의 제출 점검 · 직접 확인 1개/);
  assert.match(shown, /제출 전 사용자가 확인할 사항/);
  assert.match(shown, /두 검토 완료/);
});

test('partial draft still discloses unresolved checks alongside remaining questions', () => {
  const h = harness([freeze(application({writing_quality:{status:'needs_confirmation',
    answered_status:'needs_confirmation', reader_status:'reviewed', ready_to_use:false,
    questions:[{number:1,status:'needs_confirmation'}], missing_questions:[{number:2}]}}))], selectedHash);
  const status = byClass(h.host, 'application-writing-status')[0].textContent;
  assert.match(status, /확인·검토 필요/);
  assert.match(status, /나머지 문항 작성 필요/);
  assert(!status.includes('두 검토 완료'));
});

test('company list keeps selection in the hash and separates generation from pipeline', () => {
  const apps = freeze([application(), application({id:'second',job_id:null,company:'다른 회사',title:'디자이너'})]);
  const h = harness(apps);
  assert.equal(byClass(h.host, 'application-list-item').length, 2);
  assert.equal(byClass(h.host, 'application-list-link')[0].href, selectedHash);
  assert.equal(byClass(h.host, 'answer-body').length, 0);
  assert.match(h.host.textContent, /1문항 중 1문항 저장/);
  assert.match(h.host.textContent, /지원 진행 · 아직 지원 전/);
  assert.equal(h.calls.submitted.length, 0);
  h.window.location.hash = selectedHash; h.render();
  assert.equal(byClass(h.host, 'application-document').length, 1);
  assert.equal(byClass(h.host, 'application-back')[0].href, '#applications');
  h.window.location.hash = '#applications'; h.render();
  assert.equal(byClass(h.host, 'application-list-item').length, 2);
});

test('selected first answer is open and exact; ID, reviews, judgment and versions are disclosed', () => {
  const a = freeze(application({analysis:'PRIVATE JUDGMENT',emphasis:'PRIVATE EMPHASIS'}));
  const h = harness([a], selectedHash);
  const body = byClass(h.host, 'answer-body')[0];
  assert.equal(body.textContent, exact);
  for (let n = body.parent; n && n !== h.host; n = n.parent) assert.notEqual(n.tagName, 'DETAILS');
  assert(!visible(h.host).includes(a.id));
  assert(!visible(h.host).includes('PRIVATE JUDGMENT'));
  assert(!visible(h.host).includes('PRIVATE EVIDENCE'));
  assert(!visible(h.host).includes('실제 제출본 등록'));
  assert.equal(h.calls.submitted[0], a, 'Parent helper receives the original object');
  assert.equal(byClass(h.host, 'application-title')[0].textContent, '가상 회사 · 개발자');
});

test('copy is byte-for-byte stored body through parent action refresh and preserves archives', async () => {
  const a = freeze(application()); const before = JSON.stringify(a);
  const h = harness([a], selectedHash);
  const panel = [...h.host.querySelectorAll('details[data-application-panel]')].find(n => n.dataset.applicationPanel === 'reviews');
  panel.open = true;
  await byText(h.host, '답변 본문 복사').click();
  assert.equal(h.calls.copies[0], exact);
  assert.equal(JSON.stringify(a), before);
  assert.equal(h.calls.posts.length, 0);
  assert.equal(h.calls.refresh, 1);
  assert.equal(h.window.location.hash, selectedHash);
  assert([...h.host.querySelectorAll('details[data-application-panel]')].find(n => n.dataset.applicationPanel === 'reviews').open);
  assert.equal(h.document.activeElement.dataset.applicationControl, 'copy-a/? 한글-1');
});

test('Q2 then Q1 always binds the matching pure body, including parent helper and refresh', async () => {
  const q1 = '  Q1 고유 본문\r\n**기호 보존**😀  \n';
  const q2 = '\tQ2 다른 본문\n\n끝  ';
  const a = freeze(application({answers:[{number:1,question:'첫 문항',text:q1},{number:2,question:'둘째 문항',text:q2}]}));
  for (const parentHelper of [false, true]) {
    const h = harness([a], selectedHash);
    if (parentHelper) {
      h.ctx.copyText = async value => { h.calls.copies.push(value); };
      h.navigator.clipboard.writeText = async () => { throw new Error('Parent helper must own copying'); };
      h.render();
    }
    const copy = async index => {
      await byClass(h.host, 'answer-jump-button')[index].click();
      const answer = byClass(h.host, 'answer-item')[0];
      await byText(answer, '답변 본문 복사').click();
    };
    await copy(1); await copy(0); await copy(1); await copy(0);
    assert.deepEqual(h.calls.copies, [q2,q1,q2,q1]);
    assert.deepEqual(h.calls.errors, []);
    assert.equal(h.calls.refresh, 4);
    assert.equal(h.calls.posts.length, 0);
    assert.equal(h.window.location.hash, selectedHash + '&question=1');
    const revised = '  Q1 최신 저장본\n';
    h.ctx.state = {...h.ctx.state,applications:[freeze({...a,answers:[{...a.answers[0],text:revised},a.answers[1]]})]};
    h.render(); await copy(1); await copy(0);
    assert.deepEqual(h.calls.copies.slice(-2), [q2,revised]);
    assert.equal(a.answers[0].text, q1);
    assert.equal(a.versions[0].markdown, 'ARCHIVE MUST NOT CHANGE');
  }
});

test('Codex request names application, company and question and preserves other bodies and versions', async () => {
  const h = harness([freeze(application())], selectedHash);
  await byText(h.host, '이 문항 수정 요청 복사').click();
  const prompt = h.calls.copies[0];
  for (const s of ['$career-room','지원서 ID: a/? 한글','회사: 가상 회사','수정할 문항: 1. 지원 동기','다른 문항의 본문은 그대로 보존','실제 제출본·보관 기록은 변경하지']) assert(prompt.includes(s), s);
  assert(!prompt.includes(exact), 'Request does not leak answer text into the instructions');
  await byText(h.host, '지원서 전체 수정 요청 복사').click();
  assert.match(h.calls.copies[1], /문항 번호와 원하는 수정 내용·이유/);
  assert(!h.calls.copies[1].includes('수정할 문항: 1. 지원 동기'));
  assert.equal(byText(h.host, 'Codex 수정 요청문 복사'), undefined);
  assert.equal(h.calls.posts.length, 0); assert.equal(h.calls.fetch.length, 0);
});

test('legacy question sections still copy pure bodies, excluding research and judgment', async () => {
  const a = freeze(application({answers:[],text:'# 기업 조사\nRESEARCH\n## 문항 1. 동기\n\n**레거시** 답변\n\n## Q2: 경험\n둘째 답변\n# 작성 판단\nPRIVATE JUDGMENT'}));
  const h = harness([a], selectedHash);
  await byText(h.host, '전체 문항 보기').click();
  assert.equal(byClass(h.host, 'answer-body').length, 2);
  await byClass(h.host, 'answer-copy-button')[0].click();
  assert.equal(h.calls.copies[0], '레거시 답변');
  assert.equal(byClass(h.host, 'answer-body')[1].textContent, '둘째 답변');
  assert(!visible(h.host).includes('PRIVATE JUDGMENT'));
});

test('legacy subheadings and fenced fake questions keep exact newlines, counts and copied body', async () => {
  for (const newline of ['\n','\r\n','\r']) for (const fence of ['```','~~~~']) {
    const body = ['**첫** 문단  ', '', '### 판단과 행동', '  원문의 들여쓰기',
      '#### 77. 하위 제목', fence + 'text', '## 문항 88. 코드 속 가짜 문항',
      '# 작성 판단', fence, '마지막 본문'].join(newline);
    const expected = body.replace('**첫**','첫');
    const preface = [fence + 'text', '## 문항 99. 예시', fence, ''].join(newline);
    const markdown = preface + '## 문항 1. 협업' + newline + body + newline + newline +
      '# 문항 2. 포부' + newline + '둘째 **답변**' + newline + '# 작성 판단' + newline + 'PRIVATE JUDGMENT';
    const a = freeze(application({answers:[],text:markdown,answer_checks:[
      {number:1,limit:{value:80,unit:'chars'},used:0,state:'ok'},
      {number:2,limit:{value:20,unit:'chars'}}]}));
    const before = JSON.stringify(a), h = harness([a],selectedHash);
    await byText(h.host, '전체 문항 보기').click();
    assert.deepEqual(byClass(h.host,'answer-body').map(n=>n.textContent),[expected,'둘째 답변']);
    assert.equal(byClass(h.host,'answer-count')[0].textContent,`${[...expected].length} / 80자(공백 포함) · 제한 초과`);
    const copies = byClass(h.host,'answer-copy-button').filter(n=>n.textContent === '답변 본문 복사');
    await copies[0].click();
    assert.equal(h.calls.copies[0],expected); assert(!visible(h.host).includes('PRIVATE JUDGMENT'));
    assert.equal(JSON.stringify(a),before); assert.equal(h.calls.posts.length,0);
  }
});

test('legacy code fences close only on matching markers and same-level judgment ends the body', async () => {
  for (const ending of ['````\n### 결과\n보존\n## 작성 판단\nPRIVATE JUDGMENT','']) {
    const prefix = '````text\n## 문항 9. 코드\n```\n# 작성 판단\n~~~~\n';
    const expected = ending ? prefix + '````\n### 결과\n보존' : prefix.trimEnd();
    const markdown = '## 문항 1. 경험\n' + prefix + ending;
    const h = harness([freeze(application({answers:[],text:markdown}))],selectedHash);
    assert.equal(byClass(h.host,'answer-body').length,1);
    assert.equal(byClass(h.host,'answer-body')[0].textContent,expected);
    await byText(h.host,'답변 본문 복사').click(); assert.equal(h.calls.copies[0],expected);
    assert(!visible(h.host).includes('PRIVATE JUDGMENT'));
  }
});

test('legacy explicit questions split at every heading depth and copy only their own bodies', async () => {
  for (let first = 1; first <= 6; first++) for (let second = 1; second <= 6; second++) {
    for (const newline of ['\n','\r\n','\r']) {
      const markdown = '#'.repeat(first) + ' 문항 1. 지원동기' + newline + '첫 본문' + newline +
        '#'.repeat(second) + ' 문항 2. 협업 경험' + newline + '둘째 본문  ';
      const a = freeze(application({answers:[],text:markdown,answer_checks:[
        {number:1,limit:{value:4,unit:'chars'}},{number:2,limit:{value:5,unit:'chars'}}]}));
      const before = JSON.stringify(a), h = harness([a],selectedHash);
      await byText(h.host, '전체 문항 보기').click();
      assert.deepEqual(byClass(h.host,'answer-body').map(n=>n.textContent),['첫 본문','둘째 본문']);
      assert.deepEqual(byClass(h.host,'answer-count').map(n=>n.textContent),[
        '4 / 4자(공백 포함) · 제한 안','5 / 5자(공백 포함) · 제한 안']);
      const copies = byClass(h.host,'answer-copy-button').filter(n=>n.textContent === '답변 본문 복사');
      await copies[1].click();
      await byClass(h.host,'answer-copy-button').filter(n=>n.textContent === '답변 본문 복사')[0].click();
      assert.deepEqual(h.calls.copies,['둘째 본문','첫 본문']);
      assert.equal(JSON.stringify(a),before); assert.equal(h.calls.posts.length,0);
    }
  }
});

test('legacy deeper explicit question markers are questions while ordinary subheadings remain body', async () => {
  for (const marker of ['문항 77.','질문 77.','Q77:']) {
    const body = '첫 본문\n### 판단과 행동\n#### 77. 세부 항목\n마지막';
    const markdown = '## 문항 1. 경험\n' + body + '\n#### ' + marker + ' 새 문항\n다음 본문';
    const h = harness([freeze(application({answers:[],text:markdown}))],selectedHash);
    await byText(h.host, '전체 문항 보기').click();
    assert.deepEqual(byClass(h.host,'answer-body').map(n=>n.textContent),[body,'다음 본문']);
    const copies = byClass(h.host,'answer-copy-button').filter(n=>n.textContent === '답변 본문 복사');
    await copies[0].click(); assert.equal(h.calls.copies[0],body);
  }
});

test('absent, empty, malformed and partially unknown checklists never claim all passed', () => {
  for (const review of [undefined, {}, {checklist:{}}, {checklist:[]}, {checklist:'pass'},
    {checklist:{one:null}}, {checklist:{one:{status:'unknown'}}},
    {checklist:{one:{status:'pass'},two:{status:'unknown'}}}, {error:'FAILED',checklist:{one:{status:'pass'}}}]) {
    const h = harness([application({review})], selectedHash);
    const summary = byClass(h.host, 'application-review-status')[0].textContent;
    assert(!summary.includes('모두 통과'), JSON.stringify(review));
    assert.match(summary, /미검토|기록 없음|미완료/);
  }
  const good = harness([application({review:{checklist:{one:{status:'pass'}}}})], selectedHash);
  assert.match(byClass(good.host, 'application-review-status')[0].textContent, /기록된 항목 모두 통과/);
});

test('actionable review, stale reader review, stretch and length warnings remain visible', () => {
  const a = application({review:{labels:{internal_id:'근거 확인'},checklist:{internal_id:{status:'fail',note:'역할 재확인'}},stretches:[{quote:'과장된 문장',why:'설명 근거 부족',suggestion:'완화'}]},
    reader_review:{status:'stale',issues:[{number:1,quote:'내부 용어',reason:'프로젝트 배경 설명 필요'}]},
    answer_checks:[{number:1,limit:{value:5,unit:'chars'},used:1,counts:{with_spaces:1}}]});
  const h = harness([freeze(a)], selectedHash); const shown = visible(h.host);
  for (const s of ['역할 재확인','다시 검토','프로젝트 배경 설명 필요','설명하기 어려울','분량 제한을 초과']) assert(shown.includes(s), s);
  assert(!shown.includes('internal_id'));
  assert(!shown.includes('과장된 문장'));
  assert(!shown.includes('완화안'));
});

test('length display measures the current body using Unicode and UTF-8, ignoring stale counts', () => {
  const h = harness([application({answers:[{number:1,question:'동기',text:'가 😀\n'}],answer_checks:[{number:1,limit:{value:10,unit:'bytes'},used:999,counts:{with_spaces:999}}]})], selectedHash);
  assert.equal(byClass(h.host, 'answer-count')[0].textContent, '9 / 10바이트(UTF-8) · 제한 안');
  const panel = byClass(h.host, 'answer-count-details')[0];
  assert(!panel.open); assert.match(panel.textContent, /공백 포함 4자 · 공백 제외 2자 · UTF-8 9바이트/);
});

test('upper-only limits accept short answers without a guessed minimum and keep legacy labels', async () => {
  for (const [body,limit,line] of [
    ['가😀',{value:100,unit:'chars',without_spaces:false},'2 / 100자(공백 포함) · 제한 안'],
    ['가👩‍💻',{value:100,unit:'chars',without_spaces:false},'4 / 100자(공백 포함) · 제한 안'],
    [' 가\t😀\n',{value:100,unit:'chars',without_spaces:true},'2 / 100자(공백 제외) · 제한 안'],
    ['가😀',{value:100,unit:'bytes',without_spaces:false},'7 / 100바이트(UTF-8) · 제한 안']
  ]) {
    const a = freeze(application({answers:[{number:1,question:'동기',text:body}],
      answer_checks:[{number:1,limit,state:'short',used:0,counts:{with_spaces:0,without_spaces:0,bytes_utf8:0}}]}));
    const before = JSON.stringify(a); const h = harness([a],selectedHash);
    assert.equal(byClass(h.host,'answer-count')[0].textContent,line);
    assert.equal(byClass(h.host,'answer-state-ok').length,1);
    assert(!visible(h.host).includes('분량이 적어요'));
    assert.equal(byClass(h.host,'application-warning-list').length,0);
    await byText(h.host,'답변 본문 복사').click();
    assert.equal(h.calls.copies[0],body); assert.equal(JSON.stringify(a),before);
    assert.equal(byClass(h.host,'answer-count')[0].textContent,line);
  }
});

test('zero upper bounds allow an empty body and reject nonempty characters or bytes', async () => {
  for (const [unit,body,status,line] of [
    ['chars','','ok','0 / 0자(공백 포함) · 제한 안'],
    ['chars','가😀','over','2 / 0자(공백 포함) · 제한 초과'],
    ['bytes','','ok','0 / 0바이트(UTF-8) · 제한 안'],
    ['bytes','가😀','over','7 / 0바이트(UTF-8) · 제한 초과']
  ]) {
    const a = freeze(application({answers:[{number:1,question:'1자 미만',text:body}],
      answer_checks:[{number:1,limit:{value:0,unit,without_spaces:false},state:'no_limit',used:999}]}));
    const before = JSON.stringify(a); const h = harness([a],selectedHash);
    assert.equal(byClass(h.host,'answer-count')[0].textContent,line);
    assert.equal(byClass(h.host,`answer-state-${status}`).length,1);
    assert.equal(visible(h.host).includes('분량 제한을 초과'),status === 'over');
    const copy = byText(h.host,'답변 본문 복사'); assert.equal(copy.disabled,!body);
    if (body) { await copy.click(); assert.equal(h.calls.copies[0],body); }
    assert.equal(JSON.stringify(a),before);
  }
});

test('unknown or missing units show real issues without guessing characters or bytes', async () => {
  const body = '  가😀\r\n'; const issue = '지원하지 않는 분량 단위: 단어 <script>원문</script>';
  for (const fields of [
    {value:50,unit:'words'}, {value:50}, {value:null,unit:'단어',minimum:10}, {value:0,unit:'words'}
  ]) {
    const a = freeze(application({answers:[{number:1,question:'50단어 이내',text:body}],
      answer_checks:[{number:1,limit:{...fields,without_spaces:false,ambiguous:true,issues:[issue]},
        used:999,state:'over',counts:{with_spaces:999,bytes_utf8:999}}]}));
    const before = JSON.stringify(a); const h = harness([a],selectedHash);
    const line = `분량 단위 확인 필요: ${issue}`;
    assert.equal(byClass(h.host,'answer-count')[0].textContent,line);
    assert.equal(byClass(h.host,'answer-state-ambiguous').length,1);
    const meta = byClass(h.host,'answer-meta')[0];
    assert(!/\d+\s*(?:자|바이트)|UTF-8|최소 10|\/ 50|\/ 0|999/.test(meta.textContent));
    const fold = byClass(h.host,'answer-count-details')[0];
    assert(!fold.open); assert.match(fold.textContent,/분량 조건 상세/); assert(fold.textContent.includes(issue));
    assert(visible(h.host).includes(`문항 1 · ${line}`));
    assert.equal(walk(h.host).filter(n=>n.tagName === 'SCRIPT').length,0);
    fold.open = true; await byText(h.host,'답변 본문 복사').click();
    assert.equal(h.calls.copies[0],body); assert.equal(byClass(h.host,'answer-body')[0].textContent,body);
    assert(byClass(h.host,'answer-count-details')[0].open);
    assert.equal(h.document.activeElement.dataset.applicationControl,'copy-a/? 한글-1');
    assert.equal(byClass(h.host,'answer-count')[0].textContent,line);
    assert.equal(JSON.stringify(a),before); assert.equal(h.calls.posts.length,0);
  }
});

test('explicit minimum and range boundaries use below_min, ok and over from current code points', async () => {
  const limit = {value:4,unit:'chars',without_spaces:false,minimum:2};
  for (const [body,status,label] of [
    ['', 'below_min','최소 분량 미달'], ['😀','below_min','최소 분량 미달'],
    ['가😀','ok','조건 충족'], ['가😀나','ok','조건 충족'], ['가😀나다','ok','조건 충족'],
    ['가😀나다라','over','제한 초과']
  ]) {
    const a = freeze(application({answers:[{number:1,question:'경험',text:body}],
      answer_checks:[{number:1,limit,state:'over',used:999,counts:{with_spaces:999}}]}));
    const h = harness([a],selectedHash);
    assert.equal(byClass(h.host,'answer-count')[0].textContent,`${[...body].length} / 최소 2~최대 4자(공백 포함) · ${label}`);
    assert.equal(byClass(h.host,`answer-state-${status}`).length,1,body);
    assert.equal(visible(h.host).includes('최소 분량에 미달'),status === 'below_min');
    assert.equal(visible(h.host).includes('분량 제한을 초과'),status === 'over');
    const copy = byText(h.host,'답변 본문 복사');
    assert.equal(copy.disabled,!body);
    if (body) { await copy.click(); assert.equal(h.calls.copies[0],body); }
  }
});

test('minimum-only conditions have no invented upper bound and preserve copied whitespace', async () => {
  for (const [body,status,line] of [
    [' 가\t😀\r\n','below_min','2자(공백 제외) · 최소 3자(공백 제외) · 최소 분량 미달'],
    [' 가\t😀나\r\n','ok','3자(공백 제외) · 최소 3자(공백 제외) · 조건 충족'],
    ['가나다라마바사😀','ok','8자(공백 제외) · 최소 3자(공백 제외) · 조건 충족']
  ]) {
    const a = freeze(application({answers:[{number:1,question:'최소 분량',text:body}],
      answer_checks:[{number:1,limit:{value:null,unit:'chars',without_spaces:true,minimum:3},state:'no_limit',used:null}]}));
    const h = harness([a],selectedHash);
    assert.equal(byClass(h.host,'answer-count')[0].textContent,line);
    assert.equal(byClass(h.host,`answer-state-${status}`).length,1);
    assert(!line.includes('최대')); assert(!line.includes('제한 미기록'));
    await byText(h.host,'답변 본문 복사').click();
    assert.equal(h.calls.copies[0],body); assert.equal(byClass(h.host,'answer-body')[0].textContent,body);
  }
});

test('explicit minimum near the upper bound overrides an otherwise acceptable fill ratio', async () => {
  const body = '가나다라마바사😀';
  const a = freeze(application({answers:[{number:1,question:'분량',text:body}],
    answer_checks:[{number:1,limit:{value:10,unit:'chars',without_spaces:false,minimum:9},used:10,state:'ok'}]}));
  const h = harness([a],selectedHash);
  assert.equal(byClass(h.host,'answer-count')[0].textContent,'8 / 최소 9~최대 10자(공백 포함) · 최소 분량 미달');
  assert.equal(byClass(h.host,'answer-state-below_min').length,1);
  await byText(h.host,'답변 본문 복사').click(); assert.equal(h.calls.copies[0],body);
});

test('bytes without spaces encode the stripped body but details and copies retain all UTF-8 bytes', async () => {
  const body = ' \t가😀\r\n\u0085\u001c\u3000';
  for (const [limit,status,line] of [
    [{value:7,unit:'bytes',without_spaces:true},'ok','7 / 7바이트(UTF-8, 공백 제외) · 제한 안'],
    [{value:6,unit:'bytes',without_spaces:true},'over','7 / 6바이트(UTF-8, 공백 제외) · 제한 초과'],
    [{value:8,unit:'bytes',without_spaces:true,minimum:7},'ok','7 / 최소 7~최대 8바이트(UTF-8, 공백 제외) · 조건 충족'],
    [{value:null,unit:'bytes',without_spaces:true,minimum:8},'below_min','7바이트(UTF-8, 공백 제외) · 최소 8바이트(UTF-8, 공백 제외) · 최소 분량 미달'],
    [{value:17,unit:'bytes',without_spaces:false},'ok','17 / 17바이트(UTF-8) · 제한 안']
  ]) {
    const a = freeze(application({answers:[{number:1,question:'바이트 분량',text:body}],
      answer_checks:[{number:1,limit,state:'over',used:999,counts:{bytes_utf8:999}}]}));
    const before = JSON.stringify(a); const h = harness([a],selectedHash);
    assert.equal(byClass(h.host,'answer-count')[0].textContent,line);
    assert.equal(byClass(h.host,`answer-state-${status}`).length,1);
    assert.match(byClass(h.host,'answer-count-details')[0].textContent,/공백 포함 9자 · 공백 제외 2자 · UTF-8 17바이트/);
    await byText(h.host,'답변 본문 복사').click();
    assert.equal(h.calls.copies[0],body); assert.equal(JSON.stringify(a),before);
  }
});

test('conflicting conditions require confirmation using actual inert issue messages', async () => {
  const issue = '문항의 글자·바이트 조건이 상충합니다. <img src=x onerror=alert(1)>';
  for (const limit of [
    {value:null,unit:'chars',without_spaces:false,ambiguous:true,issues:[issue,'공백 포함·제외 조건을 확인하세요.']},
    {value:1,unit:'chars',without_spaces:false,minimum:5,ambiguous:true,issues:[issue]},
    {value:10,unit:'chars',without_spaces:false,minimum:5,ambiguous:true,issues:[issue]}
  ]) {
    const body = ' 가😀\r\n'; const a = freeze(application({answers:[{number:1,question:'상충 조건',text:body}],
      answer_checks:[{number:1,limit,state:'ok',used:0,issues:['오래된 오류는 사용하지 않음']}]}));
    const before = JSON.stringify(a); const h = harness([a],selectedHash);
    const line = byClass(h.host,'answer-count')[0].textContent;
    assert(line.includes(`조건 확인 필요: ${issue}`));
    for (const message of limit.issues) assert(visible(h.host).includes(message),message);
    assert.equal(byClass(h.host,'answer-state-ambiguous').length,1);
    assert.equal(byClass(h.host,'answer-state-over').length,0);
    assert.equal(byClass(h.host,'answer-state-below_min').length,0);
    assert(!line.includes('조건 충족')); assert(!line.includes('제한 미기록')); assert(!line.includes('null'));
    assert(!visible(h.host).includes('오래된 오류'));
    assert.equal(walk(h.host).filter(n=>n.tagName === 'IMG').length,0);
    await byText(h.host,'답변 본문 복사').click();
    assert.equal(h.calls.copies[0],body); assert.equal(JSON.stringify(a),before);
  }
  const h = harness([application({answer_checks:[{number:1,limit:{value:3,unit:'chars',minimum:5}}]})],selectedHash);
  assert.equal(byClass(h.host,'answer-state-ambiguous').length,1);
  assert.match(byClass(h.host,'answer-count')[0].textContent,/조건 확인 필요/);
});

test('current length recomputes after DOM refresh while folds, focus, original and latest copies survive', async () => {
  const originalBody = ' 😀'; const nextBody = ' 가😀나\r\n';
  const limit = {value:3,unit:'chars',without_spaces:true,minimum:2};
  const a = freeze(application({answers:[{number:1,question:'갱신',text:originalBody}],
    answer_checks:[{number:1,limit,used:999,state:'over',counts:{with_spaces:999}}]}));
  const before = JSON.stringify(a); const h = harness([a],selectedHash);
  assert.equal(byClass(h.host,'answer-state-below_min').length,1);
  const fold = byClass(h.host,'answer-count-details')[0]; assert(!fold.open); fold.open = true;
  const review = [...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel === 'reviews'); review.open = true;
  await byText(h.host,'답변 본문 복사').click();
  assert.equal(h.calls.copies[0],originalBody);
  const next = freeze({...a,answers:[{...a.answers[0],text:nextBody}]});
  h.ctx.state = {...h.ctx.state,applications:[next]}; h.render();
  assert.equal(byClass(h.host,'answer-count')[0].textContent,'3 / 최소 2~최대 3자(공백 제외) · 조건 충족');
  assert.equal(byClass(h.host,'application-warning-list').length,0);
  assert(byClass(h.host,'answer-count-details')[0].open);
  assert([...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel === 'reviews').open);
  assert.equal(h.document.activeElement.dataset.applicationControl,'copy-a/? 한글-1');
  await byText(h.host,'답변 본문 복사').click();
  assert.deepEqual(h.calls.copies,[originalBody,nextBody]);
  assert.equal(byClass(h.host,'answer-body')[0].textContent,nextBody);
  assert.equal(h.window.location.hash,selectedHash); assert.equal(h.calls.posts.length,0);
  assert.equal(JSON.stringify(a),before); assert.equal(next.versions,a.versions);
});

test('long document question jumps focus the answer without replacing selection', async () => {
  const h = harness([application({answers:[1,2,3].map(number => ({number,question:'문항',text:'답변'}))})], selectedHash);
  const jump = byClass(h.host, 'answer-jump')[0]; assert(jump);
  await jump.children[2].click();
  assert(h.document.activeElement === byClass(h.host, 'answer-item')[0]);
  assert.equal(byClass(h.host, 'answer-item').length, 1);
  assert.match(h.document.activeElement.textContent, /문항 3/);
  assert(h.document.activeElement.scrolled); assert.equal(h.window.location.hash, selectedHash + '&question=3');
});

test('manual status and hide/restore use only their existing endpoints, even without a draft', async () => {
  const a = freeze(application({answers:[],text:'',status:'error'}));
  const h = harness([a], selectedHash);
  const select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; await select.dispatch('change');
  assert.equal(h.calls.posts[0][0], '/api/applications/a%2F%3F%20%ED%95%9C%EA%B8%80/status');
  assert.equal(h.calls.posts[0][1].status, 'applied');
  await byText(h.host, '숨기기').click();
  assert.equal(h.calls.posts[1][0], '/api/applications/a%2F%3F%20%ED%95%9C%EA%B8%80/hide');
  const hidden = harness([application({hidden:true})], selectedHash);
  await byText(hidden.host, '되돌리기').click();
  assert.equal(hidden.calls.posts[0][0], '/api/applications/a%2F%3F%20%ED%95%9C%EA%B8%80/restore');
});

test('status failure restores the saved value and keeps the failed choice for explicit retry', async () => {
  const app = freeze(application({pipeline_view:{status:'drafted',changed_at:'2026-11-18T01:00:00Z'}}));
  const requests = [];
  const h = harness([app], selectedHash, {post:async (path, payload) => {
    requests.push([path, payload.status, payload.request_id]);
    if (requests.length === 1) throw new Error('연결 실패');
    return {pipeline:'applied',pipeline_at:'2026-11-18T03:00:00Z'};
  }});
  const management = [...h.host.querySelectorAll('details[data-application-panel]')].find(n => n.dataset.applicationPanel === 'management');
  management.open = true;
  const input = byClass(h.host, 'fixture-submitted-input')[0]; input.value = '작성 중인 제출본';
  let select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; await select.dispatch('change');
  select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  assert.equal(select.value, 'drafted');
  assert.match(visible(h.host), /‘지원함’ 상태를 저장하지 못했어요/);
  assert.match(visible(h.host), /연결 실패/);
  assert.deepEqual(h.calls.errors, ['연결 실패']);
  assert.equal(h.calls.notices.length, 0);
  assert.equal(requests.length, 1, 'No automatic retry');
  assert.equal(byClass(h.host, 'fixture-submitted-input')[0].value, '작성 중인 제출본');

  h.ctx.state = {...h.ctx.state, applications:[{...app,revision:4}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'drafted');
  assert.match(visible(h.host), /‘지원함’ 상태를 저장하지 못했어요/);
  await byText(h.host, '상태 저장 다시 시도').click();
  assert.deepEqual(requests.map(([,status]) => status), ['applied','applied']);
  assert.equal(requests[0][2],requests[1][2]);
  assert.match(requests[0][2],/^[a-f0-9-]{36}$/);
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'applied');
  assert.equal(byText(h.host, '상태 저장 다시 시도'), undefined);
  assert.match(h.calls.notices[0], /지원함/);
  assert.equal(byClass(h.host, 'fixture-submitted-input')[0].value, '작성 중인 제출본');
});

test('pending status survives refresh, prevents duplicate writes, and failure restores the latest observed value', async () => {
  const app = application({pipeline_view:{status:'drafted',changed_at:'2026-11-18T01:00:00Z'}});
  let fail; const requests = [];
  const h = harness([app], selectedHash, {post:(path, payload) => {
    requests.push(payload.status);
    if (requests.length === 1) return new Promise((resolve, reject) => { fail = reject; });
    return Promise.resolve({pipeline_at:'2026-11-18T03:00:00Z'});
  }});
  let select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; const pending = select.dispatch('change');
  h.ctx.state = {...h.ctx.state, applications:[{...app,pipeline_view:{status:'interview',changed_at:'2026-11-18T02:00:00Z'}}]}; h.render();
  select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  assert.equal(select.value, 'applied'); assert.equal(select.disabled, true);
  assert.match(h.host.textContent, /지원 진행 · 면접/);
  select.value = 'rejected'; await select.dispatch('change');
  assert.deepEqual(requests, ['applied']);
  fail(new Error('저장 실패')); await pending;
  select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  assert.equal(select.value, 'interview'); assert.equal(select.disabled, false);
  h.ctx.state = {...h.ctx.state, applications:[{...app,revision:4}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'interview');
  await byText(h.host, '상태 저장 다시 시도').click();
  assert.deepEqual(requests, ['applied','applied']);
});

test('successful status ignores late older snapshots and accepts newer external changes', async () => {
  const app = application({pipeline_view:{status:'drafted',changed_at:'2026-11-18T01:00:00Z'}});
  const h = harness([app], selectedHash, {post:async () => ({pipeline_at:'2026-11-18T03:00:00Z'})});
  const select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; await select.dispatch('change');
  h.ctx.state = {...h.ctx.state, applications:[{...app,revision:4}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'applied');
  assert.match(h.host.textContent, /지원 진행 · 지원함/);
  h.ctx.state = {...h.ctx.state, applications:[{...app,pipeline_view:{status:'applied',changed_at:'2026-11-18T03:00:00Z'}}]}; h.render();
  h.ctx.state = {...h.ctx.state, applications:[{...app,revision:5}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'applied');
  h.ctx.state = {...h.ctx.state, applications:[{...app,pipeline_view:{status:'interview',changed_at:'2026-11-18T04:00:00Z'}}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'interview');
});

test('a new status choice replaces the failed retry intent', async () => {
  const requests = [];
  const h = harness([application()], selectedHash, {post:async (path, payload) => {
    requests.push(payload.status); throw new Error('연결 실패');
  }});
  let select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; await select.dispatch('change');
  select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'interview'; await select.dispatch('change');
  assert.match(h.host.textContent, /‘면접’ 상태를 저장하지 못했어요/);
  await byText(h.host, '상태 저장 다시 시도').click();
  assert.deepEqual(requests, ['applied','interview','interview']);
});

test('retry remains locked while pending and untimestamped polls wait for confirmation', async () => {
  const app = application(); const requests = []; let finish;
  const h = harness([app], selectedHash, {post:(path, payload) => {
    requests.push(payload.status);
    if (requests.length === 1) return Promise.reject(new Error('연결 실패'));
    return new Promise(resolve => { finish = resolve; });
  }});
  let select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; await select.dispatch('change');
  const retrying = byText(h.host, '상태 저장 다시 시도').click();
  select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  assert.equal(select.value, 'applied'); assert(select.disabled);
  assert.equal(byText(h.host, '상태 저장 다시 시도'), undefined);
  await select.dispatch('change'); assert.deepEqual(requests, ['applied','applied']);
  finish(); await retrying;
  h.ctx.state = {...h.ctx.state,applications:[{...app,revision:4}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'applied');
  h.ctx.state = {...h.ctx.state,applications:[{...app,pipeline_view:{status:'applied'}}]}; h.render();
  h.ctx.state = {...h.ctx.state,applications:[{...app,pipeline_view:{status:'interview'}}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'interview');
});

test('status ordering retains server microseconds within the same millisecond', async () => {
  const app = application({pipeline_view:{status:'drafted',changed_at:'2026-11-18T01:00:00.123100Z'}});
  const h = harness([app], selectedHash, {post:async () => ({pipeline_at:'2026-11-18T01:00:00.123500Z'})});
  const select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; await select.dispatch('change');
  h.ctx.state = {...h.ctx.state,applications:[{...app,revision:4}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'applied');
  h.ctx.state = {...h.ctx.state,applications:[{...app,pipeline_view:{status:'interview',changed_at:'2026-11-18T01:00:00.123900Z'}}]}; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'interview');
});

test('status stays disabled after the write while the parent action refresh is pending', async () => {
  let finishRefresh; const requests = [];
  const h = harness([application()], selectedHash, {
    post:async (path, payload) => { requests.push(payload.status); return {pipeline_at:'2026-11-18T03:00:00Z'}; },
    action:async (key, node, run) => {
      if (node.disabled) return;
      node.disabled = true;
      try { await run(); await new Promise(resolve => { finishRefresh = resolve; }); }
      catch {} finally { node.disabled = false; }
    }
  });
  const original = byClass(h.host, 'application-pipeline-select')[0].children[0];
  original.value = 'applied'; const pending = original.dispatch('change');
  await new Promise(resolve => setImmediate(resolve));
  const select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  assert.equal(select.value, 'applied'); assert(select.disabled);
  await select.dispatch('change'); assert.deepEqual(requests, ['applied']);
  finishRefresh(); await pending;
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].disabled, false);
});

test('a late failed save does not replace another selected application', async () => {
  let fail;
  const app = application(), second = application({id:'second',pipeline_view:{status:'interview'}});
  const h = harness([app,second], selectedHash, {post:() => new Promise((resolve, reject) => { fail = reject; })});
  const select = byClass(h.host, 'application-pipeline-select')[0].children[0];
  select.value = 'applied'; const pending = select.dispatch('change');
  h.window.location.hash = '#applications?application=second'; h.render();
  fail(new Error('저장 실패')); await pending;
  assert.equal(h.window.location.hash, '#applications?application=second');
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'interview');
  assert.equal(byText(h.host, '상태 저장 다시 시도'), undefined);
  h.window.location.hash = selectedHash; h.render();
  assert.equal(byClass(h.host, 'application-pipeline-select')[0].children[0].value, 'drafted');
  assert.match(h.host.textContent, /‘지원함’ 상태를 저장하지 못했어요/);
});

test('stored interview and followup copies stay exact and download delegates to saved Markdown', async () => {
  const h = harness([freeze(application({interview_markdown:'  면접\n**저장본**\n',followup_markdown:'  문의\n\n초안  '}))], selectedHash);
  await byText(h.host, '저장된 면접 준비 자료 복사').click();
  await byText(h.host, '저장된 문의 메일 초안 복사').click();
  assert.deepEqual(h.calls.copies, ['  면접\n**저장본**\n','  문의\n\n초안  ']);
  await byText(h.host, 'Markdown 다운로드').click();
  assert.equal(h.calls.fetch[0][0], '/api/applications/a%2F%3F%20%ED%95%9C%EA%B8%80/download');
  assert.equal(h.calls.fetch[0][1].credentials, 'same-origin');
  assert.deepEqual(h.calls.downloads, ['UNMODIFIED STORED MARKDOWN']);
  assert.equal(h.calls.posts.length, 0);
});

test('clipboard failure does not claim success; fallback failure removes its textarea', async () => {
  const h = harness([application()], selectedHash);
  h.navigator.clipboard.writeText = async () => { throw new Error('permission denied'); };
  await byText(h.host, '답변 본문 복사').click();
  assert.deepEqual(h.calls.notices, []); assert.deepEqual(h.calls.errors, ['permission denied']);
  h.navigator.clipboard = null; h.document.execCommand = () => false;
  await byText(h.host, '답변 본문 복사').click();
  assert.equal(byClass(h.document.body, 'clipboard-fallback').length, 0);
  assert.equal(h.calls.notices.length, 0); assert.match(h.calls.errors[1], /복사 권한/);
});

test('existing textarea fallback receives the pure body and restores button focus', async () => {
  const h = harness([application()], selectedHash);
  h.navigator.clipboard = null;
  let fallbackBody;
  h.document.execCommand = command => { assert.equal(command, 'copy'); fallbackBody = h.document.activeElement.value; return true; };
  await byText(h.host, '답변 본문 복사').click();
  assert.equal(fallbackBody, exact);
  assert.equal(h.document.activeElement.dataset.applicationControl, 'copy-a/? 한글-1');
  assert.equal(byClass(h.document.body, 'clipboard-fallback').length, 0);
});

test('state refresh uses revised body while archived state remains unchanged', async () => {
  const a = freeze(application()); const h = harness([a], selectedHash);
  const next = freeze({...a,revision:4,answers:[{number:1,question:'지원 동기',text:'새 저장본  \n'}]});
  h.ctx.state = {...h.ctx.state,applications:[next]}; h.render();
  await byText(h.host, '답변 본문 복사').click();
  assert.equal(h.calls.copies[0], '새 저장본  \n'); assert.equal(next.versions, a.versions);
});

test('empty and missing selection states do not select another application', async () => {
  const h = harness([]); await byText(h.host, 'Codex 작성 요청문 복사').click();
  assert.match(h.calls.copies[0], /^\$career-room/);
  const missing = harness([application()], '#applications?application=missing');
  assert.match(missing.host.textContent, /지원서를 찾을 수 없어요/);
  assert.equal(byClass(missing.host, 'answer-body').length, 0);
  assert.equal(byText(missing.host, '지원서 목록으로', 'A').href, '#applications');
});

test('content audit loads only when opened and keeps source notes outside copied answer', async () => {
  const app = {id:'audit',job_id:'j1',status:'done',answers:[{number:1,question:'문제 해결',text:'예약 처리 순서를 수정했습니다.\n\n테스트했습니다.'}]};
  const h = harness([app], '#applications?application=audit');
  let reads = 0;
  h.ctx.get = async target => {
    reads++; assert.equal(target,'/api/applications/audit/writing-quality');
    return {writing_quality:{status:'needs_confirmation'},writing_quality_by_question:{'1':{
      status:'needs_confirmation',episodes:[{episode:'중복 예약 재현',reason:'직접 판단한 순서 변경을 보여 줌'}],
      claims:[{quote:'예약 처리 순서를 수정했습니다.',support:'partial',reason:'전체 해소는 미확인',refs:[{evidence_id:'ev_test',quote:'원문 <script>실행하지 않음</script>'}]}],gaps:['해결 결과 확인'],issues:[]}}};
  };
  assert.equal(reads,0);
  const panel = [...h.host.querySelectorAll('details[data-application-panel]')].find(n => n.dataset.applicationPanel === 'writing-quality');
  assert(panel); panel.open = true; await panel.dispatch('toggle');
  assert.equal(reads,1); assert.match(panel.textContent,/직접 판단한/); assert.match(panel.textContent,/해결 결과 확인/);
  assert.equal(walk(panel).filter(n=>n.tagName==='SCRIPT').length,0);
  await byText(h.host,'답변 본문 복사').click();
  assert.equal(h.calls.copies[0],app.answers[0].text);
  assert(!h.calls.copies[0].includes('원문')); assert(!h.calls.copies[0].includes('선택 이유'));
});

test('failed audit read retries on reopening and never replaces stored answer', async () => {
  const app = {id:'retry',status:'done',answers:[{number:1,question:'경험',text:'보존 본문'}]};
  const h = harness([app],'#applications?application=retry'); let reads=0;
  h.ctx.get = async () => { if (++reads===1) throw new Error('일시 연결 실패'); return {writing_quality:{status:'unreviewed'}}; };
  const panel=[...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel==='writing-quality');
  panel.open=true; await panel.dispatch('toggle'); assert.match(panel.textContent,/일시 연결 실패/);
  panel.open=false; await panel.dispatch('toggle'); panel.open=true; await panel.dispatch('toggle');
  assert.equal(reads,2); assert.match(panel.textContent,/미검토/); assert.equal(app.answers[0].text,'보존 본문');
});

function auditPanel(h) {
  return [...h.host.querySelectorAll('details[data-application-panel]')].find(n => n.dataset.applicationPanel === 'writing-quality');
}
async function openAudit(h, data) {
  h.ctx.get = async () => data;
  const panel = auditPanel(h); panel.open = true; await panel.dispatch('toggle'); return panel;
}

test('lazy quality checks show eight Korean criteria, recommendations and exact inert quotations', async () => {
  const quotation = '  <img src=x onerror=alert(1)> & "<script>사실 원문</script>"\r\n';
  const app = freeze(application({writing_quality:{status:'needs_confirmation',reader_status:'reviewed',ready_to_use:false}}));
  const checks = [
    ['question_fit','pass','문항 요구 충족'],
    ['judgment_action','revise','판단 이유와 구체적 행동'],
    ['role_boundary','revise','개인·팀의 역할 구분'],
    ['result_scope','pass','결과·수치·기간의 범위'],
    ['company_role_fit','not_applicable','회사·직무와의 연결'],
    ['episode_distinction','revise','문항 간 사례·문장 중복'],
    ['korean_clarity','revise','배경 설명과 한국어 문장'],
    ['source_scope','pass','주장·정정·출처·개인정보 범위']
  ];
  const data = freeze({writing_quality:app.writing_quality,writing_quality_by_question:{'1':{
    status:'needs_confirmation',quality_checks:checks.map(([criterion,status], index) => ({
      criterion,status,quote:index === 1 ? quotation : '',reason:`검토 이유 ${index + 1}`})),
    claims:[{quote:quotation,support:'partial',reason:'역할 범위 확인',refs:[{evidence_id:'ev_literal',quote:quotation}]}],
    issues:[{severity:'style',reason:'짧은 문장 제안'},{severity:'fact',reason:'본인 역할 확인'},{severity:'required',reason:'질문의 둘째 요구 보완'}]
  }}});
  const before = JSON.stringify({app,data});
  const h = harness([app], selectedHash); let reads = 0;
  h.ctx.get = async () => { reads++; return data; };
  assert.equal(reads,0); assert.equal(byClass(h.host,'writing-quality-check').length,0);
  assert(!visible(h.host).includes('검토 이유'));
  const panel = auditPanel(h); panel.open = true; await panel.dispatch('toggle');
  assert.equal(reads,1);
  const rendered = byClass(panel,'writing-quality-check'); assert.equal(rendered.length,8);
  for (const [criterion,status,label] of checks) {
    const item = rendered.find(n => n.textContent.includes(label)); assert(item,label);
    assert(!panel.textContent.includes(criterion),criterion);
    assert.match(item.textContent,status === 'pass' ? /점검 통과/ : status === 'not_applicable' ? /해당 없음/ : /확인 필요|보완 필요|다듬기 권고/);
    if (status === 'revise') {
      assert.equal(item.className.includes('inline-error'),['judgment_action','role_boundary'].includes(criterion));
    }
  }
  const style = rendered.find(n=>n.textContent.includes('배경 설명과 한국어 문장'));
  assert.match(style.textContent,/문체·구성/); assert.match(style.textContent,/다듬기 권고/);
  assert(byClass(panel,'help').some(n=>n.textContent === '문체 권고 · 짧은 문장 제안'));
  assert(byClass(panel,'inline-error').some(n=>n.textContent === '사실·근거 확인 · 본인 역할 확인'));
  assert(byClass(panel,'inline-error').some(n=>n.textContent === '요구사항 보완 · 질문의 둘째 요구 보완'));
  assert.equal(walk(panel).filter(n=>['SCRIPT','IMG'].includes(n.tagName)).length,0);
  assert.equal(walk(panel).filter(n=>n.tagName === 'BLOCKQUOTE' && n.textContent === quotation).length,2);
  assert(walk(panel).some(n=>n.textContent === `원문 · ${quotation} (ev_literal)`));
  panel.open = false; await panel.dispatch('toggle'); panel.open = true; await panel.dispatch('toggle');
  assert.equal(reads,1,'Opening an already loaded drawer does not fetch again');
  await byText(h.host,'답변 본문 복사').click();
  assert.equal(h.calls.copies[0],exact); assert.equal(byClass(h.host,'answer-body')[0].textContent,exact);
  assert.equal(JSON.stringify({app,data}),before);
  assert.equal(h.calls.posts.length,0);
});

test('context notes and style recommendations remain optional; essential gaps require confirmation', async () => {
  const ready = {status:'ready',reader_status:'reviewed',ready_to_use:true};
  const h = harness([freeze(application({writing_quality:ready}))], selectedHash);
  const note = '실측 수치 없음 <b>추가 수치는 사용하지 않음</b>';
  const panel = await openAudit(h,freeze({writing_quality:ready,writing_quality_by_question:{'1':{
    status:'ready',context_notes:[note],gaps:[],issues:[{severity:'style',reason:'문장 끝의 반복을 줄이기'}],
    quality_checks:[{criterion:'korean_clarity',status:'revise',quote:'첫 문장',reason:'의미를 유지하며 짧게 다듬기'}]
  }}}));
  assert.match(panel.textContent,/사용 준비/);
  assert.match(panel.textContent,/두 검토 완료/);
  assert.match(panel.textContent,/참고 사항/);
  assert.equal(byClass(panel,'writing-quality-context-note')[0].textContent,note);
  assert.equal(byClass(panel,'inline-error').length,0);
  assert.equal(byClass(panel,'writing-quality-gap').length,0);
  assert.match(panel.textContent,/아래 내용은 필수 확인 정보가 아니에요/);
  const blocked = harness([application({writing_quality:{status:'needs_confirmation',reader_status:'reviewed',ready_to_use:false}})], selectedHash);
  const blockedPanel = await openAudit(blocked,{writing_quality:{status:'needs_confirmation',reader_status:'reviewed',ready_to_use:false},
    writing_quality_by_question:{'1':{status:'needs_confirmation',context_notes:['선택 보완'],gaps:['당시 본인 권한 확인'],issues:[]}}});
  assert.match(blockedPanel.textContent,/필수 확인 정보/);
  assert.match(blockedPanel.textContent,/사용 준비를 마치기 전에 확인/);
  assert.equal(byClass(blockedPanel,'writing-quality-gap')[0].textContent,'필수 확인 · 당시 본인 권한 확인');
  assert(byClass(blockedPanel,'writing-quality-gap')[0].className.includes('inline-error'));
  assert(!blockedPanel.textContent.includes('두 검토 완료'));
});

test('content and reader readiness are combined without turning legacy passes into ready', () => {
  for (const [content,reader,flag,ready] of [
    ['ready','reviewed',true,true], ['ready','unreviewed',false,false], ['ready','stale',true,false],
    ['needs_confirmation','reviewed',true,false], ['stale','reviewed',true,false],
    ['unreviewed','reviewed',true,false], ['ready','reviewed',false,false], ['ready','reviewed',undefined,false]
  ]) {
    const h = harness([application({review:{checklist:{one:{status:'pass'}}},reader_review:{status:reader},
      writing_quality:{status:content,reader_status:reader,ready_to_use:flag}})], selectedHash);
    const status = byClass(h.host,'application-writing-status')[0].textContent;
    assert.equal(status.includes('두 검토 완료'),ready,`${content}/${reader}/${flag}`);
    assert.match(status,/내용·근거 검토/); assert.match(status,/독자 관점 AI 검토/);
    if (!ready) assert.match(status,/사용 준비 · 확인·검토 필요/);
  }
  const legacy = harness([application({review:{checklist:{one:{status:'pass'}}},reader_review:{status:'reviewed'}})], selectedHash);
  assert.match(byClass(legacy.host,'application-writing-status')[0].textContent,/내용·근거 검토 · 미검토/);
  assert(!byClass(legacy.host,'application-writing-status')[0].textContent.includes('두 검토 완료'));
});

test('drawer uses freshly fetched combined readiness instead of the earlier application state', async () => {
  const h = harness([application({writing_quality:{status:'ready',reader_status:'reviewed',ready_to_use:true}})], selectedHash);
  const panel = await openAudit(h,{writing_quality:{status:'ready',reader_status:'stale',ready_to_use:false},writing_quality_by_question:{}});
  assert.match(panel.textContent,/독자 관점 AI 검토 · 재검토 필요/);
  assert.match(panel.textContent,/사용 준비 · 확인·검토 필요/);
  assert(!panel.textContent.includes('두 검토 완료'));
  assert(!byClass(h.host,'application-writing-status')[0].textContent.includes('두 검토 완료'));
});

test('cleared stale details explain absence without claiming the old records are displayed', async () => {
  for (const rows of [{},{'1':{status:'stale',quality_checks:[],context_notes:[],gaps:[],episodes:[],claims:[],issues:[]}}]) {
    const h = harness([application()], selectedHash);
    const panel = await openAudit(h,{writing_quality:{status:'stale',reader_status:'reviewed',ready_to_use:false},writing_quality_by_question:rows});
    assert.match(panel.textContent,/이전 상세 기록은 표시하지 않아요/);
    assert(!panel.textContent.includes('아래는 이전 작성 당시의 기록'));
    assert(!panel.textContent.includes('이전 지원서는 미검토 상태'));
    assert(!panel.textContent.includes('두 검토 완료'));
    assert.equal(byClass(panel,'writing-quality-check').length,0);
    assert.equal(walk(panel).filter(n=>n.tagName === 'BLOCKQUOTE').length,0);
    assert.equal(byClass(h.host,'answer-body')[0].textContent,exact);
  }
});

test('stale question details stay hidden while another question keeps its current explanation', async () => {
  const h = harness([application()], selectedHash);
  await byText(h.host, '전체 문항 보기').click();
  const panel = await openAudit(h,{writing_quality:{status:'stale'},writing_quality_by_question:{
    '1':{status:'stale',quality_checks:[{criterion:'source_scope',status:'pass',quote:'REVOKED',reason:'REVOKED'}],
      context_notes:['REVOKED'],episodes:[{episode:'REVOKED'}],claims:[{quote:'REVOKED'}],gaps:['REVOKED'],issues:[{reason:'REVOKED'}]},
    '2':{status:'ready',quality_checks:[{criterion:'question_fit',status:'pass',quote:'현재 문장',reason:'현재 요구에 답함'}],
      context_notes:['현재 문항의 참고'],episodes:[{episode:'현재 경험',reason:'현재 선택 이유'}]}
  }});
  assert(!panel.textContent.includes('REVOKED'));
  assert.match(panel.textContent,/현재 선택 이유/); assert.match(panel.textContent,/현재 문항의 참고/);
  assert.equal(byClass(panel,'writing-quality-question').length,2);
  assert.equal(byClass(panel,'writing-quality-check').length,1);
});

test('each quality criterion folds its full notes and quotations while revise shows a short preview', async () => {
  const quotation = '  <script>정확한 반복 인용</script>\r\n' + '긴 본문 인용 '.repeat(100);
  const reason = '판단 이유를 보완하세요. ' + '😀'.repeat(100) + ' 전체 이유의 끝';
  const app = freeze(application()); const before = JSON.stringify(app);
  const h = harness([app], selectedHash);
  const panel = await openAudit(h,freeze({writing_quality:{status:'needs_confirmation'},writing_quality_by_question:{'1':{
    status:'needs_confirmation',quality_checks:[
      {criterion:'question_fit',status:'pass',quote:quotation,reason:'통과한 이유'},
      {criterion:'company_role_fit',status:'not_applicable',quote:quotation,reason:'해당 없음의 이유'},
      {criterion:'judgment_action',status:'revise',quote:quotation,reason}
    ],episodes:[{episode:'그대로 보이는 선택 사례',reason:'사례의 선택 이유'}],
    claims:[{quote:'그대로 보이는 주장',support:'supported',reason:'주장 연결',refs:[{quote:'그대로 보이는 원문',evidence_id:'ev_fixture'}]}]
  }}}));
  const folds = byClass(panel,'writing-quality-check-details'); assert.equal(folds.length,3);
  assert(folds.every(n=>n.tagName === 'DETAILS' && !n.open));
  const shown = visible(panel);
  for (const label of ['문항 요구 충족 · 점검 통과','회사·직무와의 연결 · 해당 없음','판단 이유와 구체적 행동 · 요구사항 보완 필요']) assert(shown.includes(label),label);
  for (const hidden of ['정확한 반복 인용','통과한 이유','해당 없음의 이유','전체 이유의 끝','문항 요구사항']) assert(!shown.includes(hidden),hidden);
  assert(shown.includes('판단 이유를 보완하세요.'));
  const preview = byClass(panel,'writing-quality-check-preview'); assert.equal(preview.length,1);
  assert.equal([...preview[0].textContent.replace(/^이유 · /,'')].length,81);
  assert(preview[0].textContent.endsWith('…'));
  assert(!preview[0].textContent.includes('\ufffd'),'Preview must preserve complete emoji code points');
  for (const expected of ['그대로 보이는 선택 사례','사례의 선택 이유','그대로 보이는 주장','그대로 보이는 원문']) assert(shown.includes(expected),expected);
  folds[0].open = true; await folds[0].dispatch('toggle');
  assert(visible(panel).includes(quotation)); assert(visible(panel).includes('통과한 이유'));
  assert(!visible(panel).includes('해당 없음의 이유'),'Opening one criterion keeps the others closed');
  folds[2].open = true; await folds[2].dispatch('toggle');
  assert(visible(panel).includes(reason),'Expanding a criterion restores the full unmodified reason');
  assert.equal(walk(folds[2]).find(n=>n.tagName === 'BLOCKQUOTE').textContent,quotation);
  assert.equal(walk(panel).filter(n=>n.tagName === 'SCRIPT').length,0);
  await byText(h.host,'답변 본문 복사').click();
  assert.equal(h.calls.copies[0],exact); assert.equal(JSON.stringify(app),before);
});

test('default reader mounts one body, includes unanswered navigation and lazily preserves the full draft', async () => {
  const original = '# 기업 조사\nORIGINAL RESEARCH\n## 문항 1\nFIRST\n## 문항 2\nLONG SECOND';
  const app = freeze(application({text:original, answers:[{number:1,question:'첫 질문',text:'FIRST'},
    {number:2,question:'둘째 질문',text:'LONG SECOND'}], missing_questions:[{number:3,question:'셋째 질문'}]}));
  const h = harness([app], selectedHash);
  assert.deepEqual(byClass(h.host,'answer-body').map(n=>n.textContent), ['FIRST']);
  assert(!h.host.textContent.includes('LONG SECOND'), 'Other answer bodies are not mounted in collapsed support panels');
  assert.match(h.host.textContent,/3문항 중 2문항 저장/);
  const nav = byClass(h.host,'answer-jump-button'); assert.equal(nav.length,3);
  assert.match(nav[2].textContent,/아직 작성 전/);
  await nav[2].click();
  assert.equal(byClass(h.host,'answer-body').length,0);
  assert.equal(byClass(h.host,'application-question-empty').length,1);
  assert.equal(byText(h.host,'답변 본문 복사'),undefined);
  assert.equal(h.calls.posts.length,0);
  await byText(h.host,'전체 문항 보기').click();
  assert.deepEqual(byClass(h.host,'answer-body').map(n=>n.textContent),['FIRST','LONG SECOND']);
  assert.equal(byClass(h.host,'application-question-empty').length,1);
  await byText(h.host,'한 문항씩 보기').click();
  assert.equal(byClass(h.host,'answer-body').length,0,'The selected unanswered question stays selected');
  const draft=[...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel==='draft');
  draft.open=true; await draft.dispatch('toggle');
  assert.equal(byClass(draft,'fixture-markdown')[0].textContent,original);
  assert.equal(app.text,original);
});

test('question navigation has keyboard-native controls and preserves ID selection after refresh and back', async () => {
  const app=freeze(application({answers:[1,2].map(number=>({number,question:`질문 ${number}`,text:`답변 ${number}`}))}));
  const h=harness([app],selectedHash);
  await byClass(h.host,'answer-jump-button')[1].click();
  assert.equal(h.window.location.hash,selectedHash+'&question=2');
  assert.deepEqual(byClass(h.host,'answer-jump-button').map(n=>n.attributes['aria-current']),['false','true']);
  assert.equal(byClass(h.host,'answer-jump-button')[1].attributes['aria-controls'],byClass(h.host,'answer-item')[0].id);
  const before=byClass(h.host,'answer-item')[0]; h.render();
  assert(before===byClass(h.host,'answer-item')[0],'An unchanged poll retains the body DOM');
  h.ctx.state={...h.ctx.state,applications:[freeze({...app,answers:[app.answers[0],{...app.answers[1],text:'수정된 답변 2'}]})]}; h.render();
  assert.equal(byClass(h.host,'answer-body')[0].textContent,'수정된 답변 2');
  h.window.location.hash='#applications'; h.render();
  h.window.location.hash=selectedHash; h.render();
  assert.equal(byClass(h.host,'answer-body')[0].textContent,'수정된 답변 2');
  h.window.location.hash=selectedHash+'&question=1'; h.render();
  assert.equal(byClass(h.host,'answer-body')[0].textContent,'답변 1');
});

test('a removed selected question stays unavailable instead of silently showing another answer', async () => {
  const app=application({answers:[{number:1,question:'첫째',text:'첫째 본문'},{number:2,question:'둘째',text:'둘째 본문'}]});
  const h=harness([app],selectedHash+'&question=2');
  h.ctx.state={...h.ctx.state,applications:[{...app,answers:[app.answers[0]]}]}; h.render();
  assert.equal(byClass(h.host,'answer-body').length,0);
  assert.match(visible(h.host),/선택한 문항을 찾을 수 없어요/);
  assert.equal(h.window.location.hash,selectedHash+'&question=2');
  await byClass(h.host,'answer-jump-button')[0].click();
  assert.equal(byClass(h.host,'answer-body')[0].textContent,'첫째 본문');
});

test('next question opens the matching saved body without rendering other long answers', async () => {
  const h=harness([application({answers:[{number:1,question:'첫째',text:'A'},{number:2,question:'둘째',text:'B'}]})],selectedHash);
  await byText(h.host,'다음 문항: 둘째 →').click();
  assert.deepEqual(byClass(h.host,'answer-body').map(n=>n.textContent),['B']);
  await byText(h.host,'답변 본문 복사').click(); assert.deepEqual(h.calls.copies,['B']);
  assert.equal(byClass(h.host,'application-next-question').length,0);
});

test('submitted registration keeps the original helper, unsaved input, focus and open management across polls', async () => {
  const app=freeze(application()); const h=harness([app],selectedHash);
  await byText(h.host,'이 버전을 제출본으로 등록').click();
  const input=byClass(h.host,'fixture-submitted-input')[0];
  input.value='  실제 제출 원문\r\n**그대로 보관**  '; input.focus(); input.selectionStart=3; input.selectionEnd=7;
  input.setSelectionRange=(start,end)=>{input.selectionStart=start; input.selectionEnd=end;};
  h.render(); assert(h.document.activeElement===input);
  h.ctx.state={...h.ctx.state,applications:[freeze({...app,revision:4,answers:[{...app.answers[0],text:'갱신된 초안'}]})]}; h.render();
  assert(byClass(h.host,'fixture-submitted-input')[0]===input);
  assert(h.document.activeElement===input); assert.equal(input.selectionStart,3); assert.equal(input.selectionEnd,7);
  assert.equal(input.value,'  실제 제출 원문\r\n**그대로 보관**  ');
  assert.equal(h.calls.submitted.length,1); assert.equal(h.calls.posts.length,0);
  h.window.location.hash='#applications'; h.render(); h.window.location.hash=selectedHash; h.render();
  assert(byClass(h.host,'fixture-submitted-input')[0]===input);
  assert(byClass(h.host,'submitted-version')[0].open);
  assert([...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel==='management').open);
});

test('pending copies stay disabled across a changed poll and cannot execute twice', async () => {
  const app=application(); const h=harness([app],selectedHash); let complete;
  h.ctx.copyText=value=>new Promise(resolve=>{h.calls.copies.push(value); complete=resolve;});
  const pending=byText(h.host,'답변 본문 복사').click();
  h.ctx.state={...h.ctx.state,applications:[{...app,revision:4,answers:[{...app.answers[0],text:'NEXT BODY'}]}]}; h.render();
  const copy=byText(h.host,'답변 본문 복사'); assert(copy.disabled);
  await copy.click(); assert.deepEqual(h.calls.copies,[exact]);
  complete(); await pending;
  assert.equal(byText(h.host,'답변 본문 복사').disabled,false);
  h.ctx.copyText=async value=>{h.calls.copies.push(value);};
  await byText(h.host,'답변 본문 복사').click(); assert.deepEqual(h.calls.copies,[exact,'NEXT BODY']);
  assert.deepEqual(h.calls.errors,[]);
});

test('company preview, search, sorting and scroll return to the selected application after detail', async () => {
  const h=harness([application(),application({id:'second',company:'다른 회사',job_id:null,updated_at:'2026-11-04'})]);
  const search=walk(h.host).find(n=>n.dataset.applicationControl==='application-search');
  search.value='회사'; await search.dispatch('input');
  const sort=walk(h.host).find(n=>n.dataset.applicationControl==='application-sort'); sort.value='oldest'; await sort.dispatch('change');
  await byClass(h.host,'application-list-link').find(n=>n.dataset.applicationPreview==='second').click();
  const list=byClass(h.host,'application-list')[0]; list.scrollTop=180;
  await byClass(h.host,'application-preview-open')[0].dispatch('click');
  h.window.location.hash='#applications?application=second'; h.render();
  h.window.location.hash='#applications'; h.render();
  assert.equal(walk(h.host).find(n=>n.dataset.applicationControl==='application-search').value,'회사');
  assert.equal(walk(h.host).find(n=>n.dataset.applicationControl==='application-sort').value,'oldest');
  assert.equal(byClass(h.host,'application-list-link').find(n=>n.attributes['aria-current']==='true').dataset.applicationPreview,'second');
  assert.equal(byClass(h.host,'application-list')[0].scrollTop,180);
  assert.equal(h.document.activeElement.dataset.applicationControl,'preview-second');
});

test('mobile company links enter detail and back returns to the same list selection', async () => {
  const h=harness([application(),application({id:'mobile',job_id:null,company:'모바일 회사'})]);
  h.window.matchMedia=()=>({matches:true}); let prevented=false;
  const row=byClass(h.host,'application-list-link').find(n=>n.dataset.applicationPreview==='mobile');
  await row.dispatch('click',{preventDefault(){prevented=true;}});
  assert.equal(prevented,false,'The link keeps native mobile navigation');
  h.window.location.hash=row.href; h.render(); assert.match(byClass(h.host,'application-title')[0].textContent,/모바일 회사/);
  h.window.location.hash='#applications'; h.render();
  assert.equal(h.document.activeElement.dataset.applicationControl,'preview-mobile');
  assert.equal(byClass(h.host,'application-list-link').find(n=>n.attributes['aria-current']==='true').dataset.applicationPreview,'mobile');
});

async function openVersions(h) {
  const panel=[...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel==='versions');
  panel.open=true; await panel.dispatch('toggle'); return panel;
}

test('version history uses optional parent reads, copies immutable originals and never registers on selection', async () => {
  const original='  # 실제 제출본\r\n<img src=x> & **보존**  \n';
  const version=freeze({id:'submitted-v1',kind:'submitted',version_number:7,confirmed_at:'2026-11-01',sha256:'original-hash'});
  const app=freeze(application({versions:[version],latest_submitted_version_id:version.id})); const h=harness([app],selectedHash);
  let lists=0, reads=0;
  h.ctx.listVersions=async received=>{assert(received===app); lists++; return {versions:[version]};};
  h.ctx.readVersion=async (received,id)=>{assert(received===app); assert.equal(id,version.id); reads++; return {...version,markdown:original,answers:[{number:1,question:'동기',text:exact}]};};
  assert.equal(lists,0); assert.equal(reads,0);
  const panel=await openVersions(h); assert.equal(lists,1); assert.equal(reads,0);
  const pick=byClass(panel,'application-version-option').find(n=>n.textContent.startsWith('제출본 7')); await pick.click();
  assert.equal(reads,1); assert.match(panel.textContent,/변경되지 않는 보관본/);
  await byText(panel,'보관본 원문 복사').click(); assert.equal(h.calls.copies[0],original);
  await byText(panel,'문항 1 본문 복사').click(); assert.equal(h.calls.copies[1],exact);
  await byText(panel,'보관본 Markdown 다운로드').click(); assert.equal(await h.calls.downloads[0].text(),original);
  assert.equal(h.calls.posts.length,0); assert.equal(h.calls.fetch.length,0);
  h.ctx.state={...h.ctx.state,applications:[freeze({...app,text:'NEW DRAFT',pipeline_view:{status:'applied'},revision:9})]}; h.render();
  assert(byClass(h.host,'application-version-option').find(n=>n.attributes['aria-current']==='true').textContent.startsWith('제출본 7'));
  assert.equal(byClass(h.host,'application-version-content')[0].textContent.includes(original),true);
  assert.equal(version.sha256,'original-hash'); assert.equal(h.calls.submitted.length,1);
});

test('history errors retry without invented endpoints or a false empty history', async () => {
  const h=harness([application({versions:[]})],selectedHash); let attempts=0;
  h.ctx.listVersions=async()=>{if(++attempts===1) throw new Error('읽기 실패'); return {versions:[{id:'old',kind:'draft',version_number:2}]};};
  const panel=await openVersions(h); assert.match(panel.textContent,/읽기 실패/);
  assert(!panel.textContent.includes('보관된 이전 버전이 없어요'));
  panel.open=false; await panel.dispatch('toggle'); panel.open=true; await panel.dispatch('toggle'); assert.equal(attempts,2);
  let reads=0; h.ctx.readVersion=async()=>{if(++reads===1) throw new Error('본문 실패'); return {id:'old',markdown:'ARCHIVE'};};
  await byText(panel,'이전 초안 2').click(); assert.match(panel.textContent,/본문 실패/);
  await byText(panel,'이전 초안 2').click(); assert.equal(reads,2); assert.match(panel.textContent,/ARCHIVE/);
  assert.equal(h.calls.posts.length,0); assert.equal(h.calls.fetch.length,0);
});

test('unwired version and evidence reads remain explicit without fabricating backend routes', async () => {
  const h=harness([application({versions:[{id:'metadata-only',kind:'submitted',version_number:1}]})],selectedHash);
  const panel=await openVersions(h); await byText(panel,'제출본 1').click();
  assert.match(panel.textContent,/보관본 원문 조회가 연결되지 않았어요/);
  assert.match(panel.textContent,/metadata-only/); assert.equal(h.calls.posts.length,0); assert.equal(h.calls.fetch.length,0);
});

test('current-question evidence uses the optional parent callback and keeps the other question unmounted', async () => {
  const a=application({answers:[{number:1,question:'첫째',text:'FIRST'},{number:2,question:'둘째',text:'SECOND'}]});
  const h=harness([a],selectedHash), ref=freeze({evidence_id:'source-1',quote:'원문 <script>인용</script>'}); let opened;
  h.ctx.openEvidence=async value=>{opened=value;};
  const data={writing_quality:{status:'ready'},writing_quality_by_question:{
    '1':{status:'ready',claims:[{quote:'첫째 주장',refs:[ref]}]},
    '2':{status:'ready',episodes:[{episode:'다른 문항의 긴 설명',reason:'다른 선택 이유'}]}}};
  const panel=await openAudit(h,data);
  assert(!panel.textContent.includes('다른 문항의 긴 설명'));
  await byText(panel,'원문 근거 읽기').click();
  assert(opened.application===a); assert.equal(opened.question,'1'); assert(opened.ref===ref);
  assert.equal(walk(panel).filter(n=>n.tagName==='SCRIPT').length,0); assert.equal(h.calls.posts.length,0);
  await byClass(h.host,'answer-jump-button')[1].click();
  assert.match(auditPanel(h).textContent,/다른 문항의 긴 설명/);
  assert(!auditPanel(h).textContent.includes('첫째 주장'));
});

test('polling while an evidence read is pending reuses the read and the current question drawer', async () => {
  const h=harness([application({answers:[{number:1,question:'하나',text:'ONE'},{number:2,question:'둘',text:'TWO'}]})],selectedHash);
  let finish,reads=0;
  h.ctx.get=()=>{reads++; return new Promise(resolve=>{finish=resolve;});};
  const panel=auditPanel(h); panel.open=true; const pending=panel.dispatch('toggle');
  await byClass(h.host,'answer-jump-button')[1].click();
  const current=auditPanel(h); assert(current.open); await current.dispatch('toggle'); assert.equal(reads,1);
  finish({writing_quality:{status:'ready'},writing_quality_by_question:{'1':{status:'ready',context_notes:['ONE NOTE']},'2':{status:'ready',context_notes:['TWO NOTE']}}}); await pending;
  assert.match(current.textContent,/TWO NOTE/); assert(!current.textContent.includes('ONE NOTE'));
  assert.equal(byClass(h.host,'answer-body')[0].textContent,'TWO');
});

test('the company preview question-one link opens its pure body directly', async () => {
  const h=harness([application({answers:[{number:1,question:'첫 문항',text:exact},{number:2,question:'둘째',text:'SECOND'}]})]);
  const direct=byClass(h.host,'application-preview-question')[0];
  assert.equal(direct.href,selectedHash+'&question=1');
  h.window.location.hash=direct.href; h.render();
  assert.deepEqual(byClass(h.host,'answer-body').map(n=>n.textContent),[exact]);
  await byText(h.host,'답변 본문 복사').click(); assert.equal(h.calls.copies[0],exact);
  assert.equal(h.window.location.hash,selectedHash+'&question=1');
});

test('unrelated application polls and status-only changes retain the selected body node', () => {
  const app=application(), other=application({id:'other'}); const h=harness([app,other],selectedHash);
  const body=byClass(h.host,'answer-body')[0]; body.focus();
  h.ctx.state={...h.ctx.state,applications:[app,{...other,revision:9}]}; h.render();
  assert(body===byClass(h.host,'answer-body')[0]); assert(h.document.activeElement===body);
  h.ctx.state={...h.ctx.state,applications:[{...app,pipeline_view:{status:'applied'}},other]}; h.render();
  assert(body===byClass(h.host,'answer-body')[0]); assert(h.document.activeElement===body);
});

test('parent clipboard fallbacks restore focus without taking focus from another control', async () => {
  const h=harness([application()],selectedHash);
  h.ctx.copyText=async value=>{h.calls.copies.push(value); h.document.activeElement=h.document.body;};
  await byText(h.host,'답변 본문 복사').click();
  assert.equal(h.document.activeElement.dataset.applicationControl,'copy-a/? 한글-1');
  const other=byClass(h.host,'application-register')[0];
  h.ctx.copyText=async()=>{other.focus();}; await byText(h.host,'답변 본문 복사').click();
  assert(h.document.activeElement===other);
});

test('a cached answer does not stay disabled when its pending copy finishes on another question', async () => {
  const h=harness([application({answers:[{number:1,question:'첫째',text:'FIRST'},{number:2,question:'둘째',text:'SECOND'}]})],selectedHash); let finish;
  h.ctx.copyText=()=>new Promise(resolve=>{finish=resolve;});
  const pending=byText(h.host,'답변 본문 복사').click();
  h.ctx.state={...h.ctx.state,applications:[{...h.ctx.state.applications[0],pipeline_view:{status:'applied'}}]}; h.render();
  await byClass(h.host,'answer-jump-button')[1].click(); finish(); await pending;
  await byClass(h.host,'answer-jump-button')[0].click();
  assert.equal(byText(h.host,'답변 본문 복사').disabled,false);
});

test('version registration reveals the existing parent form and never submits by opening it', async () => {
  const h=harness([application()],selectedHash), panel=await openVersions(h);
  await byText(panel,'새 제출본 등록').click();
  assert(byClass(h.host,'submitted-version')[0].open);
  assert([...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel==='management').open);
  assert(h.document.activeElement===byClass(h.host,'submitted-version')[0]);
  assert.equal(h.calls.submitted.length,1); assert.equal(h.calls.posts.length,0);
});

const settleReads = () => new Promise(resolve=>setImmediate(resolve));
const versionMetadata = (id,number=1) => ({id,application_id:'a/? 한글',kind:'submitted',version_number:number});
const versionOptions = versions => ({
  listVersions:async()=>({versions:versions.map(({markdown,answers,...meta})=>meta)}),
  readVersion:async(_application,id)=>versions.find(v=>v.id===id)
});

test('list polling accepts browser-like NodeLists without Array.find and preserves selection and scroll', async () => {
  const app=application(), other=application({id:'other',company:'다른 회사',job_id:null});
  const h=harness([app,other]);
  const nodes=h.host.querySelectorAll('ul'); assert.equal(nodes.find,undefined); assert.equal(nodes.filter,undefined);
  assert.equal(nodes.item(0),[...nodes][0]);
  await byClass(h.host,'application-list-link').find(n=>n.dataset.applicationPreview==='other').click();
  byClass(h.host,'application-list')[0].scrollTop=123;
  h.ctx.state={...h.ctx.state,applications:[{...app,updated_at:'2026-11-05'},other]};
  assert.doesNotThrow(h.render);
  assert.equal(byClass(h.host,'application-list')[0].scrollTop,123);
  assert.equal(byClass(h.host,'application-list-link').find(n=>n.attributes['aria-current']==='true').dataset.applicationPreview,'other');
});

test('a fresh version deep URL automatically opens the actual immutable reader without extra clicks', async () => {
  const version=freeze({...versionMetadata('v/? 한글'),markdown:'  # 보관본\r\n**그대로**  ',answers:[{number:2,text:exact}]});
  const app=freeze(application({versions:[]})); const original=JSON.stringify(app); let lists=0,reads=0;
  const h=harness([app],selectedHash+'&question=2&version='+encodeURIComponent(version.id),{
    listVersions:async a=>{assert(a===app); lists++;return {versions:[versionMetadata(version.id)]};},
    readVersion:async(a,id)=>{assert(a===app); assert.equal(id,version.id); reads++;return version;}
  });
  await settleReads();
  const panel=[...h.host.querySelectorAll('details[data-application-panel]')].find(n=>n.dataset.applicationPanel==='versions');
  assert(panel.open); assert.equal(lists,1); assert.equal(reads,1);
  assert(byClass(h.host,'application-document')[0].className.includes('is-version-view'));
  assert.equal(byClass(h.host,'application-reading-layout')[0].hidden,true);
  assert.equal(byClass(h.host,'answer-body').length,0,'The current draft is not mounted as the archived answer');
  assert.match(visible(h.host),/변경되지 않는 보관본/); assert(visible(h.host).includes(version.markdown));
  assert(!visible(h.host).includes('WRONG LEGACY BODY'));
  await byText(panel,'문항 2 본문 복사').click(); assert.equal(h.calls.copies[0],exact);
  assert.equal(new URLSearchParams(h.window.location.hash.split('?')[1]).get('question'),'2');
  assert.equal(JSON.stringify(app),original); assert.equal(h.calls.posts.length,0);
});

test('version picks write the encoded URL; Back, Forward and a fresh renderer restore the selected version', async () => {
  const one={...versionMetadata('one',1),markdown:'FIRST ARCHIVE'},two={...versionMetadata('two',2),markdown:'SECOND ARCHIVE'};
  const options=versionOptions([one,two]); const h=harness([application({versions:[]})],selectedHash+'&question=1&keep=yes',options);
  let panel=await openVersions(h);
  await byText(panel,'제출본 1').click(); const first=h.window.location.hash;
  assert.equal(new URLSearchParams(first.split('?')[1]).get('version'),'one');
  assert.equal(new URLSearchParams(first.split('?')[1]).get('keep'),'yes');
  await byText(panel,'제출본 2').click(); const second=h.window.location.hash;
  assert.match(visible(h.host),/SECOND ARCHIVE/);
  h.window.history.back(); h.render(); await settleReads();
  assert.equal(h.window.location.hash,first); assert.match(visible(h.host),/FIRST ARCHIVE/);
  assert(!visible(h.host).includes('SECOND ARCHIVE'));
  h.window.history.forward(); h.render(); await settleReads();
  assert.equal(h.window.location.hash,second); assert.match(visible(h.host),/SECOND ARCHIVE/);
  const reload=harness([application({versions:[]})],second,options); await settleReads();
  assert.match(visible(reload.host),/SECOND ARCHIVE/);
  assert.equal(byClass(reload.host,'application-version-option').find(n=>n.attributes['aria-current']==='true').textContent,'제출본 2');
});

test('omitted and explicit current versions show the current question and retain the archived Back entry', async () => {
  const version={...versionMetadata('old'),markdown:'OLD IMMUTABLE'};
  const app=application({versions:[],answers:[{number:1,question:'첫째',text:'ONE'},{number:2,question:'둘째',text:'TWO'}]});
  const options=versionOptions([version]), initial=selectedHash+'&question=2&version=old';
  const h=harness([app],initial,options); await settleReads();
  await byText(h.host,'현재 초안').click();
  const query=new URLSearchParams(h.window.location.hash.split('?')[1]);
  assert.equal(query.has('version'),false); assert.equal(query.get('question'),'2');
  assert.equal(byClass(h.host,'application-reading-layout')[0].hidden,false);
  assert.equal(byClass(h.host,'answer-body')[0].textContent,'TWO');
  assert.equal(h.document.activeElement.dataset.applicationControl,'question-body-a/? 한글-2');
  h.window.history.back(); h.render(); await settleReads(); assert.equal(h.window.location.hash,initial); assert.match(visible(h.host),/OLD IMMUTABLE/);
  h.window.location.hash=selectedHash+'&question=2&version=current'; h.render();
  assert.equal(byClass(h.host,'answer-body')[0].textContent,'TWO');
  const reload=harness([app],h.window.location.hash,options); await settleReads();
  assert.equal(byClass(reload.host,'answer-body')[0].textContent,'TWO');
});

test('missing or cross-application version responses stay on the requested URL and never substitute the draft', async () => {
  for (const wrongApplication of [false,true]) {
    let attempts=0;
    const h=harness([application({versions:[]})],selectedHash+'&question=1&version=missing',{
      listVersions:async()=>({versions:[]}),readVersion:async()=>{
        attempts++; if(attempts===1) {
          if(wrongApplication) return {...versionMetadata('missing'),application_id:'other',markdown:'OTHER PRIVATE BODY'};
          throw new Error('찾을 수 없는 버전 (404)');
        }
        return {...versionMetadata('missing'),markdown:'RECOVERED'};
      }
    });
    await settleReads();
    assert.match(visible(h.host),wrongApplication ? /다른 응답/ : /404/);
    assert.equal(byClass(h.host,'answer-body').length,0); assert(!visible(h.host).includes('OTHER PRIVATE BODY'));
    assert.equal(new URLSearchParams(h.window.location.hash.split('?')[1]).get('version'),'missing');
    await byText(h.host,'보관본 다시 불러오기').click(); assert.equal(attempts,2); assert.match(visible(h.host),/RECOVERED/);
    assert.equal(h.calls.posts.length,0);
  }
});

test('late version reads cannot change a newer route and polling deduplicates pending reads', async () => {
  const app=application({versions:[]}); const completions={}; const reads=[];
  const h=harness([app],selectedHash+'&question=1&version=one',{
    listVersions:async()=>({versions:[versionMetadata('one'),versionMetadata('two',2)]}),
    readVersion:(_app,id)=>{reads.push(id);return new Promise(resolve=>{completions[id]=resolve;});}
  });
  await settleReads();
  h.ctx.state={...h.ctx.state,applications:[{...app,revision:4}]}; h.render();
  await settleReads(); assert.deepEqual(reads,['one']);
  h.window.location.hash=selectedHash+'&question=1&version=two'; h.render(); await settleReads();
  completions.two({...versionMetadata('two',2),markdown:'TWO ARCHIVE'}); await settleReads(); assert.match(visible(h.host),/TWO ARCHIVE/);
  completions.one({...versionMetadata('one'),markdown:'ONE LATE'}); await settleReads();
  assert.match(visible(h.host),/TWO ARCHIVE/); assert(!visible(h.host).includes('ONE LATE'));
  assert.equal(new URLSearchParams(h.window.location.hash.split('?')[1]).get('version'),'two');
  h.window.location.hash=selectedHash+'&question=1'; h.render();
  assert.equal(byClass(h.host,'answer-body')[0].textContent,exact); assert.equal(h.calls.posts.length,0);
});

test('open versions, successfully register a submitted version, then reenter fetches exactly twice and shows the new entry', async () => {
  const {versions:unused,...app}=application({latest_submitted_version_id:'old'});
  const old=freeze({...versionMetadata('old'),markdown:'IMMUTABLE ORIGINAL'});
  const added=freeze({...versionMetadata('new',2),markdown:'NEW SUBMITTED'});
  let rows=[versionMetadata('old')], gets=0, reads=0;
  const h=harness([app],selectedHash,{
    listVersions:async()=>{gets++;return {versions:rows};},
    readVersion:async(_app,id)=>{reads++;assert.equal(id,'old');return old;}
  });
  const panel=await openVersions(h); assert.equal(gets,1);
  await byText(panel,'제출본 1').click();
  await byText(panel,'현재 초안').click();
  assert.equal(reads,1);
  // Model the existing parent's successful write and subsequent /api/state refresh.
  const form=byClass(h.host,'submitted-version')[0], input=byClass(form,'fixture-submitted-input')[0];
  h.ctx.post=async (target,payload)=>{
    h.calls.posts.push([target,payload]);
    assert.equal(target,'/api/applications/a%2F%3F%20%ED%95%9C%EA%B8%80/submitted-version');
    assert.equal(payload.markdown,added.markdown);
    rows=[versionMetadata('old'),versionMetadata('new',2)];
    h.ctx.state={...h.ctx.state,applications:[{...app,latest_submitted_version_id:'new',updated_at:'2026-11-05T12:00:00'}]};
    return added;
  };
  const save=h.ctx.button('제출본 등록',b=>h.ctx.action(`submitted-${app.id}`,b,async()=>{
    await h.ctx.post(`/api/applications/${encodeURIComponent(app.id)}/submitted-version`,{request_id:'submitted-fixture-1',markdown:input.value});
    input.value='';form.open=false;
  }));
  form.append(save);
  await byText(panel,'새 제출본 등록').click(); input.value=added.markdown; await save.click();
  assert.equal(h.ctx.state.applications[0].versions,undefined);
  assert.equal(gets,1,'Invalidation waits for reentry instead of polling all versions');
  await byText(h.host,'버전 보기').click();
  assert.equal(gets,2); assert(byText(panel,'제출본 2'));
  for(let i=0;i<3;i++) {
    h.ctx.state={...h.ctx.state,applications:[{...h.ctx.state.applications[0],updated_at:`status-${i}`,pipeline_view:{status:'applied',days_waiting:i}}]};
    h.render(); await byText(h.host,'버전 보기').click();
  }
  assert.equal(gets,2,'Status-only refreshes and reentry reuse the refreshed list');
  await byText(panel,'제출본 1').click(); assert.equal(reads,1,'Known immutable bodies remain cached');
  assert.match(visible(h.host),/IMMUTABLE ORIGINAL/); assert.equal(old.markdown,'IMMUTABLE ORIGINAL');
  assert.equal(h.calls.posts.length,1);
});

test('current version markers invalidate the list once without coupling it to ordinary refresh timestamps', async () => {
  for(const marker of ['revision','current_version_id','preserved_draft_version_id']) {
    const {versions:unused,...app}=application(); let gets=0;
    const h=harness([app],selectedHash,{listVersions:async()=>({versions:[versionMetadata(`v${++gets}`,gets)]})});
    await openVersions(h); assert.equal(gets,1);
    h.ctx.state={...h.ctx.state,applications:[{...app,updated_at:'pipeline-only',pipeline_view:{status:'applied'}}]}; h.render();
    await byText(h.host,'버전 보기').click(); assert.equal(gets,1);
    h.ctx.state={...h.ctx.state,applications:[{...h.ctx.state.applications[0],[marker]:marker==='revision'?4:'new-marker'}]}; h.render();
    await byText(h.host,'버전 보기').click(); assert.equal(gets,2,marker);
    assert(byText(h.host,'제출본 2')); h.render(); await byText(h.host,'버전 보기').click(); assert.equal(gets,2,marker);
  }
});

test('version-list invalidation preserves a pending immutable body read', async () => {
  const {versions:unused,...app}=application({latest_submitted_version_id:'old'}); let gets=0,reads=0,finish;
  const h=harness([app],selectedHash+'&question=1&version=old',{
    listVersions:async()=>({versions:++gets===1?[versionMetadata('old')]:[versionMetadata('old'),versionMetadata('new',2)]}),
    readVersion:()=>{reads++;return new Promise(resolve=>{finish=resolve;});}
  });
  await settleReads(); assert.equal(gets,1); assert.equal(reads,1);
  h.ctx.state={...h.ctx.state,applications:[{...app,latest_submitted_version_id:'new'}]}; h.render();
  await byText(h.host,'버전 보기').click(); assert.equal(gets,2); assert.equal(reads,1); assert(byText(h.host,'제출본 2'));
  finish({...versionMetadata('old'),markdown:'PENDING ORIGINAL PRESERVED'}); await settleReads();
  assert.match(visible(h.host),/PENDING ORIGINAL PRESERVED/);
  assert.equal(new URLSearchParams(h.window.location.hash.split('?')[1]).get('version'),'old');
  await byText(h.host,'보관본 원문 복사').click(); assert.equal(h.calls.copies[0],'PENDING ORIGINAL PRESERVED');
  assert.equal(gets,2); assert.equal(reads,1);
});

test('an old in-flight list cannot mark an invalidated version list as fresh', async () => {
  const {versions:unused,...app}=application({latest_submitted_version_id:'old'}); let gets=0,finish;
  const h=harness([app],selectedHash,{
    listVersions:()=>{if(++gets===1) return new Promise(resolve=>{finish=resolve;});return Promise.resolve({versions:[versionMetadata('old'),versionMetadata('new',2)]});}
  });
  const first=openVersions(h); await settleReads(); assert.equal(gets,1);
  h.ctx.state={...h.ctx.state,applications:[{...app,latest_submitted_version_id:'new'}]}; h.render();
  const reentry=byText(h.host,'버전 보기').click();
  finish({versions:[versionMetadata('old')]}); await Promise.all([first,reentry]);
  assert.equal(gets,2); assert(byText(h.host,'제출본 2'));
  await byText(h.host,'버전 보기').click(); assert.equal(gets,2);
});
