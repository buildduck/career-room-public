// node --test tests/test_profile_summary_frontend.cjs — synthetic, no network/server.
'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../static/profile-summary.js'),'utf8');
class Element {
  constructor(tag,doc) { this.tagName=tag.toUpperCase(); this.doc=doc; this.children=[]; this.events={}; this.attributes={}; this.className=''; this._text=''; this._value=''; this.hidden=false; this.disabled=false; this.open=false; }
  set textContent(value) { this._text=String(value); this.replaceChildren(); }
  get textContent() { return this._text+this.children.map(n=>n.textContent).join(''); }
  set innerHTML(_) { throw new Error('HTML parsing is not allowed'); }
  set value(value) { this._value=this.tagName === 'TEXTAREA' ? String(value).replace(/\r\n?/g,'\n') : String(value); }
  get value() { return this._value; }
  append(...nodes) { for (const n of nodes) { n.parent=this; this.children.push(n); } }
  replaceChildren(...nodes) { this.children.forEach(n=>n.parent=null); this.children=[]; this.append(...nodes); }
  setAttribute(key,value) { this.attributes[key]=String(value); }
  addEventListener(key,fn) { (this.events[key] ||= []).push(fn); }
  async fire(key,props={}) { for (const fn of this.events[key] || []) await fn({target:this,currentTarget:this,preventDefault(){},...props}); }
  async click() {
    if (this.disabled) return; this.focus(); await this.fire('click');
    if (this.type === 'submit') { let p=this.parent; while (p && p.tagName !== 'FORM') p=p.parent; await p?.fire('submit'); }
  }
  focus() { this.doc.activeElement=this; }
  showModal() { this.open=true; }
  close() { this.open=false; void this.fire('close'); }
}
const walk=node=>node.children.flatMap(n=>[n,...walk(n)]);
const button=(host,label)=>walk(host).find(n=>n.tagName === 'BUTTON' && n.textContent === label);
const input=(host,name)=>walk(host).find(n=>n.name === name);
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const defer=()=>{let resolve,reject; const promise=new Promise((a,b)=>{resolve=a;reject=b;}); return {promise,resolve,reject};};
const exact='  첫 줄😀\r\n\r\n**원문**\t<img src=x onerror=alert(1)>  \n끝  ';
const profile=(extra={})=>({revision:7,name:'합성 이름',status:'졸업 예정',role:'작성 기획',location:'서울',preferences:'시간제',resume:exact,dealbreakers:'야간',culture:'자율',energizing:'협업',draining:'반복 입력',...extra});
const prefs=(extra={})=>({revision:3,confirmed:true,career_level:'entry',experience_months:0,role:'추천 운영',location:'부산',career_source:'직접 확인',...extra});
const reply=(p=profile(),c=prefs())=>({profile:p,preferences:c,saved:true});
function harness(handler,initial={profile:profile(),discovery_preferences:prefs()},onSaved) {
  const document={activeElement:null}; document.createElement=tag=>new Element(tag,document); document.body=document.createElement('body');
  const host=document.createElement('div'); document.body.append(host);
  const notices=[],calls=[],saved=[]; let sequence=0;
  const window={}; vm.runInNewContext(source,{window,document,crypto:{randomUUID:()=>`request-${++sequence}`}});
  const controller=window.CareerProfileSummary.mount(host,{post:async(url,payload)=>{
    assert.equal(url,'/api/career-discovery'); const copy=JSON.parse(JSON.stringify(payload)); calls.push(copy);
    return handler ? handler(copy) : reply();
  },notify:message=>notices.push(message),onSaved:async result=>{saved.push(result); await onSaved?.(result);}});
  controller.update(initial);
  const dialog=walk(document.body).find(n=>n.tagName === 'DIALOG');
  const edit=async(section='identity',context='profile')=>{await controller.edit(section,context); await settle();};
  const change=async(name,value)=>{const field=input(dialog,name); assert(field,`field ${name}`); field.value=value; await field.fire(name === 'career_level' ? 'change' : 'input');};
  const click=async label=>{const control=button(dialog,label); assert(control,label); await control.click(); await settle();};
  return {host,dialog,document,controller,notices,calls,saved,edit,change,click};
}

