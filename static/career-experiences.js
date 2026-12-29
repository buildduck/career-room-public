'use strict';
(() => {
  const endpoint = '/api/career-experiences';
  const count = value => Number.isInteger(value) && value >= 0 ? value : 0;
  const list = value => Array.isArray(value) ? value : [];
  const text = value => value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value);
  const el = (tag, cls, value) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value != null) node.textContent = text(value);
    return node;
  };
  const button = (label, run, cls = 'button secondary') => {
    const node = el('button', cls, label); node.type = 'button';
    node.addEventListener('click', () => run(node)); return node;
  };
  const isStale = memory => memory.source_stale === true || memory.status === 'source_stale';
  const isActive = memory => memory.status === 'active' && !isStale(memory);
  const statusLabel = memory => isStale(memory) ? '원문 변경 · 다시 확인 필요'
    : memory.status === 'superseded' ? '정정된 이전 기록' : isActive(memory) ? '사용 중' : '상태 미확인';
  const originLabel = memory => memory.verification === 'user_corrected' ? '직접 정정 · 원문 근거 보존'
    : memory.origin === 'document' || memory.verification === 'source_derived' ? '자료를 읽어 자동 정리 · 본인 확인 전'
    : memory.origin === 'conversation' ? '대화에서 자동 추출' : ['manual','user'].includes(memory.origin) ? '직접 입력' : text(memory.origin);
  const jobLabels = {queued:'대기 중',pending:'대기 중',running:'읽고 정리하는 중',processing:'읽고 정리하는 중',
    prepared:'Codex에서 정리 준비 중',ready:'완료',completed:'완료',done:'완료',error:'정리 실패',failed:'정리 실패'};
  const preparedCount = data => list(data?.jobs).filter(job => job.status === 'prepared').length;
  const running = data => count(data?.active) > preparedCount(data) || list(data?.jobs).some(job => ['queued','running','processing'].includes(job.status));
  const pipelineRunning = data => ['queued','running'].includes(data?.pipeline?.status);
  const isRunning = data => running(data) || pipelineRunning(data);

  function browseExperiences(host, panel) {
    const records = document.getElementById('memories-list');
    const view = document.getElementById('view-memory');
    if (!records || !view || typeof MutationObserver === 'undefined') return null;
    const intro = el('div','experience-design-heading');
    const copy = el('div'); copy.append(el('h2','','정리할 내용'),el('p','','경험에 아직 묶이지 않은 기록을 확인하고 수정하세요.'));
    const art = el('span','experience-folder-art'); art.setAttribute('aria-hidden','true'); intro.append(copy,art);
    const progress = el('details','experience-progress');
    const progressSummary = el('summary','','자료 정리 상태 · 기존 자료 정리');
    progress.append(progressSummary,panel); host.replaceChildren(intro,progress);

    let workspace = view.querySelector('.experience-browser');
    if (!workspace) {
      workspace = el('div','experience-browser');
      const sidebar = el('aside','experience-browser-sidebar'); sidebar.setAttribute('aria-label','경험 목록');
      const header = el('div','experience-browser-heading');
      const add = el('button','link-button','＋ 경험 추가'); add.type = 'button'; add.dataset.addExperience = 'true';
      const oldHeading = document.getElementById('memory-count')?.parentElement;
      if (oldHeading) header.append(oldHeading);
      header.append(add); sidebar.append(header);
      const search = document.getElementById('memory-search-form'); if (search) sidebar.append(search);
      const choices = el('nav','experience-browser-choices'); choices.setAttribute('aria-label','정리한 경험 선택'); sidebar.append(choices);
      workspace.append(sidebar);
      const detail = el('div','experience-browser-detail'); workspace.append(detail);
      records.before(workspace); detail.append(records);
      const pagination = document.getElementById('memory-pagination');
      if (pagination) {const error = pagination.nextElementSibling; detail.append(pagination); if (error?.getAttribute('role') === 'alert') detail.append(error);}
      const extra = el('details','experience-browser-extra'); extra.append(el('summary','','최근 기록과 자료 안내'));
      for (const selector of ['#memory-materials-note','.recent-memories']) {
        const node = view.querySelector(selector); if (node) extra.append(node);
      }
      workspace.after(extra);
      const manual = document.getElementById('memory-manual-fold'); if (manual) workspace.after(manual);
    }
    // Progress is optional detail; it should not separate the heading from the work area.
    workspace.after(progress);
    const choices = workspace.querySelector('.experience-browser-choices');
    const detailPane = workspace.querySelector('.experience-browser-detail');
    const placeholder = el('div','experience-browser-empty');
    placeholder.append(el('span','experience-folder-art'),el('h3','','표시할 기록이 없어요.'),el('p','','정리할 내용이 없거나 현재 검색·보관 범위에 맞는 기록이 없어요. 세부 기록 전체에서도 확인할 수 있어요.'));
    detailPane.prepend(placeholder);
    const add = workspace.querySelector('[data-add-experience]');
    const addExperience = () => {
      const fold = document.getElementById('memory-manual-fold');
      const form = document.getElementById('memory-form');
      if (!fold || !form || form.dataset.busy) return;
      const cancel = document.getElementById('memory-cancel');
      const content = form.elements.content;
      if (cancel && !cancel.hidden) {
        if (cancel.disabled) return;
        const draft = ['kind','scope','content','source'].map(key => [form.elements[key],form.elements[key].value]);
        const caret = [content.selectionStart,content.selectionEnd,content.selectionDirection];
        // The app owns the correction ID. Reuse its reset, then restore the
        // draft so this becomes a new record without discarding typed input.
        cancel.click();
        for (const [field,value] of draft) field.value = value;
        content.setSelectionRange(...caret);
      }
      fold.open = true; content.focus();
    };
    add.addEventListener('click',addExperience);
    records.tabIndex = 0; records.setAttribute('aria-label','경험 내용과 원문 근거');
    // Keep every original card and its controls in the detail scroll pane.
    // Search, correction and pagination continue to own these nodes.
    let selectedId = '', cards = [], links = new Map();
    const kindTitles = new Set(['사실','경험','목표','선호','맥락','fact','experience','goal','preference','context']);
    function select(id, scroll = false) {
      selectedId = id;
      for (const [key,node] of links) node.setAttribute('aria-current',key === id ? 'true' : 'false');
      for (const card of cards) card.hidden = card.id !== id;
      placeholder.hidden = cards.length > 0;
      if (scroll) records.scrollTop = 0;
    }
    function rebuild() {
      const focusId = choices.contains(document.activeElement) ? document.activeElement?.dataset.memoryId : null;
      cards = [...records.querySelectorAll('.memory-card')]; links = new Map();
      choices.replaceChildren();
      for (const card of cards) {
        const title = card.querySelector('h3')?.textContent || '경험 기록';
        const open = button('',() => select(card.id,true),'experience-browser-choice');
        open.dataset.memoryId = card.id; open.setAttribute('aria-controls',card.id);
        const icon = el('span','experience-folder-icon'); icon.setAttribute('aria-hidden','true');
        const label = el('span','experience-browser-label');
        const generic = kindTitles.has(title);
        const content = card.querySelector('.memory-content')?.textContent || '';
        const excerpt = generic && content.trim() ? Array.from(content).slice(0,45).join('') : '';
        const name = el('strong',excerpt ? 'experience-browser-excerpt' : '',excerpt || title);
        if (excerpt) name.title = excerpt;
        const status = card.querySelector('.pill')?.textContent || '';
        label.append(name,el('span','',generic ? `${title} · ${status}` : status));
        open.append(icon,label); links.set(card.id,open); choices.append(open);
      }
      if (!cards.length) choices.append(el('p','help','검색어와 보여줄 내용·보관 범위를 확인하세요.'));
      const first = cards.find(card => card.dataset.kind === 'experience' && card.dataset.scope === 'shared' && card.dataset.status === 'active') || cards.find(card => card.dataset.kind === 'experience' && card.dataset.scope === 'shared' && card.dataset.status === 'source_stale') || cards.find(card => card.dataset.scope === 'shared') || cards[0];
      select(links.has(selectedId) ? selectedId : first?.id || '',true);
      if (focusId) links.get(focusId)?.focus({preventScroll:true});
    }
    const observer = new MutationObserver(rebuild); observer.observe(records,{childList:true}); rebuild();
    return {
      update(data,message) {
        const failed = message || count(data?.errors) || data?.pipeline?.status === 'error';
        progressSummary.textContent = failed ? '자료 정리 확인 필요 · 상태와 재시도 보기'
          : isRunning(data) ? '자료 정리 진행 중 · 진행 상태 보기' : '자료 정리 상태 · 기존 자료 정리';
        progress.dataset.state = failed ? 'error' : isRunning(data) ? 'running' : 'idle';
      },
      dispose() {observer.disconnect(); add.removeEventListener('click',addExperience); progress.remove(); placeholder.remove();}
    };
  }

  function mount(host, {post, notify = () => {}, refresh = () => {}}) {
    const subscribers = new Set();
    let alive = true, data = null, inFlight = null, timer = null, polls = 0, failures = 0;
    let paused = false, message = '', actionFailed = false, materialSignature = null, jobsSignature = null, needsStatus = false;
    let dialog = null, readEpoch = 0, browser = null;
    const panel = el('section','experience-analysis panel'); panel.setAttribute('aria-label','자료 경험 정리');
    const heading = el('h2','','새 자료를 가져와 경험과 직무 정보를 정리해요');
    const summary = el('p','experience-analysis-summary','정리 상태를 확인하고 있어요.'); summary.setAttribute('role','status');
    const note = el('p','help');
    const stages = el('ol','experience-pipeline-stages');
    const stageNames = [['experiences','경험 정리'],['organize','대표경험으로 묶기'],['keywords','키워드 추출'],['jobs','맞춤 공고 찾기']];
    const stageNodes = stageNames.map(([,label]) => {const item=el('li','',label); stages.append(item); return item;});
    stages.hidden = true;
    const pipelineError = el('p','inline-error'); pipelineError.setAttribute('role','alert'); pipelineError.hidden = true;
    const failure = el('p','inline-error'); failure.setAttribute('role','alert'); failure.hidden = true;
    const controls = el('div','button-row');
    const analyze = button('기존 자료 정리', () => load('analyze'), 'button');
    const reload = button('정리 상태 다시 확인', () => {paused = false; polls = failures = 0; return load('status');}); reload.hidden = true;
    const nextStep = el('a','button secondary'); nextStep.hidden = true;
    const details = el('details','experience-analysis-details'), detailTitle = el('summary','','문서별 진행 상태');
    const jobs = el('ul','experience-analysis-jobs'); details.append(detailTitle,jobs); details.hidden = true;
    controls.append(analyze,nextStep,reload);
    panel.append(heading,summary,note,stages,pipelineError,controls,failure,details,
      el('p','help','새 자료는 경험 정리, 대표경험으로 묶기, 직무·기술 키워드 추출, 맞춤 공고 찾기까지 이어져요. 직접 고친 제목·중요도와 이전 키워드 선택은 유지돼요.'),
      el('p','help experience-analysis-privacy','새로 가져온 자료는 Codex가 내용을 읽어 경험과 원문 근거를 함께 정리해요. 기존 로그인과 Codex 사용량을 사용하며, 원본 파일과 개인 보관 범위는 유지해요. 기존 자료 일괄 정리는 취업 자료만 대상으로 해요.'));
    host.replaceChildren(panel);

    function stopTimer() { if (timer != null) clearTimeout(timer); timer = null; }
    function render() {
      if (!alive) return;
      const busy = !!inFlight, active = isRunning(data), pipeline = data?.pipeline;
      panel.setAttribute('aria-busy',String(busy));
      if (data) {
        summary.textContent = `대상 ${count(data.documents)}개 · 완료 ${count(data.completed)}개 · 진행·준비 ${count(data.active)}개 · 미분석 ${count(data.pending)}개 · 오류 ${count(data.errors)}개 · 정리한 경험 ${count(data.memories)}개`;
        note.textContent = text(data.note) || (active ? 'Codex가 원문을 읽고 있어요. 다른 화면에서 작업해도 정리는 계속돼요.' : '정리한 내용과 근거를 확인하고, 필요한 내용은 직접 정정하세요.');
        stages.hidden = !pipeline;
        if (pipeline) {
          const order = ['experiences','organize','keywords','preferences','jobs','done'];
          const at = order.indexOf(pipeline.phase);
          const phase = pipeline.phase || 'experiences';
          stageNodes.forEach((node,index) => {
            const key=stageNames[index][0], reached=at > order.indexOf(key);
            node.setAttribute('aria-current',key===phase ? 'step' : 'false');
            node.className = reached ? 'is-complete' : '';
          });
          if (pipeline.status === 'ready' || pipeline.phase === 'done') stageNodes.forEach(node => node.className='is-complete');
          note.textContent = pipeline.status === 'prepared' ? `자동 진행은 여기서 멈췄어요. Codex에서 계속하거나 아래 버튼으로 GUI에서 이어가세요.${pipeline.note ? ` ${text(pipeline.note)}` : ''}` : text(pipeline.note) || (pipeline.status === 'error' ? '자동 정리가 중단됐어요. 오류 내용을 확인하고 다시 시도할 수 있어요.' : `${stageNames.find(([key]) => key === phase)?.[1] || (phase === 'preferences' ? '추천 조건 확인' : '자동 정리')} ${pipeline.status === 'ready' ? '완료' : '진행 중'} · 새로 가져온 자료 정리는 자동으로 이어져요.`);
          pipelineError.hidden = pipeline.status !== 'error';
          pipelineError.textContent = pipeline.status === 'error' ? (text(pipeline.error) || text(pipeline.note) || '자동 정리를 마치지 못했어요. 다시 시도해 주세요.') : '';
        } else { pipelineError.hidden = true; pipelineError.textContent = ''; }
        if (!active && preparedCount(data)) note.textContent += ' Codex에서 계속하거나 ‘기존 자료 정리’를 눌러 GUI에서 이어가세요.';
        detailTitle.textContent = `문서별 진행 상태 (${list(data.jobs).length}개)`;
        details.hidden = !list(data.jobs).length;
        const signature = JSON.stringify(data.jobs);
        if (signature !== jobsSignature) {
          jobsSignature = signature;
          const priority = job => ['error','failed'].includes(job.status) ? 0 : ['queued','pending','prepared','running','processing'].includes(job.status) ? 1 : 2;
          const shown = list(data.jobs).slice().sort((a,b) => priority(a) - priority(b)).slice(0,30);
          jobs.replaceChildren(...shown.map(job => {
            const row = el('li','experience-analysis-job');
            row.append(el('strong','',job.title || job.document_id || '자료'),
              el('span','help',`${jobLabels[job.status] || '상태 확인 필요'} · ${count(job.completed_chunks)}/${count(job.chunk_count)}부분 · 경험 ${count(job.memory_count)}개`));
            if (job.error) row.append(el('p','inline-error',job.error));
            return row;
          }));
          if (list(data.jobs).length > shown.length) jobs.append(el('li','help',`진행·오류 문서부터 ${shown.length}개 표시 · 전체 ${data.jobs.length}개`));
        }
      }
      const pipelineFailed = data?.pipeline?.status === 'error', pipelinePrepared = data?.pipeline?.status === 'prepared';
      analyze.textContent = pipelinePrepared ? 'Codex 준비 작업 이어서 실행' : pipelineFailed ? '자동 정리 다시 시도' : actionFailed ? '경험 정리 요청 재시도' : count(data?.errors) > 0 ? '오류 작업 재시도 · 미완료 자료 정리' : '기존 자료 정리';
      analyze.disabled = busy || !data || data.read_only === true || active || !(pipelinePrepared || pipelineFailed || count(data.pending) || count(data.errors) || preparedCount(data));
      const waiting = data?.pipeline?.status === 'waiting';
      nextStep.hidden = !waiting;
      nextStep.href = '#jobs';
      nextStep.textContent = data?.pipeline?.phase === 'preferences' ? '추천 조건 확인하기' : '최신 조건으로 공고 찾기';
      reload.hidden = !message && !paused;
      reload.disabled = busy;
      failure.hidden = !message;
      failure.textContent = message;
      browser?.update(data,message);
      for (const listener of subscribers) listener(data ? {...data, busy, request_error:message} : {busy, request_error:message});
    }
    function schedule() {
      stopTimer();
      if (!alive || paused || !isRunning(data)) return;
      if (polls >= 1200) {
        paused = true; message = '정리가 오래 걸려 자동 상태 조회를 잠시 멈췄어요. 정리 상태를 다시 확인하면 이어서 볼 수 있어요.'; render(); return;
      }
      timer = setTimeout(() => {timer = null; polls++; return load('status', true);},1500);
    }
    function load(action = 'status', automatic = false) {
      if (!alive) return Promise.resolve();
      if (inFlight) return inFlight;
      stopTimer();
      // Polls can observe existing work only. Retrying analysis always needs a click.
      if (action === 'analyze' && (!data || data.read_only === true || isRunning(data))) return Promise.resolve();
      if (!automatic) {failures = 0; polls = 0; paused = false;}
      const previous = data;
      const task = (async () => {
        try {
          const result = await post(endpoint,{action});
          if (!alive) return;
          if (!result || !Number.isInteger(result.documents) || !Array.isArray(result.jobs)) throw new Error('경험 정리 상태 응답을 확인하지 못했어요.');
          data = result; failures = 0;
          if (action === 'analyze' || !automatic) actionFailed = false;
          if (!actionFailed) message = '';
          if (action === 'analyze') notify('자료 경험 정리를 요청했어요. 진행 상태와 원문 근거를 확인하세요.');
          const pipelineChanged = previous && JSON.stringify(['status','phase','generation','keyword_revision','found_count'].map(key => previous.pipeline?.[key] ?? null)) !== JSON.stringify(['status','phase','generation','keyword_revision','found_count'].map(key => result.pipeline?.[key] ?? null));
          if (previous && (previous.memories !== result.memories || previous.completed !== result.completed || pipelineChanged)) {
            try { await refresh(); } catch { if (alive) message = '정리 상태는 확인했지만 경험 목록을 갱신하지 못했어요. 정리 상태를 다시 확인해 주세요.'; }
          }
        } catch (error) {
          if (!alive) return;
          failures++;
          if (action === 'analyze') {
            actionFailed = true;
            message = `원문 보관과 별개로 경험 정리 요청에 실패했어요: ${text(error.message)}. 정리 상태를 먼저 확인한 뒤 오류 작업을 다시 요청하세요.`;
          } else message = `경험 정리 상태를 확인하지 못했어요: ${text(error.message)}. 원문 저장 실패를 뜻하지 않아요.`;
          if (!automatic || failures >= 3 || action === 'analyze') {
            paused = true;
            if (automatic && failures >= 3) message += ' 자동 조회를 멈췄어요.';
          }
        }
      })();
      inFlight = task;
      render();
      return task.finally(() => {
        if (!alive) return;
        inFlight = null; render();
        if (needsStatus && !paused) {needsStatus = false; load('status');}
        else schedule();
      });
    }

    function showSource(reference, memory, returnFocus) {
      if (!alive) return;
      if (dialog) {const previous = dialog; dialog = null; readEpoch++; previous.close(); previous.remove();}
      const modal = el('dialog','experience-source-dialog'); dialog = modal;
      const title = el('h2','','근거 원문'); title.id = 'experience-source-title';
      modal.setAttribute('aria-labelledby',title.id);
      const head = el('div','dialog-heading');
      const close = button('닫기', () => modal.close()); head.append(title,close);
      const source = el('p','help',reference.title || memory.title || '저장한 자료');
      const state = el('p','help'); state.setAttribute('role','status');
      const warning = el('p','experience-source-warning'); warning.setAttribute('role','status'); warning.hidden = true;
      const raw = el('pre','material-source'); raw.tabIndex = 0; raw.setAttribute('aria-label','저장한 근거 원문');
      const problem = el('p','inline-error'); problem.setAttribute('role','alert'); problem.hidden = true;
      const pagination = el('div','button-row');
      let index = count(reference.chunk_index), wanted = index, total = 0, busy = false, open = true;
      const sync = () => {previous.disabled = busy || index <= 0; next.disabled = busy || !total || index + 1 >= total; retry.disabled = busy;};
      const read = async requested => {
        if (busy || !alive || !open) return;
        busy = true; wanted = requested; sync(); problem.hidden = true;
        const epoch = ++readEpoch; state.textContent = '저장한 원문을 읽고 있어요.';
        try {
          const result = await post('/api/materials/read',{document_id:reference.document_id,chunk_index:requested,include_personal:memory.scope === 'personal'});
          if (!alive || !open || epoch !== readEpoch) return;
          if (typeof result.text !== 'string' || !Number.isInteger(result.chunk_count) || result.chunk_count < 1) throw new Error('원문 응답을 확인하지 못했어요.');
          index = Number.isInteger(result.chunk_index) ? result.chunk_index : requested; total = result.chunk_count;
          raw.textContent = result.text;
          state.textContent = `저장 원문 ${index + 1}/${total} · ${result.scope === 'personal' ? '개인 보관' : result.scope === 'shared' ? '지원서에 활용' : '범위는 저장 자료에서 확인하세요'}`;
          const changed = reference.sha256 && result.sha256 && reference.sha256 !== result.sha256;
          const stale = isStale(memory) || changed || (result.status && result.status !== 'active');
          warning.hidden = !stale;
          warning.textContent = stale ? memory.source_note || '근거로 정리한 당시와 원문 상태가 달라요. 현재 자료를 확인하고 경험을 다시 검토하세요.' : '';
          retry.hidden = true;
        } catch (error) {
          if (!alive || !open || epoch !== readEpoch) return;
          problem.textContent = `원문을 불러오지 못했어요: ${text(error.message)}`; problem.hidden = false; retry.hidden = false;
          state.textContent = '경험과 저장된 근거 인용은 그대로 유지돼요.';
        } finally {
          if (alive && open && epoch === readEpoch) {busy = false; sync();}
        }
      };
      const previous = button('이전 부분', () => read(index - 1));
      const next = button('다음 부분', () => read(index + 1));
      const retry = button('원문 다시 읽기', () => read(wanted)); retry.hidden = true;
      pagination.append(previous,next,retry);
      modal.append(head,source,state,warning,raw,problem,pagination);
      modal.addEventListener('close', () => {
        open = false; modal.remove();
        if (dialog === modal) {readEpoch++; dialog = null; if (alive && returnFocus.isConnected) returnFocus.focus();}
      });
      document.body.append(modal); modal.showModal(); read(index);
    }
    function evidence(memory) {
      const box = el('div','memory-evidence');
      const references = list(memory.evidence).filter(ref => ref && typeof ref === 'object');
      if (memory.source_document_id && !references.some(ref => ref.document_id === memory.source_document_id && text(ref.quote) === text(memory.source_quote))) {
        references.unshift({document_id:memory.source_document_id,sha256:memory.source_sha256,quote:memory.source_quote,chunk_index:count(memory.source_chunk),title:memory.title});
      }
      const seen = new Set();
      const uncertainty = text(memory.uncertainty);
      if (uncertainty.trim()) box.append(el('p','memory-uncertainty',`확인 필요 · ${uncertainty}`));
      if (text(memory.source_quote).trim() || references.length) box.append(el('p','help','근거 원문'));
      // Keep the original quotation visible even after a user correction.
      if (text(memory.source_quote).trim()) {box.append(el('blockquote','memory-quote',memory.source_quote)); seen.add(text(memory.source_quote));}
      for (const ref of references) {
        const row = el('div','experience-evidence-source');
        if (text(ref.quote).trim() && !seen.has(text(ref.quote))) {row.append(el('blockquote','memory-quote',ref.quote)); seen.add(text(ref.quote));}
        if (ref.title) row.append(el('p','help',ref.title));
        if (ref.document_id) row.append(button('원문 보기', control => showSource(ref,memory,control), 'button secondary small'));
        box.append(row);
      }
      if (isStale(memory)) box.append(el('p','experience-source-warning',memory.source_note || '원문이 변경되었거나 현재 사용할 수 없어요. 다시 확인하기 전에는 현재 경험으로 사용하지 않아요.'));
      box.hidden = !seen.size && !references.length && !isStale(memory) && !uncertainty.trim();
      return box;
    }
    const controller = {
      analyze:() => load('analyze'),
      subscribe(listener) {
        subscribers.add(listener);
        listener(data ? {...data,busy:!!inFlight,request_error:message} : {busy:!!inFlight,request_error:message});
        return () => subscribers.delete(listener);
      },
      refresh:() => {paused = false; polls = failures = 0; return load('status');},
      update(state) {
        if (!alive) return;
        if (!browser && state.product_mode === 'career' && document.getElementById) browser = browseExperiences(host,panel);
        // The common snapshot is authoritative even when no document changed.
        // Search retries must clear old errors here as well as in the jobs view.
        if (data && Object.hasOwn(state,'material_pipeline')) {
          data = {...data,pipeline:state.material_pipeline}; render(); schedule();
        }
        const signature = JSON.stringify(state.materials?.documents || state.materials?.counts || null);
        if (materialSignature !== signature) {
          materialSignature = signature;
          // A collection update may have queued work on the server; observing it never launches analysis.
          if (!paused) {if (inFlight) needsStatus = true; else load('status');}
        }
      },
      evidence,
      unmount() {alive = false; browser?.dispose(); subscribers.clear(); stopTimer(); readEpoch++; if (dialog) {const previous = dialog; dialog = null; previous.close(); previous.remove();}}
    };
    load('status');
    return controller;
  }
  window.CareerExperiences = {mount,isActive,isStale,statusLabel,originLabel};
})();
