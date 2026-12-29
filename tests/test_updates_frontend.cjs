// node --test tests/test_updates_frontend.cjs (no dependencies or real update calls).
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.join(__dirname,'..');
const source = fs.readFileSync(path.join(root,'static/updates.js'),'utf8');

class Element {
  constructor(tag,document) {
    this.tagName = tag.toUpperCase(); this.document = document; this.children = []; this.events = {};
    this.attributes = {}; this.className = ''; this.dataset = {}; this._text = ''; this.disabled = false; this.hidden = false;
    this.classList = {add:name => {this.className += ' ' + name;}};
  }
  set textContent(value) {this._text = String(value); this.replaceChildren();}
  get textContent() {return this._text + this.children.map(n => n.textContent).join('');}
  set innerHTML(_) {throw new Error('Unescaped HTML is forbidden');}
  append(...nodes) {for (const node of nodes) {node.parent = this; this.children.push(node);}}
  replaceChildren(...nodes) {this.children.forEach(n => {n.parent = null;}); this.children = []; this.append(...nodes);}
  setAttribute(key,value) {this.attributes[key] = String(value);}
  addEventListener(name,fn) {(this.events[name] ||= []).push(fn);}
  async fire(name) {for (const fn of this.events[name] || []) await fn({target:this,preventDefault(){}});}
  async click() {if (!this.disabled) {this.document.activeElement = this; return this.fire('click');}}
}
const walk = node => node.children.flatMap(n => [n,...walk(n)]);
const byClass = (host,cls) => walk(host).find(n => n.className.split(/\s+/).includes(cls));
const button = (host,label) => walk(host).find(n => n.tagName === 'BUTTON' && n.textContent === label);
const visible = node => node.hidden ? '' : node._text + (node.tagName === 'DETAILS' && !node.open
  ? node.children.filter(n => n.tagName === 'SUMMARY') : node.children).map(visible).join('\n');
const settle = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => {let resolve,reject; const promise = new Promise((a,b) => {resolve=a; reject=b;}); return {promise,resolve,reject};};
const freeze = value => {if (value && typeof value === 'object') {Object.values(value).forEach(freeze); Object.freeze(value);} return value;};
const installed = {version:'0.12.0',release_id:'test-012',contract_version:1,data_schema:1,kind:'native',path:'/synthetic/CareerRoom.app'};
const state = (status = 'idle',extra = {}) => ({installed:{...installed},enabled:true,feed_configured:true,signature_configured:true,
  feed_error:null,feed_error_code:null,retryable:false,next_action:'',checked_at:null,retry_after:null,online_available:true,
  source_state:'current',max_offline_bytes:128*1024*1024,index_sequence:null,publication_state:'current',
  status,message:'',available:null,transaction:null,can_apply:true,...extra});
const verified = (extra = {}) => state('verified',{available:{version:'0.12.1',summary:'경험 지도와 업데이트 개선'},
  transaction:{id:'tx /?한글',status:'verified',message:'서명·내용 검증 완료',preserved_files:[],reconnect_required:false,backup_path:''},...extra});

function harness(handler = () => state(), {holdFile = false, now = () => Date.now()} = {}) {
  const document = {activeElement:null}; document.createElement = tag => new Element(tag,document);
  const host = document.createElement('div'), window = {}, calls = [], notices = [], timers = new Map(), readers = [];
  let timerId = 0;
  class FileReader {
    constructor() {this.readyState = 0; readers.push(this);}
    readAsDataURL(file) {
      this.readyState = 1;
      this.finish = () => {
        if (this.readyState !== 1) return;
        this.readyState = 2;
        if (file.failRead) this.onerror();
        else {this.result = 'data:application/zip;base64,' + (file.content || 'UEsDBA=='); this.onload();}
      };
      if (!holdFile) Promise.resolve().then(this.finish);
    }
    abort() {this.readyState = 2; this.aborted = true; this.onabort();}
  }
  class Clock extends Date {static now() {return now();}}
  vm.runInNewContext(source,{window,document,FileReader,Date:Clock,
    setTimeout:(fn,delay) => {const id=++timerId; timers.set(id,{fn,delay}); return id;},clearTimeout:id => timers.delete(id)}, {filename:'updates.js'});
  const controller = window.CareerUpdates.mount({root:host,notify:message => notices.push(message),request:async (url,options = {}) => {
    assert.match(url,/^\/api\/updates(?:\/(?:check|download|prepare|apply|recover))?$/);
    const call = {url,...JSON.parse(JSON.stringify(options))}; calls.push(call); return handler(call);
  }});
  const activate = async () => {controller.setActive(true); await settle();};
  const tick = async () => {const next=timers.entries().next().value; if (next) {timers.delete(next[0]); await next[1].fn(); await settle();}};
  const choose = async (file = {name:'CareerRoom.zip',size:4}) => {
    const input = walk(host).find(n => n.tagName === 'INPUT'); input.files = [file]; input.value = 'C:\\fakepath\\' + file.name;
    await input.fire('change'); return input;
  };
  return {host,controller,calls,notices,timers,readers,activate,tick,choose};
}

test('entering Settings reads once; normal renders and idle status do not poll or change anything', async () => {
  const h = harness(); assert.equal(h.calls.length,0); assert.equal(button(h.host,'업데이트 적용').disabled,true);
  await h.activate(); assert.deepEqual(h.calls,[{url:'/api/updates'}]);
  for (let i=0;i<20;i++) h.controller.setActive(true);
  assert.equal(h.calls.length,1); assert.equal(h.timers.size,0); assert.equal(h.notices.length,0);
  assert.match(visible(h.host),/설치된 버전\nv0.12.0/);
  assert.equal(walk(h.host).filter(n => n.tagName === 'INPUT').length,1);
  assert.equal(walk(h.host).find(n => n.tagName === 'INPUT').type,'file');
});

test('checking is an explicit empty JSON POST, and an available release never applies automatically', async () => {
  const h = harness(call => call.url.endsWith('/check')
    ? state('available',{available:{version:'0.12.1',summary:'새 기능\n자료 유지'}}) : state());
  await h.activate(); await button(h.host,'업데이트 확인').click();
  const call=h.calls[1]; assert.equal(call.url,'/api/updates/check'); assert.equal(call.method,'POST');
  assert.deepEqual(JSON.parse(call.body),{}); assert.equal(call.headers['Content-Type'],'application/json');
  assert.match(visible(h.host),/v0.12.1/); assert.match(visible(h.host),/새 기능\n자료 유지/);
  assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(h.calls.length,2); assert.equal(h.timers.size,0);
});