test('empty summary is a reader with honest blanks, no invented persona or automatic write',async()=>{
  const h=harness(null,{profile:{revision:0},discovery_preferences:prefs({revision:0,confirmed:false,career_level:'unknown',experience_months:null,role:'',location:''})});
  assert.match(h.host.textContent,/미입력/); assert.match(h.host.textContent,/미확인/);
  assert.match(h.host.textContent,/저장한 이력서 원문이 없어요/);
  assert.equal(walk(h.host).filter(n=>['INPUT','TEXTAREA','SELECT'].includes(n.tagName)).length,0);
  assert.equal(h.controller.isDirty(),false); assert.equal(h.calls.length,0);
  await h.edit(); assert(input(h.dialog,'name')); assert(input(h.dialog,'status'));
  assert.equal(input(h.dialog,'role'),undefined); assert.equal(button(h.dialog,'저장').disabled,true);
});

test('identity is actual name/current state/career; desired role and both existing differences are labelled',()=>{
  const h=harness();
  const identity=walk(h.host).find(n=>n.className.includes('profile-summary-identity'));
  assert.match(identity.textContent,/합성 이름/); assert.match(identity.textContent,/졸업 예정/); assert.match(identity.textContent,/신입/);
  assert.doesNotMatch(identity.textContent,/작성 기획|추천 운영/);
  assert.match(h.host.textContent,/희망 직무 · 작성용작성 기획/); assert.match(h.host.textContent,/희망 직무 · 추천용추천 운영/);
  assert.match(h.host.textContent,/희망 지역 · 작성용서울/); assert.match(h.host.textContent,/희망 지역 · 추천용부산/);
  assert.doesNotMatch(h.host.textContent,/같은 희망 조건을 사용/);
  h.controller.update({preferences:prefs({role:'작성 기획',location:'서울'})});
  assert.match(h.host.textContent,/같은 희망 조건을 사용/);
});

test('resume reader and explicit editor keep the complete literal text; unchanged normalized textarea never saves',async()=>{
  const h=harness(); const pre=walk(h.host).find(n=>n.tagName === 'PRE'); assert.equal(pre.textContent,exact);
  assert.equal(walk(h.host).filter(n=>n.tagName === 'IMG').length,0);
  await h.edit('resume'); const area=input(h.dialog,'resume');
  assert.equal(area.value,exact.replace(/\r\n?/g,'\n'));
  await area.fire('input'); assert.equal(h.controller.isDirty(),false);
  await h.click('저장'); assert.equal(h.calls.length,0);
  await h.change('resume',area.value.replace('첫 줄','첫 수정 줄'));
  await h.click('저장'); assert.equal(h.calls[0].changes.resume,exact.replace('첫 줄','첫 수정 줄'));
});

test('uniform CRLF originals keep CRLF when a user explicitly inserts a line',async()=>{
  const original='  첫째\r\n둘째\r\n  ';
  const h=harness(null,{profile:profile({resume:original}),discovery_preferences:prefs()});
  await h.edit('resume'); await h.change('resume','  첫째\n새 줄\n둘째\n  '); await h.click('저장');
  assert.equal(h.calls[0].changes.resume,'  첫째\r\n새 줄\r\n둘째\r\n  ');
});

test('work editor sends only changed work fields and preserves all unseen profile/resume fields',async()=>{
  const h=harness(); await h.edit('work');
  assert.equal(input(h.dialog,'culture').value,'자율'); assert.equal(input(h.dialog,'dealbreakers').value,'야간');
  await h.change('culture','명확한 소통'); await h.click('저장');
  assert.deepEqual(h.calls,[{action:'save_common',request_id:'request-1',profile_revision:7,revision:3,changes:{culture:'명확한 소통'}}]);
  assert.equal(h.saved.length,1); assert.equal(h.dialog.open,false);
});

