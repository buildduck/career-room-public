'use strict';
(() => {
  const endpoint = '/api/experience-catalog';
  const list = value => Array.isArray(value) ? value : [];
  const text = value => value == null ? '' : String(value);
  const count = value => Number.isInteger(value) && value >= 0 ? value : 0;
  const importance = item => item.importance_source === 'conflict' ? '중요도 확인 필요'
    : item.importance_source === 'user' && Number.isInteger(item.importance) ? `중요도 ${item.importance} · 직접 지정` : '중요도 미설정';
  const actions = {update:'내용 수정',merge:'경험 합치기',split:'경험 나누기',undo:'변경 되돌리기',organize:'경험 정리',create:'경험 추가'};
  const aspects = {role:'맡은 일',action:'행동',result:'결과',judgment:'판단 이유',decision:'판단 이유',learning:'배운 점',context:'상황'};
  const sections = [
    ['high','우선 활용','가장 먼저 활용할 경험이에요. 직접 지정한 중요도 4~5에 해당해요.'],
    ['normal','보통','상황에 따라 활용할 경험이에요. 중요도 미설정과 1~3을 함께 보여요.'],
    ['excluded','작성 제외','지금은 지원서 작성에 사용하지 않는 경험이에요.'],
    ['review','중요도 확인 필요','이전에 지정한 중요도가 서로 달라요. 내용을 보고 다시 정해 주세요.'],
    ['personal','개인 보관','개인 보관 범위를 유지해요. 지원서 작성에 자동으로 사용하지 않아요.']
  ];
  const sectionFor = item => item.scope === 'personal' ? 'personal' : item.use_for_applications === false ? 'excluded'
    : item.importance_source === 'conflict' ? 'review'
    : item.importance_source === 'user' && Number.isInteger(item.importance) && item.importance >= 4 ? 'high' : 'normal';
  function el(tag, cls, value) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value != null) node.textContent = text(value);
    return node;
  }
  function button(label, run, cls = 'button secondary') {
    const node = el('button',cls,label); node.type = 'button';
    node.addEventListener('click', () => run(node)); return node;
  }
  function field(label, input) {const node = el('label','experience-catalog-field',label); input.setAttribute('aria-label',label); node.append(input); return node;}
  function validateRevision(result) {
    if (!result || !Number.isInteger(result.revision) || result.revision < 0) throw new Error('경험 응답을 확인하지 못했어요. 다시 불러와 주세요.');
    return result;
  }

  function mount(host, {post, notify = () => {}, addMaterials = () => {}, analyze = () => {}, showInMap = () => {},
    openMaterials = () => {}, addNote = () => {}, refreshPreparation = () => {}, sourceName = () => '',
    openEvidence:openEvidenceCallback, onOpenEvidence, onSelectMap, onSelection = () => {}}) {
    const evidenceCallback = openEvidenceCallback || onOpenEvidence;
    let alive = true, active = false, data = null, readEpoch = 0, detailEpoch = 0, viewEpoch = 0, timer = null;
    let includePersonal = false, query = '', offset = 0, loading = false, pending = false, readOnly = false, stateStamp = '';
    let currentDialog = null, listSignature = '', needsRefresh = false, organizing = false;
    let selectedId = '', selectedScope = false, detailData = null, detailSignature = '', detailRequest = null;
    let state = {}, preparation = null, analysisRequested = false;
    let mobileDetail = false, listScroll = 0, pageScroll = 0, listOrigin = null;
    const mobile = window.matchMedia?.('(max-width: 760px)');
    const selected = new Map(), subscribers = new Set();
    const root = el('section','experience-catalog experience-catalog-master-detail panel'); root.setAttribute('aria-labelledby','experience-catalog-title');
    const title = el('h2','sr-only','경험 목록과 상세'); title.id = 'experience-catalog-title';
    const preparationPanel = el('section','experience-catalog-preparation'); preparationPanel.hidden = true;
    preparationPanel.setAttribute('aria-label','경험 정리 안내');
    const preparationTitle = el('h3'), preparationCopy = el('p'), preparationStatus = el('p','help');
    preparationStatus.setAttribute('role','status'); preparationStatus.setAttribute('aria-live','polite');
    const preparationActions = el('div','button-row');
    const preparationPrimary = button('', () => runPreparationAction(),'button');
    const preparationSources = button('원문 자료 보기',openMaterials,'link-button');
    preparationActions.append(preparationPrimary,preparationSources);
    const preparationReadFailure = el('div','experience-catalog-read-failure'); preparationReadFailure.hidden = true;
    const preparationReadMessage = el('p','inline-error'); preparationReadMessage.setAttribute('role','alert');
    const retryList = button('목록 다시 확인', () => load());
    preparationReadFailure.append(preparationReadMessage,retryList);
    preparationPanel.append(preparationTitle,preparationCopy,preparationStatus,preparationActions,preparationReadFailure);
    const sidebar = el('div','experience-catalog-sidebar');
    const detail = el('section','experience-catalog-detail'); detail.setAttribute('aria-label','선택한 경험');
    const detailStatus = el('p','help experience-detail-status'); detailStatus.setAttribute('role','status');
    const detailBody = el('div','experience-catalog-detail-body'); detail.append(detailStatus,detailBody);
    const back = button('경험 목록으로', () => {
      mobileDetail = false; syncLayout(); rows.scrollTop = listScroll;
      const origin = listOrigin?.isConnected ? listOrigin : [...rows.querySelectorAll('.experience-catalog-row')].find(row => row.dataset.experienceId === selectedId)?.querySelector('button');
      origin?.focus({preventScroll:true});
      window.scrollTo?.({top:pageScroll,behavior:'instant'});
    },'link-button experience-catalog-back'); back.hidden = true; detail.append(back);
    const reload = button('목록 새로고침', () => load());
    const stats = el('p','experience-catalog-stats'); stats.setAttribute('role','status');
    const tools = el('form','experience-catalog-tools'); tools.setAttribute('role','search');
    tools.id = 'experience-catalog-search-form';
    const search = el('input'); search.type = 'search'; search.placeholder = '경험 제목이나 내용 찾기'; search.maxLength = 200;
    const searchControl = field('경험 검색',search);
    const searchCaption = el('span','','경험 검색'); searchControl.replaceChildren(searchCaption,search);
    let searchHost = null;
    const searchButton = el('button','button secondary','찾기'); searchButton.type = 'submit';
    const personal = el('input'); personal.type = 'checkbox';
    const scopeLabel = el('label','experience-catalog-scope'); scopeLabel.append(personal,el('span','','개인 보관도 보기'));
    const options = el('details','experience-catalog-options'); options.append(el('summary','','목록 옵션'),scopeLabel,reload);
    const organize = button('여러 경험 선택', () => {
      if (pending || readOnly || currentDialog) return;
      organizing = !organizing; root.dataset.organizing = String(organizing);
      organize.setAttribute('aria-pressed',String(organizing)); organize.textContent = organizing ? '선택 모드 끝내기' : '여러 경험 선택';
      if (!organizing) selected.clear(); renderList(true);
    });
    organize.setAttribute('aria-pressed','false'); root.dataset.organizing = 'false';
    tools.append(searchControl,searchButton,options,organize);
    const selection = el('div','experience-catalog-selection');
    const selectionText = el('span');
    const merge = button('선택한 경험 합치기', () => openMerge());
    const clear = button('선택 해제', () => {selected.clear(); renderList(true);});
    selection.append(selectionText,merge,clear); selection.hidden = true;
    const status = el('p','help'); status.setAttribute('role','status'); status.setAttribute('aria-live','polite');
    const problem = el('p','inline-error'); problem.setAttribute('role','alert'); problem.hidden = true;
    const rows = el('div','experience-catalog-list');
    rows.addEventListener('scroll', () => {if (!sidebar.hidden) listScroll = rows.scrollTop;});
    const pages = el('div','experience-catalog-pages');
    const previous = button('이전 경험', () => {offset = Math.max(0,offset - 20); return load();});
    const pageText = el('span','help');
    const next = button('다음 경험', () => {offset += 20; return load();});
    pages.append(previous,pageText,next);
    sidebar.append(stats,tools,selection,status,problem,rows,pages);
    root.append(title,preparationPanel,sidebar,detail); host.replaceChildren(root);
    emptyDetail();

    function preparationView() {
      const documents = count(state.materials?.counts?.shared);
      const view = {documents,pending:documents,completed:0,active:0,errors:0,memories:0,jobs:[],pipeline:state.material_pipeline,...preparation};
      if (!Number.isInteger(view.documents)) view.documents = documents;
      const jobs = list(view.jobs), pipeline = view.pipeline;
      // Guidance is loaded after this module. Resolve it when rendering, never at mount time.
      let kind = window.CareerExperienceGuidance?.describe(view)?.kind;
      if (!kind) {
        const prepared = jobs.filter(job => job.status === 'prepared').length;
        kind = view.request_error ? 'unavailable'
          : jobs.some(job => ['queued','running','processing'].includes(job.status)) || count(view.active) > prepared || ['queued','running'].includes(pipeline?.status) ? 'running'
          : count(view.errors) || pipeline?.status === 'error' ? 'error'
          : prepared || pipeline?.status === 'prepared' ? 'prepared'
          : count(view.pending) ? count(view.completed) || count(view.memories) ? 'partial' : 'invite'
          : count(view.completed) ? count(view.memories) ? 'ready' : 'zero' : 'empty';
      }
      if (kind !== 'unavailable' && kind !== 'running' && pipeline?.status === 'error') kind = 'error';
      if (preparation?.busy && !Number.isInteger(preparation.documents) && !preparation.request_error) kind = 'loading';
      // Shared documents can be known before the subscribed status has arrived.
      if (kind === 'empty' && view.documents > 0) kind = 'invite';
      return {...view,kind};
    }
    function hasExperiences() {
      return !!data?.items.length || count(data?.stats?.representatives ?? state.experience_catalog?.representatives) > 0;
    }
    function syncLayout() {
      const hero = !query && !search.value.trim() && !hasExperiences();
      searchControl.hidden = !!searchHost && hero && !!data && !loading;
      // Keep the same opt-in control reachable even when the shared catalog is empty.
      // Moving it, rather than cloning it, preserves explicit consent and disclosure state.
      const focus = options.contains(document.activeElement) ? document.activeElement : null;
      if (hero && !preparationPanel.contains(options)) preparationPanel.append(options);
      else if (!hero && !tools.contains(options)) tools.append(options,organize);
      root.dataset.empty = String(hero); root.dataset.view = mobileDetail ? 'detail' : 'list';
      sidebar.hidden = hero || !!mobile?.matches && mobileDetail;
      detail.hidden = hero || !!mobile?.matches && !mobileDetail;
      back.hidden = hero || !mobile?.matches || !mobileDetail;
      if (focus?.isConnected && document.activeElement !== focus) focus.focus({preventScroll:true});
    }
    function setSearchHost(host) {
      if (host === searchHost) return;
      searchHost = host;
      searchCaption.className = host ? 'sr-only' : '';
      searchButton.hidden = !!host;
      if (host) {
        search.setAttribute('form',tools.id);
        host.append(searchControl);
      } else {
        search.removeAttribute('form');
        tools.prepend(searchControl);
      }
      syncLayout();
    }
    function renderPreparation() {
      const view = preparationView(), hero = !query && !search.value.trim() && !hasExperiences();
      syncLayout();
      const newMaterials = ['invite','partial'].includes(view.kind);
      preparationPanel.hidden = !hero && (readOnly && newMaterials || !['invite','partial','running','prepared','error','unavailable'].includes(view.kind));
      preparationPanel.dataset.state = view.kind;
      preparationPanel.dataset.presentation = hero ? 'hero' : newMaterials ? 'compact' : 'strip';
      preparationPanel.setAttribute('aria-busy',String(!!view.busy || analysisRequested));
      const n = count(view.documents), pendingCount = count(view.pending);
      const titles = {empty:'경험을 정리할 자료를 추가해 주세요.',invite:hero ? '자료는 잘 저장됐어요.' : '새 자료를 경험에 반영할 수 있어요.',
        partial:hero ? '자료는 잘 저장됐어요.' : '새 자료를 경험에 반영할 수 있어요.',running:'자료에서 경험을 정리하고 있어요.',
        prepared:'준비한 경험 정리를 이어갈 수 있어요.',error:'멈춘 경험 정리를 이어갈 수 있어요.',
        zero:'자료를 읽었지만 활용할 경험을 찾지 못했어요.',ready:'정리한 경험 목록을 확인해 주세요.',
        unavailable:'경험 정리 상태를 확인하지 못했어요.',loading:'경험 정리 상태를 확인하고 있어요.'};
      const descriptions = {empty:'이력서·이전 지원서·프로젝트 기록을 추가하면 원문 근거와 함께 경험을 정리할 수 있어요.',
        invite:`저장된 취업 자료 ${n}개에서 맡은 일·행동·결과를 모아볼 수 있어요.`,
        partial:`저장된 취업 자료 ${n}개 중 미정리 자료 ${pendingCount}개를 반영해요. 기존 경험과 직접 고친 내용은 유지돼요.`,
        running:`자료 ${n}개 · 읽기 완료 ${count(view.completed)}개 · 진행·준비 ${count(view.active)}개 · 미분석 ${pendingCount}개 · 오류 ${count(view.errors)}개`,
        prepared:'작업 준비를 마쳤고 자동 진행은 멈춰 있어요. Codex에서 계속하거나 ‘이어서 정리’를 눌러 실행할 수 있어요.',
        error:`자료 ${n}개와 기존 정리 결과는 유지돼요. 오류·미완료 자료부터 이어서 정리할 수 있어요.`,
        zero:`자료 ${count(view.completed)}개를 읽었어요. 본인이 맡은 일이나 판단이 드러나는 활동 기록을 몇 줄 추가해 보세요.`,
        ready:'원문과 정리 결과는 유지돼요. 목록을 다시 확인하거나 원문 자료를 볼 수 있어요.',
        unavailable:'원문 저장 실패를 뜻하지 않아요. 상태를 다시 확인하면 다음 행동을 안내해요.'};
      preparationTitle.textContent = titles[view.kind] || titles.loading;
      preparationCopy.textContent = descriptions[view.kind] || '';
      preparationCopy.hidden = !hero && newMaterials;
      preparationSources.hidden = !hero && newMaterials;
      const phase = {experiences:'경험과 원문 근거 정리 중',organize:'경험별로 묶는 중',keywords:'직무·강점 키워드 정리 중',preferences:'추천 조건 확인 중',jobs:'맞춤 공고 찾는 중',done:'정리 마무리 중'}[view.pipeline?.phase] || '경험과 원문 근거 정리 중';
      preparationStatus.textContent = view.kind === 'running' ? phase
        : view.kind === 'unavailable' ? text(view.request_error)
        : view.kind === 'error' ? text(view.pipeline?.error || list(view.jobs).find(job => ['error','failed'].includes(job.status))?.error)
        : ['invite','partial'].includes(view.kind) ? '기존 Codex 로그인과 사용량으로 정리해요.' : '';
      if (readOnly) preparationStatus.textContent = '미리보기에서는 AI 정리를 실행하지 않아요.';
      preparationStatus.hidden = !preparationStatus.textContent;
      const labels = {empty:'자료 추가',invite:hero ? '경험 정리 시작' : '새 자료 반영',partial:hero ? '경험 정리 시작' : '새 자료 반영',
        prepared:'이어서 정리',error:'이어서 정리',zero:'기억나는 활동 적기',unavailable:'정리 상태 다시 확인',ready:'목록 새로고침'};
      preparationPrimary.textContent = labels[view.kind] || '';
      preparationPrimary.hidden = !labels[view.kind];
      const ai = ['invite','partial','prepared','error'].includes(view.kind);
      preparationPrimary.disabled = !!view.busy || analysisRequested || ai && readOnly;
      preparationReadFailure.hidden = !hero || problem.hidden;
      preparationReadMessage.textContent = preparationReadFailure.hidden ? '' : problem.textContent;
      retryList.disabled = loading || pending;
    }
    async function runPreparationAction() {
      const view = preparationView();
      if (!alive || preparationPrimary.disabled) return;
      if (view.kind === 'empty') return addMaterials();
      if (view.kind === 'zero') return addNote();
      if (view.kind === 'unavailable') return refreshPreparation();
      if (view.kind === 'ready') return load();
      if (!['invite','partial','prepared','error'].includes(view.kind) || readOnly || view.busy || analysisRequested) return;
      analysisRequested = true; renderPreparation();
      try {await analyze();}
      catch (error) {if (alive) {preparation = {...view,request_error:text(error.message)};}}
      finally {if (alive) {analysisRequested = false; renderPreparation();}}
    }
    const onResize = () => syncLayout(); mobile?.addEventListener?.('change',onResize);
    function publish() {for (const listener of subscribers) listener({loaded:!!data,stats:data?.stats,revision:data?.revision,busy:loading || pending});}
    function sync() {
      root.setAttribute('aria-busy',String(loading || pending));
      reload.disabled = loading || pending; searchButton.disabled = loading || pending;
      personal.disabled = pending || !!currentDialog;
      organize.disabled = pending || readOnly || !!currentDialog;
      previous.disabled = loading || pending || offset <= 0;
      next.disabled = loading || pending || !data || offset + data.items.length >= data.total;
      selection.hidden = !organizing || !selected.size; selectionText.textContent = `${selected.size}개 선택`;
      merge.disabled = pending || readOnly || selected.size < 2;
      clear.disabled = pending;
      for (const check of rows.querySelectorAll('input')) check.disabled = !organizing || readOnly || pending;
      renderPreparation();
      publish();
    }
    function renderList(force = false) {
      sync(); if (!data) return;
      stats.textContent = `경험 ${count(data.stats?.representatives)}개${count(data.stats?.review_count) ? ` · 확인 필요 ${count(data.stats.review_count)}개` : ''}`;
      pageText.textContent = data.total ? `${offset + 1}–${Math.min(offset + data.items.length,data.total)} / ${data.total}개` : '0개';
      pages.hidden = data.total <= 20;
      const signature = JSON.stringify([data.items,[...selected.keys()],readOnly,query,includePersonal,organizing]);
      // Background reads must not remove a focused checkbox or detail button.
      if (!force && (listSignature === signature || rows.contains(document.activeElement))) return;
      listSignature = signature;
      const scroll = mobile?.matches && mobileDetail ? listScroll : rows.scrollTop;
      rows.replaceChildren();
      const groups = new Map();
      for (const [key,label,description] of sections) {
        const items = data.items.filter(item => sectionFor(item) === key);
        if (!items.length) continue;
        const section = el('section','experience-priority-section'); section.dataset.priority = key;
        const heading = el('div','experience-priority-heading');
        const name = el('h3','',label); name.id = `experience-priority-${key}`;
        section.setAttribute('aria-labelledby',name.id);
        heading.append(name,el('span','experience-priority-count',String(items.length)));
        const content = el('div','experience-priority-items'); section.append(heading,content); rows.append(section); groups.set(key,content);
      }
      for (const item of data.items) {
        const row = el('article','experience-catalog-row'); row.dataset.experienceId = text(item.id);
        const check = el('input'); check.type = 'checkbox'; check.checked = selected.has(item.id); check.disabled = readOnly || pending;
        check.setAttribute('aria-label',`${text(item.title)} 합칠 경험으로 선택`);
        check.addEventListener('change', () => {if (!organizing || pending || readOnly) return; if (check.checked) selected.set(item.id,item); else selected.delete(item.id); sync();});
        const choose = el('label','experience-catalog-check'); choose.hidden = !organizing;
        check.disabled = !organizing || readOnly || pending; choose.append(check,el('span','sr-only','합칠 경험 선택'));
        const body = el('div','experience-catalog-copy');
        const open = button(item.title || '제목 없는 경험', control => {listOrigin = control; return select(item.id,{reveal:true});},'experience-catalog-name');
        open.setAttribute('aria-current',String(item.id === selectedId));
        open.title = text(item.title);
        const label = el('span','experience-catalog-importance',importance(item)); label.dataset.source = item.importance_source || 'default';
        body.append(open);
        const meta = el('div','experience-card-meta');
        meta.append(el('span','',`자료 ${count(item.document_count)}개`),label);
        if (item.scope === 'personal') meta.append(el('span','','개인 보관'));
        if (count(item.review_count)) meta.append(el('span','experience-catalog-review','확인 필요'));
        body.append(meta);
        const folder = el('span','experience-folder-mini'); folder.setAttribute('aria-hidden','true');
        row.dataset.selected = String(item.id === selectedId);
        row.append(choose,folder,body); groups.get(sectionFor(item)).append(row);
      }
      if (!data.items.length && query) {
        const empty = el('div','experience-catalog-empty');
        empty.append(el('h3','','찾는 경험이 없어요.'),el('p','','다른 이름으로 찾거나 검색어를 지워 보세요.'));
        rows.append(empty);
      }
      rows.scrollTop = scroll;
    }
    function emptyDetail(message = '왼쪽에서 경험을 선택해 주세요.') {
      detailStatus.textContent = '';
      const empty = el('div','experience-detail-empty');
      const art = el('span','experience-folder-art'); art.setAttribute('aria-hidden','true');
      empty.append(art,el('p','',message)); detailBody.replaceChildren(empty);
    }
    function markSelection() {
      for (const row of rows.querySelectorAll('.experience-catalog-row')) {
        const current = row.dataset.experienceId === selectedId;
        row.dataset.selected = String(current); row.querySelector('.experience-catalog-name')?.setAttribute('aria-current',String(current));
      }
    }
    function sourceReferences(claim, host, {experienceId,scope = false,navigate = true} = {}) {
      const references = list(claim.evidence).filter(ref => ref && typeof ref === 'object');
      if (claim.source_quote && !references.some(ref => text(ref.quote || ref.source_quote) === text(claim.source_quote))) {
        const source = el('div','experience-source-reference');
        source.append(el('p','experience-source-label','기록에 저장된 인용'),el('blockquote','',claim.source_quote)); host.append(source);
      }
      for (const [index,ref] of references.entries()) {
        const title = text(ref.title).trim() || text(ref.document_title).trim() || (ref.document_id && sourceName(ref.document_id)) || (ref.conversation_id ? '대화에서 저장된 인용' : `연결된 원문 ${index + 1}`);
        const source = el('div','experience-source-reference');
        const sourceHeading = el('div','experience-source-heading');
        sourceHeading.append(el('span','experience-source-label',title));
        if (navigate && ref.document_id && typeof evidenceCallback === 'function') {
          const open = button('원문 보기', () => evidenceCallback(ref.document_id,{includePersonal:scope,experienceId}),'link-button experience-source-open');
          open.setAttribute('aria-label',`${title} 원문 보기`); sourceHeading.append(open);
        }
        source.append(sourceHeading);
        if (ref.quote || ref.source_quote) source.append(el('blockquote','',ref.quote || ref.source_quote));
        host.append(source);
      }
    }
    function readFacts(result, scope) {
      const facts = el('div','experience-read-facts');
      function renderClaim(claim) {
        const row = el('article','experience-read-claim'); row.dataset.claimId = text(claim.id);
        row.append(el('p','experience-catalog-claim-content',claim.content));
        if (claim.uncertainty) row.append(el('p','experience-catalog-review',`확인 필요 · ${text(claim.uncertainty)}`));
        sourceReferences(claim,row,{experienceId:result.item.id,scope});
        if (claim.id != null && text(claim.id)) {
          const link = el('a','text-link experience-record-open','이 기록 수정');
          link.href = '#profile?tab=keywords&view=records&record=' + encodeURIComponent(text(claim.id));
          row.append(link);
        }
        return row;
      }
      for (const [key,label] of Object.entries(aspects).filter(([key]) => key !== 'decision')) {
        const entries = result.claims.filter(c => (c.aspect === 'decision' ? 'judgment' : aspects[c.aspect] ? c.aspect : 'context') === key);
        if (!entries.length) continue;
        const section = el('section','experience-fact-section'); section.append(el('h3','',label));
        const content = el('div','experience-fact-content');
        content.append(...entries.slice(0,2).map(renderClaim));
        if (entries.length > 2) {
          const more = el('details','experience-read-details');
          more.append(el('summary','',`나머지 기록 ${entries.length - 2}개`),...entries.slice(2).map(renderClaim));
          content.append(more);
        }
        section.append(content); facts.append(section);
      }
      if (!result.claims.length) facts.append(el('p','help','아직 연결된 기록이 없어요.'));
      return facts;
    }
    function renderSelected(result) {
      const item = result.item;
      detailBody.replaceChildren(); detailStatus.textContent = '';
      const heading = el('div','experience-detail-heading');
      const name = el('h3','experience-catalog-detail-title',item.title);
      const map = button('지도에서 보기', () => typeof onSelectMap === 'function' ? onSelectMap(item.id) : showInMap(item),'link-button');
      const edit = button('내용 수정',control => openDetail(item.id,{returnFocus:control,edit:true}));
      heading.append(name,edit); detailBody.append(heading);
      const meta = el('div','experience-detail-meta');
      const priority = button(importance(item),control => openDetail(item.id,{returnFocus:control,edit:true}),'button secondary');
      priority.setAttribute('aria-label',`${importance(item)} · ${text(item.title)} 중요도·활용 변경`); priority.dataset.source = item.importance_source || 'default';
      meta.append(priority,el('span','',item.scope === 'personal' ? '개인 보관 · 지원서 작성 범위 밖'
        : item.use_for_applications === false ? '지원서 작성에 사용 안 함' : '지원서 작성에 사용'));
      detailBody.append(meta);
      if (item.uncertainty) detailBody.append(el('p','experience-catalog-review',`확인 필요 · ${text(item.uncertainty)}`));
      if (item.summary && !result.claims.some(claim => text(claim.content) === text(item.summary))) {
        detailBody.append(el('p','experience-summary-preview',item.summary));
      }
      detailBody.append(readFacts(result,includePersonal && selectedScope));
      if (list(item.labels).length) {
        const labels = el('p','experience-related-labels',list(item.labels).map(label => label.term).filter(Boolean).join(' · '));
        labels.setAttribute('aria-label','관련 키워드'); detailBody.append(labels);
      }
      const controls = el('div','experience-detail-actions');
      controls.append(map,
        button(`전체 근거·경험 나누기 (${result.claims.length})`,control => openDetail(item.id,{returnFocus:control,section:'claims'}),'link-button'),
        button(`변경 이력·되돌리기 (${result.history.length})`,control => openDetail(item.id,{returnFocus:control,section:'history'}),'link-button'));
      detailBody.append(controls);
    }
    function applySelected(result, {automatic = false} = {}) {
      if (!selectedId || result.item.id !== selectedId || result.item.scope === 'personal' && (!includePersonal || !selectedScope)) return;
      const signature = JSON.stringify([result.item,result.claims,result.history]);
      detailData = result;
      if (signature === detailSignature) {detailStatus.textContent = ''; return;}
      if (automatic && detailBody.contains(document.activeElement)) {
        detailStatus.replaceChildren(el('span','','저장된 경험이 바뀌었어요. '),button('최신 상세 보기', () => {
          if (detailData) {detailSignature = JSON.stringify([detailData.item,detailData.claims,detailData.history]); renderSelected(detailData);}
        })); return;
      }
      detailSignature = signature; renderSelected(result);
    }
    async function readSelected({automatic = false} = {}) {
      if (!alive || !selectedId) return null;
      const id = selectedId, scope = includePersonal && selectedScope;
      if (detailRequest && detailRequest.id === id && detailRequest.scope === scope) return detailRequest.promise;
      const epoch = ++viewEpoch, request = {id,scope,promise:null}; detailRequest = request;
      if (!automatic || !detailData) detailStatus.textContent = '경험과 근거를 불러오고 있어요.';
      detail.setAttribute('aria-busy','true');
      request.promise = (async () => {
        try {
          const result = validateRevision(await post(endpoint,{action:'detail',id,include_personal:scope}));
          if (!alive || epoch !== viewEpoch || selectedId !== id || scope !== (includePersonal && selectedScope)) return null;
          if (!result.item || result.item.id !== id || !Array.isArray(result.claims) || !Array.isArray(result.history)) throw new Error('경험 상세 응답을 확인하지 못했어요.');
          if (result.item.scope === 'personal' && !scope) throw new Error('개인 보관 경험은 보기 옵션에서 직접 표시한 뒤 선택해 주세요.');
          if (data && result.revision < data.revision) throw new Error('목록이 더 최근에 바뀌었어요. 최신 상세를 다시 확인해 주세요.');
          if (detailData && result.revision < detailData.revision) return null;
          applySelected(result,{automatic}); return result;
        } catch (error) {
          if (!alive || epoch !== viewEpoch) return null;
          if (error.status === 404 || error.status === 403 || !detailData) {
            detailData = null; detailSignature = '';
            emptyDetail('선택한 경험이 없거나 현재 범위에서 볼 수 없어요. 목록에서 다른 경험을 선택해 주세요.');
          }
          detailStatus.replaceChildren(el('span','',`상세를 확인하지 못했어요. ${text(error.message)} `),button('상세 다시 불러오기', () => readSelected()));
          return null;
        } finally {
          if (detailRequest === request) detailRequest = null;
          if (alive && epoch === viewEpoch) detail.setAttribute('aria-busy','false');
        }
      })();
      return request.promise;
    }
    // includePersonal is a visibility hint, never consent to expand the list scope.
    // URL selection can restrict an opted-in scope; only the visible checkbox opts in.
    async function select(id, {includePersonal:requestedScope,reveal = false} = {}) {
      if (!alive) return null;
      const nextId = text(id), scope = includePersonal && requestedScope !== false;
      // Reapplying the same URL during a state refresh must not undo mobile Back.
      if (nextId && (nextId !== selectedId || scope !== selectedScope || reveal)) {
        if (!mobile?.matches || !mobileDetail) {listScroll = rows.scrollTop; pageScroll = window.scrollY || 0;}
        mobileDetail = true;
      } else if (!nextId) mobileDetail = false;
      syncLayout();
      if (reveal && mobile?.matches && !back.hidden) {
        back.focus({preventScroll:true});
        back.scrollIntoView?.({block:'nearest'});
      }
      if (nextId === selectedId && scope === selectedScope && detailData) return detailData;
      if (nextId === selectedId && detailRequest?.scope === scope) return detailRequest.promise;
      const changedId = nextId !== selectedId;
      selectedId = nextId; selectedScope = scope; viewEpoch++; detailRequest = null;
      detailData = null; detailSignature = ''; emptyDetail(); markSelection();
      if (changedId) onSelection(selectedId);
      if (!selectedId) {detail.setAttribute('aria-busy','false'); return null;}
      return readSelected();
    }
    async function load({automatic = false,afterSave = false} = {}) {
      if (!alive) return;
      if (pending && !afterSave) {needsRefresh = true; return;}
      const epoch = ++readEpoch, scope = includePersonal, q = query, requestedOffset = offset;
      loading = true; if (!automatic) {problem.hidden = true; status.textContent = '경험을 불러오고 있어요.';} sync();
      try {
        const result = validateRevision(await post(endpoint,{action:'list',include_personal:scope,q,offset:requestedOffset,limit:20}));
        if (!alive || epoch !== readEpoch || scope !== includePersonal || q !== query) return;
        if (!Array.isArray(result.items) || !Number.isInteger(result.total)) throw new Error('경험 목록 응답을 확인하지 못했어요.');
        if (data && result.revision < data.revision) return;
        const priorRevision = data?.revision;
        data = result; offset = count(result.offset);
        if (!result.items.length && offset > 0 && result.total <= offset) {offset = Math.max(0,Math.floor((result.total - 1) / 20) * 20); return load({automatic,afterSave});}
        status.textContent = readOnly ? '미리보기에서는 경험을 수정하지 않아요.' : '';
        problem.hidden = true; renderList(); markSelection();
        if (selectedId && !currentDialog && (!detailData || detailData.revision < result.revision || result.revision !== priorRevision)) readSelected({automatic:true});
      } catch (error) {
        if (alive && epoch === readEpoch) {problem.textContent = `경험을 불러오지 못했어요. ${text(error.message)}`; problem.hidden = false; status.textContent = '목록 새로고침으로 다시 확인하세요. 입력한 내용은 유지돼요.';}
      } finally {if (alive && epoch === readEpoch) {loading = false; sync();}}
    }
    function changed(revision) {
      window.dispatchEvent(new CustomEvent('careerroom:experience-catalog-changed',{detail:{revision}}));
    }
    function dialog(title, returnFocus = document.activeElement) {
      if (currentDialog) return null;
      const modal = el('dialog','experience-catalog-dialog');
      const heading = el('div','experience-catalog-dialog-heading'), name = el('h2','',title);
      name.id = 'experience-catalog-dialog-title'; modal.setAttribute('aria-labelledby',name.id);
      const owner = {modal,dirty:false,busy:false,receipt:null,revision:null,closed:false,scope:includePersonal};
      const close = button('닫기', () => requestClose()); heading.append(name,close);
      const body = el('div','experience-catalog-dialog-body'), message = el('p','inline-error'); message.hidden = true; message.setAttribute('role','alert');
      const feedback = el('div','experience-catalog-feedback'); feedback.setAttribute('aria-live','polite');
      modal.append(heading,body,message,feedback); Object.assign(owner,{body,message,feedback,close});
      const discard = el('div','experience-catalog-confirm'); discard.hidden = true;
      discard.append(el('p','','저장하지 않은 내용을 버리고 닫을까요?'),button('계속 편집', () => {discard.hidden = true; close.focus();}),
        button('내용 버리고 닫기', () => {owner.dirty = false; modal.close();})); modal.append(discard);
      function requestClose() {if (owner.busy) return; if (owner.dirty) {discard.hidden = false; discard.querySelector('button')?.focus();} else modal.close();}
      modal.addEventListener('cancel', event => {event.preventDefault(); requestClose();});
      modal.addEventListener('close', () => {
        owner.closed = true; detailEpoch++; if (currentDialog === owner) currentDialog = null; modal.remove(); sync();
        if (returnFocus?.isConnected) returnFocus.focus({preventScroll:true});
        if (alive && selectedId && data && (!detailData || detailData.revision < data.revision)) readSelected({automatic:true});
      });
      currentDialog = owner; document.body.append(modal); modal.showModal(); close.focus(); sync(); return owner;
    }
    function showError(owner,error) {owner.message.textContent = text(error.message); owner.message.hidden = false;}
    function lock(owner,value) {
      owner.busy = value; pending = value; owner.modal.setAttribute('aria-busy',String(value));
      for (const control of owner.modal.querySelectorAll('button,input,textarea,select')) control.disabled = value || control.dataset.readOnly === 'true';
      sync();
    }
    async function mutate(owner, payload, onSuccess, refreshVersion) {
      if (!alive || owner.closed || owner.busy || pending || readOnly || owner.conflicted) return;
      const intent = {...payload,revision:owner.revision,include_personal:owner.scope};
      const key = JSON.stringify(intent);
      // A timeout can follow a successful write. Only an identical intent may reuse its ID.
      if (!owner.receipt || owner.receipt.key !== key) owner.receipt = {key,payload:{...intent,request_id:crypto.randomUUID()}};
      lock(owner,true); owner.message.hidden = true; owner.feedback.replaceChildren(el('p','help','변경을 저장하고 있어요.'));
      let result;
      try {
        result = validateRevision(await post(endpoint,owner.receipt.payload));
        if (!alive || owner.closed) return;
        owner.dirty = false; owner.receipt = null;
        notify(list(result.export_warnings).length
          ? `경험은 저장했어요. ${list(result.export_warnings).map(warning => text(warning.error)).join(' ')}`
          : '경험 변경을 저장했어요.');
      } catch (error) {
        if (!alive || owner.closed) return;
        showError(owner,error); owner.feedback.replaceChildren();
        if (error.status === 409) {
          owner.conflicted = true;
          owner.message.textContent = '다른 곳에서 경험이 바뀌었어요. 작성한 내용은 그대로 있어요. 최신 상태를 확인한 뒤 다시 저장하세요.';
          owner.feedback.append(button('작성 내용 유지하고 최신 상태 확인', async () => {
            if (owner.busy) return;
            lock(owner,true);
            try {await refreshVersion(); owner.receipt = null; owner.conflicted = false; owner.message.hidden = true;}
            catch (readError) {showError(owner,readError);}
            finally {if (!owner.closed) lock(owner,false);}
          }));
        } else owner.feedback.append(el('p','help','같은 내용으로 다시 저장하면 중복 변경을 피할 수 있어요.'));
      } finally {if (!result) {if (alive && !owner.closed) lock(owner,false); else pending = false;}}
      if (result && alive && !owner.closed) {
        owner.feedback.replaceChildren(); changed(result.revision);
        try {
          needsRefresh = false; await load({afterSave:true});
          await onSuccess(result);
        } finally {if (!owner.closed) lock(owner,false); else {pending = false; sync();}}
      } else if (needsRefresh && alive) {needsRefresh = false; load({automatic:true});}
    }
    function showLatest(owner,result) {
      owner.revision = validateRevision(result).revision;
      owner.feedback.replaceChildren(el('p','help',result.item
        ? `현재 저장된 제목: ${text(result.item.title)} · ${importance(result.item)}. 작성한 내용을 확인하고 저장을 다시 눌러 주세요.`
        : '최신 목록을 확인했어요. 선택한 경험을 확인하고 합치기를 다시 눌러 주세요.'));
    }
    async function openDetail(id, {include_personal,returnFocus,edit = false,section} = {}) {
      if (!alive || !id || currentDialog) return;
      const owner = dialog('경험 자세히',returnFocus); if (!owner) return;
      const scope = includePersonal && include_personal !== false; owner.scope = scope;
      const read = () => post(endpoint,{action:'detail',id,include_personal:scope});
      async function fill() {
        const epoch = ++detailEpoch; owner.body.replaceChildren(el('p','help','경험과 근거를 불러오고 있어요.')); owner.message.hidden = true;
        try {
          const result = validateRevision(await read());
          if (!alive || owner.closed || epoch !== detailEpoch) return;
          if (!result.item || result.item.id !== id || !Array.isArray(result.claims) || !Array.isArray(result.history)) throw new Error('경험 상세 응답을 확인하지 못했어요.');
          if (result.item.scope === 'personal' && !scope) throw new Error('개인 보관 경험은 보기 옵션에서 직접 표시한 뒤 선택해 주세요.');
          owner.revision = result.revision; owner.body.replaceChildren(); owner.feedback.replaceChildren(); owner.dirty = false; owner.conflicted = false;
          renderDetail(owner,result,read,fill,edit,section); applySelected(result);
        } catch (error) {if (alive && !owner.closed && epoch === detailEpoch) {showError(owner,error); owner.body.replaceChildren(button('상세 다시 불러오기',fill));}}
      }
      await fill();
    }
    function renderDetail(owner,result,read,fill,edit = false,section) {
      const item = result.item;
      owner.body.append(el('h3','experience-catalog-detail-title',item.title));
      const editor = el('details','experience-edit-section'); editor.open = edit;
      editor.append(el('summary','','제목·설명·중요도 수정'));
      const form = el('form','experience-catalog-edit');
      const titleInput = el('input'); titleInput.name = 'title'; titleInput.required = true; titleInput.maxLength = 200; titleInput.value = text(item.title);
      const summary = el('textarea'); summary.name = 'summary'; summary.rows = 3; summary.value = text(item.summary);
      const priority = el('select'); priority.name = 'importance';
      for (const [value,label] of [['','미설정'],['1','1 · 가볍게'],['2','2 · 보조'],['3','3 · 보통'],['4','4 · 중요'],['5','5 · 가장 중요']]) {
        const option = el('option','',label); option.value = value; priority.append(option);
      }
      priority.value = item.importance_source === 'user' && Number.isInteger(item.importance) ? String(item.importance) : '';
      const priorityNote = el('p','help',importance(item));
      form.append(field('경험 제목 · 나를 설명하는 키워드',titleInput),field('짧은 설명',summary),field('내가 정한 중요도',priority),priorityNote,
        el('p','help','미설정은 보통 크기로 보여요. 중요도는 선호이며 사실 여부나 실력 점수가 아니에요.'));
      let usage = null;
      if (typeof item.use_for_applications === 'boolean') {
        usage = el('input'); usage.type = 'checkbox'; usage.name = 'use_for_applications'; usage.checked = item.use_for_applications;
        const label = el('label','experience-catalog-scope'); label.append(usage,el('span','','지원서 작성에 사용')); form.append(label);
        if (item.scope === 'personal') {usage.disabled = true; usage.dataset.readOnly = 'true'; form.append(el('p','help','개인 보관 범위는 그대로 유지돼요.'));}
      }
      const save = el('button','button','경험 저장'); save.type = 'submit';
      const reload = button('최신 내용으로 다시 불러오기', () => {
        if (!owner.dirty) return fill();
        const confirm = el('div','experience-catalog-confirm');
        confirm.append(el('p','','작성 중인 내용을 버리고 저장된 내용을 불러올까요?'),button('계속 편집', () => {confirm.remove(); reload.focus();}),
          button('내용 버리고 불러오기', () => {owner.receipt = null; fill();})); owner.feedback.replaceChildren(confirm);
      });
      const formActions = el('div','button-row'); formActions.append(save,reload); form.append(formActions);
      const initialPriority = priority.value;
      let priorityChanged = false;
      priority.addEventListener('change', () => {priorityChanged = true;});
      if (readOnly) {for (const control of [...form.querySelectorAll('input,textarea,select'),save]) {control.disabled = true; control.dataset.readOnly = 'true';}}
      form.addEventListener('input', () => {owner.dirty = true;}); form.addEventListener('change', () => {owner.dirty = true;});
      function edits() {
        const changes = {};
        if (titleInput.value.trim() !== text(item.title)) changes.title = titleInput.value.trim();
        if (summary.value.trim() !== text(item.summary)) changes.summary = summary.value.trim();
        if (priorityChanged || priority.value !== initialPriority) changes.importance = priority.value === '' ? null : Number(priority.value);
        if (usage && item.scope !== 'personal' && usage.checked !== item.use_for_applications) changes.use_for_applications = usage.checked;
        return changes;
      }
      function requireSaved() {
        if (!Object.keys(edits()).length) return true;
        showError(owner,new Error('제목·설명·중요도 변경을 먼저 저장한 뒤 나누거나 되돌려 주세요.')); return false;
      }
      form.addEventListener('submit', event => {
        event.preventDefault(); if (!titleInput.value.trim()) {showError(owner,new Error('경험 제목을 적어 주세요.')); titleInput.focus(); return;}
        const changes = edits();
        if (!Object.keys(changes).length) {owner.feedback.replaceChildren(el('p','help','바뀐 내용이 없어요.')); return;}
        return mutate(owner,{action:'update',id:item.id,changes},fill,async () => showLatest(owner,await read()));
      });
      editor.append(form); owner.body.append(editor);
      if (list(item.labels).length) {
        const labels = el('details','experience-catalog-extra'); labels.append(el('summary','','관련 직무·기술·강점'));
        for (const label of item.labels) labels.append(el('p','help',label.term)); owner.body.append(labels);
      }
      const claims = el('details','experience-catalog-claims'); claims.append(el('summary','',`원문 근거 · 세부 내용 ${result.claims.length}개`));
      claims.open = section === 'claims';
      const claimChoices = new Map();
      for (const claim of result.claims) {
        const row = el('article','experience-catalog-claim');
        const check = el('input'); check.type = 'checkbox'; check.disabled = readOnly;
        check.setAttribute('aria-label',`${text(claim.content)} 다른 경험으로 나눌 내용 선택`);
        if (readOnly) check.dataset.readOnly = 'true'; claimChoices.set(claim.id,check);
        const label = el('label','experience-catalog-scope'); label.append(check,el('span','',aspects[claim.aspect] || '세부 내용'));
        row.append(label,el('p','experience-catalog-claim-content',claim.content));
        check.addEventListener('change', () => {owner.dirty = true;});
        if (claim.uncertainty) row.append(el('p','experience-catalog-review',`확인 필요 · ${text(claim.uncertainty)}`));
        sourceReferences(claim,row,{experienceId:item.id,scope:owner.scope,navigate:false});
        claims.append(row);
      }
      if (!result.claims.length) claims.append(el('p','help','아직 연결된 세부 내용이 없어요. 기존 자료 정리 상태를 확인하세요.'));
      const splitName = el('input'); splitName.maxLength = 200; splitName.placeholder = '예: 좌석 예약 오류 개선';
      splitName.addEventListener('input', () => {owner.dirty = true;});
      const splitControls = el('details','experience-catalog-extra'); splitControls.append(el('summary','','일부 내용을 다른 경험으로 나누기'),
        el('p','help','위에서 나눌 내용을 고르고 새 경험 제목을 적으세요. 원문 근거는 함께 유지돼요.'),field('새 경험 제목',splitName));
      const split = button('선택한 내용 나누기', () => {
        if (!requireSaved()) return;
        const ids = [...claimChoices].filter(([,check]) => check.checked).map(([id]) => id);
        if (!ids.length || ids.length >= result.claims.length || !splitName.value.trim()) {
          showError(owner,new Error('새 제목과 나눌 내용을 선택해 주세요. 기존 경험에도 내용을 하나 이상 남겨 주세요.')); return;
        }
        const newTitle = splitName.value.trim();
        confirmation(owner,`선택한 내용 ${ids.length}개를 ‘${newTitle}’ 경험으로 나눌까요?`, '이 내용으로 나누기', () => {
          if (!requireSaved()) return;
          const currentIds = [...claimChoices].filter(([,check]) => check.checked).map(([id]) => id);
          if (splitName.value.trim() !== newTitle || JSON.stringify(currentIds) !== JSON.stringify(ids)) {
            owner.feedback.replaceChildren(); showError(owner,new Error('선택한 내용이나 새 제목이 바뀌었어요. 나누기를 다시 확인해 주세요.')); return;
          }
          return mutate(owner,{action:'split',id:item.id,claim_ids:ids,title:newTitle},fill,async () => showLatest(owner,await read()));
        });
      }); split.disabled = readOnly; if (readOnly) split.dataset.readOnly = 'true'; splitControls.append(split); claims.append(splitControls); owner.body.append(claims);
      const history = el('details','experience-catalog-extra'); history.append(el('summary','',`변경 이력 ${result.history.length}건`));
      history.open = section === 'history';
      for (const event of result.history) {
        const row = el('div','experience-catalog-history'); row.append(el('p','',`${actions[event.action] || '경험 변경'}${event.created_at ? ' · ' + text(event.created_at) : ''}`));
        if (event.id && event.action !== 'undo' && event.undone !== true && !event.undone_by && event.action !== 'migrate') {
          const undo = button('이 변경 되돌리기', () => {if (requireSaved()) confirmation(owner,'이 변경을 되돌릴까요? 이후 변경과 충돌하면 저장되지 않아요.','변경 되돌리기',
            () => {if (requireSaved()) return mutate(owner,{action:'undo',event_id:event.id},async () => {owner.dirty = false; owner.modal.close();},async () => showLatest(owner,await read()));});});
          undo.disabled = readOnly; if (readOnly) undo.dataset.readOnly = 'true'; row.append(undo);
        }
        history.append(row);
      }
      owner.body.append(history);
    }
    function confirmation(owner,message,label,run) {
      if (owner.busy || readOnly) return;
      const box = el('div','experience-catalog-confirm'); box.setAttribute('role','group'); box.setAttribute('aria-label','변경 확인');
      const cancel = button('취소', () => box.remove());
      box.append(el('p','',message),cancel,button(label,run,'button')); owner.feedback.replaceChildren(box); cancel.focus();
    }
    async function openMerge() {
      if (!organizing || readOnly || pending || selected.size < 2 || !data) return;
      const items = [...selected.values()];
      if (new Set(items.map(item => item.scope)).size > 1) {problem.textContent = '개인 보관과 취업 자료는 따로 합쳐 주세요.'; problem.hidden = false; return;}
      const owner = dialog('선택한 경험 합치기'); if (!owner) return;
      owner.revision = data.revision;
      owner.body.append(el('p','','같은 활동을 설명하는 경험끼리 합쳐 주세요. 원문과 세부 근거는 보존돼요. 중요도가 다르면 다시 확인해야 해요.'));
      const names = el('ul'); for (const item of items) names.append(el('li','',item.title)); owner.body.append(names);
      const submit = button('이 경험들을 하나로 합치기', () => mutate(owner,{action:'merge',ids:items.map(item => item.id)},async result => {
        selected.clear(); renderList(true); owner.modal.close(); if (result.item?.id) await select(result.item.id);
      },async () => {
        const latest = validateRevision(await post(endpoint,{action:'list',include_personal:includePersonal,q:query,offset,limit:20}));
        showLatest(owner,latest);
      }),'button'); owner.body.append(submit);
    }
    tools.addEventListener('submit', event => {event.preventDefault(); query = search.value.trim(); offset = 0; load();});
    search.addEventListener('input', () => {
      if (searchHost && mobileDetail && mobile?.matches) {mobileDetail = false; syncLayout();}
      clearTimeout(timer); timer = setTimeout(() => {query = search.value.trim(); offset = 0; load();},250);
    });
    function setPersonalVisibility(value) {
      if (pending || currentDialog || typeof value !== 'boolean') {personal.checked = includePersonal; return;}
      personal.checked = value; if (includePersonal === value) return;
      includePersonal = value; selected.clear(); offset = 0; data = null; listSignature = ''; rows.replaceChildren();
      viewEpoch++; detailRequest = null; selectedScope = includePersonal; detailData = null; detailSignature = '';
      emptyDetail(selectedId ? '선택한 경험을 현재 범위에서 다시 확인해요.' : undefined); detail.setAttribute('aria-busy','false'); load();
    }
    personal.addEventListener('change', () => setPersonalVisibility(personal.checked));
    const beforeUnload = event => {if (currentDialog?.dirty || pending) {event.preventDefault(); event.returnValue = '';}};
    window.addEventListener('beforeunload',beforeUnload);
    const poll = setInterval(() => {if (active && !pending) load({automatic:true});},15000);
    function updateReadOnly() {
      readOnly = state.demo?.enabled === true || state.demo === true || state.experience_catalog?.read_only === true || preparation?.read_only === true;
    }
    return {
      setActive(value) {const became = value && !active; active = value; if (became) load({automatic:true});},
      setPreparation(next) {
        if (!alive) return;
        preparation = next; updateReadOnly(); sync();
      },
      update(nextState) {
        state = nextState; updateReadOnly(); renderPreparation();
        const stamp = JSON.stringify([state.experience_catalog,state.material_pipeline,state.materials?.counts,state.materials?.documents?.map(d => [d.id,d.sha256,d.scope,d.status]),state.memories?.map(m => [m.id,m.status])]);
        if (stateStamp !== stamp) {stateStamp = stamp; if (active || !data) load({automatic:true});}
      },
      refresh:load, select, openDetail, setSearchHost, setPersonalVisibility, isPersonalVisible:()=>includePersonal,
      subscribe(listener) {subscribers.add(listener); listener({loaded:!!data,stats:data?.stats,revision:data?.revision,busy:loading || pending}); return () => subscribers.delete(listener);},
      unmount() {alive = false; readEpoch++; detailEpoch++; viewEpoch++; clearTimeout(timer); clearInterval(poll); mobile?.removeEventListener?.('change',onResize); window.removeEventListener('beforeunload',beforeUnload); currentDialog?.modal.close(); subscribers.clear();}
    };
  }
  window.CareerExperienceCatalog = {mount,importance};
})();