test('official feed download uses an empty JSON POST, verifies the result and still requires explicit apply', async () => {
  const h=harness(call => call.url.endsWith('/download') ? verified() : state('available',{
    available:{version:'0.12.1',summary:'공식 업데이트',url:'https://official.example/CareerRoom.zip'}}));
  await h.activate(); const download=button(h.host,'업데이트 내려받기');
  assert.equal(download.hidden,false); assert.equal(download.disabled,false); await download.click();
  assert.equal(h.calls[1].url,'/api/updates/download'); assert.equal(h.calls[1].method,'POST');
  assert.deepEqual(JSON.parse(h.calls[1].body),{}); assert(!h.calls[1].body.includes('url'));
  assert.equal(button(h.host,'업데이트 적용').disabled,false); assert.equal(h.calls.length,2); assert.equal(h.notices.length,0);
});

test('download is unavailable without all official feed prerequisites, and failed downloads never become success', async () => {
  for (const extra of [{feed_configured:false},{signature_configured:false},{enabled:false},{available:{version:'0.12.1'}}]) {
    const h=harness(() => state('available',{available:{version:'0.12.1',url:'https://official.example/update.zip'},...extra}));
    await h.activate(); const download=button(h.host,'업데이트 내려받기'); assert.equal(download.hidden,true);
    await download.fire('click'); assert.equal(h.calls.length,1);
  }
  const h=harness(call => {if (call.url.endsWith('/download')) throw Object.assign(new Error('서명 불일치'),{status:400});
    return state('available',{available:{version:'0.12.1',url:'https://official.example/update.zip'}});});
  await h.activate(); await button(h.host,'업데이트 내려받기').click();
  assert.match(visible(h.host),/서명 불일치/); assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(h.notices.length,0);
});

test('backed_up and validating are pending states that block actions and poll without invalid-response errors', async () => {
  for (const status of ['backed_up','validating']) {
    const h=harness(() => verified({status})); await h.activate();
    assert.equal(h.host.dataset.status,status); assert.equal(byClass(h.host,'inline-error').hidden,true);
    assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(button(h.host,'업데이트 확인').disabled,true);
    assert.equal(button(h.host,'업데이트 ZIP 선택').disabled,true); assert.equal(h.timers.size,1);
    await h.tick(); assert.equal(h.calls.at(-1).url,'/api/updates'); assert.equal(h.notices.length,0);
  }
});

test('ZIP preparation sends only filename and base64 in JSON; applying requires a separate click and transaction ID body', async () => {
  const h = harness(call => call.url.endsWith('/prepare') ? freeze(verified()) : call.url.endsWith('/apply')
    ? state('waiting_for_idle',{transaction:{id:'tx /?한글',status:'waiting_for_idle',preserved_files:[]}}) : state());
  await h.activate(); const input=await h.choose({name:'CareerRoom.ZIP',size:4,content:'UEsDBA=='});
  assert.equal(input.value,''); assert.equal(h.readers.length,1);
  assert.deepEqual(JSON.parse(h.calls[1].body),{filename:'CareerRoom.ZIP',content_base64:'UEsDBA=='});
  assert.equal(h.calls[1].url,'/api/updates/prepare'); assert.equal(h.calls[1].method,'POST');
  assert.equal(h.calls[1].headers['Content-Type'],'application/json'); assert.equal(h.calls.length,2);
  assert.match(visible(h.host),/검증한 버전 · v0.12.1/); assert.match(visible(h.host),/앱이 닫히거나 다시 시작/);
  assert.equal(button(h.host,'업데이트 적용').disabled,false); assert.equal(h.notices.length,0);
  await button(h.host,'업데이트 적용').click();
  assert.equal(h.calls[2].url,'/api/updates/apply'); assert.deepEqual(JSON.parse(h.calls[2].body),{transaction_id:'tx /?한글'});
  assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(h.timers.size,1); assert.equal(h.notices.length,0);
});

test('unconfigured feed and signing are product readiness issues; check and server validation remain usable', async () => {
  const h = harness(() => verified({feed_configured:false,signature_configured:false})); await h.activate();
  assert.match(visible(h.host),/공식 배포 준비 중\. 운영 공개키가 포함된 전환 버전이 필요해요\./);
  assert.match(visible(h.host),/운영 공개키가 없어 파일의 서명을 검증하거나 적용할 수 없어요/);
  assert.match(visible(h.host),/제품의 배포 준비가 완료되지 않았어요/);
  assert(!visible(h.host).includes('연결 문제'));
  assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(button(h.host,'업데이트 확인').disabled,false);
  assert.equal(button(h.host,'업데이트 ZIP 선택').disabled,false);
  await button(h.host,'업데이트 적용').fire('click'); assert.equal(h.calls.length,1);
  await h.choose(); assert.equal(h.calls[1].url,'/api/updates/prepare'); assert.equal(h.calls.length,2);
});

test('source checkout cannot apply even an inconsistent can_apply:true; source validation errors remain visible', async () => {
  const h = harness(call => {
    if (call.url.endsWith('/prepare')) throw new Error('지원하지 않는 서명 형식');
    return verified({installed:{...installed,kind:'source'},enabled:false,can_apply:false});
  });
  await h.activate(); assert.match(visible(h.host),/소스 체크아웃에서 실행 중/);
  assert.equal(button(h.host,'업데이트 적용').disabled,true); await h.choose();
  assert.match(visible(h.host),/지원하지 않는 서명 형식/); assert.equal(h.notices.length,0);
  assert.equal(button(h.host,'업데이트 확인').disabled,false);
  const inconsistent=harness(() => verified({installed:{...installed,kind:'source'}})); await inconsistent.activate();
  await button(inconsistent.host,'업데이트 적용').fire('click'); assert.equal(inconsistent.calls.length,1);
});