test('shared preferences uses entry-point values; untouched differences never enter payload',async()=>{
  const h=harness(); await h.edit('preferences','jobs');
  assert.equal(input(h.dialog,'role').value,'추천 운영'); assert.equal(input(h.dialog,'location').value,'부산');
  await h.change('role','교육 운영'); await h.click('저장');
  assert.deepEqual(h.calls[0].changes,{role:'교육 운영'});
  await h.edit('preferences','profile'); assert.equal(input(h.dialog,'role').value,'작성 기획');
  assert.equal(input(h.dialog,'location').value,'서울');
});

test('explicit blanks are different from omission for name, location and complete resume',async()=>{
  for (const [section,key] of [['identity','name'],['preferences','location'],['resume','resume']]) {
    const h=harness(); await h.edit(section); await h.change(key,''); await h.click('저장');
    assert.deepEqual(h.calls[0].changes,{[key]:''});
  }
});

test('refresh and remote revisions retain focused input DOM, caret and composed draft',async()=>{
  const h=harness(); await h.edit(); const field=input(h.dialog,'name'); field.focus(); field.selectionStart=2;
  await field.fire('compositionstart'); await h.change('name','입력중');
  h.controller.update({profile:profile({revision:8,name:'다른 화면'})});
  assert.equal(input(h.dialog,'name'),field); assert.equal(h.document.activeElement,field); assert.equal(field.selectionStart,2);
  assert.equal(field.value,'입력중'); assert.equal(h.controller.isDirty(),true); assert.equal(button(h.dialog,'저장').disabled,true);
  await field.fire('compositionend'); assert.equal(field.value,'입력중');
});

test('lost response survives cancel/close/reopen/update and retries the exact UUID and original payload',async()=>{
  let count=0;
  const h=harness(()=>++count === 1 ? Promise.reject(new Error('응답 끊김')) : reply(profile({revision:8,name:'새 이름'})));
  await h.edit(); await h.change('name','새 이름'); await h.click('저장');
  assert.equal(h.controller.isDirty(),true); const original=JSON.parse(JSON.stringify(h.calls[0]));
  await h.click('취소'); assert.equal(h.dialog.open,false); assert.equal(h.controller.isDirty(),true);
  h.controller.update({profile:profile({revision:8,name:'새 이름'}),preferences:prefs({revision:4})});
  await h.edit(); assert.equal(input(h.dialog,'name').value,'새 이름'); assert.equal(input(h.dialog,'name').disabled,true);
  await h.click('닫기'); await h.edit(); await h.click('같은 요청으로 저장 확인');
  assert.deepEqual(h.calls[1],original); assert.equal(h.controller.isDirty(),false); assert.equal(h.saved.length,1);
});

test('closing while saving retains pending state; late success does not close another section',async()=>{
  const pending=defer(); const h=harness(()=>pending.promise);
  await h.edit(); await h.change('name','새 이름'); await h.click('저장');
  assert.equal(h.controller.isDirty(),true); await h.click('취소');
  await h.edit('work'); await h.change('culture','다른 입력');
  pending.resolve(reply(profile({revision:8,name:'새 이름'}))); await settle();
  assert.equal(h.dialog.open,true); assert.equal(input(h.dialog,'culture').value,'다른 입력');
  assert.match(h.dialog.textContent,/다른 화면에서 변경/); assert.equal(h.saved.length,1);
});

