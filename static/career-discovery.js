'use strict';
(() => {
  const POLL_MS = 1500, MAX_POLLS = 1200, MAX_FAILURES = 3;
  const listeners = new Set();
  const model = {loaded:false, busy:'', job:null, pending:null, error:'', paused:false,
    keywords:{loaded:false, revision:0, items:[], dirty:false, busy:false}, jobs:[]};
  const preferences = {loaded:false, busy:'', saved:null, draft:null, error:'', conflict:false, pending:null, message:'', localCriteria:new Map()};
  const setups = new Map();
  const levels = {unknown:'미확인',entry:'신입',experienced:'경력'};
  const fits = {match:'기본 조건 일치',check:'조건 확인 필요',mismatch:'조건이 다른 공고'};
  let preferenceEpoch = 0, formSequence = 0, setupSession = null;
  let view, deps, unsubscribeKeywords, timer = null, epoch = 0, inFlight = false, polls = 0, failures = 0;
  const active = () => ['queued','running'].includes(model.job?.status);
  const connected = () => !!view?.host.isConnected;
  const isBusy = () => !model.loaded || !!model.busy || !!preferences.busy || active();
  const eligible = () => preferences.loaded && preferences.saved.confirmed && !preferencesDirty() && !preferences.pending && !preferences.conflict && model.keywords.loaded && !model.keywords.dirty && !model.keywords.busy && !model.keywords.conflict &&
    model.keywords.items.some(item => ['high','normal'].includes(item.priority));
  const node = (tag, cls, value) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (value != null) n.textContent = String(value);
    return n;
  };
  const button = (label, fn, cls = 'button secondary') => {
    const b = node('button',cls,label); b.type = 'button'; b.addEventListener('click',fn); return b;
  };
  const strings = value => Array.isArray(value) ? value.filter(v => typeof v === 'string') : [];
  const bounded = (value, max = 1000) => typeof value === 'string' ? Array.from(value).slice(0,max).join('') : '';
  const explanations = value => strings(value).slice(0,6).map(text => bounded(text));
  function preferenceSnapshot(data) {
    if (!Number.isInteger(data?.revision) || data.revision < 0 || !Object.hasOwn(levels,data.career_level) ||
      !(data.experience_months === null || Number.isInteger(data.experience_months) && data.experience_months >= 0 && data.experience_months <= 600) ||
      typeof data.role !== 'string' || typeof data.location !== 'string' || Array.from(data.role).length > 200 || Array.from(data.location).length > 200 || typeof data.signature !== 'string' ||
      (Object.hasOwn(data,'confirmed') && typeof data.confirmed !== 'boolean')) {
      throw new Error('추천 조건을 읽지 못했어요. 입력한 조건은 유지돼요.');
    }
    return {revision:data.revision,confirmed:data.confirmed ?? data.revision > 0,career_level:data.career_level,experience_months:data.experience_months,role:data.role,location:data.location,
      career_source:bounded(data.career_source,100) || '미확인',missing:explanations(data.missing),signature:data.signature};
  }
  function draftFrom(data) {
    const months = data.career_level === 'entry' ? 0 : data.experience_months;
    return {career_level:data.career_level,years:months === null ? '' : String(Math.floor(months / 12)),months:months === null ? '' : String(months % 12),role:data.role,location:data.location};
  }
  const preferencesDirty = (state = preferences) => state.loaded && JSON.stringify(state.draft) !== JSON.stringify(draftFrom(state.saved));
  function preferencePayload(draft = preferences.draft) {
    if (!Object.hasOwn(levels,draft.career_level)) throw new Error('실제 직무 경력을 선택해 주세요.');
    const years = draft.years.trim(), months = draft.months.trim();
    let total = null;
    if (draft.career_level === 'entry') total = 0;
    else if (years || months) {
      if ([years,months].some(value => value && !/^\d+$/u.test(value)) || Number(months || 0) > 11) throw new Error('경력은 년과 추가 개월(0~11)의 정수로 입력해 주세요.');
      total = Number(years || 0) * 12 + Number(months || 0);
      if (!Number.isSafeInteger(total) || total > 600) throw new Error('경력은 총 50년(600개월) 이내로 입력해 주세요.');
    }
    if (draft.career_level === 'experienced' && total === 0) throw new Error('경력을 선택했다면 0개월을 입력할 수 없어요. 기간을 비워 두거나 실제 경력을 입력하세요.');
    if (draft.career_level === 'unknown' && total !== null) throw new Error('경력 기간을 입력했다면 신입 또는 경력을 선택해 주세요.');
    const role = draft.role.trim(), location = draft.location.trim();
    if (Array.from(role).length > 200 || Array.from(location).length > 200) throw new Error('희망직무와 희망지역은 각각 200자 이내로 입력해 주세요.');
    return {career_level:draft.career_level,experience_months:total,role,location};
  }
  function observePreferences(state, raw) {
    const data = preferenceSnapshot(raw);
    if (data.revision < (state.remote || state.saved)?.revision || state.saved && JSON.stringify(data) === JSON.stringify(state.saved)) return;
    if (preferencesDirty(state) || state.busy === 'save' || state.pending || state.conflict) {
      const request = state.pending?.payload;
      const pendingMatches = request && data.revision === request.revision + 1 &&
        ['career_level','experience_months','role','location'].every(name => data[name] === request[name]);
      state.remote = data;
      // A poll may see our own write before its acknowledgement. Keep the UUID
      // retry available without treating the poll as proof of a successful save.
      if (!pendingMatches) state.conflict = true;
      return;
    }
    state.saved = data; state.draft = draftFrom(data); state.loaded = true; state.error = '';
  }
  function acknowledgePreferences(state, data, draftKey) {
    if (data.revision < state.saved.revision) throw new Error('이전 버전의 조건이 반환되어 저장 완료를 확인하지 못했어요.');
    state.saved = data; state.pending = null;
    if (JSON.stringify(state.draft) === draftKey) state.draft = draftFrom(data);
    state.conflict = !!(state.remote && state.remote.revision >= data.revision && JSON.stringify(state.remote) !== JSON.stringify(data));
    if (!state.conflict) state.remote = null;
  }
  function cancelPreferences(state, render) {
    // An unacknowledged write may already have reached the server. Resolve it first.
    if (!state.loaded || state.busy || (state.pending && !state.conflict)) return;
    state.draft = draftFrom(state.saved); state.error = ''; state.message = '저장본으로 변경을 취소했어요.';
    render();
  }
  function preferenceFields(state, render) {
    const fields = new Map(), prefix = `career-preference-${++formSequence}`;
    const field = (name,label,input) => {
      input.id = `${prefix}-${name}`; input.name = name;
      const wrapper = node('label','',label); wrapper.htmlFor = input.id; wrapper.append(input); fields.set(name,input);
      input.addEventListener(name === 'career_level' ? 'change' : 'input',() => {
        if (!state.loaded || state.busy === 'load' || state.finishing) return;
        const wasEntry = state.draft.career_level === 'entry';
        state.draft[name] = input.value;
        if (name === 'career_level' && input.value === 'entry') { state.draft.years = '0'; state.draft.months = '0'; }
        else if (name === 'career_level' && (wasEntry || input.value === 'unknown')) { state.draft.years = ''; state.draft.months = ''; }
        state.error = ''; state.message = ''; render();
      });
      return wrapper;
    };
    const level = node('select');
    for (const [value,label] of Object.entries(levels)) { const option = node('option','',label); option.value = value; level.append(option); }
    const years = node('input'), months = node('input');
    for (const input of [years,months]) { input.type = 'number'; input.min = '0'; input.step = '1'; input.inputMode = 'numeric'; input.placeholder = '미확인'; }
    years.max = '50'; months.max = '11';
    const role = node('input'), location = node('input');
    role.type = location.type = 'text'; role.maxLength = location.maxLength = 200;
    role.placeholder = '예: 고객 지원, 서비스 기획'; location.placeholder = '예: 서울, 전국, 원격';
    const duration = node('div','career-preferences-duration'); duration.append(field('years','총 직무 경력 · 년 (선택)',years),field('months','추가 개월 (0~11, 선택)',months));
    const grid = node('div','career-preferences-grid'); grid.append(field('career_level','실제 직무 경력',level),duration,field('role','희망직무',role),field('location','희망지역',location));
    return {grid,fields,duration};
  }
  function renderPreferenceFields(form, state) {
    for (const [name,input] of form.fields) {
      const value = state.draft?.[name] ?? (name === 'career_level' ? 'unknown' : '');
      if (input.value !== value) input.value = value;
      input.disabled = !state.loaded || state.busy === 'load' || !!state.finishing || (['years','months'].includes(name) && state.draft?.career_level !== 'experienced');
    }
    form.duration.hidden = state.draft?.career_level !== 'experienced';
  }
  function criteriaSummary(criteria) {
    if (!criteria) return '추천 조건을 확인하고 있어요.';
    const months = criteria.experience_months;
    const duration = Number.isInteger(months) && months >= 0 ? [Math.floor(months / 12) ? `${Math.floor(months / 12)}년` : '',months % 12 || !months ? `${months % 12}개월` : ''].filter(Boolean).join(' ') : '기간 미확인';
    const level = criteria.career_level === 'entry' ? '신입' : criteria.career_level === 'experienced' ? `경력 · ${duration}` : `경력 구분 미확인${months !== null && Number.isInteger(months) ? ` · 총 ${duration}` : ''}`;
    return `${level} / ${bounded(criteria.role,200).trim() || '희망직무 미확인'} / ${bounded(criteria.location,200).trim() || '희망지역 미확인'}`;
  }
  // Server stale flags cover profile changes. Only local saves can supersede our cached baseline;
  // a newer server search must not become stale merely because its defaults changed elsewhere.
  const savedCriteriaStale = id => preferences.loaded && preferences.localCriteria.has(id) && preferences.localCriteria.get(id) !== preferences.saved.signature;
  function criteriaChanged() { return !!(model.job && savedCriteriaStale(model.job.discovery_id)); }
  function recommendationStale(rec) {
    return !!rec.stale || (model.keywords.loaded && rec.keyword_revision !== model.keywords.revision) ||
      savedCriteriaStale(rec.discovery_id) || !!(model.job && model.job.discovery_id === rec.discovery_id && model.job.stale);
  }
  function groupOf(job) {
    const rec = job.recommendation, status = rec.eligibility?.status;
    return recommendationStale(rec) || !Object.hasOwn(fits,status) ? 'prior' : status;
  }
  async function loadPreferences() {
    if (preferences.busy) return;
    const generation = preferenceEpoch, baseline = preferences.saved;
    preferences.busy = 'load'; preferences.error = ''; preferences.message = ''; publish();
    try {
      let data = preferenceSnapshot(await deps.post('/api/career-discovery',{action:'preferences'}));
      if (generation !== preferenceEpoch || !connected()) return;
      const latest = preferences.remote || preferences.saved;
      if (latest && (latest.revision > data.revision || latest !== baseline && latest.revision === data.revision)) data = latest;
      preferences.saved = data; preferences.draft = draftFrom(data); preferences.loaded = true; preferences.conflict = false; preferences.pending = null; preferences.remote = null;
    } catch (e) { if (generation === preferenceEpoch) preferences.error = e.message || '추천 조건을 불러오지 못했어요.'; }
    finally { if (generation === preferenceEpoch) { preferences.busy = ''; publish(); } }
  }
  async function savePreferences() {
    if (!preferences.loaded || preferences.busy || preferences.conflict || (!preferencesDirty() && !preferences.pending && preferences.saved.confirmed) || model.busy === 'start') return;
    let fields;
    try { if (!preferences.pending) fields = preferencePayload(); }
    catch (e) { preferences.error = e.message; publish(); return; }
    preferences.pending ||= {draftKey:JSON.stringify(preferences.draft),payload:{action:'save_preferences',request_id:crypto.randomUUID(),revision:preferences.saved.revision,...fields}};
    const request = preferences.pending, search = model.job;
    const generation = preferenceEpoch;
    preferences.busy = 'save'; preferences.error = ''; preferences.message = ''; publish();
    try {
      const data = preferenceSnapshot(await deps.post('/api/career-discovery',request.payload));
      if (generation !== preferenceEpoch || !connected()) return;
      const previousSignature = preferences.saved.signature;
      acknowledgePreferences(preferences,data,request.draftKey);
      if (search?.criteria_signature && data.signature !== previousSignature) preferences.localCriteria.set(search.discovery_id,search.criteria_signature);
      preferences.message = preferencesDirty() ? '추천 조건을 저장했어요. 저장 중 추가한 변경은 아직 초안이에요.' : active() ? '추천 조건을 저장했어요. 최신 조건으로 이어서 반영해요.' : '추천 조건을 저장했어요. 다음 공고 검색부터 적용돼요.';
      deps.notify?.(preferences.message); refreshJobs();
    } catch (e) {
      if (generation !== preferenceEpoch) return;
      preferences.error = e.message || '추천 조건 저장을 확인하지 못했어요. 입력을 유지하며 같은 요청으로 다시 저장할 수 있어요.';
      if (e.status === 409) preferences.conflict = true;
      else if (e.status >= 400 && e.status < 500 && ![408,429].includes(e.status)) preferences.pending = null;
    } finally { if (generation === preferenceEpoch) { preferences.busy = ''; publish(); } }
  }
  function safeUrl(value) { try { const u = new URL(value); return ['https:','http:'].includes(u.protocol) && !u.username && !u.password ? u.href : null; } catch { return null; } }
  function subscribe(listener) { listeners.add(listener); listener(); return () => listeners.delete(listener); }
  function searchStatus() {
    if (active()) return model.paused ? '공고 검색 상태 확인을 멈췄어요. 같은 검색의 상태를 다시 확인해 주세요.' : '맞춤 공고를 찾고 있어요. 저장한 변경은 최신 조건으로 이어서 반영해요.';
    if (model.busy === 'start') return '맞춤 공고 검색을 요청하고 있어요. 잠시 기다려 주세요.';
    if (model.busy === 'get' || !model.loaded) return '저장된 공고 검색 상태를 확인하고 있어요.';
    if (model.error || model.job?.status === 'error') return model.error || '공고 검색을 완료하지 못했어요. 다시 시도해 주세요.';
    if (model.pending) return '검색 요청의 접수를 확인하지 못했어요. 같은 요청으로 다시 시도해 주세요.';
    if (preferences.busy) return preferences.busy === 'save' ? '추천 조건을 저장하고 있어요.' : '추천 조건을 불러오고 있어요.';
    if (preferences.loaded && !preferences.saved.confirmed) return '공고 화면에서 경력·희망 직무·지역을 한 번 확인해 주세요. 미정으로 저장해도 괜찮아요.';
    if (model.job?.status === 'prepared') return '공고 검색이 준비됐어요. Codex에서 이어갈 수 있어요.';
    return model.job?.status === 'ready' ? '맞춤 공고 검색을 마쳤어요.' : '';
  }
  function publish() { if (connected()) render(); else stop(); for (const fn of listeners) fn(); }
  function stop() { if (timer !== null) clearTimeout(timer); timer = null; epoch++; inFlight = false; }
  function receive(data) {
    if (!data || typeof data.discovery_id !== 'string' || !data.discovery_id ||
      !['queued','running','ready','error','prepared'].includes(data.status) || !Number.isInteger(data.keyword_revision)) {
      throw new Error('공고 검색 상태를 읽지 못했어요. 같은 검색의 상태를 다시 확인하세요.');
    }
    if (model.job?.discovery_id !== data.discovery_id) { polls = 0; failures = 0; model.paused = false; }
    model.job = data; model.pending = null;
    model.error = data.status === 'error' ? (typeof data.error === 'string' && data.error || '공고 검색을 완료하지 못했어요. 아래 내용을 확인하고 다시 시도하세요.') : '';
    if (data.status === 'ready') refreshJobs();
  }
  function refreshJobs() {
    // A status poll never replaces forms or starts a second search.
    Promise.resolve().then(() => deps?.refresh?.()).catch(e => {
      model.error = `공고 목록을 갱신하지 못했어요. ${e.message || ''}`; publish();
    });
  }
  async function load() {
    if (model.busy) return;
    stop(); // A pipeline replacement invalidates any outstanding poll of the old search.
    const generation = epoch;
    // A cached terminal search is no longer current until this lookup succeeds.
    // Keep reload/reentry available if the request fails or the view is detached.
    model.loaded = false; model.busy = 'get'; model.error = ''; publish();
    try {
      const data = await deps.post('/api/career-discovery',{action:'get'});
      if (generation !== epoch || !connected()) return;
      if (!data || !Object.hasOwn(data,'discovery')) throw new Error('저장된 공고 검색 상태를 읽지 못했어요.');
      if (data.discovery !== null) receive(data.discovery);
      else model.job = null;
      model.loaded = true;
    } catch (e) { if (generation === epoch) model.error = e.message || '공고 검색 상태를 불러오지 못했어요.'; }
    finally { if (generation === epoch) { model.busy = ''; publish(); schedule(); } }
  }
  async function start(revision = model.keywords.revision) {
    if (!connected() || isBusy()) return false;
    if (!preferences.loaded || !preferences.saved.confirmed || preferencesDirty() || preferences.pending || preferences.conflict) {
      view.preferencesDetails.open = true;
      deps.notify?.(!preferences.loaded ? '추천 조건을 먼저 불러와 주세요.' : !preferences.saved.confirmed ? '경력·희망 직무·지역을 한 번 확인하고 저장해 주세요. 미정이어도 괜찮아요.' : preferences.conflict ? '다른 화면에서 추천 조건이 바뀌었어요. 초안을 확인하고 저장본을 명시적으로 불러오세요.' : preferences.pending ? '추천 조건 저장 결과를 확인하지 못했어요. 같은 저장 요청을 재시도하세요.' : '추천 조건에 저장하지 않은 변경이 있어요. 공고를 찾기 전에 추천 조건을 먼저 저장하세요.');
      publish(); return false;
    }
    // An ambiguous start is retried with its original revision and UUID, even if the editor changed.
    if (!model.pending && (!eligible() || revision !== model.keywords.revision)) {
      deps.notify?.('키워드 변경을 먼저 저장하고 우선·보통 키워드를 하나 이상 선택하세요.'); return false;
    }
    model.pending ||= {action:'start',request_id:crypto.randomUUID(),keyword_revision:revision};
    stop(); polls = 0; failures = 0;
    const generation = epoch;
    model.busy = 'start'; model.error = ''; model.paused = false; publish();
    try {
      const data = await deps.post('/api/career-discovery',model.pending);
      if (generation !== epoch || !connected()) return false;
      receive(data);
      if (data.status === 'error') { deps.notify?.(model.error); return false; }
      deps.notify?.(data.status === 'ready' ? '공고 검색을 마쳤어요. 추천 이유와 모집 상태를 확인하세요.' : '저장한 키워드로 공고 찾기를 요청했어요.');
      return true;
    } catch (e) {
      if (generation !== epoch) return false;
      // A definitive validation rejection did not accept a job; transport errors remain retryable.
      if (e.status >= 400 && e.status < 500 && ![408,429].includes(e.status)) model.pending = null;
      model.error = e.message || '검색 요청의 접수를 확인하지 못했어요. 같은 요청으로 다시 시도하세요.';
      return false;
    } finally {
      if (generation === epoch) { model.busy = ''; publish(); schedule(); }
    }
  }
  function schedule(delay = POLL_MS) {
    if (timer !== null || inFlight || !connected() || !active() || model.paused) return;
    if (polls >= MAX_POLLS) {
      model.paused = true; model.error = '검색이 오래 걸려 자동 조회를 멈췄어요. 서버 작업은 계속될 수 있어요. 같은 검색의 상태를 다시 확인하세요.';
      publish(); return;
    }
    timer = setTimeout(() => { timer = null; return poll(); },delay);
  }
  async function poll() {
    if (!connected() || !active() || inFlight || model.paused) return;
    const generation = epoch, id = model.job.discovery_id;
    inFlight = true; polls++;
    try {
      const data = await deps.post('/api/career-discovery',{action:'status',discovery_id:id});
      if (generation !== epoch || !connected() || model.job?.discovery_id !== id) return;
      if (data?.discovery_id !== id) throw new Error('조회한 검색 ID가 달라요. 같은 검색의 상태를 다시 확인하세요.');
      receive(data); failures = 0;
    } catch (e) {
      if (generation !== epoch || model.job?.discovery_id !== id) return;
      failures++; model.paused = failures >= MAX_FAILURES;
      model.error = `${e.message || '공고 검색 상태에 연결할 수 없어요.'} ${model.paused ? '자동 조회를 멈췄어요. 같은 검색의 상태를 다시 확인하세요.' : '잠시 후 다시 확인해요.'}`;
    } finally {
      if (generation === epoch) { inFlight = false; publish(); schedule(Math.min(POLL_MS * (failures + 1),6000)); }
    }
  }
  function resume() { stop(); polls = 0; failures = 0; model.paused = false; model.error = ''; publish(); return poll(); }
  function recommendationCard(job) {
    const rec = job.recommendation, card = node('article','job-card career-recommendation');
    const top = node('div','card-top'); top.append(node('span','company',job.company || '회사명 미확인'));
    const isSample = rec.verification === 'synthetic_demo';
    if (!isSample) top.append(node('span',`pill ${rec.availability === 'open' ? 'discovery-open' : 'discovery-unknown'}`,
      rec.availability === 'open' ? '공고 페이지 확인' : '모집 상태 확인 필요'));
    card.append(top,node('h3','',job.title || '공고명 미확인'));
    const eligibility = rec.eligibility, group = groupOf(job);
    card.append(node('span',`pill career-eligibility eligibility-${group}`,group === 'prior' ?
      (Object.hasOwn(fits,eligibility?.status) ? '이전 조건 검토 · 재확인 필요' : '경력·희망 조건 미검토') : fits[group]));
    const meta = node('div','job-meta'); meta.append(node('span','',job.location || '지역 미확인'),node('span','',`마감 · ${job.deadline || '미확인'}`)); card.append(meta);
    if (model.job && rec.discovery_id !== model.job.discovery_id) card.append(node('p','help','이전 검색에서 보관한 추천'));
    if (recommendationStale(rec)) card.append(node('p','career-discovery-stale','이전 키워드·경력·희망 조건 기준 추천이에요. 현재 저장본으로 다시 찾아보세요.'));
    card.append(node('p','career-recommendation-reason',bounded(rec.reason,2000) || '추천 이유가 제공되지 않았어요. 원본 공고를 직접 확인하세요.'));
    const fitReasons = explanations(eligibility?.reasons), unknowns = explanations(eligibility?.unknowns);
    if (fitReasons.length || unknowns.length) {
      const block = node('div','career-eligibility-reasons');
      if (fitReasons.length) { block.append(node('strong','',group === 'prior' ? '이전 조건 검토 근거' : '기본 조건 검토 근거')); const list = node('ul'); fitReasons.forEach(value => list.append(node('li','',value))); block.append(list); }
      if (unknowns.length) { block.append(node('strong','','아직 확인하지 못한 조건')); const list = node('ul'); unknowns.forEach(value => list.append(node('li','',value))); block.append(list); }
      card.append(block);
    }
    if (group === 'mismatch') card.append(node('p','help','희망 조건과 다른 부분이 있어요. 지원 전에 위 조건과 원본 공고를 먼저 확인하세요.'));
    const terms = node('ul','career-discovery-chips'); terms.setAttribute('aria-label','추천에 연결된 키워드');
    for (const term of strings(rec.matched_terms)) terms.append(node('li','',term));
    if (terms.children.length) card.append(terms);
    const cautions = strings(rec.cautions);
    if (cautions.length) {
      const box = node('div','career-discovery-cautions'); box.append(node('strong','','확인할 조건'));
      const list = node('ul'); cautions.forEach(value => list.append(node('li','',value))); box.append(list); card.append(box);
    }
    if (!isSample) card.append(node('p','help',`확인 시점 · ${typeof rec.checked_at === 'string' && rec.checked_at || '미확인'}`));
    const actions = node('div','button-row'), url = safeUrl(job.url);
    const saved = deps.openSavedApplication?.(job);
    if (saved) actions.append(saved);
    if (url) { const a = node('a','text-link','원본 공고'); a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; actions.append(a); }
    if (deps.writeJob) actions.append(button('지원서 작성 요청 복사',async () => {
      try { await deps.writeJob(job); } catch (e) { deps.notify?.(e.message || '요청문을 복사하지 못했어요.'); }
    },'button secondary small'));
    if (deps.hideJob) actions.append(button('숨기기',async event => {
      const control = event.currentTarget || event.target; control.disabled = true;
      try { await deps.hideJob(job); } catch (e) { deps.notify?.(e.message || '공고를 숨기지 못했어요.'); }
      finally { control.disabled = false; }
    },'button secondary small'));
    const reference = node('details','job-reference');
    reference.append(node('summary','','공고 ID'),node('p','help',`공고 ID · ${job.id}`));
    card.append(actions,reference); return card;
  }
  function render() {
    const job = model.job, keys = model.keywords;
    view.root.setAttribute('aria-busy',String(!!model.busy));
    view.start.disabled = isBusy() || !preferences.loaded || preferencesDirty() || !!preferences.pending || preferences.conflict || (!model.pending && !eligible());
    view.start.textContent = model.busy === 'start' ? '공고 찾기 요청 중…' : model.pending ? '같은 검색 요청 재시도' : '맞춤 공고 찾기';
    view.help.textContent = isBusy() ? searchStatus() : preferences.pending ? '추천 조건 저장 결과를 확인하지 못했어요. 같은 저장 요청을 재시도하세요.' : preferencesDirty() ? '경력·희망 조건에 저장하지 않은 변경이 있어요. 추천 조건을 먼저 저장하거나 변경을 취소하세요.' : !preferences.loaded ? '추천 조건을 먼저 불러와 주세요.' :
      preferences.conflict ? '추천 조건 저장본이 바뀌었어요. 초안을 확인하고 저장본을 불러오세요.' : keys.dirty ? '키워드에 저장하지 않은 변경이 있어요. 먼저 저장하세요.' : !keys.loaded ? '저장한 키워드를 확인하고 있어요.' :
      !keys.items.some(i => ['high','normal'].includes(i.priority)) ? '내 자료에서 우선·보통 키워드를 하나 이상 저장하세요.' : `저장한 키워드 버전 ${keys.revision}을 검색 조건으로 사용해요.`;
    view.status.textContent = model.busy === 'get' ? '이전 공고 검색을 확인하고 있어요.' : model.busy === 'start' ? '새 공고 검색 요청을 접수하고 있어요.' :
      model.pending ? '새 검색 요청의 접수를 확인하지 못했어요. 같은 요청으로 재시도할 수 있어요.' : !job ? '아직 키워드로 찾은 공고가 없어요.' :
      job.status === 'prepared' ? 'Codex에서 공고 찾기를 준비한 상태예요. 웹에서 새 검색을 시작할 수도 있어요.' :
      job.status === 'ready' ? `${job.stale ? '이전 검색 결과' : '공고 검색 완료'} · ${Number.isInteger(job.found_count) && job.found_count >= 0 ? job.found_count : 0}개를 찾았어요.` :
      job.status === 'error' ? '공고 검색을 완료하지 못했어요.' : model.paused ? '공고 검색 자동 조회를 멈췄어요. 서버 작업은 계속될 수 있어요.' :
      job.status === 'queued' ? 'Codex 공고 검색 대기 중이에요.' : 'Codex가 새 공고를 찾고 있어요. 몇 분 걸릴 수 있어요.';
    view.stage.textContent = typeof job?.stage === 'string' ? job.stage : '';
    view.error.textContent = model.error; view.error.hidden = !model.error;
    view.retry.hidden = !model.paused || !active(); view.retry.disabled = inFlight || !!model.busy;
    view.reload.hidden = model.loaded; view.reload.disabled = !!model.busy;
    view.stale.hidden = !job?.stale && !criteriaChanged() && !(job && keys.loaded && job.keyword_revision !== keys.revision);
    view.stale.textContent = active() ? '추천 조건이 바뀌었어요. 진행 중인 검색 확인이 끝나면 최신 저장본으로 이어서 찾아요.' : '현재 저장본과 다른 키워드·경력·희망 조건 기준의 검색이에요. 현재 조건으로 다시 찾아보세요.';
    renderPreferences();
    view.criteria.textContent = job?.criteria ? `이번 검색 기준 · ${criteriaSummary(job.criteria)}` : '';
    const counts = job?.fit_counts;
    view.fitCounts.textContent = counts && ['match','check','mismatch'].every(key => Number.isInteger(counts[key]) && counts[key] >= 0) ?
      `이번 검색 · 기본 조건 일치 ${counts.match}개 · 확인 필요 ${counts.check}개 · 조건이 다른 공고 ${counts.mismatch}개` : '';
    view.notes.hidden = !strings(job?.notes).length;
    const notesKey = JSON.stringify(job?.notes);
    if (view.notesKey !== notesKey) { view.notesKey = notesKey; view.notesList.replaceChildren(...strings(job?.notes).map(value => node('li','',value))); }
    const keywordKey = JSON.stringify(job?.keywords);
    if (view.keywordKey !== keywordKey) {
      view.keywordKey = keywordKey;
      view.used.replaceChildren(...(Array.isArray(job?.keywords) ? job.keywords : []).filter(i => typeof i?.term === 'string' && ['high','normal'].includes(i.priority)).map(i => node('li','',`${i.term}${i.priority === 'high' ? ' · 우선' : ''}`)));
    }
    const jobs = model.jobs.filter(j => j?.recommendation && typeof j.recommendation === 'object');
    const hasKeywords = keys.items.some(i => ['high','normal'].includes(i.priority));
    const needsConditions = preferences.loaded && (!preferences.saved.confirmed || preferencesDirty() || preferences.pending || preferences.conflict);
    const needsKeywords = preferences.loaded && !needsConditions && keys.loaded && (!hasKeywords || keys.dirty || keys.conflict);
    const needsSetup = !!(needsConditions || needsKeywords) && !active() && !model.pending;
    view.root.setAttribute('data-setup',String(needsSetup));
    view.conditions.hidden = !needsConditions || !needsSetup;
    if (deps.openPreferences && !needsConditions && !view.preferencesDetails.hidden) {
      const hadFocus = view.preferencesDetails.contains(document.activeElement);
      view.preferencesDetails.open = false;
      view.preferencesDetails.hidden = true;
      if (hadFocus) requestAnimationFrame(() => (needsKeywords ? view.keywordSetup : view.start).focus());
    }
    view.keywordSetup.hidden = !needsKeywords || !needsSetup;
    view.retryConditions.hidden = preferences.loaded || !preferences.error;
    view.start.hidden = needsSetup || !preferences.loaded;
    view.setupMessage.hidden = !needsSetup;
    view.setupMessage.textContent = needsConditions
      ? '경력, 희망 직무, 지역을 한 번 확인하면 맞춤 공고를 볼 수 있어요.'
      : hasKeywords ? '변경한 키워드를 저장하면 최신 기준으로 공고를 찾을 수 있어요.'
      : '공고를 찾을 때 사용할 직무나 기술 키워드를 먼저 골라 주세요.';
    view.keywordLink.hidden = needsKeywords && needsSetup;
    view.editConditions.hidden = !preferences.loaded || needsConditions && needsSetup;
    if (!preferences.loaded && preferences.error) {
      view.help.hidden = false;
      view.help.textContent = preferences.error;
    }
    if (preferences.loaded || !preferences.error) view.help.hidden = !isBusy() && !preferencesDirty() && !preferences.pending && !preferences.conflict && !keys.dirty;
    view.status.hidden = !job && !model.busy && !model.pending;
    view.heading.hidden = jobs.length === 0;
    if (needsSetup) view.status.hidden = true;
    if (!isBusy() && !needsSetup && !model.pending) view.start.textContent =
      deps.sampleMode?.() ? (jobs.length ? '샘플 추천 다시 보기' : '샘플 추천 보기') : (jobs.length ? '맞춤 공고 다시 찾기' : '맞춤 공고 찾기');
    const linkedApplications = jobs.map(item => deps.savedApplicationId?.(item));
    const cardsKey = JSON.stringify([jobs,linkedApplications,keys.loaded ? keys.revision : null,job?.discovery_id,job?.stale,job?.criteria_signature,preferences.saved?.signature]);
    view.count.textContent = String(jobs.length);
    if (view.cardsKey !== cardsKey) {
      view.cardsKey = cardsKey;
      for (const [group,section] of view.groups) {
        const entries = jobs.filter(item => groupOf(item) === group);
        section.root.hidden = !entries.length;
        section.title.textContent = `${section.label} (${entries.length})`;
        section.cards.replaceChildren(...entries.map(recommendationCard));
      }
    }
    view.empty.hidden = !!jobs.length && !(job?.status === 'ready' && job.found_count === 0);
    view.empty.textContent = job?.status === 'ready' && job.found_count === 0 ? `이번 검색에서 확인한 새 공고가 없어요. ${jobs.length ? '이전 검색의 추천은 아래에 남아 있어요.' : '키워드를 조정하거나 관심 공고를 직접 보관할 수 있어요.'}` :
      job?.status === 'ready' ? '찾은 공고 목록을 확인하고 있어요. 보이지 않으면 공고 목록을 다시 불러오세요.' : '공고를 찾으면 추천 이유와 연결된 키워드를 여기에 표시해요.';
    view.empty.hidden = view.empty.hidden || needsSetup;
    if (!job && !jobs.length && !needsSetup) view.empty.textContent = deps.sampleMode?.() ? '가상 공고에서 추천 이유와 조건 확인 방법을 둘러볼 수 있어요.' : '저장한 조건과 키워드로 맞춤 공고를 찾아보세요.';
    if (job?.status === 'ready' && job.found_count > 0 && jobs.length && !model.busy && !model.pending) view.status.hidden = true;
    if (deps.sampleMode?.() && job?.status === 'ready') view.status.textContent = `가상 공고 ${job.found_count}개`;
    view.refresh.hidden = job?.status !== 'ready';
    for (const item of [view.criteria,view.fitCounts,view.used,view.stage]) item.hidden = !job || (!item.textContent && !item.childElementCount);
    view.searchInfo.hidden = !job && !active();
  }
  function renderPreferences() {
    const form = view.preferences;
    form.summary.textContent = preferences.loaded ? `추천 조건 · ${criteriaSummary(preferences.saved)}` : preferences.busy === 'load' ? '추천 조건을 불러오고 있어요.' : '추천 조건을 불러오지 못했어요.';
    form.source.textContent = preferences.saved ? `저장본 경력 출처 · ${preferences.saved.career_source}` : '경력 미확인을 신입이나 0개월로 간주하지 않아요.';
    form.missing.textContent = preferences.saved?.missing.length ? `미확인 · ${preferences.saved.missing.map(value => bounded(value,120)).join(' · ')}` : '';
    renderPreferenceFields(form,preferences);
    form.save.disabled = !preferences.loaded || (!preferencesDirty() && !preferences.pending && preferences.saved.confirmed) || !!preferences.busy || preferences.conflict || model.busy === 'start';
    form.save.textContent = preferences.busy === 'save' ? '추천 조건 저장 중…' : '추천 조건 저장';
    form.cancel.hidden = !preferencesDirty();
    form.cancel.disabled = !!preferences.busy || !!(preferences.pending && !preferences.conflict);
    form.reload.hidden = preferences.loaded && !preferences.conflict;
    form.reload.disabled = !!preferences.busy;
    form.reload.textContent = preferences.loaded ? '현재 조건 초안 대신 저장본 불러오기' : '추천 조건 다시 불러오기';
    form.error.textContent = preferences.error; form.error.hidden = !preferences.error;
    form.conflict.hidden = !preferences.conflict;
    form.status.textContent = preferences.busy === 'save' ? '추천 조건을 저장하고 있어요.' : preferences.pending && !preferences.conflict ? '저장 결과를 확인하지 못했어요. 입력을 유지하며 같은 요청으로 다시 저장하세요.' : preferencesDirty() ? '저장하지 않은 조건 변경이 있어요. 검색 전에 저장하거나 변경을 취소하세요.' : preferences.message;
  }
  function preferenceForm() {
    const container = node('div','career-discovery-preferences'), summary = node('p','career-preferences-summary');
    const details = node('details','career-preferences-editor'); details.append(node('summary','','추천 조건 확인·수정'));
    const form = node('form','career-preferences-form');
    const {grid,fields,duration} = preferenceFields(preferences,publish);
    const source = node('p','help'), missing = node('p','help');
    const status = node('p','help'); status.setAttribute('role','status');
    const error = node('p','career-keywords-error'); error.id = 'career-preferences-error'; error.setAttribute('role','alert'); form.setAttribute('aria-describedby',error.id);
    const conflict = node('p','career-keywords-error','다른 화면에서 추천 조건이 바뀌었어요. 초안은 유지돼요. 저장본 불러오기를 누르면 현재 조건 초안이 교체돼요.');
    const save = node('button','button secondary','추천 조건 저장'); save.type = 'submit';
    const reload = button('추천 조건 다시 불러오기',loadPreferences);
    const cancel = button('변경 취소',() => cancelPreferences(preferences,publish));
    const actions = node('div','career-keywords-actions'); actions.append(save,cancel,reload);
    form.addEventListener('submit',event => {event.preventDefault(); return savePreferences();});
    form.append(grid,node('p','help','미정인 조건은 비워 두고 나중에 수정할 수 있어요. 저장한 변경은 다음 검색 또는 진행 중인 검색에 이어서 반영해요.'),source,missing,status,error,conflict,actions);
    details.append(form); container.append(summary,details);
    return {container,summary,details,fields,duration,source,missing,status,error,conflict,save,cancel,reload};
  }
  function mountSetup(host, options = {}) {
    if (setups.has(host)) return setups.get(host).controller;
    const state = setupSession?.state || {loaded:false,busy:'',saved:null,draft:null,error:'',conflict:false,pending:null,message:''};
    let disposed = false, continuation = setupSession?.continuation || null;
    setupSession = null;
    const live = () => !disposed && host.isConnected;
    const root = node('section','career-discovery-preferences career-discovery-setup');
    const form = node('form','career-preferences-form');
    const controls = preferenceFields(state,renderSetup);
    const summary = node('p','career-preferences-summary'), status = node('p','help'), error = node('p','career-keywords-error');
    status.setAttribute('role','status'); error.setAttribute('role','alert');
    error.id = `career-setup-error-${formSequence}`; form.setAttribute('aria-describedby',error.id);
    const conflict = node('p','career-keywords-error','다른 화면에서 조건이 바뀌었어요. 초안은 유지돼요. 저장본을 불러와 확인해 주세요.');
    const save = node('button','button','이 조건으로 추천받기'); save.type = 'submit';
    const reload = button('추천 조건 다시 불러오기',loadSetup);
    const cancel = button('변경 취소',() => cancelPreferences(state,renderSetup));
    const actions = node('div','career-keywords-actions'); actions.append(save,cancel,reload);
    form.addEventListener('submit',event => {event.preventDefault(); return saveSetup();});
    form.append(controls.grid,node('p','help','미정인 조건은 비워 두고 나중에 수정할 수 있어요.'),status,error,conflict,actions);
    root.append(node('h3','','맞춤 공고를 위한 조건 확인'),summary,form); host.replaceChildren(root);
    function renderSetup() {
      if (!live()) return;
      renderPreferenceFields(controls,state);
      root.setAttribute('aria-busy',String(!!state.busy));
      summary.textContent = !state.loaded ? '추천 조건을 불러와 확인해 주세요.' : state.saved.confirmed ? '저장한 조건을 확인해 주세요.' : '자료에서 제안한 조건이에요. 확인 후 추천받기를 눌러 주세요.';
      save.disabled = !state.loaded || !!state.busy || state.conflict;
      save.textContent = state.busy === 'save' ? '추천 조건 저장 중…' : continuation && !preferencesDirty(state) ? '저장한 조건으로 계속하기' : '이 조건으로 추천받기';
      reload.disabled = !!state.busy;
      reload.textContent = state.loaded ? '현재 조건 초안 대신 저장본 불러오기' : '추천 조건 다시 불러오기';
      cancel.hidden = !preferencesDirty(state);
      cancel.disabled = !!state.busy || !!(state.pending && !state.conflict);
      conflict.hidden = !state.conflict;
      error.textContent = state.error; error.hidden = !state.error;
      status.textContent = state.busy === 'load' ? '추천 조건을 불러오고 있어요.' : state.busy === 'save' ? '추천 조건을 저장하고 있어요.' :
        state.pending && !state.conflict ? '저장 결과를 확인하지 못했어요. 같은 요청으로 다시 저장할 수 있어요.' : state.message;
    }
    async function loadSetup() {
      if (!live() || state.busy) return;
      const baseline = state.saved;
      state.busy = 'load'; state.error = ''; state.message = ''; renderSetup();
      try {
        let data = preferenceSnapshot(await options.post('/api/career-discovery',{action:'preferences'}));
        if (!live()) return;
        const latest = state.remote || state.saved;
        if (latest && (latest.revision > data.revision || latest !== baseline && latest.revision === data.revision)) data = latest;
        state.saved = data; state.draft = draftFrom(data); state.loaded = true;
        state.conflict = false; state.pending = null; state.remote = null; continuation = null;
      } catch (e) { if (live()) state.error = e.message || '조건을 불러오지 못했어요. 입력은 유지돼요.'; }
      finally { if (live()) { state.busy = ''; renderSetup(); } }
    }
    async function continueSaved() {
      state.finishing = true; renderSetup();
      try {
        await options.onSaved?.(continuation);
        if (live()) { continuation = null; state.message = '추천 조건을 저장했어요.'; }
      } catch (e) {
        if (live()) state.error = `조건은 저장됐어요. 화면을 갱신하지 못했어요. 다시 눌러 이어가세요. ${e.message || ''}`;
      } finally { if (live()) { state.finishing = false; renderSetup(); } }
    }
    async function saveSetup() {
      if (!live() || !state.loaded || state.busy || state.conflict) return;
      if (!state.pending && continuation && !preferencesDirty(state)) {
        state.busy = 'save'; state.error = ''; renderSetup();
        await continueSaved();
        if (live()) { state.busy = ''; renderSetup(); }
        return;
      }
      try {
        state.pending ||= {draftKey:JSON.stringify(state.draft),payload:{action:'save_preferences',request_id:crypto.randomUUID(),revision:state.saved.revision,...preferencePayload(state.draft)}};
      } catch (e) { state.error = e.message; renderSetup(); return; }
      const request = state.pending;
      state.busy = 'save'; state.error = ''; state.message = ''; renderSetup();
      try {
        const raw = await options.post('/api/career-discovery',request.payload);
        if (!live()) return;
        acknowledgePreferences(state,preferenceSnapshot(raw),request.draftKey);
        continuation = raw;
        state.message = preferencesDirty(state) ? '조건을 저장했어요. 저장 중 추가한 변경도 확인 후 저장해 주세요.' : '추천 조건을 저장했어요.';
        if (!preferencesDirty(state) && !state.conflict) await continueSaved();
      } catch (e) {
        if (!live()) return;
        state.error = e.message || '저장 결과를 확인하지 못했어요. 입력을 유지하며 같은 요청으로 다시 저장할 수 있어요.';
        if (e.status === 409) state.conflict = true;
        else if (e.status >= 400 && e.status < 500 && ![408,429].includes(e.status)) state.pending = null;
      } finally { if (live()) { state.busy = ''; renderSetup(); } }
    }
    const controller = {update(serverState = {}) {
      if (!live() || !serverState.discovery_preferences) return;
      const baseline = state.saved;
      try {
        observePreferences(state,serverState.discovery_preferences);
        if (state.saved !== baseline) continuation = null;
      }
      catch (e) { state.error = e.message; }
      renderSetup();
    },unmount() {
      if (disposed) return;
      // Copy the session draft and request before detaching. Late responses belong
      // to this controller and cannot acknowledge the next controller's retry.
      setupSession = JSON.parse(JSON.stringify({state:{...state,busy:'',finishing:false},continuation}));
      disposed = true; setups.delete(host); host.replaceChildren();
    }};
    setups.set(host,{controller,state}); renderSetup(); if (!state.loaded) loadSetup();
    return controller;
  }
  function keywordLink(label, className) {
    const link = node('a',className,label);
    link.href = '#jobs?view=keywords';
    return link;
  }
  function mount(host, options = {}) {
    if (view?.host === host && host.isConnected) return view.controller;
    if (view) view.controller.unmount();
    deps = options;
    const root = node('section','career-discovery'); root.setAttribute('aria-labelledby','career-discovery-title');
    const title = node('h2','','내 조건으로 공고 찾기'); title.id = 'career-discovery-title';
    const actions = node('div','career-keywords-actions jobs-view-actions'), startButton = button('맞춤 공고 찾기',() => start(),'button jobs-discovery-start');
    const toggleConditions = () => {
      const details = view.preferencesDetails;
      details.open = !details.open;
      details.hidden = !details.open;
      conditionsButton.setAttribute('aria-expanded',String(details.open));
      if (details.open) details.querySelector?.('select')?.focus();
    };
    const conditionsButton = button('추천 조건 확인',toggleConditions,'button');
    conditionsButton.setAttribute('aria-controls','jobs-view-conditions');
    conditionsButton.setAttribute('aria-expanded','false');
    const keywordSetup = keywordLink('추천 키워드 고르기','button');
    keywordSetup.id = 'job-keywords-setup';
    const setupMessage = node('p','jobs-view-setup-message');
    const retryConditions = button('추천 조건 다시 시도',loadPreferences,'button');
    actions.append(startButton,conditionsButton,keywordSetup,retryConditions);
    const help = node('p','help'), status = node('p','career-discovery-status'); status.setAttribute('role','status');
    const preferenceEditor = preferenceForm();
    const editConditions = button('조건 수정',options.openPreferences || toggleConditions,'link-button');
    const editKeywords = keywordLink('키워드 수정','text-link');
    editKeywords.id = 'job-keywords-entry';
    preferenceEditor.details.id = 'jobs-view-conditions';
    preferenceEditor.details.hidden = true;
    preferenceEditor.details.addEventListener('toggle', () => {
      conditionsButton.setAttribute('aria-expanded',String(preferenceEditor.details.open));
    });
    const settingsActions = node('div','jobs-view-settings-actions');
    settingsActions.append(editConditions,editKeywords);
    preferenceEditor.container.append(settingsActions);
    const stage = node('p','help'), used = node('ul','career-discovery-chips'); used.setAttribute('aria-label','이번 검색의 키워드');
    const criteria = node('p','help'), fitCounts = node('p','help');
    const stale = node('p','career-discovery-stale','현재 저장본과 다른 키워드·경력·희망 조건 기준의 검색이에요. 현재 조건으로 다시 찾아보세요.');
    const error = node('p','career-keywords-error'); error.setAttribute('role','alert');
    const retry = button('같은 검색 상태 다시 확인',resume), reload = button('이전 검색 다시 불러오기',load);
    const notes = node('details','career-keywords-analysis'), notesList = node('ul'); notes.append(node('summary','','검색 범위·확인할 점'),notesList);
    const heading = node('h2','career-discovery-heading','추천 결과 '), count = node('span','muted','0'); heading.append(count);
    const empty = node('p','help'), groups = new Map();
    for (const [group,label] of [['match','기본 조건 일치'],['check','조건 확인 필요'],['mismatch','조건이 다른 공고'],['prior','이전 추천 · 조건 재확인 필요']]) {
      const collapsed = ['mismatch','prior'].includes(group), section = node(collapsed ? 'details' : 'section',`career-discovery-group group-${group}`);
      const title = node(collapsed ? 'summary' : 'h3','',label), cards = node('div','jobs-grid career-discovery-jobs');
      section.append(title,cards); groups.set(group,{root:section,title,cards,label});
    }
    const refresh = button('공고 목록 다시 불러오기',refreshJobs,'button secondary small');
    const header = node('div','jobs-view-recommendation-header');
    header.append(title,actions);
    const panel = node('div','jobs-view-recommendation-panel');
    panel.append(header,setupMessage,preferenceEditor.container,status,help,stage,empty,stale,error,retry,reload);
    const searchInfo = node('details','career-discovery-explanation');
    searchInfo.append(node('summary','','이번 검색에 사용한 조건'),criteria,used,fitCounts,notes,refresh);
    const explanation = node('details','career-discovery-explanation');
    explanation.append(node('summary','','검색 범위와 개인정보 안내'),
      node('p','help','검색은 기존 Codex 로그인과 사용량을 사용해요. 검색에는 키워드와 필요한 최소 경력·희망 직무·지역 조건을 사용하며, 이력서 전문이나 이름은 보내지 않아요.'),
      node('p','help','추천은 기본 조건을 검토한 결과예요. 지원 전에 원본 공고에서 지원 조건과 마감일을 확인하세요.'));
    root.append(panel,heading,...[...groups.values()].map(group => group.root),searchInfo,explanation);
    host.replaceChildren(root);
    view = {host,root,start:startButton,help,status,stage,criteria,fitCounts,used,stale,error,retry,reload,notes,notesList,count,groups,empty,refresh,heading,searchInfo,setupMessage,conditions:conditionsButton,keywordSetup,keywordLink:editKeywords,editConditions,retryConditions,preferences:preferenceEditor,preferencesDetails:preferenceEditor.details};
    const current = view;
    const controller = {update(state) {
      model.jobs = Array.isArray(state.jobs) ? state.jobs : [];
      if (state.discovery_preferences) {
        try { observePreferences(preferences,state.discovery_preferences); }
        catch (e) { preferences.error = e.message; }
      }
      const pipeline = state.material_pipeline;
      const token = pipeline?.discovery_id ? `${pipeline.discovery_id}:${pipeline.status}` : '';
      if (token && token !== model.pipelineToken && !model.busy) {
        model.pipelineToken = token;
        // Observe a server-started search once. Never start another search or
        // reload the user's preferences form while it is being edited.
        load();
      }
      publish();
    }, unmount() {
      if (view !== current) return;
      unsubscribeKeywords?.(); unsubscribeKeywords = null; stop(); preferenceEpoch++; preferences.busy = ''; model.busy = ''; host.replaceChildren(); view = null;
    }};
    view.controller = controller;
    unsubscribeKeywords = options.subscribeKeywords?.(keywords => { model.keywords = keywords; publish(); });
    publish(); if (!preferences.loaded) loadPreferences(); if (!model.loaded) load(); else schedule();
    return controller;
  }
  window.addEventListener?.('beforeunload',event => {
    if (preferencesDirty() || preferences.pending || preferences.busy === 'save' ||
      setupSession && (preferencesDirty(setupSession.state) || setupSession.state.pending) ||
      [...setups.values()].some(({state}) => preferencesDirty(state) || state.pending || state.busy === 'save')) { event.preventDefault(); event.returnValue = ''; }
  });
  window.CareerDiscovery = {mount,mountSetup,start,subscribe,isBusy,searchStatus};
})();