test('only verified, enabled, signed, server-allowed transactions can apply', async t => {
  const cases = [verified({can_apply:false}),verified({enabled:false}),verified({signature_configured:false}),
    verified({transaction:null}),verified({transaction:{id:'   ',status:'verified'}}),verified({transaction:{id:42,status:'verified'}}),
    verified({transaction:{id:'t1',status:'error'}}),verified({transaction:{id:'t1',status:'complete'}}),
    verified({available:null}),verified({available:{version:'',summary:'대상 버전 없음'}}),
    ...['idle','available','waiting_for_idle','backed_up','applying','validating','complete','partial','rolled_back','error','recovery_required'].map(status => verified({status}))];
  for (const [i,result] of cases.entries()) await t.test(`${i}: ${result.status}`,async () => {
    const h=harness(() => freeze(result)); await h.activate();
    const apply=button(h.host,'업데이트 적용'); assert.equal(apply.disabled,true);
    await apply.fire('click'); assert.equal(h.calls.length,1); assert.equal(h.notices.length,0);
  });
  const offline=harness(() => verified({feed_configured:false})); await offline.activate();
  assert.equal(button(offline.host,'업데이트 적용').disabled,false);
});

test('file limits reject oversize, non-ZIP and empty files before reading or uploading; exact 128MiB is allowed', async () => {
  const h = harness(); await h.activate();
  for (const file of [{name:'x.zip',size:128*1024*1024+1},{name:'x.txt',size:5},{name:'x.zip',size:0}]) {
    await h.choose(file); assert.equal(h.calls.length,1); assert.equal(h.readers.length,0);
    assert.equal(button(h.host,'업데이트 적용').disabled,true);
  }
  await h.choose({name:'x.zip',size:128*1024*1024}); assert.equal(h.calls.length,2); assert.equal(h.readers.length,1);
  assert.equal(h.notices.length,0);
});

test('source readiness, unpublished, offline and rate-limited states never report latest or installation success', async t => {
  const cases = [
    ['not_configured',{feed_configured:false,signature_configured:false},/제품 배포 준비 미완료/],
    ['not_published',{},/정식 게시 미완료/],
    ['offline',{},/온라인 확인 불가/],
    ['rate_limited',{},/조회 재시도 대기/],
    ['invalid_index',{},/배포 목록 확인 실패/],
    ['compatible_version_unavailable',{},/호환 업데이트 없음/]
  ];
  for (const [status,extra,expected] of cases) await t.test(status,async () => {
    const h=harness(() => state(status,{source_state:status,publication_state:status,online_available:false,
      next_action:'공식 안내에 따라 다음 배포를 확인하세요.',...extra}));
    await h.activate(); assert.equal(h.host.dataset.status,status); assert.match(visible(h.host),expected);
    assert.match(visible(h.host),/다음 행동 · 공식 안내에 따라 다음 배포를 확인하세요/);
    assert.equal(byClass(h.host,'inline-error').hidden,true); assert.equal(button(h.host,'업데이트 적용').disabled,true);
    assert.equal(h.calls.length,1); assert.equal(h.timers.size,0); assert.equal(h.notices.length,0);
    assert(!visible(h.host).includes('최신 버전')); assert(!visible(h.host).includes('설치 완료'));
  });
});

test('online errors have distinct explanations, expose safe metadata and keep cached releases informational', async t => {
  const cases = [
    ['not_published','not_published',/아직 게시되지 않았어요/],
    ['expired','invalid_index',/유효 기간이 지났어요/],
    ['withdrawn','compatible_version_unavailable',/배포가 철회됐어요/],
    ['signature_invalid','invalid_index',/목록의 서명을 확인하지 못했어요/],
    ['network_error','offline',/서버에 연결하지 못했어요/],
    ['rate_limited','rate_limited',/요청 한도에 도달했어요/],
    ['unsupported_platform','compatible_version_unavailable',/운영체제나 CPU에 맞는 공식 업데이트 파일이 없어요/]
  ];
  for (const [code,sourceState,expected] of cases) await t.test(code,async () => {
    const h=harness(() => state('available',{source_state:sourceState,publication_state:sourceState,
      feed_error_code:code,feed_error:'정제된 조회 오류',online_available:false,retryable:code === 'network_error',
      checked_at:1792200000,index_sequence:17,message:'최신 버전이에요.',
      available:{version:'0.12.1',summary:'이전에 확인한 변경 내용',url:'https://official.example/cached.zip'}}));
    await h.activate(); assert.match(visible(h.host),expected); assert.match(visible(h.host),/기존 자료 작업은 계속/);
    assert.match(visible(h.host),/마지막 온라인 확인 · /); assert(!visible(h.host).includes('최신 버전이에요'));
    assert.match(visible(h.host),/이전에 확인한 변경 내용/);
    assert.match(visible(h.host),/이전에 확인한 버전 · v0.12.1/);
    const download=button(h.host,'업데이트 내려받기'); assert.equal(download.disabled,true);
    await download.fire('click'); assert.equal(h.calls.length,1); assert.equal(h.notices.length,0);
    byClass(h.host,'updates-details').open=true;
    assert.match(visible(h.host),new RegExp('온라인 오류 코드\\n'+code)); assert.match(visible(h.host),/배포 목록 순번\n17/);
  });
});

test('cached URLs cannot download without a positive online availability signal, even with inconsistent status fields', async () => {
  for (const extra of [
    {online_available:false}, {online_available:undefined}, {feed_error:'연결 실패'},
    {feed_error_code:'network_error'}, {source_state:'offline'}, {source_state:'invalid_index'},
    {source_state:'compatible_version_unavailable'}, {publication_state:'not_published'}
  ]) {
    const h=harness(() => state('available',{available:{version:'0.12.1',url:'https://official.example/cached.zip'},...extra}));
    await h.activate(); assert.equal(button(h.host,'업데이트 내려받기').disabled,true);
    await button(h.host,'업데이트 내려받기').fire('click'); assert.equal(h.calls.length,1);
  }
});