test('409 keeps draft and shows latest actual value; explicit rebase sends only user edits with fresh revisions',async()=>{
  let count=0; const latest=reply(profile({revision:8,name:'저장된 새 이름',status:'재학'}),prefs({revision:4}));
  const h=harness(()=>++count === 1 ? Promise.reject(Object.assign(new Error('동시 수정 충돌'),{status:409,data:{current_state:latest}})) : reply(profile({revision:9,name:'내 수정'}),prefs({revision:4})));
  await h.edit(); await h.change('name','내 수정'); await h.click('저장');
  assert.equal(input(h.dialog,'name').value,'내 수정'); assert.match(h.dialog.textContent,/저장된 새 이름/);
  assert.equal(h.calls.length,1); await h.click('취소'); await h.edit();
  assert.equal(input(h.dialog,'name').value,'내 수정');
  await h.click('최신 저장본을 확인했고 다시 저장할게요');
  assert.equal(input(h.dialog,'status').value,'재학');
  await h.click('저장');
  assert.deepEqual(h.calls[1],{action:'save_common',request_id:'request-2',profile_revision:8,revision:4,changes:{name:'내 수정'}});
});

test('unrelated validation error allows correction; 500 retains exact retry and malformed receipt stays unacknowledged',async()=>{
  let count=0; const h=harness(()=>{count++; if (count === 1) throw Object.assign(new Error('형식 확인'),{status:400}); if (count === 2) throw Object.assign(new Error('응답 확인 실패'),{status:500}); return {};});
  await h.edit(); await h.change('name','수정'); await h.click('저장');
  assert.equal(input(h.dialog,'name').disabled,false);
  await h.change('name','다시 수정'); await h.click('저장');
  assert.notEqual(h.calls[0].request_id,h.calls[1].request_id); assert.equal(input(h.dialog,'name').disabled,true);
  await h.click('같은 요청으로 저장 확인'); assert.deepEqual(h.calls[2],h.calls[1]);
  assert.equal(h.controller.isDirty(),true); assert.equal(h.saved.length,0);
});

test('late replay receipt never rolls back a newer observed profile or preference state',async()=>{
  const pending=defer(); const h=harness(()=>pending.promise);
  await h.edit(); await h.change('name','초기 요청'); await h.click('저장');
  h.controller.update({profile:profile({revision:10,name:'나중 저장'}),preferences:prefs({revision:5,role:'최신 조건'})});
  pending.resolve(reply(profile({revision:8,name:'초기 요청'}),prefs({revision:3}))); await settle();
  assert.match(h.host.textContent,/나중 저장/); assert.match(h.host.textContent,/최신 조건/); assert.equal(h.controller.isDirty(),false);
});

test('onSaved integration failure reports committed save, leaves no retryable request',async()=>{
  const h=harness(null,undefined,()=>{throw new Error('refresh failed');});
  await h.edit(); await h.change('name','새 이름'); await h.click('저장');
  assert.equal(h.controller.isDirty(),false); assert.equal(h.dialog.open,false);
  assert.match(h.notices.join(' '),/저장은 완료/); assert.equal(h.calls.length,1);
});

test('missing preferences are read once and late read cannot supersede a newer update',async()=>{
  const pending=defer(); const h=harness(()=>pending.promise,{profile:profile(),discovery_preferences:null});
  h.controller.update({profile:profile()}); assert.deepEqual(h.calls,[{action:'preferences'}]);
  h.controller.update({preferences:prefs({revision:5,role:'최신 추천'})});
  pending.resolve(prefs({revision:3,role:'과거 추천'})); await settle();
  await h.edit('preferences','jobs'); assert.equal(input(h.dialog,'role').value,'최신 추천');
});

test('same draft survives ordinary close and jobs/profile re-entry; explicit cancel discards unsent edits',async()=>{
  const h=harness(); const trigger=h.document.createElement('button'); h.document.body.append(trigger); trigger.focus();
  await h.edit('preferences','profile'); await h.change('role','입력 초안'); await h.click('닫기');
  assert.equal(h.document.activeElement,trigger); assert.equal(h.controller.isDirty(),true);
  await h.edit('preferences','jobs'); assert.equal(input(h.dialog,'role').value,'입력 초안'); assert.equal(input(h.dialog,'location').value,'서울');
  await h.click('취소'); assert.equal(h.controller.isDirty(),false);
  await h.edit('preferences','jobs'); assert.equal(input(h.dialog,'role').value,'추천 운영');
});

