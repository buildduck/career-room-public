'use strict';
(() => {
  // Both entry points share a page-local draft. State polling never owns it.
  const views = new Set(), mounted = new WeakMap(), listeners = new Set();
  let discoverySubscription;
  const priorities = {high:'우선', normal:'보통', excluded:'제외'};
  const categories = {strength:'강점', role:'직무 제안', skill:'기술·분야'};
  const POLL_MS = 1500, MAX_POLLS = 1200, MAX_FAILURES = 3;
  const model = {loaded:false, busy:'', revision:0, items:[], saved:[], candidates:new Map(),
    hasResult:false, stats:null, note:'', aliases:new Map(), error:'', conflict:false, pending:null, manual:'', manualError:'',
    analysis:null, analysisRequest:null, analysisError:'', paused:false, needsResult:false, restoreOnly:false, evidenceAnalysisId:null,
    automatic:new Set(), touched:new Set(), dismissed:new Set()};
  let serial = 0, transport;
  let pollTimer = null, pollEpoch = 0, pollInFlight = false, pollCount = 0, pollFailures = 0;
  let sourceEpoch = 0, evidenceVersion = 0, evidenceCheck = null, evidenceCheckPending = false, pipelineError = '';
  const sourceSignatures = new Map();
  const fold = term => term.normalize('NFKC').trim().replace(/\s+/gu, ' ').toLowerCase().replace(/ß/gu, 'ss').replace(/ς/gu, 'σ');
  const key = term => { const normalized = fold(term); return fold(model.aliases.get(normalized) || normalized); };
  const signature = items => JSON.stringify(items.map(i => [key(i.term), i.priority]).sort((a,b) => a[0].localeCompare(b[0])));
  const dirty = () => signature(model.items) !== signature(model.saved);
  const savedState = () => ({loaded:model.loaded, revision:model.revision, items:model.saved.map(item => ({...item})),
    dirty:dirty() || !!model.manual.trim(), busy:!!model.busy || analysisActive(), conflict:model.conflict,
    error:model.analysisError || model.error, analysisStatus:model.analysis?.status || ''});
  function subscribe(listener) { listeners.add(listener); listener(savedState()); return () => listeners.delete(listener); }
  const node = (tag, cls, value) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (value != null) n.textContent = String(value);
    return n;
  };
  const button = (label, fn, cls = 'button secondary') => {
    const b = node('button', cls, label); b.type = 'button'; b.addEventListener('click', fn); return b;
  };
  function snapshot(data) {
    if (!Number.isInteger(data?.revision) || data.revision < 0 || !Array.isArray(data.items) ||
      data.items.some(i => typeof i?.term !== 'string' || !i.term.trim() || !Object.hasOwn(priorities, i.priority))) {
      throw new Error('키워드 저장 결과를 확인하지 못했어요. 초안은 유지돼요.');
    }
    return data.items.map(i => ({term:i.term, priority:i.priority}));
  }
  function announce(message) { transport.notify?.(message); }
  function connectedViews() {
    for (const view of views) if (!view.host.isConnected) views.delete(view);
    return views.size > 0;
  }
  const analysisActive = () => !!model.analysis?.analysis_id &&
    (['queued','running'].includes(model.analysis.status) || model.needsResult);
  function clearEvidence() {
    const changed = model.hasResult || model.candidates.size > 0;
    model.candidates.clear(); model.hasResult = false; model.stats = null; model.note = '';
    model.evidenceAnalysisId = null; evidenceVersion++; evidenceCheckPending = false;
    if (model.analysis && Array.isArray(model.analysis.candidates)) {
      const {candidates, ...analysis} = model.analysis; model.analysis = analysis;
    }
    return changed;
  }
  function revalidateEvidence() {
    if (!model.evidenceAnalysisId || !model.candidates.size || !transport) return;
    if (!connectedViews()) { evidenceCheckPending = true; return; }
    if (evidenceCheck) { evidenceCheckPending = true; return; }
    evidenceCheckPending = false;
    const id = model.evidenceAnalysisId, version = evidenceVersion, epoch = sourceEpoch;
    evidenceCheck = (async () => {
      try {
        const data = await transport.post('/api/career-keywords', {action:'analysis', analysis_id:id});
        if (!connectedViews()) { evidenceCheckPending = true; return; }
        if (version !== evidenceVersion || epoch !== sourceEpoch || data?.analysis_id !== id) return;
        // Check the analysis that supplied the displayed quotes, not a newer failed job.
        if (data.status === 'error' && clearEvidence()) publish();
      } catch (_) { /* A connection failure does not revoke previously valid evidence. */ }
    })().finally(() => {
      evidenceCheck = null;
      if (evidenceCheckPending && connectedViews()) revalidateEvidence();
    });
  }
  function observeSources(state) {
    // These values stay in memory. Reuse state metadata; never fetch raw documents on a render.
    const parts = [];
    const ordered = rows => rows.sort((a,b) => String(a[0]).localeCompare(String(b[0])));
    if (Array.isArray(state?.materials?.documents)) parts.push(['documents', ordered(state.materials.documents.map(d =>
      [d.id,d.scope,d.status,d.sha256,d.supersedes,d.length,d.doc_type,d.source?.sha256]))]);
    if (Array.isArray(state?.memories)) parts.push(['memories', ordered(state.memories.map(m =>
      [m.id,m.scope,m.status,m.supersedes,m.superseded_by,m.purpose,m.origin,m.content,m.updated_at,
        m.source_document_id,m.source_sha256,m.source_text_sha256]))]);
    if (state?.profile) parts.push(['profile', [state.profile.role,state.profile.preferences,state.profile.resume]]);
    let initialized = false, changed = false;
    for (const [name, value] of parts) {
      const next = JSON.stringify(value);
      if (!sourceSignatures.has(name)) initialized = true;
      else if (sourceSignatures.get(name) !== next) changed = true;
      sourceSignatures.set(name, next);
    }
    if (initialized || changed) sourceEpoch++;
    if (changed) {
      if (clearEvidence()) publish();
    } else if (initialized) revalidateEvidence();
    const pipeline = state?.material_pipeline;
    if (pipeline) {
      const error = pipeline.status === 'error' && pipeline.phase === 'keywords' ?
        JSON.stringify([pipeline.generation,pipeline.analysis_id,pipeline.error]) : '';
      if (error && error !== pipelineError) revalidateEvidence();
      pipelineError = error;
    }
  }
  function stopPolling() {
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = null; pollEpoch++; pollInFlight = false;
  }
  function publish(cards = true) {
    for (const view of views) {
      if (!view.host.isConnected) { views.delete(view); continue; }
      render(view, cards);
    }
    if (!views.size) stopPolling();
    for (const listener of listeners) listener(savedState());
  }
  async function run(kind, task) {
    if (model.busy) return;
    model.busy = kind; model.error = ''; publish(kind === 'load');
    try { await task(); }
    catch (e) {
      model.error = e.message || '연결을 확인한 뒤 다시 시도해 주세요. 초안은 유지돼요.';
      if (e.status === 409) model.conflict = true;
    } finally { model.busy = ''; publish(); }
  }
  async function load(replaceDraft = false) {
    await run('load', async () => {
      const epoch = sourceEpoch;
      const data = await transport.post('/api/career-keywords', {action:'get'});
      const items = snapshot(data);
      stopPolling(); pollCount = 0; pollFailures = 0;
      model.aliases = new Map(Object.entries(data.aliases || {}).filter(([,term]) => typeof term === 'string').map(([alias,term]) => [fold(alias),term]));
      model.dismissed = new Set((data.dismissed_terms || []).map(key));
      model.revision = data.revision; model.saved = items; model.items = items.map(i => ({...i}));
      model.loaded = true; model.conflict = false; model.pending = null;
      clearEvidence();
      model.automatic.clear(); model.touched.clear();
      model.manual = ''; model.manualError = '';
      model.analysis = null; model.analysisRequest = null; model.analysisError = ''; model.paused = false; model.needsResult = false;
      const last = data.last_analysis;
      if (epoch === sourceEpoch && Array.isArray(data.candidates)) applyCandidates(data, false);
      if (last) {
        if (epoch === sourceEpoch && last.status === 'ready' && Array.isArray(last.candidates)) {
          applyCandidates({...last, revision:data.revision, items:data.items}, !replaceDraft);
          model.analysis = last;
        } else {
          model.restoreOnly = replaceDraft && last.status === 'ready';
          receiveAnalysis(last, true, epoch);
        }
      }
    });
    schedulePoll();
  }
  function applyCandidates(data, merge = true) {
    const saved = snapshot(data);
    if (!Array.isArray(data.candidates)) throw new Error('Codex 분석 제안을 읽지 못했어요. 초안은 유지돼요.');
    // A result from before a successful local save cannot move its revision back.
    if (merge && data.revision > model.revision) {
      if (!dirty() && !model.pending) {
        model.revision = data.revision; model.saved = saved; model.items = saved.map(i => ({...i}));
      } else model.conflict = true;
    }
    if (merge) {
      const savedTerms = new Set([...model.saved,...saved].map(i => key(i.term)));
      // Replace only unchosen suggestions; preserve every explicit user choice.
      model.items = model.items.filter(item => {
        const termKey = key(item.term);
        if (model.automatic.has(termKey) && !savedTerms.has(termKey) && !model.touched.has(termKey)) {
          model.automatic.delete(termKey); return false;
        }
        return true;
      });
    }
    const current = new Map(model.items.map(i => [key(i.term), i]));
    const savedByTerm = new Map(saved.map(i => [key(i.term), i]));
    const candidates = new Map(), dismissed = new Set((data.dismissed_terms || []).map(key));
    for (const candidate of data.candidates) {
      if (typeof candidate?.term !== 'string' || !candidate.term.trim() || Array.from(candidate.term).length > 50) continue;
      const termKey = key(candidate.term);
      candidates.set(termKey, candidate);
      // Existing priorities, including exclusions and edits made in flight, win.
      if (merge && !current.has(termKey) && !model.dismissed.has(termKey) && !dismissed.has(termKey)) {
        const item = {term:candidate.term, priority:savedByTerm.get(termKey)?.priority || 'normal'};
        model.items.push(item); current.set(termKey, item); model.automatic.add(termKey);
      }
    }
    model.candidates = candidates; model.hasResult = true;
    model.evidenceAnalysisId = typeof data.analysis_id === 'string' ? data.analysis_id : null; evidenceVersion++;
    model.stats = data.stats || null; model.note = typeof data.note === 'string' ? data.note : '';
  }
  function receiveAnalysis(data, restoring = false, epoch = sourceEpoch) {
    if (!data || typeof data.analysis_id !== 'string' || !data.analysis_id || !['prepared','queued','running','ready','error'].includes(data.status)) {
      throw new Error('Codex 분석 상태를 읽지 못했어요. 초안은 유지돼요.');
    }
    if (data.status === 'ready' && epoch !== sourceEpoch) {
      // A response started before a material change needs one fresh status read.
      const {candidates, ...analysis} = data;
      model.analysis = analysis; model.needsResult = true; model.analysisError = ''; return;
    }
    if (data.status === 'ready') {
      if (restoring && !Array.isArray(data.candidates)) model.needsResult = true;
      else {
        applyCandidates(data, !model.restoreOnly);
        model.needsResult = false; model.restoreOnly = false; model.analysisRequest = null;
        if (!restoring) announce(model.candidates.size ? 'Codex 분석 제안이 준비됐어요. 이유와 근거를 검토하고 키워드를 저장해 주세요.' : 'Codex 분석이 끝났지만 제안이 없어요. 자료를 확인하거나 직접 추가하세요.');
      }
    } else model.needsResult = false;
    model.analysis = data;
    model.analysisError = data.status === 'error' ? (typeof data.error === 'string' && data.error || 'Codex 분석을 완료하지 못했어요. 연결 상태를 확인하고 다시 분석해 주세요.') : '';
    if (['prepared','error'].includes(data.status)) model.analysisRequest = null;
    // The server can revoke evidence after its material scope has changed.
    if (data.status === 'error' && Array.isArray(data.candidates) && !data.candidates.length) {
      clearEvidence();
    } else if (data.status === 'error') revalidateEvidence();
  }
  function schedulePoll(delay = POLL_MS) {
    if (pollTimer !== null || pollInFlight || !analysisActive() || model.paused || !connectedViews()) return;
    if (pollCount >= MAX_POLLS) {
      model.paused = true;
      model.analysisError = '분석이 오래 걸려 자동 조회를 멈췄어요. 서버의 분석은 계속될 수 있어요. 상태를 다시 확인해 주세요.';
      publish(false); return;
    }
    pollTimer = setTimeout(() => { pollTimer = null; return pollAnalysis(); }, delay);
  }
  async function pollAnalysis() {
    if (!analysisActive() || model.paused || !connectedViews() || pollInFlight) return;
    if (model.busy === 'load') { schedulePoll(); return; }
    const epoch = pollEpoch, sources = sourceEpoch, id = model.analysis.analysis_id;
    pollInFlight = true; pollCount++;
    let cards = false;
    try {
      const data = await transport.post('/api/career-keywords', {action:'analysis', analysis_id:id});
      if (epoch !== pollEpoch) return;
      if (data?.analysis_id !== id) throw new Error('요청한 Codex 분석과 조회 결과가 달라요. 상태를 다시 확인해 주세요.');
      receiveAnalysis(data, false, sources); pollFailures = 0; cards = data.status === 'ready' || (data.status === 'error' && Array.isArray(data.candidates) && !data.candidates.length);
    } catch (e) {
      if (epoch !== pollEpoch) return;
      pollFailures++;
      model.paused = pollFailures >= MAX_FAILURES;
      model.analysisError = `${e.message || '분석 상태에 연결할 수 없어요.'} ${model.paused ? '자동 조회를 멈췄어요. 상태를 다시 확인해 주세요.' : '잠시 후 상태를 다시 확인해요.'}`;
    } finally {
      if (epoch === pollEpoch) { pollInFlight = false; publish(cards); schedulePoll(Math.min(POLL_MS * (pollFailures + 1),6000)); }
    }
  }
  function resumeAnalysis() {
    stopPolling(); pollCount = 0; pollFailures = 0; model.paused = false; model.analysisError = '';
    publish(false); return pollAnalysis();
  }
  async function analyze() {
    if (!model.loaded || analysisActive()) return;
    await run('analyze', async () => {
      // An ambiguous start failure retries the same request instead of starting twice.
      model.analysisRequest ||= crypto.randomUUID();
      const epoch = sourceEpoch;
      const data = await transport.post('/api/career-keywords', {action:'analyze', request_id:model.analysisRequest});
      stopPolling(); pollCount = 0; pollFailures = 0; model.paused = false; model.restoreOnly = false;
      receiveAnalysis(data, false, epoch);
    });
    schedulePoll();
  }
  async function save() {
    if (!model.loaded || !dirty() || model.conflict) return;
    await run('save', async () => {
      const items = model.items.map(i => ({term:i.term, priority:i.priority}));
      // Clicking save explicitly chooses these terms, even if the response is lost.
      items.forEach(item => model.touched.add(key(item.term)));
      const payloadKey = JSON.stringify([model.revision, items]);
      if (model.pending?.key !== payloadKey) {
        model.pending = {key:payloadKey, payload:{action:'save', revision:model.revision,
          items, request_id:crypto.randomUUID()}};
      }
      // Retain the same payload and ID after a timeout, including ambiguous success.
      const data = await transport.post('/api/career-keywords', model.pending.payload);
      const saved = snapshot(data);
      if (data.saved !== true && data.replay !== true) throw new Error('저장 완료를 확인하지 못했어요. 초안은 유지돼요. 다시 저장해 주세요.');
      if (signature(model.items) === signature(items)) model.items = saved.map(i => ({...i}));
      model.saved = saved; model.revision = data.revision; model.pending = null;
      model.dismissed = new Set((data.dismissed_terms || []).map(key));
      announce(dirty() ? '키워드를 저장했어요. 저장 중 추가한 변경은 아직 초안이에요.' : '키워드를 저장했어요.');
    });
  }
  function add(view) {
    if (!model.loaded || model.busy === 'load') return;
    const term = model.manual.trim();
    model.manualError = !term ? '추가할 키워드를 입력해 주세요.' : Array.from(term).length > 50 ? '키워드는 50자 이내로 입력해 주세요.' : '';
    const existing = model.items.find(i => key(i.term) === key(term));
    if (!model.manualError && existing) {
      model.manualError = existing.priority === 'excluded' ? '제외한 키워드예요. 제외 탭에서 되돌릴 수 있어요.' : '이미 있는 키워드예요.';
      view.active = existing.priority;
    }
    if (!model.manualError) {
      model.items.unshift({term, priority:'normal'}); model.manual = ''; view.active = 'normal';
      model.touched.add(key(term));
      announce(`${term} 키워드를 보통에 추가했어요. 저장해 주세요.`);
    }
    publish(); view.input.focus();
  }
  function setPriority(item, priority, view) {
    item.priority = priority;
    model.touched.add(key(item.term));
    publish();
    // The card moves to another panel; return focus to the current tab.
    view.tabs.get(view.active).focus();
  }
  function card(item, view) {
    const article = node('article', 'career-keywords-card');
    const heading = node('h3', 'career-keywords-term', item.term); article.append(heading);
    const label = node('label', 'career-keywords-priority', '우선순위');
    const select = node('select'); select.setAttribute('aria-label', `${item.term} 우선순위`);
    for (const [value, title] of Object.entries(priorities)) {
      const option = node('option', '', title); option.value = value; select.append(option);
    }
    select.value = item.priority; select.disabled = model.busy === 'load';
    select.addEventListener('change', () => setPriority(item, select.value, view));
    label.append(select); article.append(label);
    if (item.priority !== 'excluded') {
      const exclude = button('추천에서 제외', () => setPriority(item, 'excluded', view), 'button secondary career-keywords-exclude');
      exclude.setAttribute('aria-label', `${item.term} 추천에서 제외`);
      exclude.disabled = model.busy === 'load'; article.append(exclude);
    }
    const candidate = model.candidates.get(key(item.term));
    if (candidate) {
      const category = Object.hasOwn(categories,candidate.category) ? candidate.category : 'other';
      article.append(node('span', `career-keywords-category category-${category}`, categories[category] || '키워드 제안'));
      if (typeof candidate.reason === 'string' && candidate.reason.trim()) article.append(node('p', 'career-keywords-reason', candidate.reason));
      const count = Number.isInteger(candidate.document_count) ? candidate.document_count : 0;
      article.append(node('p', 'help', `연결된 근거 자료 ${count}개`));
      if (Array.isArray(candidate.evidence) && candidate.evidence.length) {
        const details = node('details', 'career-keywords-evidence');
        details.open = view.open.has(key(item.term));
        details.addEventListener('toggle', () => {
          if (details.open) view.open.add(key(item.term)); else view.open.delete(key(item.term));
        });
        details.append(node('summary', '', '원문 근거 보기'));
        for (const evidence of candidate.evidence) {
          if (!evidence || typeof evidence !== 'object') continue;
          const source = node('div', 'career-keywords-source');
          source.append(node('p', 'career-keywords-source-title', evidence.title || evidence.source_id || '출처'),
            node('blockquote', '', evidence.quote || '미리보기가 없어요.'));
          details.append(source);
        }
        article.append(details);
      }
    } else article.append(node('p', 'help', model.hasResult ? '이번 분석에서 연결된 근거가 없어요.' : 'Codex 분석 후 추천 이유와 근거를 볼 수 있어요.'));
    if (item.priority === 'excluded') {
      const undo = button('보통으로 되돌리기', () => setPriority(item, 'normal', view));
      undo.disabled = model.busy === 'load'; article.append(undo);
    }
    return article;
  }
  function render(view, cards = true) {
    const isDirty = dirty(), loading = model.busy === 'load';
    view.root.setAttribute('aria-busy', String(!!model.busy));
    const active = analysisActive();
    view.analyze.disabled = !model.loaded || !!model.busy || active;
    view.analyze.textContent = model.busy === 'analyze' ? 'Codex에 분석 요청 중…' : 'Codex로 강점·직무 분석';
    const discoverable = model.saved.some(item => item.priority !== 'excluded');
    view.discover.disabled = !model.loaded || isDirty || !!model.manual.trim() || !!model.busy || active || model.conflict || !discoverable || !window.CareerDiscovery || window.CareerDiscovery.isBusy();
    view.discoverHelp.textContent = model.manual.trim() ? '입력한 키워드를 추가하고 변경 내용을 저장해 주세요.' : isDirty ? '변경을 먼저 저장하면 최신 키워드로 공고 추천이 이어져요.' : window.CareerDiscovery?.searchStatus?.() || (!discoverable ? '우선 또는 보통 키워드를 하나 이상 저장하면 새 공고를 찾을 수 있어요.' : '저장한 우선·보통 키워드로 새 공고를 찾아 추천해요.');
    view.analyze.className = !model.items.length && !isDirty ? 'button' : 'button secondary';
    const job = model.analysis, progress = job?.progress;
    const total = Number.isInteger(progress?.total) && progress.total > 0 ? progress.total : 0;
    const completed = Number.isInteger(progress?.completed) && progress.completed >= 0 ? (total ? Math.min(total,progress.completed) : progress.completed) : 0;
    view.progressBox.hidden = !job;
    view.progressText.textContent = !job ? '' : model.paused ? '분석 상태 자동 조회를 멈췄어요. 상태를 다시 확인할 수 있어요.' :
      model.needsResult ? '마지막 Codex 분석 제안을 불러오고 있어요.' : job.status === 'queued' ? 'Codex 분석 대기 중이에요.' :
      job.status === 'running' ? (total ? `Codex가 자료를 분석하고 있어요. ${completed} / ${total}` : 'Codex가 자료를 분석하고 있어요. 자료가 많으면 시간이 걸릴 수 있어요.') :
      job.status === 'prepared' ? 'Codex에서 분석 중인 자료예요. 웹에서 새 분석을 시작할 수도 있어요.' :
      job.status === 'ready' ? 'Codex 분석 완료 · 추천 이유와 원문 근거를 확인하세요.' : 'Codex 분석을 완료하지 못했어요.';
    view.progress.hidden = !active || !total;
    if (total) { view.progress.max = total; view.progress.value = completed; }
    view.analysisError.textContent = model.analysisError;
    view.analysisError.hidden = !model.analysisError;
    view.resume.hidden = !model.paused || !active;
    view.resume.disabled = !!model.busy || pollInFlight;
    view.save.disabled = !model.loaded || !isDirty || !!model.busy || model.conflict;
    view.saveBar.setAttribute('data-dirty', String(isDirty));
    view.save.textContent = model.busy === 'save' ? '저장 중…' : '키워드 저장';
    view.save.className = isDirty ? 'button' : 'button secondary';
    view.input.disabled = view.add.disabled = !model.loaded || loading;
    if (view.input.value !== model.manual) view.input.value = model.manual;
    view.manualError.textContent = model.manualError;
    view.input.setAttribute('aria-invalid', String(!!model.manualError));
    view.error.textContent = model.error;
    view.error.hidden = !model.error;
    view.conflict.hidden = !model.conflict;
    view.reload.hidden = model.loaded && !model.conflict;
    view.reload.disabled = !!model.busy;
    view.reload.textContent = model.loaded ? '초안 대신 저장본 불러오기' : '저장본 다시 불러오기';
    view.status.textContent = loading ? '저장한 키워드를 확인하고 있어요.' : !model.loaded ? '키워드를 불러오지 못했어요.' :
      model.conflict ? '저장본이 바뀌었어요. 현재 초안은 유지돼요.' : isDirty ? '저장하지 않은 변경이 있어요.' :
      model.items.length ? '저장본과 같아요.' : '저장한 키워드가 없어요. Codex로 분석하거나 직접 추가하세요.';
    const stats = model.stats;
    const counts = stats ? [['sources','출처'],['documents','문서'],['memories','기억'],['chunks','분석 묶음']].filter(([k]) => Number.isInteger(stats[k])).map(([k,label]) => `${label} ${stats[k]}개`).join(' · ') : '';
    const resultLabel = model.analysis && (model.analysis.status !== 'ready' || model.needsResult) ? '이전 분석 제안' : '분석 제안';
    view.result.textContent = !model.hasResult ? '' : model.candidates.size ? `${resultLabel} ${model.candidates.size}개 · 직접 고른 우선순위는 유지했어요.` : '분석 제안이 없어요. 다른 취업 자료를 가져오거나 직접 추가하세요.';
    view.analysis.hidden = !model.hasResult;
    view.analysisText.textContent = [counts,
      Number.isInteger(stats?.candidate_count) ? `전체 제안 ${stats.candidate_count}개 중 ${model.candidates.size}개를 표시했어요.` : '',
      Number.isInteger(stats?.additional_candidates) && stats.additional_candidates > 0 ? `추가 후보 ${stats.additional_candidates}개는 이번 응답에 포함되지 않았어요.` : '', model.note].filter(Boolean).join('\n');
    for (const [priority, tab] of view.tabs) {
      const active = view.active === priority;
      tab.textContent = `${priorities[priority]} ${model.items.filter(i => i.priority === priority).length}`;
      tab.setAttribute('aria-selected', String(active)); tab.tabIndex = active ? 0 : -1;
      const panel = view.panels.get(priority); panel.hidden = !active;
      if (cards) {
        const items = model.items.filter(i => i.priority === priority);
        const visible = Math.min(view.limits.get(priority),items.length);
        panel.replaceChildren(...items.slice(0,visible).map(i => card(i, view)));
        if (!items.length) panel.append(node('p', 'career-keywords-empty', `${priorities[priority]} 키워드가 없어요.`));
        if (visible < items.length) {
          const more = button(`키워드 ${Math.min(12,items.length-visible)}개 더 보기 (${visible} / ${items.length})`, () => {
            view.limits.set(priority,visible + 12); render(view);
            panel.children[visible].tabIndex = -1; panel.children[visible].focus();
          }, 'button secondary career-keywords-more');
          panel.append(more);
        }
      }
    }
  }
  function mount(host, {post, notify} = {}) {
    if (mounted.has(host)) {
      const existing = mounted.get(host); views.add(existing.view); render(existing.view); schedulePoll();
      if (evidenceCheckPending) revalidateEvidence();
      return existing.controller;
    }
    transport = {post, notify};
    const prefix = `career-keywords-${++serial}`;
    const root = node('section', 'career-keywords'); root.setAttribute('aria-labelledby', `${prefix}-title`);
    const title = node('h2', '', '직무·기술 키워드'); title.id = `${prefix}-title`;
    root.append(title, node('p', 'career-keywords-intro', '제외하거나 우선순위를 바꾼 뒤 키워드 저장을 누르세요.'));
    const actions = node('div', 'career-keywords-actions');
    const analyzeButton = button('Codex로 강점·직무 분석', analyze), saveButton = button('키워드 저장', save);
    const discover = button('이 키워드로 공고 찾기', async () => {
      if (discover.disabled) return;
      const request = window.CareerDiscovery.start(model.revision);
      location.hash = 'jobs';
      await request;
    });
    const discoverHelp = node('p','help'); discoverHelp.id = `${prefix}-discovery-help`;
    discover.setAttribute('aria-describedby',discoverHelp.id);
    actions.append(analyzeButton, discover);
    const usage = node('p','help career-keywords-usage','Codex는 취업 활용 자료로 강점과 직무를 제안해요. 기존 Codex 로그인과 사용량을 사용해요.');
    const progressBox = node('div','career-keywords-progress');
    const progressText = node('p','help'); progressText.setAttribute('role','status');
    const progress = node('progress'); progress.setAttribute('aria-label','Codex 자료 분석 진행');
    progressBox.append(progressText,progress);
    const analysisError = node('p','career-keywords-error'); analysisError.setAttribute('role','alert');
    const resume = button('분석 상태 다시 확인',resumeAnalysis);
    const status = node('p', 'help'); status.setAttribute('role', 'status');
    const saveBar = node('div','career-keywords-save-bar'); saveBar.append(status,saveButton);
    const result = node('p', 'help career-keywords-result');
    const analysis = node('details', 'career-keywords-analysis'); analysis.append(node('summary','','분석 범위·생략 안내'));
    const analysisText = node('p','help'); analysis.append(analysisText);
    const error = node('p', 'career-keywords-error'); error.setAttribute('role', 'alert');
    const conflict = node('p', 'career-keywords-error', '다른 화면에서 저장본이 바뀌었어요. 불러오기를 누르면 현재 초안이 저장본으로 바뀝니다.');
    const reload = button('저장본 다시 불러오기', () => load(true));
    const form = node('form', 'career-keywords-manual');
    const label = node('label', '', '키워드 직접 추가'); label.htmlFor = `${prefix}-manual`;
    const input = node('input'); input.id = label.htmlFor; input.type = 'text'; input.maxLength = 50;
    input.placeholder = '예: 품질 관리, 영업, Python'; input.autocomplete = 'off';
    input.setAttribute('aria-describedby', `${prefix}-manual-help ${prefix}-manual-error`);
    const addButton = node('button', 'button secondary', '추가'); addButton.type = 'submit';
    const manualHelp = node('p', 'help', '키워드마다 50자 이내 · 긴 목록은 12개씩 펼쳐 볼 수 있어요.'); manualHelp.id = `${prefix}-manual-help`;
    const manualError = node('p', 'career-keywords-error'); manualError.id = `${prefix}-manual-error`; manualError.setAttribute('role', 'status');
    form.append(label, input, addButton, manualHelp, manualError);
    const tablist = node('div', 'career-keywords-tabs'); tablist.setAttribute('role','tablist'); tablist.setAttribute('aria-label','키워드 우선순위');
    const view = {host, root, analyze:analyzeButton, save:saveButton, saveBar, discover, discoverHelp, progressBox, progressText, progress, analysisError, resume,
      status, result, analysis, analysisText, error, conflict, reload, input, add:addButton,
      manualError, active:'normal', tabs:new Map(), panels:new Map(), limits:new Map(), open:new Set()};
    const panels = node('div');
    for (const [priority, label] of Object.entries(priorities)) {
      const tab = button(label, () => { view.active = priority; render(view); });
      tab.id = `${prefix}-${priority}-tab`; tab.setAttribute('role','tab'); tab.setAttribute('aria-controls',`${prefix}-${priority}-panel`);
      const panel = node('div','career-keywords-grid'); panel.id = `${prefix}-${priority}-panel`;
      panel.setAttribute('role','tabpanel'); panel.setAttribute('aria-labelledby',tab.id); panel.tabIndex = 0;
      view.tabs.set(priority,tab); view.panels.set(priority,panel); view.limits.set(priority,12); tablist.append(tab); panels.append(panel);
    }
    tablist.addEventListener('keydown', event => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      const tabs = [...view.tabs.values()], index = tabs.indexOf(document.activeElement);
      if (index < 0) return;
      event.preventDefault();
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
      tabs[next].click(); tabs[next].focus();
    });
    input.addEventListener('input', () => { model.manual = input.value; model.manualError = ''; publish(false); });
    form.addEventListener('submit', event => { event.preventDefault(); add(view); });
    root.append(error, conflict, reload, saveBar, tablist, panels, form, actions, discoverHelp, usage,
      progressBox, analysisError, resume, result, analysis);
    host.replaceChildren(root); views.add(view);
    const controller = {unmount:() => { views.delete(view); mounted.delete(host); host.replaceChildren(); if (!connectedViews()) stopPolling(); }};
    mounted.set(host,{controller,view}); render(view);
    if (!discoverySubscription && window.CareerDiscovery?.subscribe) discoverySubscription = window.CareerDiscovery.subscribe(() => {
      for (const current of views) if (current.host.isConnected) render(current,false);
    });
    if (!model.loaded && !model.busy) load();
    else schedulePoll();
    if (evidenceCheckPending) revalidateEvidence();
    return controller;
  }
  window.addEventListener('beforeunload', event => {
    if (dirty() || model.manual.trim() || model.busy === 'save') { event.preventDefault(); event.returnValue = ''; }
  });
  function update(state) {
    observeSources(state);
    const data = state?.keyword_preferences;
    if (!model.loaded || model.busy || !data || data.revision <= model.revision) return;
    const saved = snapshot(data);
    if (dirty() || model.pending || model.manual.trim()) {
      // A server merge must not steal an in-progress editor or its cursor.
      if (!model.conflict) { model.conflict = true; publish(false); }
      return;
    }
    model.revision = data.revision; model.saved = saved; model.items = saved.map(i => ({...i}));
    model.dismissed = new Set((data.dismissed_terms || []).map(key));
    model.automatic.clear(); model.touched.clear(); publish();
    // Fetch explanation/evidence once per accepted revision, not every state poll.
    if (transport && connectedViews()) {
      const revision = data.revision, epoch = sourceEpoch, version = evidenceVersion, analysis = model.analysis;
      transport.post('/api/career-keywords',{action:'get'}).then(latest => {
        if (epoch !== sourceEpoch || version !== evidenceVersion || !connectedViews()) return;
        const last = latest.last_analysis;
        if (last?.status === 'error') {
          if (Array.isArray(last.candidates) && !last.candidates.length) {
            if (clearEvidence()) publish();
          } else revalidateEvidence();
          return;
        }
        if (model.revision !== revision || model.analysis !== analysis || dirty() || model.busy || model.manual.trim() || latest.revision !== revision) return;
        if (Array.isArray(last?.candidates)) applyCandidates({...last, revision:latest.revision, items:latest.items}, false);
        else clearEvidence();
        model.analysis = last || null;
        publish();
      }).catch(() => {}); // Saved terms stay usable; explicit reload can retry evidence.
    }
  }
  window.CareerKeywords = {mount, subscribe, update};
})();