test('a successful check cooldown pauses manual checks but never polls or blocks a permitted download', async () => {
  let clock=1792200000000;
  const h=harness(call => call.url.endsWith('/download') ? verified() : state('available',{
    source_state:'available',publication_state:'available',retryable:true,retry_after:clock/1000+15,
    available:{version:'0.12.1',url:'https://official.example/update.zip'}}),{now:() => clock});
  await h.activate(); const check=button(h.host,'업데이트 확인'); assert.equal(check.disabled,true);
  assert.match(visible(h.host),/재시도 가능 시각/); await check.fire('click'); assert.equal(h.calls.length,1);
  assert.equal(button(h.host,'업데이트 내려받기').disabled,false);
  clock+=15000; await h.tick(); assert.equal(h.calls.length,1); assert.equal(check.disabled,false); assert.equal(h.timers.size,0);
  await check.click(); assert.equal(h.calls.at(-1).url,'/api/updates/check');
  await button(h.host,'업데이트 내려받기').click(); assert.equal(h.calls.at(-1).url,'/api/updates/download');
  assert.equal(button(h.host,'업데이트 적용').disabled,false);
});

test('rate-limit retry-after only unlocks an explicit retry and is canceled when leaving Settings', async () => {
  let clock=1792200000000;
  const h=harness(() => state('rate_limited',{source_state:'rate_limited',publication_state:'rate_limited',
    online_available:false,feed_error_code:'rate_limited',retryable:true,retry_after:clock/1000+60}),{now:() => clock});
  await h.activate(); assert.equal(button(h.host,'업데이트 확인').disabled,true);
  await button(h.host,'업데이트 확인').fire('click'); assert.equal(h.calls.length,1);
  clock+=60000; await h.tick(); assert.equal(h.calls.length,1); assert.equal(button(h.host,'업데이트 확인').disabled,false);
  await button(h.host,'업데이트 확인').click(); assert.equal(h.calls.length,2); assert.equal(h.timers.size,1);
  h.controller.setActive(false); assert.equal(h.timers.size,0);
});

test('a successful checked_at alone enforces the same 15-second manual check interval without blocking apply', async () => {
  let clock=1792200000000;
  const h=harness(() => verified({checked_at:clock/1000,retry_after:null}),{now:() => clock});
  await h.activate(); assert.equal(button(h.host,'업데이트 확인').disabled,true);
  assert.equal(button(h.host,'업데이트 적용').disabled,false); assert.match(visible(h.host),/재시도 가능 시각/);
  await button(h.host,'업데이트 확인').fire('click'); assert.equal(h.calls.length,1);
  clock+=15000; await h.tick(); assert.equal(h.calls.length,1); assert.equal(button(h.host,'업데이트 확인').disabled,false);
});

test('web ZIP limit follows the server, falls back to 128MiB and explains the separate 512MiB local-file path', async () => {
  for (const limit of [16*1024*1024,undefined]) {
    const maximum=limit ?? 128*1024*1024;
    const h=harness(() => state('offline',{source_state:'offline',online_available:false,max_offline_bytes:limit})); await h.activate();
    assert.match(visible(h.host),new RegExp('업로드 한도는 '+maximum/(1024*1024)+'MiB'));
    assert.match(visible(h.host),/로컬 파일 경로는 최대 512MiB/); assert.match(visible(h.host),/최신 배포 철회 여부를 확인할 수 없어요/);
    await h.choose({name:'too-large.zip',size:maximum+1});
    assert.equal(h.calls.length,1); assert.equal(h.readers.length,0);
    assert.match(visible(h.host),new RegExp('최대 '+maximum/(1024*1024)+'MiB'));
    await h.choose({name:'boundary.zip',size:maximum}); assert.equal(h.calls.length,2); assert.equal(h.readers.length,1);
  }
});

test('sanitized transaction errors or their codes are visible while partial and reconnect remain independent', async () => {
  for (const [error,expected] of [['서명을 확인하지 못했어요.','서명을 확인하지 못했어요.'],['','signature_invalid'],[undefined,'signature_invalid']]) {
    const h=harness(() => state('partial',{source_state:'offline',online_available:false,feed_error_code:'network_error',
      transaction:{id:'t1',status:'partial',error,error_code:'signature_invalid',preserved_files:['SKILL.md'],reconnect_required:true}}));
    await h.activate(); assert.match(visible(h.host),/일부 적용/); assert.match(visible(h.host),/사용자 수정 유지 · 1개/);
    assert.match(visible(h.host),/Codex 재연결이 필요해요/); assert.equal(byClass(h.host,'inline-error').textContent,expected);
    assert.equal(byClass(h.host,'inline-error').hidden,false); assert.equal(h.notices.length,0);
  }
  const payload='<img src=x onerror=alert(1)>';
  const h=harness(() => state('error',{transaction:{status:'error',error:payload}})); await h.activate();
  assert.equal(byClass(h.host,'inline-error').textContent,payload); assert.equal(walk(h.host).filter(n => n.tagName === 'IMG').length,0);
});

test('an offline verified file can apply only with an explicit server boolean, independently of feed errors and cooldown', async () => {
  for (const canApply of [true,false,undefined]) {
    const h=harness(() => verified({online_available:false,source_state:'offline',feed_error_code:'network_error',retry_after:Date.now()/1000+60,
      can_apply:canApply,transaction:{id:'offline',status:'verified',manifest:{version:'0.12.1'}}}));
    await h.activate(); assert.equal(button(h.host,'업데이트 적용').disabled,canApply !== true);
    if (canApply === true) assert.match(visible(h.host),/검증 완료/);
    h.controller.unmount();
  }
});

test('a failed file read does not upload or keep a prior verified transaction actionable', async () => {
  const h=harness(() => verified()); await h.activate(); await h.choose({name:'x.zip',size:4,failRead:true});
  assert.match(visible(h.host),/파일을 읽을 수 없어요/); assert.equal(h.calls.length,1);
  assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(byClass(h.host,'updates-release').hidden,true);
});

test('duplicate apply and other update actions are blocked while an apply request is in flight', async () => {
  const gate=deferred(), h=harness(call => call.url.endsWith('/apply') ? gate.promise : verified()); await h.activate();
  const apply=button(h.host,'업데이트 적용'), request=apply.click();
  await apply.fire('click'); await button(h.host,'업데이트 확인').fire('click'); await h.choose();
  assert.equal(h.calls.length,2); assert.equal(h.calls[1].url,'/api/updates/apply');
  gate.resolve(state('applying')); await request; assert.equal(h.timers.size,1); assert.equal(h.notices.length,0);
});