test('actual career edit uses settings keys, preserves work and hope fields, validates months',async()=>{
  const h=harness(); await h.edit('preferences'); await h.change('career_level','experienced');
  assert.equal(input(h.dialog,'experience_months').value,''); await h.change('experience_months','601'); await h.click('저장');
  assert.equal(h.calls.length,0); await h.change('experience_months','24'); await h.click('저장');
  assert.deepEqual(h.calls[0].changes,{career_level:'experienced',experience_months:24});
});

test('same-revision late preferences read cannot replace a newer profile-derived effective value',async()=>{
  const pending=defer(); const h=harness(()=>pending.promise,{profile:profile(),discovery_preferences:null});
  h.controller.update({profile:profile({revision:8,role:'새 작성'}),preferences:prefs({role:'새 작성'})});
  pending.resolve(prefs({role:'이전 추천'})); await settle(); await h.edit('preferences','jobs');
  assert.equal(input(h.dialog,'role').value,'새 작성');
});

test('clean closed editor adopts the new entry context while an open snapshot stays consistent on refresh',async()=>{
  const h=harness(); await h.edit('preferences','profile'); await h.click('닫기'); await h.edit('preferences','jobs');
  assert.equal(input(h.dialog,'role').value,'추천 운영');
  h.controller.update({profile:profile({revision:8}),preferences:prefs({revision:4,role:'새 추천'})});
  assert.equal(input(h.dialog,'role').value,'추천 운영');
  await h.click('최신 저장본을 확인했고 다시 저장할게요');
  assert.equal(input(h.dialog,'role').value,'새 추천'); assert.equal(h.controller.isDirty(),false);
});

test('unchanged summary refresh keeps expanded resume reader, DOM and scroll position',()=>{
  const h=harness(); const details=walk(h.host).find(n=>n.tagName === 'DETAILS'),pre=walk(details).find(n=>n.tagName === 'PRE');
  details.open=true; pre.scrollTop=145;
  h.controller.update({profile:profile({revision:8,name:'새 이름'})});
  assert.equal(walk(h.host).find(n=>n.tagName === 'DETAILS'),details);
  assert.equal(details.open,true); assert.equal(pre.scrollTop,145);
});

test('failed or malformed read has explicit recovery and never enables editors with unusable conditions',async()=>{
  let count=0; const h=harness(()=>++count === 1 ? {} : prefs(),{profile:profile(),discovery_preferences:null});
  await settle(); assert.match(h.host.textContent,/추천 조건을 읽지 못/);
  assert.equal(h.calls.length,1);
  const reload=button(h.host,'추천 조건 다시 불러오기'); assert.equal(reload.hidden,false);
  await reload.click(); await settle(); assert.equal(h.calls.length,2); assert.equal(reload.hidden,true);
  await h.edit('identity'); assert.equal(h.dialog.open,true);
});

test('select and numeric controls have separate exact labels linked by htmlFor',async()=>{
  const h=harness(); await h.edit('preferences');
  for (const [name,title] of [['career_level','실제 직무 경력'],['experience_months','총 직무 경력 (개월, 선택)']]) {
    const control=input(h.dialog,name),label=walk(h.dialog).find(n=>n.tagName === 'LABEL' && n.htmlFor === control.id);
    assert(label); assert.equal(label.textContent,title); assert(!walk(label).includes(control));
  }
});

test('unknown career source does not add a duplicate generic note; known sources are explained',()=>{
  const h=harness(null,{profile:profile(),discovery_preferences:prefs({career_level:'unknown',experience_months:null,career_source:'미확인'})});
  const identity=walk(h.host).find(n=>n.className.includes('profile-summary-identity'));
  assert.equal((identity.textContent.match(/미확인/g) || []).length,1);
  assert.equal(walk(identity).filter(n=>n.className === 'profile-summary-note').length,0);
  h.controller.update({preferences:prefs()}); assert.match(identity.textContent,/확인 출처: 직접 확인/);
});
