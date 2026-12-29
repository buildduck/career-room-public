// Run: node --test tests/test_experience_map_races.cjs (Node built-ins only).
'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../static/experience-map.js'), 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));

// Exercise the unmodified script through mount(), DOM events and deferred POSTs.
// This adapter models only the DOM operations used by the graph, without npm.
class Element {
  constructor(tag, document) {
    this.tagName = tag.toUpperCase(); this.document = document; this.children = [];
    this.parent = null; this.dataset = {}; this.attributes = {}; this.events = {};
    this.className = ''; this._text = ''; this.hidden = false; this.disabled = false;
    this.checked = false; this.open = false; this.value = '';
    this.clientWidth = 900; this.clientHeight = 580;
    const properties = {};
    this.style = {setProperty:(key, value) => { properties[key] = String(value); },
                  getPropertyValue:key => properties[key] || ''};
    this.classList = {
      contains:name => this.className.split(/\s+/).includes(name),
      add:(...names) => { this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), ...names])].join(' '); },
      remove:(...names) => { this.className = this.className.split(/\s+/).filter(name => !names.includes(name)).join(' '); },
      toggle:(name, force) => {
        const enabled = force === undefined ? !this.classList.contains(name) : !!force;
        this.classList[enabled ? 'add' : 'remove'](name); return enabled;
      }
    };
  }
  set textContent(value) { this.replaceChildren(); this._text = String(value); }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  get lastChild() { return this.children.at(-1); }
  append(...children) {
    for (const child of children) { child.remove(); child.parent = this; this.children.push(child); }
  }
  replaceChildren(...children) {
    for (const child of this.children) child.parent = null;
    this.children = []; this._text = ''; this.append(...children);
  }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this);
    this.parent = null;
  }
  after(child) {
    assert(this.parent); child.remove(); child.parent = this.parent;
    this.parent.children.splice(this.parent.children.indexOf(this) + 1, 0, child);
  }
  setAttribute(key, value) {
    this.attributes[key] = String(value);
    if (key === 'class') this.className = String(value);
  }
  getAttribute(key) { return this.attributes[key] ?? null; }
  addEventListener(name, handler, options = {}) { (this.events[name] ||= []).push({handler, once:!!options.once}); }
  async dispatch(name, extra = {}) {
    const event = {target:this, currentTarget:this, preventDefault(){}, stopPropagation(){}, ...extra};
    for (const item of [...(this.events[name] || [])]) {
      if (item.once) this.events[name] = this.events[name].filter(other => other !== item);
      await item.handler(event);
    }
  }
  async click() { assert(!this.disabled, 'Cannot click a disabled control'); this.focus(); await this.dispatch('click'); }
  focus() { this.document.activeElement = this; }
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatch('close'); }
  getBoundingClientRect() { return {width:this.clientWidth, height:this.clientHeight, left:0, top:0}; }
  setPointerCapture() {}
  closest(selector) { return this.matches(selector) ? this : this.parent?.closest(selector) || null; }
  matches(selector) {
    return selector.split(',').some(part => {
      const match = part.trim().match(/^(\w+)?(?:\.([\w-]+))?(?:\[([\w-]+)\])?(?::(checked))?$/);
      assert(match, 'Unexpected selector: ' + part);
      const [, tag, cls, attr, pseudo] = match;
      return (!tag || this.tagName === tag.toUpperCase()) && (!cls || this.classList.contains(cls))
        && (!attr || (attr === 'open' ? this.open : attr.startsWith('data-') ? Object.hasOwn(this.dataset,attr.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())) : Object.hasOwn(this.attributes, attr)))
        && (!pseudo || this.checked);
    });
  }
  querySelectorAll(selector) { return walk(this).filter(child => child.matches(selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
function walk(element) { return element.children.flatMap(child => [child, ...walk(child)]); }
function byText(element, label, tag = 'BUTTON') {
  const result = walk(element).find(child => child.tagName === tag && child.textContent === label);
  assert(result, 'Missing ' + tag + ': ' + label); return result;
}
function graphNode(host, id) {
  const result = host.querySelectorAll('.map-node').find(element => element.dataset.nodeId === id);
  assert(result, 'Missing graph node: ' + id); return result;
}
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
}
async function flush() {
  // Drain async event handlers, the serialized save queue, and follow-up reloads.
  for (let pass = 0; pass < 3; pass++) await new Promise(resolve => setImmediate(resolve));
}
function snapshot({revision = 0, personal = false, importance = {}, groups = []} = {}) {
  const nodes = [
    {id:'root', label:'내 경험과 자료', kind:'root', scope:'shared'},
    {id:'memory:shared', label:'Shared experience', kind:'experience', scope:'shared', memory_id:'shared'},
    {id:'memory:second', label:'Second experience', kind:'experience', scope:'shared', memory_id:'second'},
    {id:'collection:reference', label:'Reference materials', kind:'collection', scope:'shared'},
    {id:'document:shared', label:'Shared note', kind:'document', scope:'shared', document_id:'shared'}
  ];
  const edges = [
    {id:'root-memory', source:'root', target:'memory:shared', origin:'stored', relation:'contains', label:'보관'},
    {id:'root-second', source:'root', target:'memory:second', origin:'stored', relation:'contains', label:'보관'},
    {id:'root-reference', source:'root', target:'collection:reference', origin:'grouping', relation:'contains', label:'보관'},
    {id:'reference-shared', source:'collection:reference', target:'document:shared', origin:'grouping', relation:'contains', label:'자료 유형'}
  ];
  if (personal) {
    nodes.push({id:'memory:private', label:'PRIVATE EXPERIENCE', description:'PRIVATE DESCRIPTION',
                kind:'experience', scope:'personal', memory_id:'private'},
               {id:'document:private', label:'PRIVATE DOCUMENT', kind:'document', scope:'personal', document_id:'private'},
               {id:'group:private', label:'PRIVATE GROUP', kind:'experience', scope:'personal'});
    edges.push({id:'root-private', source:'root', target:'memory:private', origin:'stored', relation:'contains', label:'보관'},
               {id:'private-membership', source:'group:private', target:'document:private', origin:'user', relation:'contains', label:'사용자 분류'});
  }
  for (const group of groups) {
    nodes.push({id:group.id, label:group.title, kind:'experience', scope:'shared'});
    edges.push({id:'stored-' + group.id, source:group.id, target:'document:shared', origin:'user', relation:'contains', label:'사용자 분류'});
  }
  for (const node of nodes) {
    node.importance = importance[node.id] ?? 3;
    node.importance_source = Object.hasOwn(importance, node.id) ? 'user' : 'default';
  }
  return {revision, nodes, edges, stats:{documents:personal ? 2 : 1,
    experiences:nodes.filter(node => node.kind === 'experience').length, unassigned:groups.length ? 0 : 1}, truncated:false};
}
function harness(respond) {
  const document = {activeElement:null};
  document.createElement = tag => new Element(tag, document);
  document.createElementNS = (_, tag) => document.createElement(tag);
  document.createTextNode = text => { const element = document.createElement('text'); element.textContent = text; return element; };
  document.body = document.createElement('body');
  document.querySelectorAll = selector => document.body.querySelectorAll(selector);
  document.querySelector = selector => document.body.querySelector(selector);
  const host = document.createElement('div'); document.body.append(host);
  const calls = [], polls = [], observers = [], operations = {hypot:0};
  const math = Object.create(Math);
  math.hypot = (...values) => { operations.hypot++; return Math.hypot(...values); };
  const emitted = [], window = {dispatchEvent:event => emitted.push(event)};
  const sandbox = {window, document, Math:math, crypto:{randomUUID},CustomEvent:class {constructor(type,{detail}){this.type=type;this.detail=detail;}},
    matchMedia:() => ({matches:true, addEventListener(){}}), requestAnimationFrame:fn => fn(),
    ResizeObserver:class { constructor(callback) { observers.push(callback); } observe(){} },
    setTimeout, clearTimeout, setInterval:fn => { polls.push(fn); return polls.length; }};
  vm.runInNewContext(source, sandbox, {filename:'experience-map.js'});
  const post = (url, payload) => {
    assert.equal(url, '/api/materials/map');
    const request = clone(payload); calls.push(request);
    return respond(request);
  };
  const map = window.CareerExperienceMap.mount(host, {post, notify(){}, addMaterials(){}, openMemory(){}});
  const resize = () => {
    host.querySelector('.map-viewport').clientWidth++;
    for (const callback of observers) callback();
  };
  return {host, document, map, calls, operations, resize, emitted, api:window.CareerExperienceMap};
}
async function controlled() {
  const requests = [];
  const h = harness(payload => { const wait = deferred(); requests.push({payload, ...wait}); return wait.promise; });
  h.map.setActive(true);
  assert.equal(requests.length, 1); requests.shift().resolve(snapshot()); await flush();
  return {...h, requests};
}
function importance(host, value) {
  const group = host.querySelector('.map-importance'); assert(group, 'Select an experience first');
  return byText(group, String(value));
}

test('representative folders open catalog details, hide incompatible manual linking and publish importance changes', async () => {
  const value = {revision:5,nodes:[{id:'root',kind:'root',label:'내 자료',scope:'shared'},
    {id:'experience:rep-a',representative_id:'rep-a',kind:'experience',label:'합성 대표경험',scope:'shared',importance:3,importance_source:'default',document_count:0}],
    edges:[{id:'r-a',source:'root',target:'experience:rep-a',origin:'stored',label:'경험'}],stats:{experiences:1,documents:0}};
  const h = harness(payload => {
    if (payload.action === 'importance') {value.revision++; value.nodes[1].importance = payload.value; value.nodes[1].importance_source = 'user';}
    return clone(value);
  });
  h.map.setActive(true); await flush(); await graphNode(h.host,'experience:rep-a').click(); await flush();
  assert.equal(h.host.querySelectorAll('button').some(node => node.textContent === '자료 연결하기'),false);
  const group = h.host.querySelector('.map-importance');
  assert(group.querySelectorAll('button').every(node => node.getAttribute('aria-pressed') === 'false'));
  assert(group.textContent.includes('중요도 미설정'));
  await byText(h.host,'경험 상세 열기').click();
  assert.equal(h.emitted[0].type,'careerroom:experience-open');
  assert.equal(h.emitted[0].detail.id,'rep-a'); assert.equal(h.emitted[0].detail.include_personal,false);
  await importance(h.host,5).click(); await flush();
  const event = h.emitted.find(event => event.type === 'careerroom:experience-catalog-changed');
  assert.equal(event.detail.source,'map'); assert.equal(event.detail.revision,6);
  assert(h.calls.filter(payload => payload.action === 'importance').every(payload => payload.node_id === 'experience:rep-a'));
});
function noPrivateDOM(host) {
  const rendered = host.textContent + JSON.stringify(walk(host).map(element => [element.dataset, element.attributes]));
  assert(!/PRIVATE|memory:private|document:private|group:private/.test(rendered), 'Private metadata reappeared in the DOM');
}

test('catalog handoff focuses the requested representative and rejects a late private handoff', async () => {
  const h = await controlled();
  const first = h.map.focusExperience('rep-a');
  const firstRead = h.requests.shift();
  assert.equal(firstRead.payload.node_id,'experience:rep-a');
  firstRead.resolve(snapshot({groups:[{id:'experience:rep-a',title:'선택한 대표경험'}]})); await first; await flush();
  assert.equal(graphNode(h.host,'experience:rep-a').dataset.nodeId,'experience:rep-a');
  assert.equal(h.host.querySelector('.map-inspector').hidden,false);

  const privateFocus = h.map.focusExperience('private',{include_personal:true});
  const privateRead = h.requests.shift();
  const sharedFocus = h.map.focusExperience('rep-b',{include_personal:false});
  const sharedRead = h.requests.shift(); noPrivateDOM(h.host);
  privateRead.resolve(snapshot({personal:true,groups:[{id:'experience:private',title:'PRIVATE EXPERIENCE'}]})); await privateFocus; await flush();
  noPrivateDOM(h.host);
  sharedRead.resolve(snapshot({groups:[{id:'experience:rep-b',title:'공유 대표경험'}]})); await sharedFocus; await flush();
  noPrivateDOM(h.host); assert.equal(graphNode(h.host,'experience:rep-b').dataset.nodeId,'experience:rep-b');
});

test('a delayed catalog handoff cannot replace a fresher map revision', async () => {
  const h = await controlled();
  const focus = h.map.focusExperience('rep-a'), oldRead = h.requests.shift();
  const refresh = h.map.refresh(), freshRead = h.requests.shift();
  freshRead.resolve(snapshot({revision:2,groups:[{id:'experience:rep-a',title:'최신 경험 제목'}]})); await refresh; await flush();
  assert(graphNode(h.host,'experience:rep-a').textContent.includes('최신 경험 제목'));
  oldRead.resolve(snapshot({revision:1,groups:[{id:'experience:rep-a',title:'이전 경험 제목'}]})); await focus; await flush();
  assert(graphNode(h.host,'experience:rep-a').textContent.includes('최신 경험 제목'));
  assert(!h.host.textContent.includes('이전 경험 제목'));
});
function coordinates(host) {
  return Object.fromEntries(host.querySelectorAll('.map-node').map(element =>
    [element.dataset.nodeId, {x:element.style.left, y:element.style.top}]));
}

function organizedSnapshot() {
  const graph = snapshot({groups:[{id:'group:custom', title:'직접 묶은 경험'}],
    importance:{'group:custom':5, 'document:shared':4}});
  graph.nodes.push({id:'document:orphan', label:'Unlinked original', kind:'document', scope:'shared',
    document_id:'orphan', importance:2, position:{x:720,y:480}});
  graph.nodes.find(n => n.id === 'group:custom').position = {x:-310,y:160};
  graph.nodes.find(n => n.id === 'document:shared').position = {x:120,y:-240};
  graph.edges.push({id:'reference-orphan', source:'collection:reference', target:'document:orphan',
    origin:'grouping', relation:'contains', label:'자료 유형'});
  graph.stats.documents = 2;
  return graph;
}
const visibleIds = host => host.querySelectorAll('.map-node').map(element => element.dataset.nodeId).sort();

test('experience view includes custom groups and selection expands only their connected originals', async () => {
  const graph = organizedSnapshot(), before = JSON.stringify(graph);
  const h = harness(() => graph);
  h.map.setActive(true); await flush();
  assert.equal(h.host.querySelector('.experience-map').dataset.view, 'experience');
  assert.equal(byText(h.host, '경험 중심').getAttribute('aria-pressed'), 'true');
  assert.deepEqual(visibleIds(h.host), ['group:custom','memory:second','memory:shared','root']);
  await graphNode(h.host, 'group:custom').click(); await flush();
  assert(graphNode(h.host, 'document:shared'));
  assert(!visibleIds(h.host).includes('document:orphan'));
  assert(!visibleIds(h.host).includes('collection:reference'));
  await byText(h.host.querySelector('.map-detail-head'), '×').click(); await flush();
  assert(!visibleIds(h.host).includes('document:shared'));
  assert.equal(JSON.stringify(graph), before, 'Viewing and selection must not mutate graph data');
  assert(h.calls.every(request => request.action === 'read'));
});

test('both views preserve selected originals, saved layouts and importance without saving on toggles', async () => {
  const graph = organizedSnapshot(), before = JSON.stringify(graph), h = harness(() => graph);
  h.map.setActive(true); await flush();
  const focusedCoordinates = coordinates(h.host);
  await byText(h.host, '원문 자료까지').click(); await flush();
  assert.equal(byText(h.host, '원문 자료까지').getAttribute('aria-pressed'), 'true');
  assert(graphNode(h.host, 'collection:reference'));
  assert(graphNode(h.host, 'group:custom'));
  for (const [id, point] of Object.entries(focusedCoordinates)) assert.deepEqual(coordinates(h.host)[id], point);
  const expandLabel = h.host.querySelectorAll('.map-scope').find(label => label.textContent === '원문 폴더 펼치기');
  assert.equal(expandLabel.hidden, false);
  const expand = expandLabel.querySelector('input');
  expand.checked = true; await expand.dispatch('change');
  assert(graphNode(h.host, 'document:orphan'), 'All structure must expose originals outside any experience');
  await graphNode(h.host, 'document:orphan').click(); await flush();
  const allCoordinates = coordinates(h.host), callsBefore = h.calls.length;
  for (let repeat = 0; repeat < 2; repeat++) {
    await byText(h.host, '경험 중심').click(); await flush();
    assert.equal(expandLabel.hidden, true);
    assert(!visibleIds(h.host).includes('collection:reference'));
    assert(!visibleIds(h.host).includes('document:shared'), 'Expanded file types must not leak into experience view');
    assert.equal(graphNode(h.host, 'document:orphan').getAttribute('aria-pressed'), 'true');
    assert.equal(h.host.querySelector('.map-inspector').querySelector('h3').textContent, 'Unlinked original');
    for (const [id, point] of Object.entries(coordinates(h.host))) assert.deepEqual(point, allCoordinates[id]);
    await byText(h.host, '원문 자료까지').click(); await flush();
    assert.equal(expand.checked, true, 'Switching views must retain the original-expansion choice');
    assert.deepEqual(coordinates(h.host), allCoordinates);
  }
  assert.equal(h.calls.length, callsBefore, 'Presentation toggles must not send save or read requests');
  assert.equal(graphNode(h.host, 'group:custom').style.getPropertyValue('--importance'), '5');
  assert.deepEqual(coordinates(h.host)['group:custom'], {x:'-310px',y:'160px'});
  assert.deepEqual(coordinates(h.host)['document:shared'], {x:'120px',y:'-240px'});
  assert.equal(JSON.stringify(graph), before);
  await h.map.refresh(); await flush();
  assert.equal(byText(h.host, '원문 자료까지').getAttribute('aria-pressed'), 'true', 'Refresh must retain an explicit view choice');
});

test('no-experience fallback retains the original structure and adopts experiences when organization arrives', async () => {
  let graph = organizedSnapshot();
  graph.nodes = graph.nodes.filter(n => n.kind !== 'experience');
  const remaining = new Set(graph.nodes.map(n => n.id));
  graph.edges = graph.edges.filter(e => remaining.has(e.source) && remaining.has(e.target));
  graph.stats.experiences = 0;
  const h = harness(() => graph);
  h.map.setActive(true); await flush();
  assert.equal(h.host.querySelector('.experience-map').dataset.view, 'all');
  assert.equal(byText(h.host, '경험 중심').disabled, true);
  assert.equal(byText(h.host, '원문 자료까지').getAttribute('aria-pressed'), 'true');
  assert.deepEqual(visibleIds(h.host), ['collection:reference','root']);
  assert.match(h.host.querySelector('.map-view-note').textContent, /경험 정리를 하면.*경험 폴더/);
  const expand = h.host.querySelectorAll('.map-scope').find(label => label.textContent === '원문 폴더 펼치기').querySelector('input');
  expand.checked = true; await expand.dispatch('change');
  assert(graphNode(h.host, 'document:shared')); assert(graphNode(h.host, 'document:orphan'));
  graph = organizedSnapshot(); graph.revision = 1;
  await h.map.refresh(); await flush();
  assert.equal(byText(h.host, '경험 중심').disabled, false);
  assert.equal(byText(h.host, '경험 중심').getAttribute('aria-pressed'), 'true');
  assert(graphNode(h.host, 'group:custom'));
  assert(!visibleIds(h.host).includes('collection:reference'));
  assert(h.calls.every(request => request.action === 'read'));
});

test('search reveals a matching orphan in experience view and clearing it retains the selected original', async () => {
  const graph = organizedSnapshot();
  const h = harness(request => request.action === 'search'
    ? {matches:[graph.nodes.find(n => n.id === 'document:orphan')],total:1,has_more:false} : graph);
  h.map.setActive(true); await flush();
  const search = h.host.querySelector('.map-search').querySelector('input');
  search.value = 'Unlinked'; await search.dispatch('input');
  assert(graphNode(h.host, 'document:orphan'), 'A local match must be shown without changing view');
  assert(!visibleIds(h.host).includes('document:shared'));
  await search.dispatch('keydown', {key:'Enter'}); await flush();
  assert.equal(graphNode(h.host, 'document:orphan').getAttribute('aria-pressed'), 'true');
  await search.dispatch('keydown', {key:'Escape'}); await flush();
  assert.equal(search.value, '');
  assert.equal(graphNode(h.host, 'document:orphan').getAttribute('aria-pressed'), 'true');
  for (const label of ['원문 자료까지','경험 중심']) {
    await byText(h.host, label).click(); await flush();
    assert.equal(graphNode(h.host, 'document:orphan').getAttribute('aria-pressed'), 'true');
  }
  assert(h.calls.every(request => ['read','search','focus'].includes(request.action)));
});

test('both views honor private scope for experiences, custom groups and connected originals', async () => {
  const h = harness(request => snapshot({personal:request.include_personal}));
  h.map.setActive(true); await flush();
  const privacy = h.host.querySelectorAll('.map-scope').find(label => label.textContent === '개인 보관도 보기').querySelector('input');
  for (const label of ['원문 자료까지','경험 중심']) {
    await byText(h.host, label).click(); await flush(); noPrivateDOM(h.host);
  }
  privacy.checked = true; await privacy.dispatch('change'); await flush();
  assert(graphNode(h.host, 'group:private'));
  await graphNode(h.host, 'group:private').click(); await flush();
  for (const label of ['원문 자료까지','경험 중심']) {
    await byText(h.host, label).click(); await flush();
    assert(graphNode(h.host, 'memory:private')); assert(graphNode(h.host, 'document:private'));
  }
  privacy.checked = false; await privacy.dispatch('change'); noPrivateDOM(h.host); await flush();
  for (const label of ['원문 자료까지','경험 중심']) {
    await byText(h.host, label).click(); await flush(); noPrivateDOM(h.host);
  }
  assert(h.calls.every(request => request.action === 'read'));
});

test('every experience-marked custom group survives the ordinary primary-node display limit', async () => {
  const groups = Array.from({length:100}, (_, i) => ({id:'group:' + i, title:'User group ' + i}));
  const h = harness(() => snapshot({groups}));
  h.map.setActive(true); await flush();
  for (const label of ['경험 중심','원문 자료까지']) {
    await byText(h.host, label).click(); await flush();
    const visible = new Set(visibleIds(h.host));
    for (const group of groups) assert(visible.has(group.id), 'A custom experience group was hidden: ' + group.id);
  }
  assert(h.calls.every(request => request.action === 'read'));
});

test('selecting a visible folder fetches children omitted by the bounded overview', async () => {
  const overview = snapshot();
  overview.truncated = true;
  overview.nodes.find(n => n.id === 'memory:shared').document_count = 2;
  const focused = clone(overview);
  focused.nodes.push({id:'document:late', label:'Later source', kind:'document', scope:'shared', document_id:'late', importance:3});
  focused.edges.push(...['shared', 'late'].map(id => ({id:'link-' + id, source:'memory:shared',
    target:'document:' + id, origin:'user', relation:'reference', label:'사용자 연결'})));
  const h = harness(payload => payload.action === 'focus' ? focused : overview);
  h.map.setActive(true); await flush();
  assert(!h.host.querySelectorAll('.map-node').some(e => e.dataset.nodeId === 'document:late'));
  await graphNode(h.host, 'memory:shared').click(); await flush();
  assert.equal(h.calls.filter(call => call.action === 'focus').length, 1);
  assert.equal(h.calls.at(-1).node_id, 'memory:shared');
  assert(graphNode(h.host, 'document:late'));
  assert(h.host.querySelector('.map-inspector').textContent.includes('Later source'));
  // Once the complete neighborhood is present, selecting again is local.
  await graphNode(h.host, 'memory:shared').click(); await flush();
  assert.equal(h.calls.filter(call => call.action === 'focus').length, 1);
  await graphNode(h.host, 'document:late').click(); await flush();
  await h.map.refresh(); await flush();
  assert.equal(h.calls.at(-1).action, 'focus', 'Polling must keep a selected child outside the overview');
  assert.equal(h.calls.at(-1).node_id, 'document:late');
  assert(h.host.querySelector('.map-inspector').textContent.includes('Later source'));
});

test('query/save responses cannot rewind revisions or poison the graph with malformed data', async () => {
  const h = await controlled();
  await graphNode(h.host, 'memory:shared').click();
  const oldLoad = h.map.refresh(), oldQuery = h.requests.shift();
  await importance(h.host, 5).click(); await flush();
  const save = h.requests.shift();
  assert.equal(save.payload.action, 'importance'); assert.equal(save.payload.revision, 0);
  save.resolve(snapshot({revision:1, importance:{'memory:shared':5}})); await flush();
  assert.equal(importance(h.host, 5).getAttribute('aria-pressed'), 'true');
  oldQuery.resolve(snapshot()); await oldLoad; await flush();
  assert.equal(importance(h.host, 5).getAttribute('aria-pressed'), 'true', 'Old in-flight query undid the save');

  // A lower revision from a newly started query must also be ignored.
  const staleLoad = h.map.refresh(); h.requests.shift().resolve(snapshot()); await staleLoad; await flush();
  assert.equal(importance(h.host, 5).getAttribute('aria-pressed'), 'true');
  await importance(h.host, 4).click(); await flush();
  const next = h.requests.shift(); assert.equal(next.payload.revision, 1, 'Next save used a rewound graph revision');
  next.resolve(snapshot({revision:2, importance:{'memory:shared':4}})); await flush();
  assert.equal(importance(h.host, 4).getAttribute('aria-pressed'), 'true');
  assert.equal(h.requests.length, 0);
  await malformedReadRecovery();
  await malformedSaveRecovery();
});

test('repeated personal=false changes hide private data while a private save is pending', async () => {
  const h = await controlled();
  const checkbox = h.host.querySelectorAll('.map-scope').find(label => label.textContent === '개인 보관도 보기').querySelector('input');
  checkbox.checked = true; await checkbox.dispatch('change');
  const privateQuery = h.requests.shift(); assert.equal(privateQuery.payload.include_personal, true);
  privateQuery.resolve(snapshot({personal:true})); await flush();
  await graphNode(h.host, 'memory:private').click();
  assert.match(h.host.textContent, /PRIVATE DESCRIPTION/);
  await importance(h.host, 4).click(); await flush();
  const pendingSave = h.requests.shift(); assert.equal(pendingSave.payload.include_personal, true);

  for (let repeat = 0; repeat < 2; repeat++) {
    checkbox.checked = false; await checkbox.dispatch('change'); noPrivateDOM(h.host);
  }
  assert.equal(h.requests.length, 0, 'The public reload should wait for the pending write');
  pendingSave.resolve(snapshot({revision:1, personal:true, importance:{'memory:private':4}})); await flush();
  noPrivateDOM(h.host);
  assert.equal(h.requests.length, 1);
  const publicQuery = h.requests.shift(); assert.equal(publicQuery.payload.include_personal, false);
  publicQuery.resolve(snapshot({revision:1})); await flush(); noPrivateDOM(h.host);
  assert.equal(checkbox.checked, false);
  assert.equal(h.host.querySelector('.map-summary').textContent, '경험 2개와 자료 1개가 모였어요.');
  assert.equal(h.requests.length, 0);
});

test('a group committed before response failure retries the exact request and creates one group', async () => {
  const groups = [], receipts = new Map(), writes = [];
  let revision = 0, dropFirstResponse = true;
  const h = harness(request => {
    if (request.action === 'read') return Promise.resolve(snapshot({revision, groups}));
    assert.equal(request.action, 'create_group'); writes.push(request);
    const prior = receipts.get(request.request_id);
    if (prior) {
      assert.deepEqual(request, prior, 'Retry changed the ID, revision, scope or group contents');
      return Promise.resolve(snapshot({revision, groups}));
    }
    assert.equal(request.revision, revision);
    receipts.set(request.request_id, clone(request));
    groups.push({id:'group:' + 'a'.repeat(32), title:request.title}); revision++;
    if (dropFirstResponse) { dropFirstResponse = false; return Promise.reject(new Error('Synthetic response lost after commit')); }
    return Promise.resolve(snapshot({revision, groups}));
  });
  h.map.setActive(true); await flush();
  await byText(h.host, '＋ 경험 묶기').click();
  const dialog = h.host.querySelector('.map-group-dialog'), form = dialog.querySelector('form');
  form.querySelector('input').value = 'Synthetic grouped experience';
  dialog.querySelector('.map-group-documents').querySelector('input').checked = true;
  await form.dispatch('submit'); await flush();
  assert.equal(groups.length, 1); assert.equal(revision, 1);
  assert.equal(dialog.open, true); assert.equal(byText(form, '경험 폴더 만들기').disabled, false);
  assert.match(form.querySelector('.map-inline-error').textContent, /Synthetic response lost/);
  assert(graphNode(h.host, groups[0].id), 'Failure recovery should already show the committed group');
  await form.dispatch('submit'); await flush();
  assert.equal(writes.length, 2); assert.deepEqual(writes[1], writes[0]);
  assert.equal(writes[1].revision, 0, 'Retry must retain the original revision after the reload reached revision 1');
  assert.equal(writes[1].include_personal, false); assert(writes[1].request_id);
  assert.equal(groups.length, 1); assert.equal(receipts.size, 1); assert.equal(revision, 1);
  assert.equal(h.host.querySelector('.map-group-dialog'), null);
  assert.equal(h.host.querySelectorAll('.map-node').filter(node => node.dataset.nodeId.startsWith('group:')).length, 1);
});

test('representative map grouping paginates selectable documents outside the drawn graph', async () => {
  const documentNode = (id, scope = 'shared') =>
    ({id:'document:'+id,document_id:id,label:id,kind:'document',scope});
  const overview = snapshot();
  overview.mode = 'representative';
  overview.nodes = overview.nodes.filter(item => item.kind !== 'document');
  overview.edges = overview.edges.filter(edge => !edge.target.startsWith('document:'));
  const h = harness(request => {
    if (request.action === 'read' || request.action === 'create_group') return Promise.resolve(clone(overview));
    assert.equal(request.action,'search');
    assert.equal(request.include_personal,false);
    assert.equal(request.limit,60);
    return Promise.resolve(request.offset === 0
      ? {matches:[documentNode('first'),documentNode('PRIVATE','personal')],has_more:true}
      : {matches:[documentNode('first'),documentNode('far-original')],has_more:false});
  });
  h.map.setActive(true); await flush();
  await byText(h.host, '＋ 경험 묶기').click();
  await flush();
  const dialog = h.host.querySelector('.map-group-dialog');
  const list = dialog.querySelector('.map-group-documents');
  assert.deepEqual(list.querySelectorAll('input').map(item=>item.value),['first']);
  const more = byText(dialog,'자료 더 보기');
  await more.click(); await flush();
  const inputs = list.querySelectorAll('input');
  assert.deepEqual(inputs.map(item=>item.value),['first','far-original']);
  assert.equal(more.hidden,true);
  assert.deepEqual(h.calls.filter(r=>r.action==='search').map(r=>r.offset),[0,2]);
  dialog.querySelector('form').querySelector('input').value='Stored originals';
  inputs[1].checked = true;
  await dialog.querySelector('form').dispatch('submit'); await flush();
  assert.deepEqual(h.calls.find(r=>r.action==='create_group').document_ids,['far-original']);
  assert.equal(h.host.querySelector('.map-group-dialog'),null);
});

test('link picker excludes offscreen existing links and closes on leaving the map', async () => {
  const groupId = 'group:'+'b'.repeat(32);
  const groupGraph = snapshot({groups:[{id:groupId,title:'Manual experience'}]});
  groupGraph.mode = 'representative';
  groupGraph.nodes.find(node=>node.id===groupId).document_count = 2;
  const documentNode = id => ({id:'document:'+id,document_id:id,label:id,kind:'document',scope:'shared'});
  let latePage;
  const h = harness(request => {
    if (request.action === 'read' || request.action === 'focus') return Promise.resolve(clone(groupGraph));
    assert.equal(request.action,'search');
    assert.equal(request.include_personal,false);
    if (request.parent_id === groupId)
      return Promise.resolve({matches:[documentNode('shared'),documentNode('already-linked')],has_more:false});
    if (latePage) return latePage.promise;
    return Promise.resolve({matches:[documentNode('shared'),documentNode('already-linked'),documentNode('new-link')],has_more:false});
  });
  h.map.setActive(true); await flush();
  await graphNode(h.host,groupId).click(); await flush();
  await byText(h.host,'자료 연결하기').click(); await flush();
  const picker = () => h.host.querySelector('.map-group-dialog');
  const choices = picker().querySelector('.map-group-documents');
  assert.deepEqual(choices.querySelectorAll('button').map(item=>item.textContent),['new-link']);
  await byText(picker(),'×').click();
  latePage = deferred();
  await byText(h.host,'자료 연결하기').click(); await flush();
  const closing = picker();
  h.map.setActive(false);
  assert.equal(picker(),null);
  latePage.resolve({matches:[documentNode('late-choice')],has_more:false}); await flush();
  assert(!closing.textContent.includes('late-choice'));
});

test('selection, search and importance preserve coordinates without re-running layout', async () => {
  const h = harness(request => Promise.resolve(snapshot(request.action === 'importance'
    ? {revision:1, importance:{[request.node_id]:request.value}} : {})));
  h.map.setActive(true); await flush();
  const before = coordinates(h.host), baseline = h.operations.hypot;
  assert(baseline > 0, 'Initial graph must actually run the layout');
  assert.deepEqual(before.root, {x:'0px', y:'0px'});
  for (const id of ['memory:shared', 'memory:second', 'root', 'memory:shared']) {
    await graphNode(h.host, id).click(); await flush();
    assert.deepEqual(coordinates(h.host), before, 'Selecting a node moved an unchanged graph');
  }
  const search = h.host.querySelector('.map-search').querySelector('input');
  for (const value of ['experience', 'Shared experience', '']) {
    search.value = value; await search.dispatch('input');
    assert.deepEqual(coordinates(h.host), before, 'Search moved an unchanged topology');
  }
  await importance(h.host, 5).click(); await flush();
  assert.equal(graphNode(h.host, 'memory:shared').style.getPropertyValue('--importance'), '5');
  assert.deepEqual(coordinates(h.host), before, 'Importance changed node coordinates');
  assert(h.operations.hypot - baseline < baseline / 10, 'Selection/search re-ran the expensive force layout instead of only evaluating the small focus lens');

  // The root remains anchored even when a previous layout offers a displaced root.
  const nodes = [{id:'root', kind:'root'}, {id:'memory:test', kind:'experience'}];
  const positioned = h.api.layout(nodes, [{source:'root', target:'memory:test'}], new Map([
    ['root', {x:99, y:-80, fixed:false}], ['memory:test', {x:250, y:25}]
  ]));
  const root = positioned.get('root');
  assert.equal(root.x, 0); assert.equal(root.y, 0); assert.equal(root.fixed, true);
});

async function malformedReadRecovery() {
  for (const invalid of [{}, null, {revision:0, nodes:[], edges:[]},
                         {revision:'0', nodes:[], edges:[], stats:{}}]) {
    let reads = 0;
    const h = harness(request => {
      assert.equal(request.action, 'read');
      return Promise.resolve(++reads === 1 ? invalid : snapshot());
    });
    assert.doesNotThrow(() => h.map.setActive(true)); await flush();
    const status = h.host.querySelector('.map-status');
    assert.match(status.textContent, /지도를 불러오지 못했어요/);
    assert.match(status.textContent, /지도 응답을 확인할 수 없어요.*목록 보기/);
    assert(status.classList.contains('map-inline-error'));
    assert.equal(h.host.querySelectorAll('.map-node').length, 0);
    // The old {} fixture was caught during paint, but left graph={} behind;
    // the next ResizeObserver callback then threw outside the async catch.
    assert.doesNotThrow(h.resize, 'Malformed graph escaped into ResizeObserver');
    await byText(h.host, '다시 불러오기').click(); await flush();
    assert.equal(reads, 2);
    assert(graphNode(h.host, 'memory:shared'));
    assert.equal(h.host.querySelector('.map-load-retry'), null);
    assert.equal(status.textContent, '');
    assert.doesNotThrow(h.resize);
  }
}

async function malformedSaveRecovery() {
  const h = await controlled();
  await graphNode(h.host, 'memory:shared').click();
  const before = coordinates(h.host);
  await importance(h.host, 5).click(); await flush();
  const save = h.requests.shift(); assert.equal(save.payload.action, 'importance');
  save.resolve({}); await flush();
  const status = h.host.querySelector('.map-status');
  assert.match(status.textContent, /저장하지 못했어요.*지도 응답을 확인할 수 없어요.*목록 보기/);
  assert(!status.textContent.includes('저장했어요'));
  assert.equal(importance(h.host, 3).getAttribute('aria-pressed'), 'true');
  assert.deepEqual(coordinates(h.host), before, 'Malformed save replaced the last valid graph');
  assert.doesNotThrow(h.resize, 'Malformed save poisoned later resize events');
  assert.equal(h.requests.length, 1, 'Invalid save must trigger a recovery read');
  const reload = h.requests.shift(); assert.equal(reload.payload.action, 'read');
  reload.resolve(snapshot({revision:1, importance:{'memory:shared':5}})); await flush();
  assert.equal(importance(h.host, 5).getAttribute('aria-pressed'), 'true');
  assert.match(status.textContent, /저장하지 못했어요.*지도 응답을 확인할 수 없어요/,
    'Recovery read must preserve the failed-save notice until the user retries');
  assert.doesNotThrow(h.resize);
}

test('screen-space lens expands locally without moving anchors or persisting importance', async () => {
  const h = await controlled();
  const before = coordinates(h.host), writes = h.calls.length;
  const viewport = h.host.querySelector('.map-viewport');
  await viewport.dispatch('pointermove', {pointerId:1, pointerType:'mouse', clientX:450, clientY:290});
  assert.deepEqual(coordinates(h.host), before);
  assert.equal(h.calls.length, writes, 'Hover must never save positions or importance');
  const items = [
    {id:'a', x:0, y:0, kind:'experience', importance:3},
    {id:'b', x:400, y:0, kind:'document', importance:2},
    {id:'crowded', x:20, y:10, kind:'document', importance:2},
    {id:'c', x:-400, y:0, kind:'document', importance:2},
    {id:'far', x:1600, y:0, kind:'document', importance:2}
  ];
  const original = JSON.stringify(items), camera = {x:450,y:290,scale:.5};
  const profile = h.api.focusProfile(items, camera, {x:450,y:290});
  assert.equal(profile.find(n=>n.id==='a').focus, 'primary');
  assert(Math.abs(profile.find(n=>n.id==='a').scale * camera.scale - 1) < .001);
  assert.equal(profile.find(n=>n.id==='crowded').focus, 'near', 'Every nearby folder must respond to actual distance');
  assert.equal(profile.find(n=>n.id==='crowded').label, 0, 'Only one nearby title should be emphasized');
  assert.equal(profile.find(n=>n.id==='far').label, 0);
  for (const id of ['b','c','far']) assert.equal(profile.find(n=>n.id===id).scale, .62, 'Outside the screen-space lens must keep its base scale');
  const mouse = h.api.focusProfile(items, camera, {x:1250,y:290}, 'a');
  assert.equal(mouse.find(n=>n.id==='a').focus, 'none', 'Keyboard or selection must not override the mouse location');
  assert.equal(mouse.find(n=>n.id==='far').focus, 'primary');
  assert.equal(h.api.focusProfile(items,camera,null,'a').find(n=>n.id==='a').focus, 'primary', 'Keyboard focus remains usable without a mouse');
  assert.equal(JSON.stringify(items), original, 'Lens changed saved data');
  assert(h.api.focusProfile(items,camera,null).every(n=>n.focus==='none'));
});

test('distance field has no nearest-folder jump and decays smoothly to a compact boundary', () => {
  const {api}=harness(()=>Promise.resolve(snapshot())), camera={x:0,y:0,scale:.3};
  const items=[{id:'a',x:0,y:0,kind:'document',importance:2}, {id:'b',x:200,y:0,kind:'document',importance:2}];
  let last=Infinity;
  for(let distance=0;distance<=200;distance++) {
    const item=api.focusProfile(items,camera,{x:-distance,y:0})[0];
    assert(item.scale<=last, 'Moving away increased magnification');last=item.scale;
    if(distance>=190)assert.equal(item.scale,.62);
  }
  const left=api.focusProfile(items,camera,{x:29.99,y:0}),right=api.focusProfile(items,camera,{x:30.01,y:0});
  assert.notEqual(left[0].focus,right[0].focus, 'The test must cross the nearest-folder boundary');
  for(let i=0;i<2;i++)assert(Math.abs(left[i].scale-right[i].scale)<.003, 'Nearest title switch caused an icon size jump');
  const quiet=api.focusProfile(items,camera,{x:30.01,y:0},null,'a');
  assert.equal(quiet[0].focus,'primary', 'Tiny movements around equal distance should not alternate captions');
  const outside=api.focusProfile(items,camera,{x:-190,y:0})[0],inside=api.focusProfile(items,camera,{x:-189.99,y:0})[0];
  assert(Math.abs(outside.scale-inside.scale)<.00001, 'Radius boundary is discontinuous');
});

test('animation shares one clock, reverses without overshoot and is frame-rate independent', () => {
  const {api}=harness(()=>Promise.resolve(snapshot()));
  const start={scale:.62,label:0,tiltX:0,tiltY:0,strength:0,dx:0,dy:0};
  const target={scale:3.3,label:1,tiltX:6,tiltY:-8,strength:1,dx:95,dy:-40};
  const step=api.advanceLens(start,target,16);
  assert(step.scale>start.scale&&step.scale<target.scale);
  assert(Math.abs((step.scale-start.scale)/(target.scale-start.scale)-step.label)<1e-9, 'Caption and folder use different easing clocks');
  const reversed=api.advanceLens(step,start,16);
  assert(reversed.scale>=start.scale&&reversed.scale<step.scale, 'Returning pointer overshot or jumped');
  function simulate(fps){let value=start;for(let i=0;i<fps/5;i++)value=api.advanceLens(value,target,1000/fps);return value;}
  const at60=simulate(60),at120=simulate(120);
  for(const key of Object.keys(start))assert(Math.abs(at60[key]-at120[key])<.002, 'Animation depends on refresh rate: '+key);
  let value=at60;
  for(let i=0;i<100;i++)value=api.advanceLens(value,start,16);
  assert.deepEqual({...value},start,'Animation did not settle exactly at rest');
  assert.deepEqual({...api.advanceLens(start,target,16,true)},target,'Reduced motion must not animate');
});

test('dense lens follows every pointer position continuously and clears enlarged click targets', () => {
  const {api}=harness(()=>Promise.resolve(snapshot()));
  const items=Array.from({length:150},(_,i)=>({id:'n'+i,x:(i%15-7)*40,y:(Math.floor(i/15)-5)*40,kind:'document',importance:i%5+1}));
  const original=JSON.stringify(items);
  for(const width of [589,350]){
    const camera={x:width/2,y:240,scale:.3},anchor={x:camera.x,y:camera.y};
    const offsets=api.spreadFolders(items,camera,anchor,{width,height:500});
    const profile=api.focusProfile(items,camera,anchor,null,null,offsets);
    for(const n of profile)if(n.focus==='none')assert.equal(n.scale,n.base,'A displaced neighbor remained enlarged outside the pointer lens');
    const boxes=items.map((n,i)=>{const p=profile[i];return {id:n.id,active:p.scale>p.base+.1,
      x:n.x*camera.scale+camera.x+p.dx,y:n.y*camera.scale+camera.y+p.dy,
      rx:Math.max(22,p.iconWidth*camera.scale*p.scale/2),ry:Math.max(22,p.iconWidth*.36365*camera.scale*p.scale)};});
    assert(boxes.some(n=>n.active),'Dense folders must still be readable');
    for(const a of boxes.filter(n=>n.active))for(const b of boxes)if(a!==b)
      assert(Math.abs(a.x-b.x)>=a.rx+b.rx||Math.abs(a.y-b.y)>=a.ry+b.ry,
        'Enlarged folder/click area blocked: '+a.id+' / '+b.id);
    // Test a subpixel crossing, including the former 205px rebase boundary.
    // A greedy seat reassignment has a finite jump as epsilon tends to zero.
    for(const dx of [-205,-60,-40,-.1,0,12,45,60,205]){
      const before=api.spreadFolders(items,camera,{x:anchor.x+dx,y:anchor.y},{width,height:500});
      const after=api.spreadFolders(items,camera,{x:anchor.x+dx+.001,y:anchor.y},{width,height:500});
      for(const [id,p]of before){const q=after.get(id);assert(Math.hypot(p.dx-q.dx,p.dy-q.dy)<.1,'Spacing jumped at '+dx+' / '+id);assert(Math.abs(p.scale-q.scale)<.001,'Magnification jumped');}
    }
    // The one actual hovered folder can stay clickable while its surroundings
    // continue responding; it never freezes an entire neighborhood.
    const pin={id:'n82',x:anchor.x,y:anchor.y};
    const first=api.spreadFolders(items,camera,anchor,{width,height:500},pin),
      next=api.spreadFolders(items,camera,{x:anchor.x+8,y:anchor.y+3},{width,height:500},pin);
    const pinned=items.find(n=>n.id===pin.id);
    assert.equal(pinned.x*camera.scale+camera.x+next.get(pin.id).dx,pin.x);
    assert.equal(pinned.y*camera.scale+camera.y+next.get(pin.id).dy,pin.y);
    assert([...first].some(([id,p])=>id!==pin.id&&Math.hypot(p.dx-next.get(id).dx,p.dy-next.get(id).dy)>.1));
    assert(api.focusProfile(items,camera,null).every(n=>n.dx===0&&n.dy===0),'Leaving the lens must restore all offsets');
  }
  assert.equal(JSON.stringify(items),original,'Temporary spacing changed saved anchors');
});

test('hovering one folder retains readable neighbors without a fixed neighborhood or saved changes', () => {
  const {api}=harness(()=>Promise.resolve(snapshot()));
  const items=Array.from({length:150},(_,i)=>({id:'n'+i,x:(i%15-7)*40,y:(Math.floor(i/15)-5)*40,kind:'document',importance:i%5+1}));
  const original=JSON.stringify(items);
  for(const width of [589,350]){
    const camera={x:width/2,y:240,scale:.3},anchor={x:camera.x,y:camera.y},pin={id:'n82',...anchor};
    const offsets=api.spreadFolders(items,camera,anchor,{width,height:500},pin);
    const profile=api.focusProfile(items,camera,anchor,null,null,offsets);
    const boxes=items.map((n,i)=>{const p=profile[i],w=p.iconWidth*camera.scale*p.scale;return {
      id:n.id,w,x:n.x*camera.scale+camera.x+p.dx,y:n.y*camera.scale+camera.y+p.dy,
      rx:Math.max(22,w/2),ry:Math.max(22,w*.36365),active:p.scale>p.base+.1};});
    const center=boxes.find(n=>n.id===pin.id);
    assert(center.w>=90,'The hovered folder lost its readable size');
    const neighbors=boxes.filter(n=>n.id!==pin.id&&n.w>=40&&n.x-n.rx>=0&&n.x+n.rx<=width&&n.y-n.ry>=0&&n.y+n.ry<=500);
    assert(neighbors.length>=3,'Only the hovered folder remained readable');
    for(const a of boxes.filter(n=>n.active))for(const b of boxes)if(a!==b)
      assert(Math.abs(a.x-b.x)>=a.rx+b.rx||Math.abs(a.y-b.y)>=a.ry+b.ry,'Readable neighbors overlap: '+a.id+' / '+b.id);
    const shifted=api.spreadFolders(items,camera,{x:anchor.x+.001,y:anchor.y},{width,height:500},pin);
    for(const [id,p] of offsets){const q=shifted.get(id);assert(Math.hypot(p.dx-q.dx,p.dy-q.dy)<.1);assert(Math.abs(p.scale-q.scale)<.001);}
  }
  assert.equal(JSON.stringify(items),original);
});

test('mounted pointer movement never keeps an entire neighborhood in fixed seats', async () => {
  const h=await controlled(),viewport=h.host.querySelector('.map-viewport'),world=h.host.querySelector('.map-world');
  const [cx,cy]=world.style.transform.match(/-?[\d.]+/g).map(Number),before=coordinates(h.host),writes=h.calls.length;
  const move=async(x,y)=>{await viewport.dispatch('pointermove',{target:viewport,pointerId:11,pointerType:'mouse',clientX:x,clientY:y});return h.host.querySelectorAll('.map-node').map(n=>[n.dataset.nodeId,n.style.transform]);};
  const first=await move(cx+45,cy+30),next=await move(cx+47,cy+32);
  assert.notDeepEqual(next,first,'A small move left every temporary seat frozen');
  const fromLeft=await move(cx+200,cy+30);await move(cx-200,cy-100);
  const fromRight=await move(cx+200,cy+30);
  assert.deepEqual(fromLeft,fromRight,'The same pointer location depends on a previous region anchor');
  await viewport.dispatch('pointerleave');
  for(const n of h.host.querySelectorAll('.map-node'))assert.equal(n.style.transform,'translate(calc(-50% + 0px), calc(-50% + 0px))');
  assert.deepEqual(coordinates(h.host),before);assert.equal(h.calls.length,writes,'Hover saved a layout');
});

test('overlapping transparent overview hit areas cannot steal the visually closest folder', async () => {
  const state=snapshot();
  state.nodes.find(n=>n.id==='memory:shared').position={x:120,y:0};
  state.nodes.find(n=>n.id==='document:shared').position={x:132,y:0};
  const h=harness(()=>clone(state));h.map.setActive(true);await flush();
  await byText(h.host,'원문 자료까지').click();await flush();
  const show=h.host.querySelectorAll('.map-scope').find(e=>e.textContent==='원문 폴더 펼치기').querySelector('input');show.checked=true;await show.dispatch('change');
  const viewport=h.host.querySelector('.map-viewport'),world=h.host.querySelector('.map-world');
  const [cx,cy,zoom]=world.style.transform.match(/-?[\d.]+/g).map(Number);
  await viewport.dispatch('pointermove',{target:graphNode(h.host,'document:shared'),pointerId:21,pointerType:'mouse',clientX:cx+120*zoom,clientY:cy});
  assert.equal(graphNode(h.host,'memory:shared').dataset.focus,'primary','DOM stacking selected a farther transparent hit area');
  const transform=graphNode(h.host,'memory:shared').style.transform;
  await viewport.dispatch('pointermove',{target:viewport,pointerId:21,pointerType:'mouse',clientX:cx+120*zoom+4,clientY:cy+3});
  assert.equal(graphNode(h.host,'memory:shared').style.transform,transform,'Hovered target fled the pointer');
});

test('dragging a displaced folder saves the visible drop position once, and cancel preserves the anchor', async () => {
  const state=snapshot();for(const n of state.nodes)if(n.id!=='root')n.position={x:0,y:0};
  const h=harness(payload=>{if(payload.action==='position')state.nodes.find(n=>n.id===payload.node_id).position={x:payload.x,y:payload.y};return clone(state);});
  h.map.setActive(true);await flush();
  const viewport=h.host.querySelector('.map-viewport'),world=h.host.querySelector('.map-world');
  const [cx,cy,scale]=world.style.transform.match(/-?[\d.]+/g).map(Number);
  await viewport.dispatch('pointermove',{pointerId:7,pointerType:'mouse',clientX:cx,clientY:cy,target:viewport});
  const moved=h.host.querySelectorAll('.map-node').find(n=>n.dataset.nodeId!=='root'&&n.style.transform!=='translate(calc(-50% + 0px), calc(-50% + 0px))');
  assert(moved,'Fixture must contain a temporarily displaced neighbor');
  const offset=[...moved.style.transform.matchAll(/calc\(-50% ([+-]) (-?[\d.]+)px\)/g)].map(m=>Number(m[2])*(m[1]==='-'?-1:1));
  const original={x:Number.parseFloat(moved.style.left),y:Number.parseFloat(moved.style.top)};
  const start={x:cx+original.x*scale+offset[0]*scale,y:cy+original.y*scale+offset[1]*scale};
  const event={target:moved,pointerId:7,button:0,pointerType:'mouse',clientX:start.x,clientY:start.y};
  await viewport.dispatch('pointerdown',event);
  await viewport.dispatch('pointermove',{...event,clientX:start.x+30,clientY:start.y+25});
  await viewport.dispatch('pointerup',{...event,clientX:start.x+30,clientY:start.y+25});await flush();
  const writes=h.calls.filter(p=>p.action==='position');assert.equal(writes.length,1);
  assert(Math.abs(writes[0].x-(original.x+offset[0]+30/scale))<.001);
  assert(Math.abs(writes[0].y-(original.y+offset[1]+25/scale))<.001);
  const before=coordinates(h.host),current=graphNode(h.host,moved.dataset.nodeId);
  await viewport.dispatch('pointerdown',{...event,target:current});
  await viewport.dispatch('pointermove',{...event,target:current,clientX:start.x+80,clientY:start.y+80});
  await viewport.dispatch('pointercancel',{...event,target:current});await flush();
  assert.equal(h.calls.filter(p=>p.action==='position').length,1,'Canceled drag must not persist');
  assert.deepEqual(coordinates(h.host),before,'Canceled drag changed saved anchors');
});

test('long captions choose a free side instead of covering the next clickable folder', () => {
  const {api}=harness(()=>Promise.resolve(snapshot())),camera={x:0,y:0,scale:1};
  const items=[{id:'a',x:200,y:180,importance:3,kind:'experience'}, {id:'b',x:200,y:260,importance:3,kind:'experience'}];
  let targets=api.focusProfile(items,camera,{x:200,y:180});
  assert(api.captionSeat(items,camera,targets,'a',{width:500,height:500}).y<0,'Occupied space below must move the caption above');
  const alone=api.captionSeat(items.slice(0,1),camera,targets,'a',{width:500,height:500});assert(alone.y>0,'An unobstructed caption should retain its familiar position');
  const high=items.map(n=>({...n,y:n.y-150}));targets=api.focusProfile(high,camera,{x:200,y:30});
  const side=api.captionSeat(high,camera,targets,'a',{width:500,height:500});assert(side.x!==0,'A caption must avoid both the top boundary and the folder below');
});

test('whole-store search opens a source outside the bounded initial graph and rejects late private results', async () => {
  const h = await controlled();
  const search = h.host.querySelector('.map-search').querySelector('input');
  search.value = 'source 999'; await search.dispatch('input');
  const enter = search.dispatch('keydown', {key:'Enter'}); await flush();
  const lookup = h.requests.shift(); assert.equal(lookup.payload.action, 'search');
  lookup.resolve({matches:[{id:'document:999',label:'Source 999',kind:'document',scope:'shared'}],total:1,has_more:false}); await flush();
  const focus = h.requests.shift(); assert.equal(focus.payload.action, 'focus'); assert.equal(focus.payload.node_id, 'document:999');
  const focused = snapshot(); focused.nodes.push({id:'document:999', document_id:'999', label:'Source 999',kind:'document',scope:'shared',importance:2});
  focused.edges.push({id:'last',source:'collection:reference',target:'document:999',origin:'grouping',label:'자료 유형'});
  focus.resolve(focused); await enter; await flush();
  assert.equal(h.host.querySelector('.map-inspector').querySelector('h3').textContent, 'Source 999');
  assert.equal(graphNode(h.host, 'document:999').getAttribute('aria-pressed'), 'true');
  const detail = h.host.querySelector('.map-detail-body'), callsBefore = h.calls.length;
  for (const label of ['원문 자료까지','경험 중심']) {
    await byText(h.host, label).click(); await flush();
    assert.equal(graphNode(h.host, 'document:999').getAttribute('aria-pressed'), 'true');
    assert.equal(h.host.querySelector('.map-detail-body'), detail, 'View switches must preserve the open original reader');
  }
  assert.equal(h.calls.length, callsBefore);
  // Search metadata is cleared synchronously on scope change, and cannot reappear.
  const privacy = h.host.querySelectorAll('.map-scope').find(label=>label.textContent==='개인 보관도 보기').querySelector('input');
  privacy.checked=true; await privacy.dispatch('change'); h.requests.shift().resolve(snapshot({personal:true})); await flush();
  search.value='PRIVATE'; await search.dispatch('input'); const lateEnter=search.dispatch('keydown',{key:'Enter'}); await flush();
  const late=h.requests.shift(); assert.equal(late.payload.include_personal,true);
  privacy.checked=false; await privacy.dispatch('change'); noPrivateDOM(h.host);
  h.requests.shift().resolve(snapshot()); await flush();
  late.resolve({matches:[{id:'document:private',label:'PRIVATE RESULT',kind:'document',scope:'personal'}],total:1,has_more:false});
  await lateEnter; await flush(); noPrivateDOM(h.host);
  assert(h.host.querySelector('.map-search-panel').hidden);
});