test('failed check, prepare or apply cannot report success or reuse a stale verified transaction', async t => {
  for (const action of ['check','prepare','apply']) await t.test(action,async () => {
    const h=harness(call => {if (call.url.endsWith('/'+action)) throw Object.assign(new Error('HTTP 413: 요청 크기 초과'),{status:413}); return verified();});
    await h.activate();
    if (action === 'prepare') await h.choose();
    else await button(h.host,action === 'check' ? '업데이트 확인' : '업데이트 적용').click();
    assert.match(visible(h.host),/HTTP 413: 요청 크기 초과/); assert.equal(h.notices.length,0);
    assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(byClass(h.host,'updates-release').hidden,true);
    assert.equal(button(h.host,'상태 다시 확인').hidden,false); assert.equal(h.timers.size,0);
    await button(h.host,'상태 다시 확인').click(); assert.equal(h.calls.at(-1).url,'/api/updates');
    assert.equal(button(h.host,'업데이트 적용').disabled,false);
  });
});

test('HTTP 200 error, partial, rollback and recovery states are not completion or success notifications', async t => {
  for (const status of ['error','partial','rolled_back','recovery_required']) await t.test(status,async () => {
    const h=harness(call => call.url.endsWith('/apply') ? state(status,{message:'서버 확인이 필요한 상태'}) : verified());
    await h.activate(); await button(h.host,'업데이트 적용').click();
    assert.match(visible(h.host),/서버 확인이 필요한 상태/); assert.equal(h.host.dataset.status,status);
    assert.equal(h.notices.length,0); assert.equal(h.timers.size,0); assert.equal(button(h.host,'업데이트 적용').disabled,true);
  });
});

test('partial outcome lists user modifications independently from reconnect requirement and backup metadata', async () => {
  const h=harness(() => state('partial',{transaction:{id:'tx1',status:'partial',message:'수정 파일은 유지',
    preserved_files:['.agents/skills/career-room/SKILL.md','AGENTS.md'],reconnect_required:true,backup_path:'/synthetic/backup'}}));
  await h.activate(); assert.match(visible(h.host),/일부 적용/); assert.match(visible(h.host),/사용자 수정 유지 · 2개/);
  const box=byClass(h.host,'updates-preserved'); assert.equal(box.hidden,false); box.open=true;
  assert.match(visible(h.host),/SKILL.md/); assert.match(visible(h.host),/Codex 재연결이 필요해요/);
  const details=byClass(h.host,'updates-details'); details.open=true;
  assert.match(visible(h.host),/복구 지점\n\/synthetic\/backup/); assert.equal(h.notices.length,0);
});

test('verified files and reconnect flags describe future actions without claiming they have been applied', async () => {
  const h=harness(() => verified({transaction:{id:'t1',status:'verified',preserved_files:['SKILL.md'],reconnect_required:true}}));
  await h.activate(); assert.match(visible(h.host),/사용자 수정 파일 · 1개/);
  assert.match(visible(h.host),/적용 후 Codex 재연결/);
  const preserved=byClass(h.host,'updates-preserved'); preserved.open=true;
  assert.match(visible(h.host),/적용할 때 기존 파일을 유지/);
  assert(!visible(h.host).includes('유지했어요')); assert.equal(h.notices.length,0); assert.equal(h.calls.length,1);
});

test('an offline signed ZIP displays its manifest version and summary instead of a different feed release', async () => {
  const manifest={version:'0.12.2',summary:'검증한 오프라인 ZIP'};
  const h=harness(() => verified({available:{version:'99.0.0',summary:'다른 피드 버전'},
    transaction:{id:'offline',status:'verified',manifest}}));
  await h.activate(); assert.match(visible(h.host),/검증한 버전 · v0.12.2/);
  assert.match(visible(h.host),/검증한 오프라인 ZIP/); assert(!visible(h.host).includes('99.0.0'));
  assert.equal(button(h.host,'업데이트 적용').disabled,false);
  const local=harness(() => verified({available:null,transaction:{id:'offline',status:'verified',manifest}}));
  await local.activate(); assert.equal(button(local.host,'업데이트 적용').disabled,false);
  assert.match(visible(local.host),/검증한 버전 · v0.12.2/);
});

test('installed app success, live runtime mismatch and MCP reconnect are independent', async () => {
  const h=harness(() => state('complete',{installed:{...installed,version:'0.12.2'},
    runtime:{version:'0.12.0',release_id:'old-runtime',runtime_path:'/synthetic/old'},
    runtime_matches_installed:false,mcp_version_verified:false,reconnect_required:true}));
  await h.activate(); assert.match(visible(h.host),/설치 완료/); assert.match(visible(h.host),/v0.12.2/);
  assert.match(visible(h.host),/현재 실행 버전 · v0.12.0 · 설치 버전과 다름/);
  assert.match(visible(h.host),/Codex MCP 연결 버전은 아직 확인되지 않았어요/);
  assert.match(visible(h.host),/Codex 재연결이 필요해요/); assert.equal(h.notices.length,0); assert.equal(h.timers.size,0);
  const connected=harness(() => state('complete',{runtime:{version:'0.12.0'},runtime_matches_installed:true,
    mcp_version_verified:true,reconnect_required:false,transaction:{id:'old',status:'complete',reconnect_required:true}}));
  await connected.activate(); assert.match(visible(connected.host),/Codex MCP 연결 버전 · 설치 버전과 일치 확인됨/);
  assert.equal(byClass(connected.host,'updates-reconnect').hidden,true);
});

test('native apply disconnect is a restart notice and read-only polling, then install success still requires MCP reconnect', async () => {
  let disconnected=true;
  const h=harness(call => {
    if (call.url.endsWith('/apply')) throw new TypeError('Failed to fetch');
    if (h.calls.length > 1 && disconnected) throw new TypeError('Load failed');
    return h.calls.length === 1 ? verified() : state('complete',{installed:{...installed,version:'0.12.1'},
      runtime:{version:'0.12.1'},runtime_matches_installed:true,mcp_version_verified:false,reconnect_required:true});
  });
  await h.activate(); await button(h.host,'업데이트 적용').click();
  assert.equal(h.host.dataset.status,'restarting'); assert.match(visible(h.host),/앱을 다시 시작/);
  assert.equal(byClass(h.host,'inline-error').hidden,true); assert.equal(h.notices.length,0);
  assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(h.timers.size,1);
  await h.tick(); assert.equal(h.calls.at(-1).url,'/api/updates'); assert.equal(h.host.dataset.status,'restarting');
  disconnected=false; await h.tick(); assert.equal(h.host.dataset.status,'complete'); assert.equal(h.notices.length,1);
  assert.match(visible(h.host),/Codex 재연결이 필요해요/); assert.match(visible(h.host),/MCP 연결 버전은 아직 확인되지/);
  assert.equal(h.timers.size,0); assert.equal(h.calls.filter(c => c.url.endsWith('/apply')).length,1);
  assert.equal(h.controller.connectionNotice(new TypeError('Failed to fetch')),'');
});

test('restart polling eventually pauses with a manual status retry; routing clears the polling timer', async () => {
  const h=harness(call => {if (h.calls.length === 1) return verified(); throw new TypeError('Failed to fetch');});
  await h.activate(); await button(h.host,'업데이트 적용').click();
  for (let i=0;i<35;i++) await h.tick();
  assert.equal(h.timers.size,0); assert.match(visible(h.host),/자동으로 열리지 않으면 앱을 다시 열어/);
  assert.equal(button(h.host,'상태 다시 확인').hidden,false);
  assert.equal(h.calls.filter(c => c.url.endsWith('/apply')).length,1);
  await button(h.host,'상태 다시 확인').click(); assert.equal(h.calls.at(-1).url,'/api/updates');
  h.controller.setActive(false); assert.equal(h.timers.size,0);
});

test('only expected native restarts suppress connection errors, never HTTP rejection or malformed state', async () => {
  const h=harness(() => state()); await h.activate();
  assert.equal(h.controller.connectionNotice(new TypeError('Failed to fetch')),'');
  const pending=harness(() => state('applying')); await pending.activate();
  assert(pending.controller.connectionNotice(new TypeError('Failed to fetch')));
  assert.equal(pending.controller.connectionNotice(Object.assign(new Error('보안 오류'),{status:403})),'');
  assert.equal(pending.controller.connectionNotice(Object.assign(new Error('엔진 오류'),{status:500})),'');
  const malformed=harness(call => call.url.endsWith('/apply') ? {} : verified()); await malformed.activate();
  await button(malformed.host,'업데이트 적용').click();
  assert.match(visible(malformed.host),/상태 응답을 읽을 수 없어요/); assert.equal(malformed.host.dataset.status,'unknown');
  assert.equal(malformed.timers.size,0); assert.equal(malformed.notices.length,0);
});

test('a current native installation without a prepared update is not called an unsupported environment', async () => {
  const h=harness(() => state('idle',{can_apply:false})); await h.activate();
  assert.equal(byClass(h.host,'updates-limitation').hidden,true); assert.equal(button(h.host,'업데이트 적용').disabled,true);
  const source=harness(() => state('idle',{enabled:false,installed:{...installed,kind:'app'},message:'소스 체크아웃 또는 전환 전 설치입니다.'}));
  await source.activate(); assert.match(visible(source.host),/소스 체크아웃/);
  assert.equal(byClass(source.host,'updates-warning').hidden,true); assert.equal(button(source.host,'업데이트 ZIP 선택').disabled,false);
});

test('only pending state polls; a complete outcome can still require reconnect and preserve user modifications', async () => {
  let polls=0;
  const h=harness(call => call.url.endsWith('/apply') ? state('waiting_for_idle') : ++polls === 1 ? verified()
    : polls === 2 ? state('applying') : state('complete',{transaction:{id:'tx1',status:'complete',preserved_files:[],reconnect_required:true}}));
  await h.activate(); await button(h.host,'업데이트 적용').click();
  await h.tick(); assert.equal(h.calls.at(-1).url,'/api/updates'); assert.equal(h.timers.size,1);
  await h.tick(); assert.equal(h.timers.size,0); assert.equal(h.host.dataset.status,'complete'); assert.equal(h.notices.length,1);
  assert.match(visible(h.host),/Codex 재연결이 필요해요/); assert.equal(button(h.host,'업데이트 적용').disabled,true);
});

test('skill poll failure stops polling and cannot enable check, preparation or apply until status is recovered', async () => {
  let calls=0; const h=harness(() => {if (++calls === 1) return state('applying',{installed:{...installed,kind:'skill'}}); throw new TypeError('앱 연결 종료');});
  await h.activate(); await h.tick(); assert.equal(h.timers.size,0); assert.match(visible(h.host),/앱 연결 종료/);
  assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(button(h.host,'업데이트 확인').disabled,true);
  await button(h.host,'업데이트 ZIP 선택').fire('click'); await h.choose(); assert.equal(h.calls.length,2); assert.equal(h.notices.length,0);
});

test('leaving Settings cancels scheduled polls; reentry uses a fresh GET and ignores late completions', async () => {
  const gate=deferred(); let n=0; const h=harness(() => ++n === 2 ? gate.promise : state('applying'));
  await h.activate(); const tick=h.tick(); h.controller.setActive(false);
  assert.equal(h.timers.size,0); h.controller.setActive(true); assert.equal(h.calls.length,2);
  gate.resolve(state('complete')); await tick; await settle();
  assert.equal(h.notices.length,0); assert.equal(h.calls.length,3); assert.equal(h.calls.at(-1).url,'/api/updates');
  assert.equal(h.host.dataset.status,'applying'); h.controller.setActive(false); assert.equal(h.timers.size,0);
});

test('route cleanup aborts an unfinished file read and never uploads it on reentry', async () => {
  const h=harness(() => state(),{holdFile:true}); await h.activate(); const reading=h.choose(); await settle();
  h.controller.setActive(false); assert.equal(h.readers[0].aborted,true);
  await reading; await h.activate(); assert(h.calls.every(c => c.url === '/api/updates')); assert.equal(h.notices.length,0);
});

test('unmount removes UI/timers and ignores an outstanding request without restoring or changing state', async () => {
  const gate=deferred(), h=harness(() => gate.promise); await h.activate(); h.controller.unmount(); h.controller.unmount();
  gate.resolve(verified()); await settle(); h.controller.setActive(true);
  assert.equal(h.host.children.length,0); assert.equal(h.calls.length,1); assert.equal(h.notices.length,0); assert.equal(h.timers.size,0);
});

test('recovery is an explicit empty-body POST and an error during recovery remains an error', async () => {
  const h=harness(call => {if (call.url.endsWith('/recover')) throw new Error('복구 파일 확인 필요'); return state('recovery_required');});
  await h.activate(); const recover=button(h.host,'복구 확인'); assert.equal(recover.hidden,false); assert.equal(h.calls.length,1);
  await recover.click(); assert.equal(h.calls[1].url,'/api/updates/recover'); assert.equal(h.calls[1].method,'POST');
  assert.deepEqual(JSON.parse(h.calls[1].body),{}); assert.equal(h.notices.length,0);
  assert.match(visible(h.host),/복구 파일 확인 필요/); assert.equal(button(h.host,'업데이트 적용').disabled,true);
});

test('every server-controlled string is text, including errors, versions, summary, file names and backup paths', async () => {
  const payload='<img src=x onerror=alert(1)><script>bad()</script>';
  const h=harness(() => verified({installed:{...installed,version:payload,path:payload},message:payload,
    runtime:{version:payload,release_id:payload,runtime_path:payload},
    available:{version:payload,summary:payload},transaction:{id:'t1',status:'verified',message:payload,preserved_files:[payload],backup_path:payload}}));
  await h.activate(); byClass(h.host,'updates-preserved').open=true; byClass(h.host,'updates-details').open=true;
  assert(visible(h.host).includes(payload)); assert.equal(walk(h.host).filter(n => ['IMG','SCRIPT','IFRAME','A'].includes(n.tagName)).length,0);
  const failing=harness(() => {throw new Error(payload);}); await failing.activate(); assert(visible(failing.host).includes(payload));
  assert.equal(walk(failing.host).filter(n => ['IMG','SCRIPT'].includes(n.tagName)).length,0);
});

test('malformed or unsupported responses fail closed and never become an actionable success state', async t => {
  for (const [i,value] of [null,{}, {ok:true},verified({status:'success'}),verified({can_apply:'true'}),verified({installed:{}}),
    ...[{online_available:'true'},{retryable:1},{next_action:[]},{feed_error_code:{}},{checked_at:'yesterday'},
      {retry_after:-1},{index_sequence:1.5},{max_offline_bytes:0},{source_state:null},{publication_state:{}}].map(extra => verified(extra))].entries()) {
    await t.test(String(i),async () => {
      const h=harness(() => value); await h.activate(); assert.match(visible(h.host),/상태 응답을 읽을 수 없어요/);
      assert.equal(button(h.host,'업데이트 적용').disabled,true); assert.equal(h.notices.length,0); assert.equal(h.timers.size,0);
    });
  }
});

test('browser: Settings uses shared authentication, displays safe updates on desktop/mobile and cleans up polling on navigation',
  {skip:process.env.CAREER_FRONTEND_BROWSER !== '1'}, async () => {
    const {chromium}=require('playwright'), browser=await chromium.launch({channel:'chrome',headless:true});
    try {
      const page=await browser.newPage({viewport:{width:1280,height:1000}}), errors=[], calls=[];
      page.on('pageerror',e => errors.push(e.message));
      let update=state(), ordinaryPolls=0, rejectUpload=false, offline=false, sessions=0;
      const app={product_mode:'career',version:'0.12.0',profile:{},codex:{},jobs:[],applications:[],sources:[],tasks:[],memories:[],
        workspace:{},settings:{},materials:{counts:{},documents:[]}};
      await page.route('http://127.0.0.1:8879/**',async route => {
        const url=new URL(route.request().url()), pathname=url.pathname;
        if (offline && ['/api/state','/api/updates','/api/session'].includes(pathname)) return route.abort('failed');
        if (pathname === '/api/session') return route.fulfill({json:{token:++sessions === 1 ? 'synthetic-session' : 'synthetic-session-after-restart'}});
        if (pathname === '/api/state') {ordinaryPolls++; return route.fulfill({json:app});}
        if (pathname.startsWith('/api/updates')) {
          const req=route.request(); calls.push({path:pathname,method:req.method(),token:req.headers()['x-career-token'],body:req.postData()});
          if (pathname === '/api/updates/check') update={...update,status:'available',available:{version:'0.12.1',summary:'업데이트 시험'}};
          if (pathname === '/api/updates/prepare') {
            if (rejectUpload) return route.fulfill({status:400,json:{error:'업데이트 서명이 올바르지 않아요.'}});
            update=verified();
          }
          if (pathname === '/api/updates/apply') {update=state('waiting_for_idle'); offline=true;}
          return route.fulfill({json:update});
        }
        if (pathname.startsWith('/api/')) return route.fulfill({json:{documents:0,pending:0,completed:0,active:0,errors:0,jobs:[],criteria:{},keywords:[],status:'idle'}});
        const name=pathname === '/' ? 'index.html' : pathname.slice(1), file=path.join(root,'static',name);
        if (fs.existsSync(file)) return route.fulfill({path:file});
        return route.fulfill({status:404,body:''});
      });
      await page.goto('http://127.0.0.1:8879/#settings');
      const panel=page.locator('#career-updates'); await panel.getByText('설치된 버전',{exact:true}).waitFor();
      await page.waitForFunction(() => document.querySelector('#career-updates').dataset.status === 'idle');
      assert.equal(calls.length,1); await page.waitForTimeout(3200); assert(ordinaryPolls >= 2); assert.equal(calls.length,1);
      await panel.getByRole('button',{name:'업데이트 확인',exact:true}).click();
      await panel.getByText('업데이트 시험',{exact:true}).waitFor();
      assert.equal(calls.at(-1).token,'synthetic-session'); assert.deepEqual(JSON.parse(calls.at(-1).body),{});
      await panel.locator('input[type=file]').setInputFiles({name:'synthetic.zip',mimeType:'application/zip',buffer:Buffer.from('PK-fixture')});
      await panel.getByText('검증한 버전 · v0.12.1',{exact:true}).waitFor();
      const apply=panel.getByRole('button',{name:'업데이트 적용',exact:true}); assert.equal(await apply.isEnabled(),true);
      const upload=calls.find(c => c.path.endsWith('/prepare')); assert.equal(upload.token,'synthetic-session');
      assert.deepEqual(JSON.parse(upload.body),{filename:'synthetic.zip',content_base64:Buffer.from('PK-fixture').toString('base64')});
      assert.equal(calls.some(c => c.path.endsWith('/apply')),false);
      await panel.scrollIntoViewIfNeeded();
      if (process.env.CAREER_UPDATES_SCREENSHOTS) await page.screenshot({path:path.join(process.env.CAREER_UPDATES_SCREENSHOTS,'updates-desktop.png')});
      await page.setViewportSize({width:390,height:844}); await panel.scrollIntoViewIfNeeded();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth),false);
      if (process.env.CAREER_UPDATES_SCREENSHOTS) await page.screenshot({path:path.join(process.env.CAREER_UPDATES_SCREENSHOTS,'updates-mobile.png')});
      await apply.click(); await page.waitForFunction(() => document.querySelector('#career-updates').dataset.status === 'waiting_for_idle');
      await page.waitForFunction(() => document.querySelector('#career-updates').dataset.status === 'restarting');
      await page.waitForFunction(() => document.querySelector('#connection-label').textContent.includes('앱 재시작 중'));
      assert.equal(await page.locator('#error-state').count(),0);
      assert.equal(await panel.getByRole('alert').isVisible(),false); assert.equal(await page.locator('#notice').isVisible(),false);
      if (process.env.CAREER_UPDATES_SCREENSHOTS) await page.screenshot({path:path.join(process.env.CAREER_UPDATES_SCREENSHOTS,'updates-restarting.png')});
      await page.evaluate(() => {location.hash='home';}); await page.locator('#view-home').waitFor({state:'visible'});
      const before=calls.length; await page.waitForTimeout(2300); assert.equal(calls.length,before);
      offline=false;
      update=state('complete',{installed:{...installed,version:'0.12.1'},runtime:{version:'0.12.1'},runtime_matches_installed:true,
        mcp_version_verified:false,reconnect_required:true});
      await page.evaluate(() => {location.hash='settings';}); await panel.getByText('설치 완료',{exact:true}).waitFor();
      await panel.getByText('현재 실행 버전 · v0.12.1 · 설치 버전과 일치',{exact:true}).waitFor();
      await panel.getByText('Codex MCP 연결 버전은 아직 확인되지 않았어요.',{exact:true}).waitFor();
      await panel.getByText('Codex 재연결이 필요해요.',{exact:false}).waitFor();
      assert.equal(await page.locator('#queue-banner').isVisible(),false);
      await panel.scrollIntoViewIfNeeded();
      if (process.env.CAREER_UPDATES_SCREENSHOTS) await page.screenshot({path:path.join(process.env.CAREER_UPDATES_SCREENSHOTS,'updates-installed.png')});
      update=state('idle',{installed:{...installed,kind:'source'},enabled:false,feed_configured:false,signature_configured:false,can_apply:false});
      rejectUpload=true;
      await page.evaluate(() => {location.hash='home';}); await page.locator('#view-home').waitFor({state:'visible'});
      await page.evaluate(() => {location.hash='settings';});
      await panel.getByText('소스 체크아웃에서 실행 중이에요.',{exact:false}).waitFor();
      assert.equal(await apply.isEnabled(),false);
      await panel.getByText('공식 배포 준비 중. 운영 공개키가 포함된 전환 버전이 필요해요.',{exact:true}).waitFor();
      await panel.getByRole('button',{name:'업데이트 확인',exact:true}).click();
      await panel.getByText('업데이트 시험',{exact:true}).waitFor();
      assert.equal(calls.at(-1).token,'synthetic-session-after-restart');
      await panel.locator('input[type=file]').setInputFiles({name:'bad-signature.zip',mimeType:'application/zip',buffer:Buffer.from('PK-invalid')});
      await panel.getByRole('alert').filter({hasText:'업데이트 서명이 올바르지 않아요.'}).waitFor();
      assert.equal(await apply.isEnabled(),false);
      assert.equal(calls.filter(c => c.path.endsWith('/apply')).length,1);
      await panel.scrollIntoViewIfNeeded();
      if (process.env.CAREER_UPDATES_SCREENSHOTS) await page.screenshot({path:path.join(process.env.CAREER_UPDATES_SCREENSHOTS,'updates-source-error.png')});
      for (const [code,sourceState,expected] of [
        ['not_published','not_published',/아직 게시되지 않았어요/],
        ['expired','invalid_index',/유효 기간이 지났어요/],
        ['withdrawn','compatible_version_unavailable',/배포가 철회됐어요/],
        ['signature_invalid','invalid_index',/서명을 확인하지 못했어요/],
        ['network_error','offline',/서버에 연결하지 못했어요/],
        ['rate_limited','rate_limited',/요청 한도에 도달했어요/],
        ['unsupported_platform','compatible_version_unavailable',/운영체제나 CPU/]
      ]) {
        update=state('idle',{source_state:sourceState,publication_state:sourceState,online_available:false,
          feed_error_code:code,feed_error:'정제된 조회 오류',checked_at:Date.now()/1000,index_sequence:17,
          retryable:true,retry_after:code === 'rate_limited' ? Date.now()/1000+60 : null,
          next_action:'정식 배포 안내를 확인하세요.',available:{version:'0.12.1',url:'https://official.example/cached.zip',summary:'이전 배포 정보'}});
        await page.evaluate(() => {location.hash='home';}); await page.locator('#view-home').waitFor({state:'visible'});
        await page.evaluate(() => {location.hash='settings';});
        await panel.locator('.updates-message').filter({hasText:expected}).waitFor();
        await panel.getByText('이전에 확인한 버전 · v0.12.1',{exact:true}).waitFor();
        assert.equal(await panel.getByRole('button',{name:'업데이트 내려받기',exact:true}).isEnabled(),false);
        assert.equal(await apply.isEnabled(),false);
        assert.match(await panel.locator('.updates-last-check').innerText(),/마지막 온라인 확인/);
        assert.match(await panel.locator('.updates-next-action').innerText(),/정식 배포 안내/);
        if (code === 'rate_limited') assert.equal(await panel.getByRole('button',{name:'업데이트 확인',exact:true}).isEnabled(),false);
        for (const width of [1280,390]) {
          await page.setViewportSize({width,height:1000}); await panel.scrollIntoViewIfNeeded();
          assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth),false,`${code} overflows at ${width}`);
        }
      }
      assert.equal(calls.some(c => c.path.endsWith('/download')),false);
      assert.deepEqual(errors,[]);
    } finally {await browser.close();}
  });
