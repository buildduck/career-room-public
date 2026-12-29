'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  let state = { product_mode: 'career', materials: null, profile: {}, jobs: [], applications: [], sources: [], codex: {}, tasks: [], memories: [], conversations: [], workspace: {}, settings: {} };
  let token = null, tokenPromise = null, polling = false, loaded = false, profileDirty = false, profileFilled = false;
  const signatures = new Map();
  let selectedMaterialId = '', selectedJobId = '', materialOffset = 0, materialQueryStamp = '';
  const mobileJobs = window.matchMedia('(max-width: 820px)');
  let pendingJobFocus = '';
  let experienceView = 'cards', recordsView = false, recordsReturnHash = '#profile?tab=keywords';
  let mapHandoff = null;
  const personalMaterialAccess = new Set();
  const navigationViews = new Map(); let routedHash = '', sourceJump = null, sourceReturnState = null, appliedExperienceRoute = '', evidenceNavigation = 0;
  let materialView = 'map';
  try { materialView = localStorage.getItem('careerroom.material-view') === 'list' ? 'list' : 'map'; } catch {}
  let experienceMap, careerDiscovery, careerExperiences, experienceCatalog, experienceGuidance, careerUpdates, profileSummary;
  let homeExperienceState = null, homeKeywordState = null, homeCatalogState = null, homeExperienceSubscription;
  function syncMaterialView() {
    const career = !isSpace(), showMap = career && experienceView === 'map';
    const parent = career ? $('experience-map-slot') : $('materials-panel');
    if ($('materials-map').parentElement !== parent) parent.append($('materials-map'));
    $('materials-map').hidden = career ? !showMap : materialView !== 'map';
    $('experience-map-slot').hidden = !showMap;
    $('experience-catalog').hidden = showMap;
    $('experience-toolbar').dataset.mode = showMap ? 'map' : 'list';
    $('experience-map-search').hidden = !showMap;
    $('experience-list-search').hidden = showMap;
    const viewLinks = [$('map-back-link'), $('library-map-link')];
    viewLinks[Number(showMap)].setAttribute('aria-current','page');
    viewLinks[Number(!showMap)].removeAttribute('aria-current');
    $('materials-list-view').hidden = !career && materialView !== 'list';
    const switcher = $('materials-map-view').parentElement, heading = $('materials-title').closest('.section-heading');
    const sidebar = document.querySelector('.materials-sidebar');
    if (career) {if (heading.parentElement !== sidebar) sidebar.prepend(heading,switcher);}
    else if (heading.parentElement !== $('materials-panel')) $('materials-panel').prepend(heading,switcher);
    switcher.hidden = career;
    $('materials-map-view').hidden = career;
    $('materials-table-view').hidden = career;
    $('materials-map-view').setAttribute('aria-pressed', String(materialView === 'map'));
    $('materials-table-view').setAttribute('aria-pressed', String(materialView === 'list'));
    $('materials-title').textContent = career ? '원문 자료' : materialView === 'map' ? '내 경험 지도' : '보관한 원문 자료';
    $('materials-title').nextElementSibling.textContent = '자료를 선택하면 원문을 확인할 수 있어요.';
    syncLibraryGuidance();
    experienceMap?.setActive(loaded && document.body.dataset.view === 'profile' && (career ? !$('library-keywords').hidden && showMap : !$('library-files').hidden && materialView === 'map'));
  }

  function syncLibraryGuidance() {
    const host = $('library-experience-guidance');
    const tab = document.body.dataset.libraryTab || 'keywords';
    const current = $(`library-${tab}`);
    if (current && host.previousElementSibling !== current) current.after(host);
    // The empty catalog already has an organize action. Keep failures visible.
    // The experience catalog owns its preparation state; do not duplicate the CTA.
    host.hidden = isSpace() || tab === 'profile' || tab === 'keywords' ||
      (tab === 'files' && $('library-files').dataset.readingLinkedSource === 'true');
  }

  const labels = { home: '홈', memory: '내 경험·근거', assistant: '대화 보관함', jobs: '공고 찾기', profile: '내 자료', applications: '지원서', settings: '설정', tutorial: '처음 사용 안내' };
  const isSpace = () => state.product_mode === 'space';
  const productName = () => isSpace() ? '나의 공간' : 'CareerRoom';
  const statuses = { queued:'대기 중', pending:'대기 중', running:'진행 중', processing:'진행 중', completed:'완료', complete:'완료', done:'완료', succeeded:'완료', success:'완료', failed:'실패', error:'오류', draft:'초안', ready:'준비됨', connected:'연결됨', disconnected:'연결 안 됨', synced:'동기화 완료', syncing:'동기화 중', idle:'대기', active:'활성' };
  const kinds = { saramin:'사람인', wanted:'원티드', greenhouse:'Greenhouse', lever:'Lever', manual:'수동 등록' };
  const fits = { high:['잘 맞아요','fit-high'], medium:['검토해 볼 만해요','fit-medium'], low:['차이가 커요','fit-low'], unknown:['판단 정보 부족','fit-unknown'] };
  const text = (value) => value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value);
  const arr = (value) => Array.isArray(value) ? value : [];
  const el = (tag, cls, value) => { const node = document.createElement(tag); if (cls) node.className = cls; if (value != null) node.textContent = text(value); return node; };
  function safeUrl(value) { try { const u = new URL(value); return ['https:', 'http:'].includes(u.protocol) && !u.username && !u.password ? u.href : null; } catch { return null; } }
  function link(label, url, cls = 'text-link') { const a = el('a', cls, label); a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; return a; }
  function button(label, action, cls = 'button') { const b = el('button', cls, label); b.type = 'button'; b.addEventListener('click', () => action(b)); return b; }
  function error(key, message) {
    let box = document.getElementById(`error-${key}`);
    document.getElementById(`dialog-error-${key}`)?.remove();
    if (!message) { box?.remove(); return; }
    if (!box) { box = el('div', 'error-banner'); box.id = `error-${key}`; box.setAttribute('role', 'alert'); $('errors').append(box); }
    box.replaceChildren(el('span', '', message), button('닫기', () => box.remove(), ''));
    const dialog = document.querySelector('dialog[open]');
    if (dialog) { const inline = el('p','inline-error',message); inline.id = `dialog-error-${key}`; inline.setAttribute('role','alert'); (dialog.querySelector('form') || dialog).append(inline); }
  }
  let noticeTimer;
  function notify(message) {
    clearTimeout(noticeTimer);
    const box = $('notice');
    const dismiss = () => { clearTimeout(noticeTimer); box.hidden = true; };
    const close = button('닫기', dismiss, 'notice-close');
    close.setAttribute('aria-label', '알림 닫기');
    box.replaceChildren(el('span', '', message), close); box.hidden = false;
    noticeTimer = setTimeout(dismiss, 8000);
  }
  async function request(path, options = {}) {
    const {timeoutMs = 25000, ...fetchOptions} = options;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(path, { credentials:'same-origin', cache:'no-store', ...fetchOptions, signal: controller.signal });
      const raw = await response.text(); let data;
      try { data = raw ? JSON.parse(raw) : {}; } catch { throw new Error(`서버 응답을 읽을 수 없습니다 (HTTP ${response.status}).`); }
      if (!response.ok) { const err = new Error(text(data.error || data.detail || data.message || `요청 실패 (HTTP ${response.status})`)); err.status = response.status; err.data = data; throw err; }
      return data;
    } catch (e) { if (e.name === 'AbortError') throw new Error('응답 시간이 초과되었습니다. 연결을 확인해 주세요.'); throw e; }
    finally { clearTimeout(timeout); }
  }
  async function session() {
    if (token) return token;
    if (!tokenPromise) tokenPromise = request('/api/session').then(data => { if (!data.token) throw new Error('세션 토큰이 없습니다. 페이지를 새로고침해 주세요.'); token = data.token; return token; }).finally(() => { tokenPromise = null; });
    return tokenPromise;
  }
  async function post(path, data = {}, timeoutMs = 25000) {
    const t = await session(); error('session',null);
    return request(path, { method:'POST', headers:{ 'Content-Type':'application/json', 'X-Career-Token':t }, body:JSON.stringify(data), timeoutMs });
  }
  async function action(key, control, run) {
    if (!control || control.disabled) return;
    control.disabled = true; const original = control.textContent; const isButton = control.tagName === 'BUTTON'; if (isButton) control.textContent = '처리 중…'; error(key, null);
    try { await run(); await refresh(); } catch (e) { error(key, e.message || '요청 중 오류가 발생했습니다.'); }
    finally { control.disabled = false; if (isButton) control.textContent = original; }
  }
  async function copyText(value) {
    if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(value); return; }
    const area = el('textarea','clipboard-fallback'); area.value = value; document.body.append(area); area.select();
    const copied = document.execCommand('copy'); area.remove();
    if (!copied) throw new Error('복사 권한을 확인하거나 본문을 직접 선택해 복사하세요.');
  }
  function submittedVersion(a) {
    const box = el('details','extra-panel submitted-version');
    box.append(el('summary','','실제 제출본 등록 · 선택'));
    box.append(el('p','help','답변 수정은 Codex에서 진행하세요. 여기는 외부에서 실제 제출한 본문을 별도 버전으로 보관하는 곳입니다. 이 등록으로 지원 상태가 바뀌거나 회사에 전송되지 않습니다.'));
    const form = el('form'); const label = el('label','','제출한 Markdown 본문 · 선택'); const input = el('textarea'); input.rows = 6;
    input.placeholder = '비워 두면 현재 저장된 지원서를 제출본으로 등록합니다.'; label.append(input);
    const result = el('p','help'); result.setAttribute('role','status');
    let requestId = null; let previousMarkdown;
    const save = el('button','button secondary','제출본 등록'); save.type = 'submit';
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (!requestId || previousMarkdown !== input.value) { requestId = crypto.randomUUID(); previousMarkdown = input.value; }
      action(`submitted-${a.id}`, save, async () => {
        const payload = { request_id:requestId }; if (input.value.trim()) payload.markdown = input.value;
        try {
          const meta = await post(`/api/applications/${encodeURIComponent(a.id)}/submitted-version`, payload);
          result.textContent = `제출본 등록 완료 · ${text(meta.id || meta.version_id || meta.version?.id || '저장됨')}`;
          input.value = ''; requestId = null; box.open = false; signatures.delete('applications');
          notify(result.textContent);
        } catch (e) {
          if ([404,405,501].includes(e.status)) throw new Error('이 서버는 제출본 등록을 지원하지 않습니다. 제출본 보관은 Codex에 요청하세요.');
          throw e;
        }
      });
    });
    form.append(label,save,result); box.append(form); return box;
  }
  function empty(title, description, actions = []) {
    const node = el('div', 'empty'); node.append(el('h3','',title),el('p','',description),...actions); return node;
  }
  function route() {
    const incomingHash = location.hash;
    const navigationChanged = incomingHash !== routedHash;
    if (routedHash && incomingHash !== routedHash) {
      evidenceNavigation++;
      navigationViews.set(routedHash,{scroll:window.scrollY,focus:document.activeElement?.id || '',
        query:$('materials-search').value,filter:$('materials-filter').value,offset:materialOffset,selected:selectedMaterialId});
      if (navigationViews.size > 60) navigationViews.delete(navigationViews.keys().next().value);
    }
    const savedNavigation = incomingHash !== routedHash ? navigationViews.get(incomingHash) : null;
    const [name, query = ''] = location.hash.slice(1).split('?');
    const requested = Object.hasOwn(labels, name) ? name : 'home';
    const params = new URLSearchParams(query);
    const legacyMemory = requested === 'memory' && loaded && !isSpace();
    const spaceExperience = requested === 'profile' && params.get('tab') === 'experiences' && loaded && isSpace();
    const oldKeywordLink = requested === 'profile' && params.get('labels') === '1';
    const keywordSettings = oldKeywordLink || (requested === 'jobs' && params.get('view') === 'keywords');
    const view = oldKeywordLink ? 'jobs' : requested === 'assistant' && loaded && !isSpace() ? 'home' : legacyMemory ? 'profile' : spaceExperience ? 'memory' : requested;
    const oldRecords = loaded && !isSpace() && (legacyMemory || (view === 'profile' && params.get('tab') === 'experiences'));
    const tab = oldRecords ? 'keywords' : ['files','experiences','keywords','profile'].includes(params.get('tab')) ? params.get('tab') : isSpace() ? 'files' : 'keywords';
    const wasRecordsView = recordsView;
    recordsView = !isSpace() && (oldRecords || tab === 'keywords' && params.get('view') === 'records');
    if (recordsView && !wasRecordsView && routedHash.startsWith('#profile?tab=keywords') && !routedHash.includes('view=records')) recordsReturnHash = routedHash;
    const previous = document.body.dataset.view, previousExperienceView = experienceView;
    const leavingKeywordSettings = !$('job-keyword-settings').hidden && !keywordSettings;
    const catalog = state.experience_catalog;
    const defaultMap = loaded && !isSpace() && incomingHash === '#profile' &&
      (catalog?.representatives || 0) > (catalog?.pending || 0);
    experienceView = defaultMap || params.get('view') === 'map' ? 'map' : 'cards';
    document.body.dataset.experienceView = experienceView;
    document.body.dataset.view = view;
    document.body.dataset.libraryTab = tab;
    if (defaultMap) history.replaceState(history.state,'','#profile?tab=keywords&view=map');
    else if (oldKeywordLink) history.replaceState(history.state,'','#jobs?view=keywords');
    else if (oldRecords) {params.set('tab','keywords'); params.set('view','records'); history.replaceState(history.state,'','#profile?'+params);}
    else if (spaceExperience) history.replaceState(history.state,'','#memory');
    else if ((loaded || requested !== 'assistant') && !Object.hasOwn(labels,name)) history.replaceState(history.state,'',`#${view}`);
    else if (requested === 'assistant' && loaded && !isSpace()) history.replaceState(history.state,'','#home');
    Object.keys(labels).forEach(key => { $(`view-${key}`).hidden = key !== view; });
    if (!isSpace()) {
      $('library-experiences').append($('view-memory'));
      $('view-memory').hidden = view !== 'profile' || !recordsView;
    } else if ($('view-memory').parentElement !== $('view-profile').parentElement) {
      $('view-assistant').before($('view-memory'));
    }
    for (const button of document.querySelectorAll('[data-library-tab]')) {
      const selected = button.dataset.libraryTab === tab;
      button.setAttribute('aria-selected',String(selected)); button.tabIndex = selected ? 0 : -1;
      $(`library-${button.dataset.libraryTab}`).hidden = !selected;
    }
    if (!isSpace()) {
      $('library-keywords').hidden = tab !== 'keywords' || recordsView;
      $('library-experiences').hidden = view !== 'profile' || !recordsView;
      $('tab-keywords').setAttribute('aria-controls',recordsView ? 'library-experiences' : 'library-keywords');
      $('library-experiences').setAttribute('aria-labelledby','tab-keywords');
      $('records-back-link').href = recordsReturnHash;
      if (loaded && recordsView) {
        const target = params.get('record') || '';
        if (target && target !== memoryBrowse.targetRecord) {
          memoryBrowse.targetRecord = target; $('memory-assignment').value = 'all'; $('memory-search').value = '';
          readMemories(false);
        } else if (!target && memoryBrowse.targetRecord) {
          memoryBrowse.targetRecord = ''; $('memory-assignment').value = 'unassigned';
          memoryBrowse.items = []; memoryBrowse.total = 0; memoryBrowse.hasMore = false;
          readMemories(false);
        } else if (!memoryBrowse.remote || !wasRecordsView) readMemories(false);
      }
    }
    document.querySelectorAll('[data-view]').forEach(a => { const active = a.dataset.view === view; a.classList.toggle('active', active); if (active) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
    $('jobs-browse').hidden = keywordSettings;
    const savedJobs = !isSpace() && (params.get('view') === 'saved' || params.has('job'));
    $('jobs-saved-panel').hidden = !isSpace() && !savedJobs;
    $('jobs-view-nav').hidden = isSpace();
    $('career-discovery').hidden = savedJobs;
    for (const [tabLink,selected] of [[$('jobs-saved-tab'),savedJobs],[$('jobs-recommended-tab'),!savedJobs]]) {
      if (selected) tabLink.setAttribute('aria-current','page');
      else tabLink.removeAttribute('aria-current');
    }
    $('job-keyword-settings').hidden = !keywordSettings;
    $('breadcrumb').textContent = keywordSettings ? '공고 찾기 / 추천 키워드' : labels[view];
    document.title = view === 'home' ? productName() : `${$('breadcrumb').textContent} · ${productName()}`;
    if (previous !== view) { window.scrollTo({top:0,behavior:'instant'}); document.querySelector('.sidebar').dataset.expanded='false'; $('nav-toggle').setAttribute('aria-expanded','false'); }
    if (loaded && view === 'applications') renderApplications();
    if (loaded && view === 'jobs' && incomingHash !== routedHash) renderJobs();
    if (loaded && view === 'profile' && tab === 'files') {
      if (savedNavigation && !sourceJump) {
        $('materials-search').value = savedNavigation.query; $('materials-filter').value = savedNavigation.filter;
        materialOffset = savedNavigation.offset; selectedMaterialId = savedNavigation.selected;
        materialQueryStamp = ''; renderMaterials(savedNavigation.offset);
      }
      const source = params.get('source');
      const doc = state.materials?.documents?.find(item => item.id === source);
      const personalAllowed = sourceJump?.id === source && sourceJump.personalAllowed;
      if (source && (source !== selectedMaterialId || sourceJump || !doc)) {
        selectedMaterialId = source;
        if (doc && (doc.scope !== 'personal' || personalAllowed || personalMaterialAccess.has(source))) {
          if (doc.scope === 'personal') personalMaterialAccess.add(source);
          $('materials-search').value = '';
          $('materials-filter').value = doc.status !== 'active' ? 'all' : doc.scope === 'personal' ? 'personal' : 'active';
          materialQueryStamp = '';
          renderMaterials(undefined,source);
        } else {
          const note = el('p','help',doc ? '개인 보관 자료예요. 아래 버튼을 눌러 원문을 확인하세요.' : '선택한 원문을 현재 자료에서 찾을 수 없어요. 자료 목록에서 확인해 주세요.');
          $('material-preview').replaceChildren(note);
          if (doc) {selectedMaterialId='';$('material-preview').append(button('이 개인 보관 원문 열기',()=>{
            sourceJump={id:source,personalAllowed:true}; route();
          },'button secondary'));} else {
            const browse = el('a','text-link','원문 자료 목록 열기');
            browse.href = '#profile?tab=files';
            $('material-preview').append(browse);
          }
        }
      }
      sourceJump = null;
    }
    const experienceId = view === 'profile' && tab === 'keywords' && !recordsView && params.get('experience');
    syncExperienceViewLinks(experienceId);
    const experienceReturn = $('source-return-experience'), applicationReturn = $('source-return-application');
    experienceReturn.hidden = !(view === 'profile' && tab === 'files' && params.get('returnExperience'));
    applicationReturn.hidden = !(view === 'profile' && tab === 'files' && params.get('returnApplication'));
    const readingLinkedSource = params.has('source') && (!experienceReturn.hidden || !applicationReturn.hidden);
    $('library-files').dataset.readingLinkedSource = String(readingLinkedSource);
    if (!experienceReturn.hidden) {
      experienceReturn.href = '#profile?tab=keywords&experience=' + encodeURIComponent(params.get('returnExperience'));
      experienceReturn.onclick=()=>{if(sourceReturnState){$('materials-search').value=sourceReturnState.query;$('materials-filter').value=sourceReturnState.filter;materialOffset=sourceReturnState.offset;selectedMaterialId=sourceReturnState.selected;materialQueryStamp='';renderMaterials(materialOffset);sourceReturnState=null;}};
    }
    if (!applicationReturn.hidden) applicationReturn.href='#applications?application='+encodeURIComponent(params.get('returnApplication'))+'&question='+encodeURIComponent(params.get('returnQuestion') || '1');
    syncMaterialView();
    if (loaded && view === 'profile' && tab === 'keywords' && !recordsView) {
      if (experienceView === 'map') {
        const handedOffScope = mapHandoff?.hash === incomingHash ? mapHandoff.scope : undefined;
        // Personal visibility may come from the other visible view, never from a bookmark.
        if (experienceId && appliedExperienceRoute !== incomingHash) {
          experienceMap?.focusExperience(experienceId,{include_personal:handedOffScope ?? experienceMap.isPersonalVisible()});
        } else if (!experienceId) {
          if (typeof handedOffScope === 'boolean') experienceMap?.setPersonalVisibility(handedOffScope);
          if (defaultMap && experienceMap?.hasSelection() || previousExperienceView === 'map' && appliedExperienceRoute) {
            experienceMap?.clearExperienceFocus();
          }
        }
        mapHandoff = null;
      } else if (experienceId) experienceCatalog?.select?.(experienceId,{reveal:appliedExperienceRoute !== incomingHash});
    }
    if (loaded || !experienceId) appliedExperienceRoute = experienceId ? incomingHash : '';
    routedHash = location.hash;
    const restorationHash = routedHash;
    if (savedNavigation) requestAnimationFrame(()=>{
      if (location.hash !== restorationHash) return;
      window.scrollTo({top:savedNavigation.scroll,behavior:'instant'});
      const target = document.getElementById(savedNavigation.focus);
      if (target?.getClientRects().length) target.focus({preventScroll:true});
      else if (leavingKeywordSettings && view === 'jobs') jobsSettingsReturnTarget().focus({preventScroll:true});
      else if (view === 'jobs' && params.has('job') && mobileJobs.matches) focusJobDetail(false);
    });
    if (!savedNavigation && navigationChanged && view === 'jobs' && params.has('job') && mobileJobs.matches) {
      requestAnimationFrame(() => {
        if (location.hash !== restorationHash) return;
        if (!focusJobDetail()) pendingJobFocus = restorationHash;
      });
    }
    if (view === 'profile' && recordsView && params.get('record')) requestAnimationFrame(()=>document.getElementById('memory-'+params.get('record'))?.scrollIntoView({block:'center'}));
    if (!savedNavigation && navigationChanged) {
      if (keywordSettings) $('job-keywords-heading').focus();
      else if (leavingKeywordSettings && view === 'jobs') jobsSettingsReturnTarget().focus();
      if (readingLinkedSource && window.matchMedia('(max-width: 760px)').matches) {
        const target = experienceReturn.hidden ? applicationReturn : experienceReturn;
        requestAnimationFrame(() => {
          if (location.hash !== restorationHash) return;
          target.focus({preventScroll:true});
          target.scrollIntoView({block:'start',behavior:'instant'});
        });
      }
      if (view === 'profile' && tab === 'keywords' && !recordsView && !defaultMap && previousExperienceView !== experienceView &&
          (experienceView === 'map' || !experienceId || !window.matchMedia('(max-width: 760px)').matches)) {
        const target = experienceView === 'map' ? $('library-map-link') : $('map-back-link');
        target.focus({preventScroll:true});
        window.scrollTo({top:0,behavior:'instant'});
      }
    }
    experienceCatalog?.setActive(loaded && view === 'profile' && tab === 'keywords' && !recordsView && experienceView !== 'map');
    careerUpdates?.setActive(view === 'settings');
  }
  function syncExperienceViewLinks(id) {
    const selection = id ? '&experience=' + encodeURIComponent(id) : '';
    $('map-back-link').href = '#profile?tab=keywords' + selection;
    $('library-map-link').href = '#profile?tab=keywords&view=map' + selection;
  }
  function changed(key, value, render) { const serialized = JSON.stringify(value); if (signatures.get(key) !== serialized) { signatures.set(key, serialized); render(); } }
  function renderProduct() {
    document.body.dataset.product = isSpace() ? 'space' : 'career';
    $('brand-name').textContent = $('crumb-brand').textContent = productName();
    labels.memory = isSpace() ? '나의 기억' : '정리한 경험';
    labels.profile = isSpace() ? '기본 정보·자료' : '내 자료';
    document.querySelectorAll('[data-space-only]').forEach(node => { node.hidden = !isSpace(); });
    document.querySelectorAll('[data-career-only]').forEach(node => { node.hidden = isSpace(); });
    document.querySelectorAll('[data-career-label]').forEach(node => { node.textContent = isSpace() ? node.dataset.spaceLabel : node.dataset.careerLabel; });
    $('profile-form').hidden = !isSpace();
    $('profile-summary').hidden = isSpace();
    experienceCatalog?.setSearchHost(isSpace() ? null : $('experience-list-search'));
    route();
  }
  function renderMaterials(restoreOffset, jumpId) {
    if (typeof restoreOffset !== 'number') restoreOffset = undefined;
    const materials = state.materials;
    const counts = $('materials-counts'), list = $('materials-list');
    counts.replaceChildren(); list.replaceChildren();
    const preview = $('material-preview'); preview.replaceChildren(el('p','help','자료를 선택하면 원문을 확인할 수 있어요.'));
    if (!materials || !Array.isArray(materials.documents)) {
      $('materials-status').textContent = '이 서버는 저장 자료 요약을 제공하지 않습니다. 기본 정보·자료에서 가져오기를 관리하고 Codex에서 자료를 확인하세요.';
      $('materials-structure').textContent = '추가 구조 요약이 없습니다.';
      return;
    }
    const q = $('materials-search').value.trim().toLocaleLowerCase();
    const filter = $('materials-filter').value;
    const documents = materials.documents.filter(doc => {
      const matchScope = filter === 'all' || (filter === 'active' ? doc.status === 'active' : doc.scope === filter && doc.status === 'active');
      return matchScope && (!q || [doc.title,doc.source?.title,doc.source?.path,doc.source?.folder,doc.doc_type,doc.source?.project].some(v=>text(v).toLocaleLowerCase().includes(q)));
    });
    const queryStamp = JSON.stringify([q,filter,documents.map(d=>d.id)]);
    if (queryStamp !== materialQueryStamp) {materialOffset = 0; materialQueryStamp = queryStamp;}
    if (restoreOffset !== undefined) materialOffset=restoreOffset;
    if (jumpId) {const index=documents.findIndex(doc=>doc.id===jumpId);if(index>=0)materialOffset=Math.floor(index/20)*20;}
    materialOffset = Math.max(0, Math.min(materialOffset, Math.floor(Math.max(0,documents.length - 1) / 20) * 20));
    $('materials-filter-result').textContent = `${documents.length}개${q ? ' · 검색 결과' : ''}`;
    const pages = $('materials-pages'); pages.replaceChildren(); pages.hidden = documents.length <= 20;
    const movePage = delta => {materialOffset += delta * 20; selectedMaterialId = ''; renderMaterials(); $('materials-list').scrollIntoView({block:'start'});};
    const back = button('이전',()=>movePage(-1),'button secondary'), forward = button('다음',()=>movePage(1),'button secondary');
    back.disabled = materialOffset === 0; forward.disabled = materialOffset + 20 >= documents.length;
    pages.append(back,el('span','help',`${materialOffset + 1}–${Math.min(materialOffset + 20,documents.length)} / ${documents.length}`),forward);
    for (const [key, label] of [['active','현재 자료'],['shared','지원서에 활용'],['personal','개인 보관'],['superseded','이전 버전']]) {
      const group = el('div'); const value = materials.counts?.[key];
      group.append(el('dt','',label), el('dd','',Number.isInteger(value) && value >= 0 ? `${value}개` : '미확인')); counts.append(group);
    }
    $('materials-status').textContent = materials.documents.length ? '지원서에 활용할 자료와 개인 보관 자료를 구분해요. 인터넷에 공개되지 않아요.' : '아직 가져온 원문이 없습니다. 폴더 자료를 가져오거나 Codex에 자료 폴더 경로를 전달하세요.';
    const types = { resume:'이력서', portfolio:'포트폴리오', experience:'경험 기록', application:'지원서', posting:'공고', reference:'참고자료', other:'참고자료', codex_history:'Codex 사용자 이야기' };
    const shown = documents.slice(materialOffset, materialOffset + 20);
    // A shared source can be previewed on entering the list. Personal sources
    // are only read after the user selects them. Never read all documents.
    if (!isSpace() && loaded && document.body.dataset.view === 'profile' && !$('library-files').hidden && !new URLSearchParams(location.hash.split('?')[1] || '').has('source') && !shown.some(doc => doc.id === selectedMaterialId)) {
      selectedMaterialId = shown.find(doc => doc.scope === 'shared')?.id || '';
    }
    for (const doc of shown) {
      const item = el('details',`material-item${doc.status === 'superseded' ? ' superseded' : ''}`);
      const source = doc.source || {};
      const path = text(source.path);
      const summary = el('summary');
      const fileIcon = el('span','material-file-icon',path.split('.').pop()?.toUpperCase().slice(0,4) || 'DOC'); fileIcon.setAttribute('aria-hidden','true'); summary.append(fileIcon);
      const originalName = source.title || doc.title || path.split(/[\\/]/).pop() || doc.id || '자료';
      const displayName = originalName.replace(/\.[^.]+$/, '').replace(/^EXP\d+[_ ]*/, '').replace(/^\d{8}[_ ]*/, '').replace(/_(활용본|증빙요약|OCR원문)$/, '').replace(/_/g,' ');
      const name = el('span','material-name',displayName); name.title = originalName;
      summary.append(name,el('span','help',doc.status === 'superseded' ? '이전 버전' : doc.scope === 'personal' ? '개인 보관' : types[doc.doc_type] || '자료'));
      const metadata = el('dl','material-metadata');
      if (doc.doc_type === 'codex_history') {
        metadata.append(el('dt','','원래 프로젝트'),el('dd','',source.project),el('dt','','원래 대화'),el('dd','',source.session_id));
      }
      for (const [label, value] of [['자료 유형',types[doc.doc_type] || doc.doc_type],['출처 폴더',source.folder],['파일 경로',path],['원문 길이',Number.isInteger(doc.length) ? `${doc.length.toLocaleString('ko-KR')}자` : null],['자료 ID',doc.id],['정정 대상',doc.supersedes],['SHA-256',doc.sha256]]) {
        if (value == null || value === '') continue;
        metadata.append(el('dt','',label),el('dd','',value));
      }
      const reader = el('div','material-reader'), raw = el('pre','material-source'), progress = el('p','material-reader-status help');
      progress.setAttribute('role','status');
      const paper = el('article','material-document'); paper.setAttribute('aria-label','읽기용 문서');
      const original = el('details','material-original'); original.append(el('summary','','저장 원문 그대로 보기'),raw);
      const pageStatus = el('span','material-page-status');
      const limitations = el('p','help');
      let chunk = 0, chunkCount = 0, readRevision = 0;
      const load = async index => {
        const revision = ++readRevision;
        progress.hidden = false; progress.textContent = '자료를 불러오고 있어요.'; progress.classList.remove('inline-error');
        let result;
        try {
          result = await post('/api/materials/read', {document_id:doc.id,chunk_index:index,include_personal:doc.scope === 'personal'});
        } catch (error) {
          if (revision !== readRevision) return;
          progress.textContent = error.message || '자료를 불러오지 못했어요.';
          progress.classList.add('inline-error');
          throw error;
        }
        if (revision !== readRevision) return;
        if (typeof result.text !== 'string' || !Number.isInteger(result.chunk_count)) {
          progress.textContent = '원문 응답을 확인하지 못했어요.'; progress.classList.add('inline-error');
          throw new Error(progress.textContent);
        }
        chunk = result.chunk_index; chunkCount = result.chunk_count;
        raw.textContent = result.text;
        paper.replaceChildren(readableMaterial(result.text));
        progress.textContent = ''; progress.hidden = true;
        pageStatus.textContent = `${chunk + 1} / ${chunkCount}`;
        limitations.textContent = result.limitations || '저장한 참고 원문이에요. 개인 사실로 확인된 자료라는 뜻은 아니에요.';
        previous.disabled = chunk === 0; next.disabled = chunk + 1 >= chunkCount;
        controls.hidden = chunkCount <= 1;
      };
      const move = async (b, index) => {
        await action(`material-${doc.id}`, b, () => load(index));
        previous.disabled = chunk === 0; next.disabled = chunk + 1 >= chunkCount;
      };
      const previous = button('이전 부분', b => move(b, chunk - 1), 'button secondary small');
      const next = button('다음 부분', b => move(b, chunk + 1), 'button secondary small');
      const controls = el('div','button-row material-page-controls'); controls.hidden = true; controls.append(previous,pageStatus,next);
      reader.append(progress,paper,controls,original);
      item.dataset.documentId = doc.id;
      const content = el('div','material-detail-content');
      const info = el('details','material-preview-info');
      info.append(el('summary','','출처·보관 정보'),limitations,metadata,button('저장 원문 보기', b => action(`material-${doc.id}`, b, () => load(0)), 'button secondary small'));
      const previewHeading = el('div','material-preview-heading');
      const previewIcon = el('span','material-file-icon',fileIcon.textContent); previewIcon.setAttribute('aria-hidden','true');
      previewHeading.append(previewIcon,el('h3','material-preview-title',displayName));
      content.append(previewHeading,reader,info);
      item.append(summary,content); list.append(item);
      summary.addEventListener('click',()=>{if(doc.scope==='personal')personalMaterialAccess.add(doc.id);});
      item.addEventListener('toggle', () => {
        if (!item.isConnected || !list.contains(item)) return;
        if (item.open) {
          selectedMaterialId = doc.id;
          const [currentView,currentQuery=''] = location.hash.slice(1).split('?');
          const params = new URLSearchParams(currentQuery);
          // A queued native toggle can arrive after the user has followed a return link.
          if (currentView === 'profile' && params.get('tab') === 'files' && document.body.dataset.view === 'profile' && document.body.dataset.libraryTab === 'files') {
            params.set('source',doc.id);
            history.replaceState(history.state,'','#profile?' + params);routedHash=location.hash;
          }
          for (const sibling of list.querySelectorAll('details[open]')) if (sibling !== item) sibling.open = false;
          preview.replaceChildren(content);
          // Read just the selected source through the existing scoped reader.
          if (!raw.textContent && !item.dataset.reading) {
            item.dataset.reading = 'true';
            load(0).catch(e => { progress.hidden = false; progress.textContent = e.message; progress.classList.add('inline-error'); })
              .finally(() => {delete item.dataset.reading;});
          }
        } else if (content.parentElement === preview) {
          content.remove(); item.append(content);
          if (!list.querySelector('details[open]')) preview.replaceChildren(el('p','help','자료를 선택하면 원문을 확인할 수 있어요.'));
        }
      });
      if (selectedMaterialId === doc.id && (doc.scope !== 'personal' || personalMaterialAccess.has(doc.id))) item.open = true;
    }
    if (!documents.length) list.append(empty(q ? '일치하는 자료가 없어요' : '이 범위에 저장된 자료가 없어요', q ? '다른 검색어를 입력하거나 사용 범위를 바꿔 보세요.' : '파일·폴더나 경험 기록을 가져와 시작하세요.',[button('자료 가져오기',()=>tutorial.addMaterials(),'button secondary')]));
    const structure = materials.structure;
    $('materials-structure').textContent = structure && typeof structure === 'object' ? JSON.stringify(structure,null,2) : '이 서버는 추가 구조 요약을 제공하지 않습니다. 위 목록에서 각 자료의 출처·범위·정정 관계를 확인하세요.';
  }
  function renderDemo() {
    const samples = state.demo?.import_mode === 'synthetic_samples';
    $('import-folder').readOnly = samples;
    $('import-pick').textContent = samples ? '샘플 폴더 고르기' : '폴더 고르기';
    if (samples) $('import-folder').value = text(state.demo.import_folder);
  }
  const hasSavedAnswer = application => arr(application.answers).some(answer => text(answer.text).trim()) || !!text(application.text).trim();
  const applicationTime = application => Date.parse(application.updated_at || application.created_at) || 0;
  const savedApplicationForJob = job => state.applications.filter(application =>
    !application.hidden && String(application.job_id) === String(job.id) && hasSavedAnswer(application)
  ).sort((a,b) => applicationTime(b) - applicationTime(a))[0];
  function jobApplicationLink(job) {
    const application = savedApplicationForJob(job);
    if (!application) return null;
    const anchor = el('a','button','작성한 지원서 열기');
    anchor.href = '#applications?application=' + encodeURIComponent(application.id);
    anchor.id = 'job-application-' + job.id;
    return anchor;
  }
  async function copyJobWritingRequest(job) {
    await copyText(`${window.CareerTutorial.writingPrompt}\n\n지원할 공고 ID: ${text(job.id)}\n회사: ${text(job.company)}\n직무: ${text(job.title)}\n원본: ${safeUrl(job.url) || '저장한 공고 원문 참고'}\n\n저장한 키워드와 원문 근거로 지원 조건을 확인하고, 실제 경험에 근거해 지원서를 작성해 주세요. 확인되지 않은 경험과 성과는 만들지 말고 필요한 지원 문항을 먼저 확인해 주세요.`);
    notify('이 공고의 작성 요청을 복사했어요. Codex에 붙여 넣고 지원 문항을 보내세요.');
  }
  function jobRouteId() {
    const [section, query] = location.hash.slice(1).split('?');
    return section === 'jobs' ? new URLSearchParams(query).get('job') || '' : '';
  }
  function jobsSettingsReturnTarget() {
    return Array.from(document.querySelectorAll('#job-keywords-entry, #job-keywords-setup'))
      .find(element => element.getClientRects().length) || $('jobs-recommended-tab');
  }
  function returnToSavedJobs() {
    if (history.state?.jobsListOrigin) history.back();
    else { history.replaceState(null,'','#jobs?view=saved'); route(); }
  }
  function focusJobDetail(scroll = true) {
    const heading = document.querySelector('#jobs-list .job-card:not([hidden]) h3, #jobs-list .job-missing h3');
    if (!heading) return false;
    if (scroll) $('jobs-list').scrollIntoView({block:'start',behavior:'instant'});
    heading.focus({preventScroll:true});
    return true;
  }
  function renderJobs() {
    const q = $('job-search').value.trim().toLocaleLowerCase();
    const requested = isSpace() ? '' : jobRouteId();
    const stored = state.jobs.filter(job => !job.recommendation && !job.hidden);
    const matches = stored.filter(job => [job.title,job.company,job.location].some(value => text(value).toLocaleLowerCase().includes(q)));
    const jobs = requested && stored.some(job => String(job.id) === requested) && !matches.some(job => String(job.id) === requested)
      ? [...matches,stored.find(job => String(job.id) === requested)] : matches;
    $('list-count').textContent = matches.length;
    $('jobs-filter-status').hidden = !q || !!requested;
    $('jobs-saved-total').textContent = $('jobs-saved-space-count').textContent = String(stored.length);
    $('view-jobs').dataset.jobScreen = requested ? 'detail' : 'list';
    $('jobs-list').replaceChildren(...jobs.map(j => {
      const card = el('article','job-card');
      const top = el('div','card-top'); top.append(el('span','company',j.company || '회사명 미입력'));
      const ai = j.ai && fits[j.ai.fit] ? j.ai : null;
      if (ai && ai.gate === 'fail') { card.classList.add('gate-fail'); top.append(el('span','pill gate-fail-pill','지원 조건 불일치')); }
      else if (ai) top.append(el('span',`pill ${fits[ai.fit][1]}`,ai.overall != null ? `${fits[ai.fit][0]} · ${ai.overall}점` : fits[ai.fit][0]));
      const title = el('h3','',j.title || '공고명 미입력');
      title.tabIndex = -1;
      card.append(top,title);
      if (j.duplicate_of) card.append(el('p','help','⚠ 이미 넣어 둔 공고와 같은 회사·직무예요. 필요 없으면 하나는 무시해도 돼요.'));
      const meta = el('div','job-meta'); meta.append(el('span','',j.location || '지역 미확인'),el('span','',`마감 · ${j.deadline || '미확인'}`)); card.append(meta);
      if (ai) {
        if (ai.gate === 'fail' || ai.gate === 'check') {
          const gate = el('div',`gate-block ${ai.gate === 'fail' ? 'gate-no' : 'gate-check'}`); gate.append(el('strong','',ai.gate === 'fail' ? '지원 자격을 확인해 주세요' : '필수 조건 확인 필요'));
          if (ai.gate_reason) gate.append(el('p','',ai.gate_reason));
          if (ai.gate_quote) gate.append(el('blockquote','',ai.gate_quote));
          card.append(gate);
        }
        if (ai.scores && Object.keys(ai.scores).length === 4) {
          const bars = el('div','score-bars');
          for (const [key, name] of [['skills','기술'],['experience','경험'],['culture','문화'],['career','방향']]) {
            const row = el('div','score-row'); const bar = el('span','score-bar'); const fill = el('i'); fill.style.width = `${ai.scores[key]}%`; bar.append(fill);
            row.append(el('span','score-name',name), bar, el('span','score-value',String(ai.scores[key]))); bars.append(row);
          }
          card.append(bars);
        }
        const reasons = el('div','reason-block'); reasons.append(el('strong','', 'Codex가 본 맞는 점'));
        if (arr(ai.reasons).length) { const list = el('ul'); ai.reasons.forEach(r => list.append(el('li','',r))); reasons.append(list); } else reasons.append(el('p','','공고와 맞닿는 근거를 찾지 못했어요.'));
        card.append(reasons);
        if (arr(ai.gaps).length) card.append(el('div','missing',`내 자료에서 확인되지 않은 조건 · ${ai.gaps.map(text).join(' · ')}`));
        if (arr(ai.unverified).length) card.append(el('p','help',`원본 공고에서 확인 · ${ai.unverified.map(text).join(' · ')}`));
        card.append(el('p','help',ai.stale ? '기본 정보나 기억이 바뀌었어요. 최신 분석은 Codex에 요청하세요.' : `적합도 평가 · ${formatDate(ai.evaluated_at)}`));
      } else {
        const reasons = el('div','reason-block'); reasons.append(el('strong','', '공통 키워드'));
        if (arr(j.reasons).length) { const list = el('ul'); j.reasons.forEach(r => list.append(el('li','',r))); reasons.append(list); } else reasons.append(el('p','', state.profile.resume ? '등록한 조건과 이력의 공통 키워드를 찾지 못했어요.' : '내 경험과 희망 조건을 입력하면 공고의 공통 키워드를 비교해요.'));
        card.append(reasons);
        if (arr(j.missing).length) card.append(el('div','missing',`확인이 필요해요 · ${j.missing.map(text).join(' · ')}`));
      }
      const actions = el('div','button-row job-actions');
      const saved = jobApplicationLink(j);
      const copy = button('Codex 작성 요청 복사', async () => {
        try { await copyJobWritingRequest(j); }
        catch (e) { notify(e.message || '작성 요청을 복사하지 못했어요. 다시 눌러 주세요.'); }
      }, saved ? 'button secondary' : 'button');
      if (saved) actions.append(saved);
      actions.append(copy);
      const url = safeUrl(j.url);
      if (url) actions.append(link('원본 공고',url));
      card.append(actions);
      if (j.fetched_at) card.append(el('p','help',`공고 확인 · ${formatDate(j.fetched_at)}`));
      if (j.parse_status === 'pending') card.append(el('p','help','이전 공고 정리 작업이 기록되어 있어요. 상태 확인은 Codex에 요청하세요.'));
      else if (j.parse_status === 'error') card.append(el('p','inline-error',`공고 정리에 실패했어요. 원문은 저장돼 있어요. ${text(j.parse_error)}`));
      else if (j.parse_status === 'not_job') card.append(el('p','inline-error','채용공고 내용이 아닌 것 같아요. 공고 본문을 다시 붙여 넣어 주세요.'));
      else if (j.parse_status === 'manual') card.append(el('p','help','원문 그대로 저장한 공고입니다. 분석은 Codex에 요청하세요.'));
      if (j.description) {
        const detail = el('details'); const body = el('p','draft-text',j.description); detail.append(el('summary','text-link','공고 내용 보기'), body);
        // Lists carry a preview only; the full posting loads the first time it is opened.
        if (j.description_truncated) detail.addEventListener('toggle', async () => {
          if (!detail.open || detail.dataset.loaded) return; detail.dataset.loaded = '1';
          try { const full = await request(`/api/jobs/${encodeURIComponent(j.id)}`); body.textContent = text(full.original_text || full.description); } catch (e) { body.textContent = `${j.description}\n\n(전체 내용을 불러오지 못했어요: ${e.message})`; }
        }, { once: false });
        card.append(detail);
      }
      const tools = el('div','job-management');
      tools.append(button('숨기기', b => action(`hide-job-${j.id}`, b, async () => {
        await post(`/api/jobs/${encodeURIComponent(j.id)}/hide`);
        if (jobRouteId() === String(j.id)) returnToSavedJobs();
        notify('공고를 숨겼어요. 설정의 ‘숨긴 공고·지원서’에서 되돌릴 수 있어요.');
      }), 'link-button'));
      const reference = el('details','job-reference');
      reference.append(el('summary','','공고 ID'),el('p','help',text(j.id)));
      tools.append(reference);
      card.append(tools);
      return card;
    }));
    const backUrl = el('a','job-list-return text-link','← 보관한 공고로');
    backUrl.href = '#jobs?view=saved';
    backUrl.addEventListener('click',event => {
      if (event.button || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      event.preventDefault();
      returnToSavedJobs();
    });
    if (requested && !jobs.some(job => String(job.id) === requested)) {
      const message = empty('이 공고를 열 수 없어요','보관한 공고 목록에서 다시 선택해 주세요.');
      message.classList.add('job-missing');
      message.querySelector('h3').tabIndex = -1;
      $('jobs-list').replaceChildren(backUrl,message);
      return;
    }
    if (jobs.length) {
      const host = $('jobs-list'), cards = [...host.children], browser = el('div','job-browser');
      const choices = el('nav','job-browser-choices'); choices.setAttribute('aria-label','저장한 공고 선택');
      const detail = el('div','job-browser-detail');
      const select = id => {
        selectedJobId = id;
        for (const b of choices.children) b.setAttribute('aria-current',String(b.dataset.jobId === id));
        cards.forEach((card,i) => {card.hidden = String(jobs[i].id) !== id;});
      };
      jobs.forEach((job,i) => {
        const id = String(job.id);
        const pick = button('',() => {
          if ((mobileJobs.matches || requested) && !isSpace()) {
            const destination = '#jobs?job=' + encodeURIComponent(id);
            // Choosing a card starts at its heading. Browser history still restores its last position.
            navigationViews.delete(destination);
            pick.focus({preventScroll:true});
            if (requested) history.replaceState(history.state,'',destination);
            else history.pushState({...history.state,jobsListOrigin:location.hash === '#jobs?view=saved'},'',destination);
            route();
          } else select(id);
        },'job-browser-choice');
        pick.dataset.jobId = id;
        pick.id = 'saved-job-' + id;
        const monogram = el('span','job-monogram',Array.from(text(job.company || '공고')).slice(0,2).join('')); monogram.setAttribute('aria-hidden','true');
        const copy = el('span'); copy.append(el('strong','',job.company || '회사명 미입력'),el('span','',job.title || '공고명 미입력'),el('small','',job.location || '지역 미확인'));
        pick.append(monogram,copy); choices.append(pick); detail.append(cards[i]);
      });
      if (requested) detail.prepend(backUrl);
      browser.append(choices,detail); host.replaceChildren(browser);
      select(requested || (jobs.some(job => String(job.id) === selectedJobId) ? selectedJobId : String(jobs[0].id)));
    }
    if (!jobs.length) $('jobs-list').append(empty(q ? '검색 결과가 없어요' : loaded ? '직접 보관한 공고가 없어요' : '공고를 불러오고 있어요', q ? '다른 회사명이나 직무, 지역으로 검색해 보세요.' : '‘공고 추가’에서 관심 있는 공고의 내용과 주소를 등록하세요.', []));
  }
  // Minimal Markdown view built from text nodes; raw HTML is never interpreted.
  function draftMarkdown(value) {
    const root = el('div','draft-text draft-markdown');
    function inline(parent, content) {
      const pattern = /\*\*([^*]+)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;
      let last = 0;
      for (const match of content.matchAll(pattern)) {
        parent.append(document.createTextNode(content.slice(last,match.index)));
        if (match[1]) parent.append(el('strong','',match[1]));
        else { const url = safeUrl(match[3]); parent.append(url ? link(match[2],url) : document.createTextNode(match[0])); }
        last = match.index + match[0].length;
      }
      parent.append(document.createTextNode(content.slice(last)));
    }
    let list = null;
    for (const line of text(value).split('\n')) {
      if (!line.trim()) { list = null; continue; }
      const heading = line.match(/^(#{1,4})\s+(.+)$/);
      const bullet = line.match(/^[-*]\s+(.+)$/);
      if (bullet) {
        if (!list) { list = el('ul'); root.append(list); }
        const item = el('li'); inline(item,bullet[1]); list.append(item); continue;
      }
      list = null;
      const quote = line.match(/^>\s?(.*)$/);
      const node = el(heading ? 'h' + Math.min(heading[1].length + 1,5) : quote ? 'blockquote' : 'p');
      inline(node,heading ? heading[2] : quote ? quote[1] : line); root.append(node);
    }
    return root;
  }
  function readableMaterial(value) {
    const lines = text(value).split('\n'), body = [], provenance = [];
    let preface = true;
    for (const line of lines) {
      if (preface && /^(?:원본(?: SHA-?256)?|원문(?: 경로)?|출처(?: 경로)?|기존 확인 근거|보관 (?:경로|위치)|SHA-256|자료 ID)\s*[:：]/i.test(line)) {
        provenance.push(line); continue;
      }
      if (line.trim() && !/^#{1,4}\s/.test(line)) preface = false;
      body.push(line);
    }
    const view = draftMarkdown(body.join('\n'));
    if (provenance.length) {
      const info = el('details','material-document-provenance');
      info.append(el('summary','','문서에 기록된 출처'),el('p','',provenance.join('\n'))); view.append(info);
    }
    return view;
  }
  async function openApplicationEvidence({application,question,ref}) {
    const requestedHash = location.hash, generation = ++evidenceNavigation;
    const evidence = await request(`/api/applications/${encodeURIComponent(application.id)}/evidence/${encodeURIComponent(ref.evidence_id)}?question=${encodeURIComponent(question)}`);
    if (generation !== evidenceNavigation || location.hash !== requestedHash) return;
    if (evidence.document_id) {
      location.hash = 'profile?tab=files&source=' + encodeURIComponent(evidence.document_id) + '&returnApplication=' + encodeURIComponent(application.id) + '&returnQuestion=' + encodeURIComponent(question);
      return;
    }
    const dialog = el('dialog','profile-summary-dialog');
    const content = el('div','profile-summary-form'); content.append(el('h2','',evidence.title || '작성에 연결한 근거'));
    content.append(el('p','help','답변 작성에 연결한 인용입니다. 사실을 독립 검증했다는 뜻은 아니에요.'));
    for (const quote of arr(evidence.quotes)) content.append(el('blockquote','application-source-quote',quote));
    if (evidence.memory_id) {
      const target = el('a','button secondary','세부 기록에서 확인'); target.href = '#profile?tab=keywords&view=records&record=' + encodeURIComponent(evidence.memory_id);
      target.addEventListener('click',()=>dialog.close());content.append(target);
    }
    const url = safeUrl(evidence.url); if (url) content.append(link('출처 웹페이지 열기',url,'button secondary'));
    content.append(button('닫기',()=>dialog.close(),'button secondary')); dialog.append(content);document.body.append(dialog);
    dialog.addEventListener('close',()=>dialog.remove(),{once:true});dialog.showModal();
  }
  function renderApplications() {
    window.CareerApplications.render({state,host:$('applications-list'),el,button,text,arr,formatDate,post,notify,action,draftMarkdown,statuses,submittedVersion,empty,copyText,get:request,
      listVersions:a=>request(`/api/applications/${encodeURIComponent(a.id)}/versions`),
      readVersion:(a,id)=>request(`/api/applications/${encodeURIComponent(a.id)}/versions/${encodeURIComponent(id)}`),
      openEvidence:openApplicationEvidence});
  }
  const memoryKinds = { fact:'사실', experience:'경험', goal:'목표', preference:'선호', context:'맥락' };
  let correctingMemory = null;
  const memoryBrowse = {items:null,query:'',total:0,nextOffset:0,hasMore:false,remote:false,busy:false,error:'',epoch:0,filterKey:'',targetRecord:''};
  let memorySearchTimer, memoryPaging;

  function resetMemory() {
    correctingMemory = null; $('memory-form').reset();
    $('memory-manual-fold').open = false;
    $('memory-form-title').textContent = isSpace() ? '새 기억 남기기' : '경험 기록하기'; $('memory-submit').textContent = isSpace() ? '기억 저장' : '기록 저장';
    $('memory-correction').hidden = $('memory-cancel').hidden = true;
  }
  function renderMemories() {
    const memories = memoryBrowse.items || (isSpace() ? state.memories : []);
    const total = memoryBrowse.items ? memoryBrowse.total : isSpace() ? state.memory_page?.total ?? state.memories.length : 0;
    const hasMore = memoryBrowse.items ? memoryBrowse.hasMore : isSpace() && state.memory_page?.has_more === true;
    $('memory-search-help').textContent = isSpace() ? '전체 보관 기록과 정정 이력에서 내용·출처·원문을 검색해요.' : $('memory-assignment').value === 'unassigned' ? '아직 경험에 묶이지 않은 기록과 목표·선호·메모예요. 원문 근거와 직접 수정한 내용은 유지돼요.' : '경험에 묶인 세부 내용과 정정 이력까지 확인해요.';
    $('memory-search-result').textContent = memoryBrowse.busy ? '전체 보관 기록에서 불러오고 있어요. 기존 결과는 그대로 있어요.'
      : memoryBrowse.error ? '기존 결과를 유지했어요. 검색을 다시 확인해 주세요.' : `${memoryBrowse.items && memoryBrowse.query ? '검색 결과' : !isSpace() && $('memory-assignment').value === 'unassigned' ? '정리할 내용' : '전체 기록'} ${total}개 · ${memories.length}개 표시 · 정정 이력 포함`;
    $('memory-count').textContent = `기록 ${total}개`;
    const noMatches = !memories.length && !!$('memory-search').value.trim() && !memoryBrowse.busy && !memoryBrowse.error;
    changed('memory-items',[memories,noMatches,isSpace()],() => {
    $('memories-list').replaceChildren(...memories.map(m => {
      const card = el('article',`memory-card${m.status === 'superseded' ? ' superseded' : ''}${window.CareerExperiences.isStale(m) ? ' source-stale' : ''}`);
      card.id = `memory-${text(m.id)}`;
      card.dataset.kind = m.kind; card.dataset.scope = m.scope; card.dataset.status = m.status;
      const displayTitle = m.title || (!isSpace() && m.kind === 'experience' ? text(m.content).split('\n')[0].slice(0,44) : memoryKinds[m.kind] || m.kind);
      const head = el('div','section-heading'); head.append(el('h3','',displayTitle),el('span','pill',window.CareerExperiences.statusLabel(m)));
      if (isSpace()) {
      card.append(head,el('p','memory-content',m.content),el('p','help',`범위 · ${m.scope === 'shared' ? '지원서에 활용' : m.scope === 'personal' ? '개인 보관' : '미확인'}`),el('p','help',`출처 · ${m.source || (m.origin === 'conversation' ? '대화 (출처 미기재)' : '직접 입력 (출처 미기재)')}`),el('p','help',`기록일 · ${m.created_at ? formatDate(m.created_at) : '미확인'}`));
      if (m.origin || m.verification) card.append(el('p','help',`등록 경로 · ${window.CareerExperiences.originLabel(m)}`));
      card.append(careerExperiences.evidence(m));
      if (m.conversation_id != null && text(m.conversation_id).trim()) card.append(el('p','help',`근거 대화 · ${text(m.conversation_id)}`));
      if (m.supersedes != null && text(m.supersedes).trim()) card.append(el('p','help',`정정 대상 · ${text(m.supersedes)}`));
      if (m.status === 'active' || m.status === 'source_stale') card.append(button('내용·범위 정정', () => startCorrection(m), 'button secondary'));
      } else {
        card.append(head);
        const main = el('section','memory-main');
        const aspects = {context:'상황',role:'내 역할',action:'내가 한 일',judgment:'판단과 선택',result:'결과',learning:'배운 점'};
        main.append(el('h4','',aspects[m.aspect] || (m.kind === 'experience' ? '경험 내용' : memoryKinds[m.kind] || '기록 내용')),el('p','memory-content',m.content));
        card.append(main);
        const metadata = el('details','memory-record-info');
        metadata.append(el('summary','','기록·보관 정보'),el('p','help',`유형 · ${memoryKinds[m.kind] || m.kind || '기록'}`),el('p','help',`범위 · ${m.scope === 'shared' ? '지원서에 활용' : m.scope === 'personal' ? '개인 보관' : '미확인'}`),el('p','help',`출처 · ${m.source || (m.origin === 'conversation' ? '대화 (출처 미기재)' : '직접 입력 (출처 미기재)')}`),el('p','help',`기록일 · ${m.created_at ? formatDate(m.created_at) : '미확인'}`));
        if (m.origin || m.verification) metadata.append(el('p','help',`등록 경로 · ${window.CareerExperiences.originLabel(m)}`));
        if (m.conversation_id != null && text(m.conversation_id).trim()) metadata.append(el('p','help',`근거 대화 · ${text(m.conversation_id)}`));
        if (m.supersedes != null && text(m.supersedes).trim()) metadata.append(el('p','help',`정정 대상 · ${text(m.supersedes)}`));
        if (m.scope === 'personal') head.append(el('span','pill','개인 보관'));
        if (m.verification === 'user_corrected') head.append(el('span','pill','직접 수정한 내용'));
        if (m.status === 'active' || m.status === 'source_stale') card.append(button('내용·범위 수정', () => startCorrection(m), 'button secondary'));
        card.append(careerExperiences.evidence(m),metadata);
      }
      return card;
    }));
    if (noMatches) $('memories-list').append(empty('검색 결과가 없어요','다른 검색어로 내용이나 근거 원문을 찾아보세요.'));
    });
    if (!memoryPaging) {
      const controls = el('div','button-row'); controls.id = 'memory-pagination'; controls.setAttribute('aria-label','기록 페이지');
      const more = button('기록 더 보기', () => readMemories(true),'button secondary');
      const reload = button('검색 결과 다시 확인', () => readMemories(false),'button secondary');
      const problem = el('p','inline-error'); problem.setAttribute('role','alert');
      controls.append(more,reload); $('memories-list').after(controls,problem); memoryPaging = {controls,more,reload,problem};
    }
    memoryPaging.more.hidden = !hasMore; memoryPaging.more.disabled = memoryBrowse.busy;
    memoryPaging.reload.hidden = !memoryBrowse.remote && !memoryBrowse.error; memoryPaging.reload.disabled = memoryBrowse.busy;
    memoryPaging.controls.hidden = !hasMore && !memoryBrowse.remote && !memoryBrowse.error;
    memoryPaging.problem.hidden = !memoryBrowse.error; memoryPaging.problem.textContent = memoryBrowse.error;
    document.querySelector('.recent-memories').hidden = !newestActive().length;
    renderMemorySummaries();
    if (!isSpace() && recordsView) {
      const target = new URLSearchParams(location.hash.split('?')[1] || '').get('record');
      if (target) requestAnimationFrame(()=>{
        const card = document.getElementById('memory-'+target);
        if (card && recordsView && new URLSearchParams(location.hash.split('?')[1] || '').get('record') === target) card.scrollIntoView({block:'center'});
      });
    }
  }
  async function readMemories(append = false) {
    const query = $('memory-search').value.trim(), before = memoryBrowse.items || (isSpace() ? state.memories : []);
    const filter = isSpace() ? {} : {assignment:$('memory-assignment').value,include_personal:$('memory-personal').checked};
    const target = !isSpace() && recordsView ? new URLSearchParams(location.hash.split('?')[1] || '').get('record') : null;
    if (target) filter.record_id = target;
    const filterKey = JSON.stringify(filter);
    if (query !== memoryBrowse.query || filterKey !== memoryBrowse.filterKey) append = false;
    const offset = append ? memoryBrowse.items ? memoryBrowse.nextOffset : (state.memory_page?.offset || 0) + before.length : 0;
    const epoch = ++memoryBrowse.epoch;
    memoryBrowse.busy = true; memoryBrowse.remote = true; memoryBrowse.error = ''; renderMemories();
    try {
      const result = await post('/api/memories/read',{query,offset,limit:100,...filter});
      if (epoch !== memoryBrowse.epoch || query !== $('memory-search').value.trim()) return;
      const items = Array.isArray(result.items) ? result.items : result.memories;
      if (!Array.isArray(items) || !Number.isInteger(result.total) || result.total < 0 || result.offset !== offset || result.has_more && !items.length) throw new Error('기록 목록 응답을 확인하지 못했어요.');
      memoryBrowse.items = append ? [...new Map([...before,...items].map(item => [text(item.id),item])).values()] : items;
      memoryBrowse.query = query;
      memoryBrowse.filterKey = filterKey;
      memoryBrowse.total = result.total; memoryBrowse.nextOffset = offset + items.length;
      memoryBrowse.hasMore = result.has_more === true; memoryBrowse.error = '';
    } catch (e) {
      if (epoch === memoryBrowse.epoch) memoryBrowse.error = `기록을 불러오지 못했어요. ${text(e.message)}`;
    } finally {if (epoch === memoryBrowse.epoch) {memoryBrowse.busy = false; renderMemories();}}
  }
  function startCorrection(m) {
    if ($('memory-form').dataset.busy) return;
    if (isSpace()) {if (location.hash !== '#memory') location.hash = 'memory';}
    else if (!recordsView) location.hash = 'profile?tab=keywords&view=records&record='+encodeURIComponent(m.id);
    correctingMemory = m.id;
    $('memory-manual-fold').open = true;
    for (const key of ['kind','scope','content','source']) $('memory-form').elements[key].value = text(m[key]);
    $('memory-form-title').textContent = isSpace() ? '기억 정정하기' : '내용 수정'; $('memory-submit').textContent = '정정 기록 저장';
    $('memory-correction').textContent = `기록 ${text(m.id)}을 정정합니다. 이전 내용은 이력으로 보존됩니다.`;
    $('memory-correction').hidden = $('memory-cancel').hidden = false;
    setTimeout(() => $('memory-form').elements.content.focus(), 0);
  }
  const newestActive = () => state.memories.filter(window.CareerExperiences.isActive).sort((a,b) => text(b.created_at).localeCompare(text(a.created_at)));
  const kindChip = (m) => el('span',`kind-chip kind-${text(m.kind)}`,memoryKinds[m.kind] || m.kind || '기억');
  // Home summaries use the same stored memories as the manual correction view.
  function renderMemorySummaries() {
    const recent = newestActive().filter(m => isSpace() || m.scope === 'shared').slice(0,3);
    $('home-memory-list').replaceChildren(...recent.map(m => {
      const row = el('a','memory-row'); row.href = '#memory';
      row.append(kindChip(m),el('span','memory-row-text',m.content),el('span','memory-row-meta',window.CareerExperiences.originLabel(m) || '직접 입력'));
      return row;
    }));
    if (!recent.length) $('home-memory-list').append(el('p','help empty-line','아직 현재 사용할 경험이 없어요. 가져온 자료는 Codex가 읽어 원문 근거와 함께 정리해요. 위에서 진행 상태를 확인하거나 기존 자료 정리를 요청하세요.'));
  }
  function renderHome() {
    const shared = state.materials?.counts?.shared;
    const known = Number.isInteger(shared) && shared >= 0;
    const resume = !!text(state.profile.resume).trim();
    const memories = state.memories.filter(m => window.CareerExperiences.isActive(m) && m.scope === 'shared').length;
    const ready = (known && shared > 0) || resume || memories > 0;
    const personal = state.materials?.counts?.personal > 0;
    $('home-materials').classList.toggle('is-ready', ready);
    document.body.dataset.materialsReady = String(ready);
    $('home-materials-summary').textContent = shared > 0 ? `취업 자료 ${shared}개가 준비됐어요.` : resume ? '직접 적은 자료가 준비됐어요.' : memories ? `정리된 경험·근거 ${memories}개로 시작할 수 있어요.` : !known ? '자료 준비 상태를 확인해 주세요.' : '내 자료를 먼저 모아 주세요.';
    $('home-materials-note').textContent = ready
      ? '필요한 자료와 경험만 확인하세요.'
      : personal ? '개인 보관 자료는 취업에 자동 사용하지 않아요. 사용할 이력서·자소서·경험 기록을 추가해 주세요.'
      : !known ? '내 자료에서 보관한 내용을 확인하거나 Codex에 자료 확인을 요청하세요.'
      : '이력서·이전 자소서·프로젝트 기록을 가져오세요. 미리 정리하지 않아도 괜찮아요.';
    $('workspace-open').className = ready ? 'button home-start-button' : 'button secondary home-start-button';
    $('workspace-open').textContent = ready ? 'Codex에서 작성' : 'Codex 먼저 열기';
    $('memory-materials-explanation').textContent = shared > 0
      ? `취업 자료 ${shared}개의 원문을 바탕으로 Codex가 경험을 정리해요. 자동 정리는 본인 확인을 대신하지 않으니 근거를 읽고 필요한 내용을 정정하세요.`
      : resume ? '저장한 이력서·경험 원문을 Codex가 읽어 경험과 근거를 정리해요. 원문과 이전 정정 기록은 보존돼요.'
      : '새로 가져온 자료는 원문과 사용 범위를 보존하며 경험으로 정리해요. 개인 보관 자료에서 정리한 경험도 개인 범위를 유지해요.';
    const applications = state.applications.filter(application => !application.hidden);
    const saved = applications.filter(hasSavedAnswer);
    const failures = applications.filter(application => ['error','failed'].includes(application.status));
    const latestFirst = (a,b) => applicationTime(b) - applicationTime(a);
    const recent = saved.sort(latestFirst).slice(0,3);
    const list = $('home-results-list');
    list.replaceChildren(...recent.map(a => {
      const job = state.jobs.find(j => String(j.id) === String(a.job_id));
      const row = el('a','home-result'); row.href = `#applications?application=${encodeURIComponent(a.id)}`;
      const info = el('div','home-result-info');
      info.append(el('h3','',job?.company || a.company || '회사 미기재'),
        el('p','home-result-role',job?.title || a.title || '저장된 지원서'));
      const count = arr(a.answers).filter(answer => text(answer.text).trim()).length;
      const status = el('span','home-result-count',count ? `답변 ${count}개` : '저장된 본문');
      const arrow = el('span','home-result-chevron','›'); arrow.setAttribute('aria-hidden','true');
      const meta = el('span','home-result-meta'); meta.append(status);
      if (applicationTime(a)) {
        const date = new Date(a.updated_at || a.created_at);
        const updated = el('time','home-result-time',new Intl.DateTimeFormat('ko-KR',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}).format(date));
        updated.dateTime = date.toISOString();
        updated.title = '최근 수정 ' + formatDate(date);
        meta.append(updated);
      }
      row.append(info,meta,arrow);
      return row;
    }));
    if (!recent.length && !failures.length) list.append(el('p','home-results-empty','아직 저장된 지원서가 없어요. Codex에서 작성하고 저장하면 여기에 표시돼요.'));
    $('home-results-count').textContent = String(recent.length);
    const notices = $('home-result-errors');
    notices.hidden = !failures.length;
    notices.replaceChildren(...failures.sort(latestFirst).slice(0,3).map(application => {
      const job = state.jobs.find(item => String(item.id) === String(application.job_id));
      const notice = el('a','home-result-error','작성 실패 · ' + (job?.company || application.company || application.title || '지원서 확인'));
      notice.href = '#applications?application=' + encodeURIComponent(application.id);
      return notice;
    }));
    renderHomePreparation();
  }
  function renderHomePreparation() {
    // Observe the existing controllers; opening Home never starts an AI job.
    const data = homeExperienceState;
    const kind = window.CareerExperienceGuidance.describe(data).kind;
    const pipeline = state.material_pipeline || data?.pipeline;
    const shared = state.materials?.counts?.shared;
    const hasMaterials = shared > 0 || !!text(state.profile.resume).trim();
    const memories = state.memories.filter(m => window.CareerExperiences.isActive(m) && m.scope === 'shared').length;
    const saved = homeKeywordState?.loaded ? homeKeywordState.items : arr(state.keyword_preferences?.items);
    const keywords = saved.filter(item => item.priority !== 'excluded').length;
    const dirty = !!homeKeywordState?.dirty || !!homeKeywordState?.conflict;
    const keywordError = homeKeywordState?.error;
    const busy = ['queued','running'].includes(pipeline?.status) || kind === 'running' || homeKeywordState?.busy;
    const errorPhase = pipeline?.status === 'error' ? pipeline.phase : keywordError ? 'keywords' : kind === 'error' ? 'experiences' : '';
    const experiencePending = ['invite','partial','prepared','error'].includes(kind);
    const representativeCount = Number.isInteger(state.experience_catalog?.representatives) ? state.experience_catalog.representatives : homeCatalogState?.stats?.representatives;
    const hasExperience = representativeCount > 0 || state.memories.some(memory =>
      memory.kind === 'experience' && memory.scope === 'shared' && window.CareerExperiences.isActive(memory));
    let next = {kind:'loading',label:'자료 준비 확인 중',title:'저장한 자료와 정리 상태를 확인하고 있어요.',description:'잠시 후 지금 필요한 작업을 안내할게요.',action:'refresh',button:'상태 다시 확인'};
    if (errorPhase) next = {kind:'error',label:'확인이 필요해요',title:{organize:'경험 묶기를 마치지 못했어요.',keywords:'키워드 추출을 마치지 못했어요.',jobs:'맞춤 공고 찾기가 멈췄어요.'}[errorPhase] || '경험 정리를 마치지 못했어요.',description:'원문과 기존 결과는 보존돼 있어요. 멈춘 단계에서 오류를 확인하고 이어가세요.',action:errorPhase === 'keywords' ? 'keywords' : errorPhase === 'jobs' ? 'jobs' : 'experiences',button:'오류 확인·다시 시도'};
    else if (data?.request_error) next = {kind:'unavailable',label:'상태 확인 필요',title:'경험 정리 상태에 연결하지 못했어요.',description:'저장한 자료가 사라진 것은 아니에요. 연결을 다시 확인해 주세요.',action:'refresh',button:'상태 다시 확인'};
    else if (busy) next = {kind:'running',label:'자료를 활용할 준비 중',title:{organize:'같은 활동을 경험별로 묶고 있어요.',keywords:'강점과 직무 키워드를 정리하고 있어요.',jobs:'키워드를 바탕으로 맞춤 공고를 찾고 있어요.'}[pipeline?.phase] || (homeKeywordState?.busy ? '키워드 상태를 확인하고 있어요.' : '자료를 읽어 경험과 근거를 정리하고 있어요.'),description:'원문과 직접 수정한 내용은 유지돼요. 아래에서 자료를 확인하며 기다려도 괜찮아요.',action:pipeline?.phase === 'jobs' ? 'jobs' : pipeline?.phase === 'keywords' || homeKeywordState?.busy ? 'keywords' : 'experiences',button:'진행 상황 보기'};
    else if (!hasMaterials && !memories && Number.isInteger(shared)) next = {kind:'empty',label:'처음 준비하기',title:'흩어진 취업 자료부터 모아 볼까요?',description:state.materials?.counts?.personal > 0 ? '개인 보관 자료는 취업에 자동 사용하지 않아요. 지원서에 쓸 자료를 추가해 주세요.' : '파일이나 폴더를 그대로 가져오세요. 미리 정리할 필요 없어요.',action:'add',button:'자료 가져오기'};
    else if (experiencePending) next = {
      kind:'organize', label:'자료 준비',
      title:kind === 'prepared' ? '준비한 경험 정리를 이어가세요.' : hasExperience && data?.pending > 0
        ? `미정리 원문 ${data.pending}개` : shared > 0 ? `원문 ${shared}개 저장됨 · 경험 정리 전` : '저장한 자료로 경험을 정리해 보세요.',
      description:'Codex가 맡은 일과 결과를 찾아 원문 근거와 연결해요.',
      action:'organize', button:kind === 'prepared' ? '경험 정리 이어가기' : hasExperience ? '새 자료 반영' : '경험 정리 시작'
    };
    else if (kind === 'zero') next = {kind:'zero',label:'경험을 조금만 보완해 주세요',title:'자료에서 활용할 경험을 찾지 못했어요.',description:'어떤 일을 했는지 떠오르는 대로 몇 줄만 적어도 괜찮아요. 사용하면서 다듬어 나가요.',action:'note',button:'기억나는 활동 적기'};
    else if (dirty) next = {kind:'keywords',label:'변경 내용 확인',title:'아직 저장하지 않은 키워드가 있어요.',description:'선택한 우선순위와 제외 항목을 저장하면 공고 추천과 Codex 작성에 반영돼요.',action:'keywords',button:'키워드 수정 이어가기'};
    else if ((hasMaterials || memories) && kind !== 'loading' && !keywords) next = {kind:'keywords',label:'나를 설명하는 경험',title:'중요한 경험을 골라 보세요.',description:'경험 제목과 원문 근거를 확인하고 중요도를 정해요. 나중에 골라도 지원서 작성은 Codex에서 시작할 수 있어요.',action:'experiences',button:'경험 제목·중요도 확인'};
    else if ((hasMaterials || memories) && kind !== 'loading') next = {kind:'ready',label:'자료가 준비돼 있어요',title:'지원서가 필요하면 Codex에서 시작하세요.',description:'이곳은 새 자료를 추가하거나 경험·키워드를 보완할 때 다시 오면 돼요.',action:'codex',button:'Codex에서 작성하기'};
    const root = $('home-next'); root.dataset.state = next.kind;
    const prioritizeMaterials = ['error','unavailable'].includes(next.kind) || (!hasExperience && (!hasMaterials || ['loading','organize','running','zero'].includes(next.kind)));
    const home = $('view-home'), workflow = home.querySelector('.home-workflow'), materials = $('home-materials');
    const priority = prioritizeMaterials ? 'materials' : 'writing';
    if (home.dataset.firstAction !== priority) {
      home.dataset.firstAction = priority;
      const focusedMaterialControl = materials.contains(document.activeElement) ? document.activeElement : null;
      if (prioritizeMaterials) workflow.prepend(materials); else workflow.append(materials);
      if (focusedMaterialControl?.getClientRects().length) focusedMaterialControl.focus({preventScroll:true});
    }
    $('home-materials').setAttribute('aria-busy',String(next.kind === 'loading'));
    const filesLabel = shared > 0 ? `원문 자료 ${shared}개` : hasMaterials ? '직접 적은 이력·경험' : memories ? `직접 적은 기록 ${memories}개` : '취업 자료 없음';
    const experienceLabel = representativeCount > 0 ? `정리한 경험 ${representativeCount}개` : Number.isInteger(representativeCount) ? '정리한 경험 없음' : '';
    const materialLink = $('home-library-link');
    materialLink.textContent = next.kind === 'loading' ? '자료 확인 중' : [filesLabel,experienceLabel].filter(Boolean).join(' · ');
    if (!isSpace()) $('workspace-open').classList.toggle('secondary',prioritizeMaterials);
    root.setAttribute('aria-busy',String(next.kind === 'loading' || next.kind === 'running'));
    $('home-title').textContent = isSpace() ? '내 경험으로, 다음 지원을.' : '홈';
    $('home-next-label').textContent = next.label; $('home-next-title').textContent = next.title;
    $('home-next-description').textContent = next.description;
    const sampleOrganize = !!state.demo?.synthetic && !!data?.read_only && next.action === 'organize';
    $('home-next-action').textContent = sampleOrganize ? '정리 상태 보기' : next.button;
    $('home-next-action').dataset.action = sampleOrganize ? 'experiences' : next.action;
    if (sampleOrganize) $('home-next-description').textContent = '이 자료로 정리한 경험과 원문을 확인해 보세요.';
    $('home-next-action').disabled = next.kind === 'loading' || (next.action === 'organize' && (!!data?.busy || data?.read_only === true) && !sampleOrganize);
    $('home-next-detail').hidden = sampleOrganize || !['organize','error'].includes(next.kind);
    $('home-next-detail').href = '#profile?tab=keywords';
    $('home-next-detail').textContent = next.kind === 'error' ? '원문 자료 확인' : '정리 상태·원문 확인';
    if (next.kind === 'error') $('home-next-detail').href = '#profile?tab=files';
    $('home-files-status').textContent = shared > 0 ? `${shared}개 보관 중` : hasMaterials ? '직접 적은 자료' : Number.isInteger(shared) ? '자료 없음' : '확인 필요';
    const experienceBusy = (kind === 'running' && (!pipeline?.phase || ['experiences','organize'].includes(pipeline.phase)));
    $('home-experiences-status').textContent = kind === 'loading' ? '확인 중' : data?.request_error ? '확인 필요' : experienceBusy ? '정리 중' : kind === 'error' ? '오류 확인' : experiencePending ? `미정리 ${data?.pending || data?.active || 0}개` : memories ? `${memories}개 활용 가능` : kind === 'zero' ? '경험 보완 필요' : '아직 없음';
    $('home-files-note').textContent = arr(state.materials?.documents).filter(doc => doc.status === 'active' && doc.scope === 'shared').slice(0,2).map(doc => text(doc.source?.title || doc.source?.path?.split(/[\\/]/).pop()).replace(/\.[^.]+$/, '').replace(/_/g,' ')).join(' · ') || (hasMaterials ? '직접 적은 이력·경험' : '이력서·자소서·프로젝트 기록');
    $('home-experiences-note').textContent = experiencePending ? '아직 정리하지 않은 자료가 있어요.' : memories ? '정리한 내용과 원문을 확인하세요.' : '자료에서 경험을 정리하면 여기에 보여요.';
    const organize = $('home-organize');
    organize.dataset.action = !hasMaterials && !memories ? 'add' : data?.request_error || kind === 'loading' ? 'refresh' : experiencePending && !busy ? 'organize' : 'experiences';
    organize.textContent = organize.dataset.action === 'organize' ? '경험 정리하기' : organize.dataset.action === 'add' ? '자료 먼저 추가' : organize.dataset.action === 'refresh' ? '상태 다시 확인' : busy ? '진행 확인' : '확인·수정';
    organize.hidden = ['organize','add','refresh'].includes(organize.dataset.action) && organize.dataset.action === next.action;
    organize.disabled = organize.dataset.action === 'organize' && (!!data?.busy || data?.read_only === true);
    $('home-keywords-status').textContent = dirty ? '보조 키워드 저장 전' : Number.isInteger(representativeCount) ? `경험 ${representativeCount}개` : keywordError || errorPhase === 'keywords' ? '오류 확인' : '경험 확인하기';
    $('home-keywords-note').textContent = dirty ? '공고 찾기의 추천 키워드에서 이어서 저장하세요.' : '경험별로 모아 보고 중요도 조정';
    $('home-step-files').classList.toggle('is-prepared',hasMaterials);
    $('home-step-experiences').classList.toggle('is-prepared',memories > 0 && !experiencePending);
    $('home-step-keywords').classList.toggle('is-prepared',representativeCount > 0 && !dirty);
    $('home-experience-details').hidden = ['loading','empty'].includes(kind);
    syncLibraryGuidance();
  }
  function conversationMemory(c) {
    const box = el('div','conversation-memory');
    const ids = arr(c.memory_ids);
    if (ids.length) { const a = el('a','text-link',`연결된 기억 · ${ids.map(text).join(', ')}`); a.href = '#memory'; box.append(a); }
    if (c.memory_error) box.append(el('p','help',`당시 기억 처리 오류 · ${c.memory_error} · 정정은 나의 기억 또는 Codex에서 진행하세요.`));
    return box;
  }
  function renderConversations() {
    // The API returns newest first. Reverse a copy so state remains untouched.
    $('conversations-list').replaceChildren(...[...state.conversations].reverse().map(c => {
      const turn = el('article','conversation-turn');
      const head = el('div','section-heading'); head.append(el('h2','',c.origin === 'codex' ? '나 · Codex' : '나 · 웹'),el('span','help',c.created_at ? formatDate(c.created_at) : '시간 미확인'));
      const user = el('div','message-user'); user.append(head,el('p','memory-content',c.message));
      const answer = el('div','message-assistant'); const answerHead = el('div','section-heading'); answerHead.append(el('h2','','나의 비서'),el('span','pill',statuses[c.status] || c.status || '상태 미확인')); answer.append(answerHead);
      if (c.text) answer.append(draftMarkdown(c.text));
      if (c.error) answer.append(el('p','inline-error',c.error));
      else if (!text(c.text).trim() && c.origin === 'codex') answer.append(el('p','help','Codex에서 나눈 대화입니다. 개인 기억은 함께 사용합니다.'));
      else if (!c.text) answer.append(el('p','help',['failed','error'].includes(c.status) ? '답변 생성에 실패했습니다. 저장된 입력은 위에서 확인할 수 있어요.' : ['completed','complete','done','succeeded','success'].includes(c.status) ? '작업이 종료되었지만 답변이 없습니다.' : '당시 입력만 저장되어 있습니다. 이어서 진행하려면 Codex에 요청하세요.'));
      user.append(conversationMemory(c));
      turn.append(user,answer); return turn;
    }));
    if (!state.conversations.length) $('conversations-list').append(empty('저장된 대화가 없어요','새 대화는 홈의 프로젝트 열기로 Codex에서 시작하세요.'));
  }
  function formatDate(value) { const d = new Date(value); return Number.isNaN(d.getTime()) ? text(value) : d.toLocaleString('ko-KR'); }
  function renderSources() {
    $('sources-list').replaceChildren(...state.sources.map(s => {
      const row = el('div','source-row'); const info = el('div','source-info'); info.append(el('strong','',s.name || '이름 없는 소스'),el('p','',`${kinds[s.kind] || s.kind || '종류 미확인'} · ${statuses[s.status] || s.status || '상태 미확인'}`));
      if (s.kind === 'saramin' || s.kind === 'wanted') info.append(el('p','',`검색어 · ${s.query || '전체'}`));
      else { const url = safeUrl(s.url); if (url) info.append(link(s.url,url)); }
      info.append(el('p','',s.last_sync ? `최근 동기화 · ${formatDate(s.last_sync)}` : '아직 동기화하지 않았어요.')); if (s.error) info.append(el('p','inline-error',s.error)); row.append(info);
      row.append(el('span','help',`공고 수집은 Codex에 요청하세요. 소스 ID · ${s.id}`)); return row;
    }));
    if (!state.sources.length) $('sources-list').append(el('p','help','등록된 소스가 없습니다. 채용보드 URL이나 수동 소스를 등록하세요. API 키가 필요한 소스의 설정은 Codex에 요청하세요.'));
  }
  function updateSourceForm() {
    const kind = $('source-kind').value; const api = kind === 'saramin' || kind === 'wanted';
    $('source-query-field').hidden = !api; $('source-url-field').hidden = api;
    $('source-url').required = kind === 'greenhouse' || kind === 'lever';
  }
  function renderWorkspace() {
    const workspace = state.workspace || {};
    const label = state.demo?.synthetic ? '가상 데모' : workspace.confirmed ? '자료 조회 기록 있음' : workspace.connection === 'configured' ? '프로젝트 준비됨' : '준비 상태 확인 필요';
    $('workspace-status').textContent = label;
    const help = state.demo?.synthetic ? '가상 자료로 확인하는 데모예요. 실제 Codex 연결은 실행하지 않아요.' : workspace.confirmed ? `Codex가 자료를 조회한 기록이 있어요${workspace.last_seen ? ' · ' + formatDate(workspace.last_seen) : ''}. 현재 로그인·연결 상태는 Codex에서 확인하세요.` : workspace.connection === 'configured' ? '프로젝트가 준비됐어요. 시작 문장을 복사한 뒤 Codex에서 자료 조회를 요청하세요.' : '프로젝트 준비 상태를 설정에서 확인하세요. 스킬만 설치해서 시작할 수도 있어요.';
    $('home-workspace-status').textContent = help;
    $('home-workspace-status').hidden = !!state.demo?.synthetic || !!workspace.confirmed || workspace.connection === 'configured';
    $('workspace-connection-help').textContent = help;
    $('connection-label').textContent = workspace.confirmed ? 'Codex 자료 조회 기록 있음' : 'AI 작성은 Codex에서';
    $('connection-dot').classList.toggle('connected', !!workspace.confirmed);
    $('workspace-path').value = text(workspace.path);
    $('workspace-note').textContent = text(workspace.note) || '프로젝트 경로가 표시되면 Codex에서 해당 폴더를 열 수 있어요.';
    $('workspace-platform').textContent = workspace.platform ? `실행 환경 · ${text(workspace.platform)}` : '실행 환경 · 미확인';
  }
  function workspaceNextSteps(box, path) {
    const actions = el('div','button-row');
    if (path) actions.append(button('프로젝트 경로 복사', b => action('copy-workspace-path',b,async()=>{ await copyText(path); notify('프로젝트 경로를 복사했어요. Codex에서 이 폴더를 선택하세요.'); }), 'button secondary small'));
    actions.append(button('지원서 작성 요청 복사', b => action('copy-workspace-request',b,async()=>{ await copyText(window.CareerTutorial.writingPrompt); notify('복사했어요. 공고와 문항을 채워 Codex 채팅에 보내세요.'); }), 'button secondary small'));
    box.append(el('p','','커리어룸 폴더에서 새 채팅을 열고, 아래 요청을 복사해 공고와 문항을 채워 보내세요.'),actions);
    const details = el('details'); details.append(el('summary','','보낼 요청문 보기'),el('pre','source-command',window.CareerTutorial.writingPrompt)); box.append(details);
    box.append(el('p','help','저장한 지원서는 웹의 최근 작성 결과와 작성함에 표시돼요. 작성 중에는 이 웹을 닫아도 괜찮아요.'));
  }
  async function openWorkspace() {
    const box = $('workspace-open-result');
    box.hidden = false;
    box.replaceChildren(el('p','','전용 프로젝트 열기를 요청하고 있어요.'));
    try {
      const result = await post('/api/workspace/open');
      const path = text(result.path || state.workspace?.path);
      box.replaceChildren(el('strong','',result.opened === true ? '프로젝트 열기를 요청했습니다.' : '프로젝트를 직접 열어 주세요.'));
      if (result.message) box.append(el('p','',result.message));
      if (path) box.append(el('p','help','프로젝트 경로 · 복사해서 사용할 수 있어요.'),el('code','workspace-result-path',path));
      if (result.opened !== true) box.append(el('p','','Linux·Windows 또는 자동 열기가 어려운 환경에서는 표시된 경로를 복사해 Codex에서 프로젝트 폴더를 선택하세요.'));
      workspaceNextSteps(box,path);
      box.append(el('p','help','Codex에서 프로젝트와 필요한 실행 권한을 직접 확인하세요. 열기 요청 성공은 로그인·MCP 호출·훅 승인 완료를 뜻하지 않습니다.'));
      return result;
    } catch (e) {
      box.replaceChildren(el('p','inline-error',e.message || '프로젝트 열기에 실패했습니다.'));
      if (state.workspace?.path) {
        box.append(el('p','help','아래 경로를 복사해 Codex에서 프로젝트를 직접 열어 주세요.'),el('code','workspace-result-path',state.workspace.path));
        workspaceNextSteps(box,state.workspace.path);
      }
      throw e;
    }
  }
  function renderStart() {
    const fallback = [{id:'resume',done:!!state.readiness?.has_materials || !!text(state.profile.resume).trim() || state.memories.some(m => m.status === 'active' && m.scope === 'shared')},{id:'role',done:!!text(state.profile.role).trim()},{id:'job',done:!!state.jobs.length}];
    const provided = arr(state.readiness?.steps);
    const steps = provided.length ? provided : fallback;
    $('start-panel').hidden = !isSpace();
    $('start-progress').textContent = `${steps.filter(s => s.done).length} / ${steps.length} 준비됨`;
    for (const step of steps) $(`start-${step.id}`)?.classList.toggle('done', !!step.done);
    $('codex-check').textContent = '자료 준비가 끝나면 Codex에서 작업을 시작하세요. AI 연결 여부와 별도로 수동 관리가 가능합니다.';
    if (!profileDirty && state.profile.role && !$('start-role-input').value) $('start-role-input').value = text(state.profile.role);
  }
  async function importResumeFile(file) {
    if (!file) return '';
    if (file.size > 20 * 1024 * 1024) throw new Error('20MB 이하 파일만 가져올 수 있어요.');
    const t = await session();
    const data = await request('/api/import-file', { method:'POST', headers:{ 'Content-Type':'application/octet-stream', 'X-Career-Token':t, 'X-File-Name':encodeURIComponent(file.name) }, body:file });
    return text(data.text);
  }
  function describeTask(t) {
    const label = t.label || { connect:'Codex 연결 확인', sync:'새 공고 받기', evaluate:'나와 맞는 정도 살펴보기', application:'지원서 초안 작성', assistant:'비서 답변', memory:'대화에서 기억 정리', import_job:'붙여 넣은 공고 정리' }[t.kind] || '작업';
    return t.detail ? `${label} · ${t.detail}` : label;
  }
  function render() {
    changed('product',state.product_mode,renderProduct);
    $('demo-notice').hidden = !state.demo?.synthetic;
    if (state.demo?.synthetic) $('demo-notice').textContent = state.demo.title ? `가상 데이터 · ${state.demo.title}` : '가상 데이터로 둘러보는 커리어룸';
    changed('demo',state.demo,renderDemo);
    changed('materials',state.materials,renderMaterials);
    experienceMap?.update(state);
    syncMaterialView();
    tutorial.update(state);
    window.CareerKeywords.update(state);
    careerDiscovery?.update(state);
    profileSummary?.update(state);
    careerExperiences?.update(state);
    experienceCatalog?.update(state);
    experienceGuidance?.update(state);
    changed('home',[state.materials?.counts,state.profile.resume,state.memories,state.applications,state.jobs,state.workspace,state.material_pipeline,state.keyword_preferences,state.experience_catalog],renderHome);
    changed('readiness',[state.readiness,state.profile.role,state.profile.resume,state.jobs.length],renderStart);

    if (!document.querySelector('.import-candidates')) changed('import',state.import,renderImport);
    const q = state.queue || {}; const banner = $('queue-banner');
    banner.hidden = !q.running && !q.waiting;
    if (!banner.hidden) banner.textContent = q.running ? `기록된 작업 · ‘${q.running.label}${q.running.detail ? ` · ${q.running.detail}` : ''}’${q.waiting ? ` 대기 기록 ${q.waiting}개` : ''}` : `대기 작업 기록 ${q.waiting}개 · 진행 여부는 Codex에서 확인하세요.`;

    $('stat-jobs').textContent = state.jobs.length;
    $('jobs-count').textContent = state.jobs.length;
    $('jobs-count').hidden = !isSpace();
    $('stat-applications').textContent = state.applications.length; $('draft-count').textContent = state.applications.filter(x => !x.pipeline_view?.final).length;
    $('stat-sources').textContent = state.sources.length;
    if (!profileFilled && !profileDirty) { for (const key of ['name','role','location','preferences','resume','status','dealbreakers','culture','energizing','draining']) $('profile-form').elements[key].value = Array.isArray(state.profile[key]) ? state.profile[key].join(', ') : text(state.profile[key]); profileFilled = true; $('work-style').open = ['status','dealbreakers','culture','energizing','draining'].some(k => text(state.profile[k]).trim()); }
    changed('jobs',[state.jobs,state.applications],renderJobs);
    if (pendingJobFocus && pendingJobFocus === location.hash) {
      pendingJobFocus = '';
      if (mobileJobs.matches) focusJobDetail();
    } else pendingJobFocus = '';
    if (!document.querySelector('.submitted-version[open]')) changed('applications',[state.applications,state.jobs],renderApplications); changed('sources',state.sources,renderSources);
    changed('workspace',state.workspace,renderWorkspace);
    changed('memories',[state.memories,state.memory_page],renderMemories);
    changed('conversations',state.conversations,renderConversations);

    changed('tasks',state.tasks, () => {
      $('tasks-list').replaceChildren(...state.tasks.filter(t => t.kind !== 'connect' || t.status !== 'done').slice(0,20).map(t => { const row = el('div','task-row'); row.append(el('span','',describeTask(t)),el('span','help',formatDate(t.created_at)),el('span','pill',statuses[t.status] || t.status || '상태 미확인')); if (t.error) row.append(el('span','task-error',t.error)); return row; }));
      if (!$('tasks-list').children.length) $('tasks-list').append(el('p','help','지금 진행 중인 일이 없어요.'));
    });
  }
  async function refresh() {
    if (polling) return; polling = true;
    try {
      const data = await request('/api/state');
      if (!data || typeof data !== 'object' || !data.profile || !data.codex || !['jobs','sources','applications','tasks'].every(k => Array.isArray(data[k]))) throw new Error('서버 상태 응답 형식이 올바르지 않습니다.');
      state = { ...data, product_mode:data.product_mode === 'space' ? 'space' : 'career', materials:data.materials || null, profile:data.profile || {}, codex:data.codex || {}, workspace: data.workspace || {}, settings: data.settings || {}, memories: arr(data.memories), conversations: arr(data.conversations) }; loaded = true; error('state',null); render();
    } catch (e) {
      const restarting = careerUpdates?.connectionNotice(e);
      if (restarting) {
        token = null; error('state',null);
        $('queue-banner').hidden = false; $('queue-banner').textContent = restarting;
        $('connection-label').textContent = '업데이트 적용 · 앱 재시작 중';
      } else {
        error('state',`상태 갱신 실패: ${e.message} 3초 간격으로 다시 확인합니다.`);
        if (!loaded) { $('jobs-list').replaceChildren(empty('연결을 확인해 주세요','서버에서 공고를 불러오지 못했습니다. 연결이 복구되면 자동으로 갱신됩니다.')); $('connection-label').textContent = '서버 연결 확인 필요'; }
      }
    }
    finally { polling = false; }
  }
  document.querySelectorAll('[data-open]').forEach(b => b.addEventListener('click', () => $(b.dataset.open).showModal()));
  document.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => b.closest('dialog').close()));
  document.querySelector('.skip-link').addEventListener('click',e=>{e.preventDefault();$('main-content').focus({preventScroll:true});$('main-content').scrollIntoView({block:'start'});});
  window.addEventListener('beforeunload',e=>{if(profileDirty || profileSummary?.isDirty()){e.preventDefault();e.returnValue='';}});
  $('job-search').addEventListener('input',renderJobs);
  $('materials-search').addEventListener('input',renderMaterials);
  $('materials-filter').addEventListener('change',renderMaterials);
  for (const [id,view] of [['materials-map-view','map'],['materials-table-view','list']]) $(id).addEventListener('click',()=>{
    materialView=view;
    try { localStorage.setItem('careerroom.material-view',view); } catch {}
    syncMaterialView();
  });
  $('nav-toggle').addEventListener('click',()=>{const sidebar=document.querySelector('.sidebar');const expanded=sidebar.dataset.expanded!=='true';sidebar.dataset.expanded=String(expanded);$('nav-toggle').setAttribute('aria-expanded',String(expanded));});
  document.querySelector('#main-nav a[data-view="profile"]').addEventListener('click', event => {
    if (location.hash === '#profile?tab=keywords&view=map' && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) event.preventDefault();
  });
  document.querySelectorAll('[data-library-tab]').forEach(b=>b.addEventListener('click',()=>{
    const tab = b.dataset.libraryTab;
    if (!isSpace() && tab === 'keywords') {
      if (document.body.dataset.libraryTab !== tab || recordsView) location.hash = 'profile';
    } else location.hash = `profile?tab=${tab}`;
  }));
  $('library-tabs').addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();const tabs=[...document.querySelectorAll('[data-library-tab]')].filter(tab=>!tab.hidden);let i=tabs.indexOf(document.activeElement);i=e.key==='Home'?0:e.key==='End'?tabs.length-1:(i+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;tabs[i].click();tabs[i].focus();});
  $('backup-import').addEventListener('click',()=>$('backup-file').click());
  $('memory-search').maxLength = 300;
  function clearRecordTarget() {
    memoryBrowse.targetRecord = '';
    const params = new URLSearchParams(location.hash.split('?')[1] || '');
    if (!isSpace() && recordsView && params.has('record')) {
      params.delete('record'); history.replaceState(history.state,'','#profile?'+params); routedHash = location.hash;
    }
  }
  for (const id of ['memory-assignment','memory-personal']) $(id).addEventListener('change',()=>{
    if (id === 'memory-assignment') clearRecordTarget();
    clearTimeout(memorySearchTimer); memoryBrowse.epoch++;
    memoryBrowse.items = []; memoryBrowse.total = 0; memoryBrowse.hasMore = false;
    readMemories(false);
  });
  $('memory-search').addEventListener('input',() => {
    clearRecordTarget(); clearTimeout(memorySearchTimer); memoryBrowse.epoch++; memoryBrowse.busy = true; renderMemories();
    memorySearchTimer = setTimeout(() => readMemories(false),250);
  });
  $('memory-search-form').addEventListener('submit', event => { event.preventDefault(); clearTimeout(memorySearchTimer); readMemories(false); });
  $('profile-form').addEventListener('input', () => { profileDirty = true; });
  $('resume-file').addEventListener('change', async e => {
    const file = e.target.files[0]; if (!file) return;
    const label = e.target.closest('label'); label?.classList.add('busy');
    try {
      notify(`${file.name}을(를) 읽고 있어요…`);
      const value = await importResumeFile(file);
      const area = $('profile-form').elements.resume;
      if (value.length + area.value.length > 200000) throw new Error('이력 본문은 20만 자 이내로 가져올 수 있어요.');
      area.value = area.value.trim() ? `${area.value}\n\n${value}` : value; profileDirty = true; error('import',null);
      notify(`${file.name}에서 ${value.length.toLocaleString('ko-KR')}자를 가져왔어요. 내용을 확인한 뒤 ‘기본 정보 저장’을 눌러 주세요.`);
    } catch (err) { error('import',err.message); } finally { e.target.value = ''; label?.classList.remove('busy'); }
  });
  $('start-role-form').addEventListener('submit', event => {
    event.preventDefault(); const form = $('start-role-form');
    action('start-role', form.querySelector('[type="submit"]'), async () => { await post('/api/profile', { role: form.elements.role.value.trim() }); profileFilled = false; notify('희망 직무를 저장했어요.'); });
  });
  document.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => { location.hash = b.dataset.go==='profile' && b.dataset.focus==='profile-form' ? 'profile?tab=profile' : b.dataset.go; if (b.dataset.focus) setTimeout(() => {const target=$(b.dataset.focus);const detail=target?.closest('details');if(detail)detail.open=true;target?.scrollIntoView({behavior:'smooth',block:'start'});},80); }));
  // Past Codex messages are opt-in reference material. Polling never reads history.
  let historyBusy = false;
  async function historyAction(run) {
    if (historyBusy) return;
    historyBusy = true;
    const panel = $('codex-history-panel');
    const controls = [...panel.querySelectorAll('button,input,select')];
    const disabled = controls.map(c => c.disabled);
    controls.forEach(c => { c.disabled = true; });
    $('codex-history-error').hidden = true;
    try { await run(); }
    catch (e) { $('codex-history-error').textContent = e.message || '가져오기를 마치지 못했어요.'; $('codex-history-error').hidden = false; }
    finally { controls.forEach((c,i) => { if(c.isConnected)c.disabled = disabled[i]; }); historyBusy = false; }
  }
  function historyWarnings(host, warnings, limited = false) {
    if (limited) host.append(el('p','help','조회 한도에 도달했어요. 아래 결과가 전체 대화는 아니에요. 필요한 기록이 없으면 검색 범위와 안내를 확인하세요.'));
    for (const warning of arr(warnings)) {
      const raw = typeof warning === 'string' ? warning : warning.message || warning.reason || '일부 기록을 읽지 못했어요.';
      const message = raw.startsWith('sqlite_wal:') ? 'Codex에 저장 중인 최근 대화는 목록에 없을 수 있어요. 나중에 목록을 다시 확인해 주세요.' : raw.startsWith('subagent_excluded:') ? 'AI가 내부 작업용으로 만든 대화는 제외했어요.' : raw;
      host.append(el('p','help',message));
    }
  }
  $('codex-history-projects').addEventListener('click', () => historyAction(async () => {
    $('codex-history-status').textContent = '이 컴퓨터의 Codex 프로젝트 목록을 확인하고 있어요…';
    const result = await post('/api/codex-history',{action:'projects'});
    const host = $('codex-history-body'); host.replaceChildren();
    const projects = arr(result.projects);
    historyWarnings(host,result.warnings);
    if (!projects.length) {
      $('codex-history-status').textContent = '가져올 수 있는 로컬 Codex 프로젝트가 없어요. 대화를 내보낸 파일은 아래 「기존 자료 가져오기」로 등록할 수 있어요.';
      return;
    }
    $('codex-history-status').textContent = `대화가 남은 작업 폴더 ${projects.length}개를 찾았어요. 검색할 프로젝트를 직접 골라 주세요. 아직 대화 본문은 읽지 않았어요.`;
    host.append(el('p','help','이 목록은 예전 대화의 작업 폴더예요. Codex 사이드바에 등록된 프로젝트 목록과 다를 수 있으며, 새 프로젝트를 추가하지 않아요.'));
    const form = el('form','codex-history-search');
    const projectLabel = el('label','','어느 프로젝트에서 찾을까요?');
    const select = el('select'); select.id = 'codex-history-project'; select.required = true;
    const placeholder = el('option','','프로젝트를 선택하세요'); placeholder.value = ''; placeholder.disabled = true; placeholder.selected = true; select.append(placeholder);
    const projectSearchLabel = el('label','','프로젝트 검색'); const projectSearch = el('input'); projectSearch.type='search'; projectSearch.placeholder='프로젝트 이름이나 폴더로 찾기'; projectSearchLabel.append(projectSearch);
    const projectInfo=el('details');projectInfo.append(el('summary','','선택한 프로젝트의 전체 경로'));const fullPath=el('p','help');projectInfo.append(fullPath);
    const displayProjects=()=>{const value=select.value;select.replaceChildren(placeholder);const q=projectSearch.value.trim().toLocaleLowerCase();for(const p of projects.filter(p=>[p.label,p.project].some(v=>text(v).toLocaleLowerCase().includes(q)))){const part=text(p.project).split(/[\\/]/).filter(Boolean).slice(-2).join('/');const option=el('option','',`${p.label || '이름 없는 프로젝트'} · ${p.sessions}개 대화 · ${part}`);option.value=p.project_id;select.append(option);}if([...select.options].some(o=>o.value===value))select.value=value;else select.value='';fullPath.textContent=projects.find(p=>p.project_id===select.value)?.project || '프로젝트를 선택하세요.';};
    projectSearch.addEventListener('input',displayProjects);select.addEventListener('change',()=>{fullPath.textContent=projects.find(p=>p.project_id===select.value)?.project || '';});displayProjects();
    projectLabel.append(select,projectInfo);
    const queryLabel = el('label','','찾을 말 · 선택'); const query = el('input'); query.id = 'codex-history-query'; query.maxLength = 200; query.placeholder = '예: 프로젝트, 맡은 역할, 수상 · 비워 두면 최근 기록'; queryLabel.append(query);
    const submit = el('button','button secondary','이 프로젝트에서 찾기'); submit.type = 'submit';
    const results = el('div','codex-history-results'); results.id = 'codex-history-results';
    form.append(projectSearchLabel,projectLabel,queryLabel,el('p','help','최근 대화 30개에서 최대 100개의 사용자 메시지를 찾아요. 저장할 때는 한 번에 40개까지 선택할 수 있어요.'),submit);
    host.append(form,results);
    form.addEventListener('submit', event => {
      event.preventDefault();
      historyAction(async () => {
        if (!select.value) throw new Error('검색할 프로젝트를 골라 주세요.');
        $('codex-history-status').textContent = '선택한 프로젝트에서 내가 쓴 메시지를 찾고 있어요…';
        const scanned = await post('/api/codex-history',{action:'scan',project_id:select.value,query:query.value.trim(),limit:30},60000);
        renderHistoryCandidates(results,scanned);
      });
    });
  }));
  function renderHistoryCandidates(host, scan) {
    host.replaceChildren();
    const candidates = arr(scan.candidates), chosen = new Set();
    $('codex-history-status').textContent = `${scan.scanned_sessions || 0}개 대화 확인 · 후보 ${candidates.length}개. 가져온 내용은 실제 경력으로 자동 확정하지 않아요.`;
    historyWarnings(host,scan.warnings,scan.limited);
    if (!candidates.length) { host.append(el('p','help','조건에 맞는 메시지가 없어요. 찾을 말을 줄이거나 다른 프로젝트를 선택해 보세요.')); return; }
    const list = el('div','codex-history-candidates');
    const scopeLabel = el('label','','선택한 내용을 어디에 보관할까요?');
    const scope = el('select'); scope.id = 'codex-history-scope';
    for (const [value,label] of [['personal','개인 보관 · 지원서에 자동 사용하지 않음'],['shared','취업 자료 · Codex 지원서 작성에 활용']]) { const option=el('option','',label); option.value=value; scope.append(option); }
    scopeLabel.append(scope);
    const count = el('p','help','0개 선택 · 최대 40개'); count.setAttribute('role','status');
    const save = button('선택한 이야기 가져오기', () => historyAction(async () => {
      if (!chosen.size) throw new Error('가져올 이야기를 선택하세요.');
      const result = await post('/api/codex-history',{action:'import',scan_id:scan.scan_id,candidate_ids:[...chosen],scope:scope.value,confirmed:true},60000);
      const imported = Number.isInteger(result.count) ? result.count : arr(result.documents).length;
      const already = arr(result.already).length;
      const message = `이야기 ${imported}개 저장 · 이미 있는 자료 ${already}개. 선택한 원문을 참고자료로 보관했어요. 기존 개인 보관 범위는 유지했어요.`;
      chosen.clear();
      host.replaceChildren(button('저장 자료에서 확인하기', () => $('materials-panel').scrollIntoView({behavior:'smooth',block:'start'}),'button secondary'));
      $('codex-history-status').textContent = message; notify(message);
      // Import success is independent of a later state-refresh failure.
      await refresh();
    })); save.id = 'codex-history-import'; save.disabled = true;
    const update = () => { count.textContent = `${chosen.size}개 선택 · 최대 40개`; save.disabled = !chosen.size; };
    for (const candidate of candidates) {
      const row = el('div','codex-history-candidate');
      const label = el('label','codex-history-choice'); const check = el('input'); check.type='checkbox'; check.value=candidate.id;
      check.setAttribute('aria-label',`${candidate.title || '대화'} · ${text(candidate.preview).slice(0,60)} 선택`);
      check.addEventListener('change', () => {
        if (check.checked && chosen.size >= 40) { check.checked=false; notify('한 번에 40개까지 가져올 수 있어요. 나머지는 다음에 선택해 주세요.'); return; }
        check.checked ? chosen.add(candidate.id) : chosen.delete(candidate.id); update();
      });
      const description = el('div'); description.append(el('strong','',candidate.title || '제목 없는 대화'),el('p','help',`${candidate.timestamp || '시각 미확인'} · ${candidate.length || 0}자${candidate.status === 'duplicate' ? ' · 이미 저장한 내용' : ''}`),el('p','codex-history-preview',candidate.preview));
      label.append(check,description); row.append(label);
      const raw = el('div','codex-history-raw');
      row.append(button('원문과 출처 확인', () => historyAction(async () => {
        const original = await post('/api/codex-history',{action:'read',scan_id:scan.scan_id,candidate_id:candidate.id});
        if (typeof original.text !== 'string') throw new Error('원문을 읽지 못했어요. 다시 검색해 주세요.');
        raw.replaceChildren(el('pre','material-source',original.text),el('p','help',original.limitations),el('p','help',`출처: ${original.source?.title || candidate.title} · 대화 ${candidate.session_id} · ${candidate.project}`));
      }),'link-button'),raw); list.append(row);
    }
    host.append(list,scopeLabel,el('p','help','개인 보관이 기본이에요. 지원서에 쓰려면 「취업 자료」를 직접 선택하세요. 기존 개인 자료는 자동으로 공유 범위를 넓히지 않아요.'),count,save);
  }

  // ---- Import existing material ---------------------------------------------------------------------
  const importSelection = new Set(); const importEdits = new Map(); let importScan = null;
  let importScope = 'shared';
  const statusText = { ready:'가져올 수 있어요', duplicate:'이미 가져왔어요', sensitive:'민감한 서류로 보여 뺐어요', too_large:'20MB 초과', unsafe:'안전하게 읽을 수 없는 경로', limit:'개수 제한' };
  function importSourcePath(file) {
    if (!file.folder || !file.source_path) return file.source_path || file.path;
    const separator = file.folder.includes('\\') ? '\\' : '/';
    const relative = separator === '\\' ? file.source_path.replaceAll('/', '\\') : file.source_path;
    return file.folder.replace(/[\\/]+$/, '') + separator + relative;
  }
  function renderImport() {
    const imp = state.import || {}; const body = $('import-body'); body.replaceChildren();
    if (imp.error) body.append(el('p','inline-error',imp.error));
    if (importScan && importScan.v04) {
      const box = el('div','import-v04'); box.append(el('strong','','이전 버전(v0.4) 자료실을 찾았어요'), el('p','help','정리해 둔 사실과 정정 기록을 그대로 나의 기억으로 옮겨요. AI를 쓰지 않아 바로 끝나요.'));
      box.append(button('이전 자료실 그대로 가져오기', b => action('import-v04', b, async () => { const r = await post('/api/import/v04', { folder: $('import-folder').value.trim() }); notify(`기억 ${r.imported}개를 가져왔어요${r.already ? ` (이미 있던 ${r.already}개는 건너뜀)` : ''}. 정정 기록 ${r.corrections}건도 유지했어요.`); importScan.v04 = ''; renderImport(); })));
      body.append(box);
    }
    if (imp.status === 'reading') body.append(el('p','help','이전 파일 작업이 기록되어 있습니다. 상태 확인은 Codex에 요청하세요.'));
    const pending = arr(imp.candidates).filter(c => c.status === 'pending');
    if (pending.length) body.append(candidateList(pending, imp));
    if (imp.status === 'done' && arr(imp.candidates).length) body.append(el('p','help',`${arr(imp.candidates).filter(c => c.status === 'accepted').length}개를 기억에 저장했어요. 다른 폴더도 가져올 수 있어요.`));
    const files = arr(importScan?.files || imp.files); if (!files.length) return;
    const ready = files.filter(f => ['ready','duplicate'].includes(f.status));
    const head = el('div','import-head'); head.append(el('strong','',`파일 ${files.length}개 · 가져올 수 있는 파일 ${ready.length}개`));
    const all = button(importSelection.size === ready.length ? '모두 해제' : '모두 선택', () => { if (importSelection.size === ready.length) importSelection.clear(); else ready.forEach(f => importSelection.add(f.path)); renderImport(); }, 'button secondary small');
    head.append(all); body.append(head);
    const list = el('div','import-files');
    for (const f of files) {
      const row = el('label',`import-file status-${f.status}`); const box = el('input'); box.type = 'checkbox'; box.disabled = !['ready','duplicate'].includes(f.status); box.checked = importSelection.has(f.path);
      box.addEventListener('change', () => { box.checked ? importSelection.add(f.path) : importSelection.delete(f.path); const save = body.querySelector('#import-documents'); if (save) save.disabled = !importSelection.size; });
      const name = el('span','import-path',f.name || f.source_path || f.path); name.title = importSourcePath(f);
      row.append(box, name, el('span','help',f.reason || statusText[f.status] || f.status)); list.append(row);
    }
    body.append(list);
    const scopeLabel = el('label','','원문 사용 범위'); const scope = el('select'); scope.id = 'import-document-scope';
    for (const [value, title] of [['shared','취업 자료 · Codex 커리어 작업에 공유'],['personal','개인 보관 · 커리어 자료에서 제외']]) { const option = el('option','',title); option.value = value; scope.append(option); }
    scope.value = importScope; scope.addEventListener('change', () => { importScope = scope.value; }); scopeLabel.append(scope); body.append(scopeLabel);
    body.append(el('p','help','선택한 파일의 원문을 출처와 함께 저장한 뒤 Codex가 내용을 읽어 경험과 근거를 자동 정리해요. 개인 보관 자료에서 정리한 경험은 개인 범위를 유지해요. 원본 파일과 기본 프로필은 바꾸지 않아요.'));
    body.append(el('p','help','같은 폴더·같은 파일의 정정은 새 버전으로 남습니다. 이전 원문은 삭제하지 않고 보존하며 Codex는 최신 활성 원문을 참고합니다.'));
    body.append(el('p','help','이미 가져온 파일도 선택해 개인 보관으로 범위를 좁힐 수 있습니다. 기존 개인 보관 자료는 정정·중복 가져오기에서도 개인 범위를 유지합니다.'));
    if (imp.read) body.append(el('p','help',`최근 불러온 원문 ${imp.read}개 · 분석과 작성은 Codex에서 진행하세요.`));
    const save = button('선택 자료 불러오기', b => action('import-documents', b, async () => {
      if (!importSelection.size) throw new Error('가져올 자료를 선택하세요.');
      const scanId = importScan?.scan_id || imp.scan_id;
      const result = await post('/api/import/documents', { paths:[...importSelection], scope:importScope, ...(scanId ? {scan_id:scanId} : {}) });
      const preserved = importScope === 'shared' ? [...arr(result.documents),...arr(result.already_documents)].filter(d => d.scope === 'personal').length : 0;
      importSelection.clear(); importScan = null; signatures.delete('import');
      notify(state.demo?.synthetic ? `가상 샘플 원문 ${result.saved}개를 임시 저장소에 저장 · 중복 ${result.already || 0}개 제외. 경험 정리 상태는 ‘정리한 경험’에서 확인하세요.` : `참고자료 원문 ${result.saved}개 저장 · 중복 ${result.already || 0}개 제외.${preserved ? ` 기존 개인 보관 ${preserved}개의 범위를 유지했습니다.` : ''} 경험 정리→키워드→맞춤 공고 추천이 자동으로 이어져요. ‘정리한 경험’에서 진행 상태를 확인하세요.`);
      await refresh(); renderImport();
    })); save.id = 'import-documents'; save.disabled = !importSelection.size; body.append(save);
    const guide = el('a','button secondary','Codex에서 작성 안내'); guide.href = '#home'; body.append(guide);
    body.append(button('선택한 파일 경로 복사', b => action('copy-paths', b, async () => {
      if (!importSelection.size) throw new Error('파일을 선택하세요.');
      const selected = files.filter(file => importSelection.has(file.path));
      if (selected.length !== importSelection.size) throw new Error('파일 목록이 바뀌었어요. 복사할 파일을 다시 선택해 주세요.');
      await copyText(selected.map(importSourcePath).join('\n')); notify('선택한 경로를 복사했어요. Codex에 전달하세요.');
    }), 'button secondary'));
  }
  function candidateList(pending, imp) {
    const wrap = el('div','import-candidates');
    wrap.append(el('strong','',`확인할 후보 ${pending.length}개`), el('p','help','맞는 것만 체크해 저장하세요. 문장은 눌러서 고칠 수 있고, 원문 근거는 파일에서 그대로 가져온 문장이에요.'));
    const chosen = new Set();
    for (const c of pending) {
      const row = el('div',`candidate conf-${c.confidence}`); const box = el('input'); box.type = 'checkbox'; box.checked = chosen.has(c.id);
      box.addEventListener('change', () => { box.checked ? chosen.add(c.id) : chosen.delete(c.id); });
      const main = el('div','candidate-main'); const content = el('textarea'); content.rows = 2; content.value = importEdits.get(c.id) || c.content;
      content.addEventListener('input', () => importEdits.set(c.id, content.value));
      main.append(content, el('p','candidate-quote',`“${c.quote}”`), el('p','help',`${c.doc}${c.doc_type === 'posting' ? ' · 채용공고로 보이는 파일이에요' : c.confidence === 'low' ? ' · 본인 역할이 불분명해요' : ''}`));
      row.append(box, main); wrap.append(row);
    }
    const actions = el('div','button-row');
    actions.append(button('체크한 것 저장', b => action('import-confirm', b, async () => {
      const accept = [...chosen]; const reject = pending.filter(c => !chosen.has(c.id)).map(c => c.id);
      const edits = Object.fromEntries([...importEdits].filter(([k]) => chosen.has(k)));
      const r = await post('/api/import/confirm', { accept, reject, edits }); importEdits.clear(); importSelection.clear(); $('import-body').replaceChildren(); signatures.delete('import');
      notify(`기억 ${r.saved}개를 저장했어요. 기존 이력과 다른 내용이 있으면 이력 사실 확인에서 물어볼게요.`);
    })), button('처음부터 다시', b => action('import-reset', b, async () => { await post('/api/import/reset'); importScan = null; importSelection.clear(); $('import-body').replaceChildren(); signatures.delete('import'); }), 'button secondary'));
    wrap.append(actions); return wrap;
  }
  $('import-folder-form').addEventListener('submit', event => {
    event.preventDefault(); const form = $('import-folder-form');
    action('import-scan', form.querySelector('[type="submit"]'), async () => {
      importScan = await post('/api/import/scan', { folder: $('import-folder').value.trim() }); importSelection.clear();
      arr(importScan.files).filter(f => f.status === 'ready').forEach(f => importSelection.add(f.path));
      await refresh(); renderImport();
    });
  });
  $('import-pick').addEventListener('click', () => action('import-pick', $('import-pick'), async () => {
    const r = await post('/api/pick-folder');
    if (r.unsupported) throw new Error('이 실행 방식에서는 폴더 선택 창을 열 수 없어요. 폴더 경로를 복사해 붙여 넣어 주세요.');
    if (r.folder) { $('import-folder').value = r.folder; $('import-folder-form').requestSubmit(); }
  }));
  $('backup-export').addEventListener('click', () => action('backup-export', $('backup-export'), async () => {
    const t = await session(); const response = await fetch(`/api/backup?token=${encodeURIComponent(t)}`, { credentials:'same-origin' });
    if (!response.ok) throw new Error(`백업을 만들지 못했어요 (HTTP ${response.status})`);
    const blob = await response.blob(); const url = URL.createObjectURL(blob); const a = document.createElement('a');
    a.href = url; a.download = (response.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'career-room-backup.zip';
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    notify('백업 파일을 내려받았어요. 새 컴퓨터의 같은 화면에서 ‘백업 파일 불러오기’로 옮길 수 있어요.');
  }));
  $('backup-file').addEventListener('change', async e => {
    const file = e.target.files[0]; if (!file) return; const label = $('backup-import'); label.classList.add('busy');
    try {
      const t = await session();
      const r = await request('/api/backup/restore', { method:'POST', headers:{ 'Content-Type':'application/zip', 'X-Career-Token':t }, body:file });
      const a = r.added || {}; notify(`백업에서 기억 ${a.memories || 0}개, 공고 ${a.jobs || 0}개, 지원서 ${a.applications || 0}개를 옮겼어요. 이미 있던 내용은 그대로 뒀어요.`);
      profileFilled = false; await refresh();
    } catch (err) { error('backup', err.message); } finally { e.target.value = ''; label.classList.remove('busy'); }
  });

  $('tasks-clear').addEventListener('click', () => action('tasks-clear',$('tasks-clear'),async () => { const r = await post('/api/tasks/clear'); notify(`끝난 일 ${r.removed}개를 목록에서 지웠어요. 이력·지원서는 그대로예요.`); }));
  async function loadHidden() {
    const data = await request('/api/hidden'); const list = $('hidden-list'); list.replaceChildren();
    const rows = [...arr(data.jobs).map(x => ({ ...x, kind:'jobs', label:'공고' })), ...arr(data.applications).map(x => ({ ...x, kind:'applications', label:'지원서' }))];
    if (!rows.length) { list.append(el('p','help','숨긴 항목이 없어요.')); return; }
    for (const x of rows) {
      const row = el('div','source-row'); const info = el('div','source-info'); info.append(el('strong','',`${x.company || '회사'} · ${x.title || x.label}`), el('p','',`${x.label} · ${formatDate(x.hidden_at)} 숨김`));
      row.append(info, button('되돌리기', b => action(`restore-${x.id}`, b, async () => { await post(`/api/${x.kind}/${encodeURIComponent(x.id)}/restore`); notify('다시 목록에 보이게 했어요.'); await loadHidden(); }), 'button secondary small'));
      list.append(row);
    }
  }
  $('hidden-load').addEventListener('click', () => action('hidden-load',$('hidden-load'),loadHidden));
  function bindForm(id,key,path,success) {
    const form = $(id); if (!form) return; form.addEventListener('submit', event => { event.preventDefault(); const data = Object.fromEntries(new FormData(form)); action(key, form.querySelector('[type="submit"]'), async () => { await post(path,data); success(form); }); });
  }
  bindForm('profile-form','profile','/api/profile', () => { profileDirty = false; notify('나의 기본 정보를 저장했습니다.'); });
  bindForm('source-form','source','/api/sources', form => { form.reset(); notify('채용 소스를 등록했습니다. 공고 수집과 분석은 Codex에 요청하세요.'); });
  $('source-kind').addEventListener('change',updateSourceForm); $('source-form').addEventListener('reset',() => setTimeout(updateSourceForm)); updateSourceForm();
  bindForm('job-form','job','/api/jobs', form => { form.reset(); $('job-dialog').close(); notify('공고를 저장했습니다.'); });
  $('memory-cancel').addEventListener('click',resetMemory);
  $('memory-form').addEventListener('submit', event => {
    event.preventDefault(); const form = $('memory-form');
    const payload = Object.fromEntries(new FormData(form)); payload.content = payload.content.trim();
    if (!payload.content) { error('memory','기억할 내용을 입력해 주세요.'); return; }
    if (correctingMemory != null) payload.supersedes = correctingMemory;
    if (form.dataset.busy) return;
    const saveHash = location.hash, saveTarget = new URLSearchParams(saveHash.split('?')[1] || '').get('record');
    form.dataset.busy = 'true'; $('memory-cancel').disabled = true;
    action('memory',$('memory-submit'),async () => {
      const saved = await post('/api/memories',payload);
      const savedId = typeof saved?.id === 'string' || Number.isInteger(saved?.id) ? text(saved.id) : '';
      if (!isSpace() && recordsView && location.hash === saveHash && savedId &&
          (saveTarget === text(payload.supersedes) || payload.scope === 'personal')) {
        const params = new URLSearchParams(saveHash.split('?')[1] || ''); params.set('record',savedId);
        history.replaceState(history.state,'','#profile?'+params); routedHash = location.hash;
        memoryBrowse.targetRecord = savedId; $('memory-assignment').value = 'all';
        // The user explicitly chose this scope in the saved form. Show only
        // that record, rather than silently expanding the private list.
        if (payload.scope === 'personal') $('memory-personal').checked = true;
      }
      resetMemory();
      if (memoryBrowse.remote) await readMemories(false);
      notify('기억을 저장했습니다. 정정된 이전 기록은 보존됩니다.');
    }).finally(() => { delete form.dataset.busy; $('memory-cancel').disabled = false; $('memory-submit').textContent = correctingMemory == null ? (isSpace() ? '기억 저장' : '기록 저장') : '정정 기록 저장'; });
  });
  $('workspace-open').addEventListener('click', () => tutorial.startHandoff());
  async function refreshTutorialMaterials() {
    // A skipped/in-flight poll is not proof that the newly saved collection was loaded.
    const latest = await request('/api/state');
    if (!latest.profile || !latest.materials || !Array.isArray(latest.materials.documents)) throw new Error('자료 목록을 확인하지 못했어요. 잠시 후 다시 확인해 주세요.');
    state = {...state, profile:latest.profile, materials:latest.materials,
      memories:arr(latest.memories), readiness:latest.readiness};
    tutorial.update(state);
    careerExperiences?.update(state);
  }
  careerExperiences = window.CareerExperiences.mount($('career-experiences'), {post,notify,refresh});
  function mountExperienceGuidance() {
    homeExperienceSubscription?.();
    homeExperienceSubscription = careerExperiences.subscribe(data => {homeExperienceState = data; experienceCatalog?.setPreparation?.(data); if (loaded) renderHomePreparation();});
    experienceGuidance = window.CareerExperienceGuidance.mount([$('home-experience-guidance'),$('library-experience-guidance')], {
      experiences:careerExperiences, addMaterials:()=>tutorial.addMaterials(), addNote:()=>tutorial.addNote(), notify
    });
    experienceGuidance.update(state);
  }
  mountExperienceGuidance();
  window.addEventListener('pagehide', () => {experienceGuidance.unmount();careerExperiences.unmount();});
  window.addEventListener('pageshow', event => {
    if (event.persisted) {careerExperiences = window.CareerExperiences.mount($('career-experiences'), {post,notify,refresh}); mountExperienceGuidance();careerExperiences.update(state); renderMemories();}
  });
  careerDiscovery = window.CareerDiscovery.mount($('career-discovery'), {
    post, notify, refresh, subscribeKeywords:window.CareerKeywords.subscribe,
    openPreferences:()=>profileSummary.edit('preferences','jobs'),
    sampleMode:() => state.demo?.recommendation_samples === true,
    writeJob:copyJobWritingRequest, openSavedApplication:jobApplicationLink, savedApplicationId:job => savedApplicationForJob(job)?.id,
    async hideJob(job) {
      await post(`/api/jobs/${encodeURIComponent(job.id)}/hide`);
      await refresh(); notify('공고를 숨겼어요. 설정에서 되돌릴 수 있어요.');
    }
  });
  profileSummary = window.CareerProfileSummary.mount($('profile-summary'), {post,notify,onSaved:async()=>{await refresh();}});
  const mountKeywords = host => window.CareerKeywords.mount(host, {post, notify});
  mountKeywords($('profile-career-keywords'));
  experienceCatalog = window.CareerExperienceCatalog.mount($('experience-catalog'), {
    post, notify, addMaterials:()=>tutorial.addMaterials(), analyze:()=>careerExperiences.analyze(),
    sourceName(id) {
      const source = state.materials?.documents?.find(doc => doc.id === id)?.source;
      return text(source?.path || source?.title).split(/[\\/]/).pop();
    },
    openMaterials:()=>{location.hash='profile?tab=files';}, addNote:()=>tutorial.addNote(),
    refreshPreparation:()=>careerExperiences.refresh(),
    onSelection(id) {
      if (document.body.dataset.view !== 'profile' || document.body.dataset.libraryTab !== 'keywords' || experienceView === 'map') return;
      const params = new URLSearchParams(location.hash.split('?')[1] || '');
      if (id) params.set('experience',id); else params.delete('experience');
      history.replaceState(history.state,'','#profile?' + params);routedHash=location.hash;appliedExperienceRoute=location.hash;
      syncExperienceViewLinks(id);
    },
    openEvidence(id,options={}) {
      sourceReturnState={query:$('materials-search').value,filter:$('materials-filter').value,offset:materialOffset,selected:selectedMaterialId};
      sourceJump={id,personalAllowed:options.includePersonal === true};
      const params = new URLSearchParams({tab:'files',source:id});
      if (options.experienceId) params.set('returnExperience',options.experienceId);
      if (options.includePersonal) params.set('personal','1');
      location.hash = 'profile?' + params;
    },
    showInMap(item) {
      const hash = '#profile?tab=keywords&view=map&experience=' + encodeURIComponent(item.id);
      mapHandoff = {hash,scope:experienceCatalog.isPersonalVisible()};
      location.hash = hash;
    }
  });
  experienceCatalog.subscribe(data => {homeCatalogState = data; if (loaded) renderHomePreparation();});
  window.addEventListener('careerroom:experience-open', event => {
    if (!event.detail?.id) return;
    const target = '#profile?tab=keywords&experience=' + encodeURIComponent(event.detail.id) + (event.detail.include_personal ? '&personal=1' : '');
    experienceCatalog.setPersonalVisibility(event.detail.include_personal === true);
    navigationViews.delete(target);
    location.hash = target;
  });
  window.addEventListener('careerroom:experience-catalog-changed', event => {
    if (event.detail?.source === 'map') experienceCatalog.refresh();
    else experienceMap?.refresh();
  });
  window.addEventListener('pagehide', () => experienceCatalog.setActive(false));
  experienceCatalog.setPreparation?.(homeExperienceState);
  window.addEventListener('pageshow', () => experienceCatalog.setActive(loaded && document.body.dataset.view === 'profile' && !$('library-keywords').hidden && !recordsView && experienceView !== 'map'));
  let textImportKey='', textImportRequest=null;
  const tutorial = window.CareerTutorial.mount($('tutorial-root'), {
    copyText, notify, mountKeywords,
    mountPreferences:(host,onSaved)=>window.CareerDiscovery.mountSetup(host,{post,onSaved:async()=>{await refresh();onSaved();}}),
    entry:$('tutorial-entry'), returnBar:$('tutorial-return'), openProject:openWorkspace,
    pickFolder:(kind='folders') => post('/api/pick-materials',{kind},310000),
    scanFolder:source => post('/api/import/scan',typeof source==='string'?{folder:source}:source),
    previewDocument:payload => post('/api/import/preview',payload),
    readFile:importResumeFile,
    async saveText(content, filename, scope) {
      const key=JSON.stringify([content,filename || '',scope]);
      if (key!==textImportKey) {textImportKey=key;textImportRequest=crypto.randomUUID();}
      const result = await post('/api/materials/text',{text:content,title:filename || '',scope,request_id:textImportRequest});
      try { await refreshTutorialMaterials(); } catch { result.refresh_warning=true; }
      return {...result,characters:content.length};
    },
    listHistoryProjects:()=>post('/api/codex-history',{action:'projects'}),
    scanHistory:payload=>post('/api/codex-history',{action:'scan',...payload},60000),
    readHistory:payload=>post('/api/codex-history',{action:'read',...payload}),
    async importHistory(payload) {
      const result=await post('/api/codex-history',{action:'import',...payload},60000);
      try { await refreshTutorialMaterials(); } catch { result.refresh_warning=true; }
      return result;
    },
    async saveDocuments(payload) {
      const result = await post('/api/import/documents',payload);
      signatures.delete('import');
      try { await refreshTutorialMaterials(); } catch { result.refresh_warning=true; }
      return result;
    },
    refreshMaterials:refreshTutorialMaterials,
    navigate(view, focus, replace = false) {
      if (replace) { history.replaceState(null, '', `#${view}`); route(); }
      else location.hash = view;
      if (focus) setTimeout(() => {
        const target = document.getElementById(focus);
        target?.scrollIntoView({behavior:'smooth',block:'start'});
        const field = target?.matches('input,textarea') ? target : target?.querySelector('input,textarea');
        field?.focus({preventScroll:true});
      }, 80);
    }
  });
  experienceMap = window.CareerExperienceMap.mount($('materials-map'), {
    post, notify, addMaterials:()=>tutorial.addMaterials(), compactToolbar:()=>!isSpace(),
    compactSlots: {search:$('experience-map-search'),options:$('experience-map-options')},
    onExperienceSelection(id) {
      if (isSpace() || document.body.dataset.view !== 'profile' || experienceView !== 'map') return;
      const params = new URLSearchParams(location.hash.split('?')[1] || '');
      if (id) params.set('experience',id); else params.delete('experience');
      history.replaceState(history.state,'','#profile?' + params);
      routedHash = location.hash;
      appliedExperienceRoute = id ? routedHash : '';
      syncExperienceViewLinks(id);
    },
    openMemory(id) {
      location.hash = isSpace() ? 'memory' : 'profile?tab=keywords&view=records&record='+encodeURIComponent(id);
      setTimeout(()=>document.getElementById(`memory-${id}`)?.scrollIntoView({behavior:'smooth',block:'center'}),80);
    }
  });
  $('library-map-link').addEventListener('click',event => {
    if (experienceView === 'map' || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    mapHandoff = {hash:new URL(event.currentTarget.href).hash,scope:experienceCatalog.isPersonalVisible()};
  });
  $('map-back-link').addEventListener('click',event => {
    if (experienceView === 'map' && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      experienceCatalog.setPersonalVisibility(experienceMap.isPersonalVisible());
    }
  });
  $('home-add-materials').addEventListener('click', event => { event.preventDefault(); tutorial.addMaterials(); });
  window.CareerKeywords.subscribe(data => {homeKeywordState = data; if (loaded) renderHomePreparation();});
  function homeAction(name) {
    if (name === 'add') return tutorial.addMaterials();
    if (name === 'note') return tutorial.addNote();
    if (name === 'organize') return careerExperiences.analyze();
    if (name === 'refresh') return careerExperiences.refresh();
    if (name === 'codex') return tutorial.startHandoff();
    location.hash = name === 'keywords' ? 'jobs?view=keywords' : name === 'jobs' ? 'jobs' : 'profile?tab=keywords';
  }
  $('home-next-action').addEventListener('click', () => homeAction($('home-next-action').dataset.action));
  $('home-organize').addEventListener('click', () => homeAction($('home-organize').dataset.action));
  document.querySelectorAll('[data-add-materials]').forEach(b=>b.addEventListener('click',event=>{event.preventDefault();tutorial.addMaterials();}));
  $('tutorial-download').addEventListener('click', () => {
    const url = URL.createObjectURL(new Blob([window.CareerTutorial.markdown()], { type:'text/markdown;charset=utf-8' }));
    const a = el('a'); a.href = url; a.download = '커리어룸_처음사용_튜토리얼.md'; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  careerUpdates = window.CareerUpdates.mount({root:$('career-updates'), notify,
    onConnectionRestored:() => {
      if ($('connection-label').textContent === '업데이트 적용 · 앱 재시작 중') {
        $('queue-banner').hidden = true; renderWorkspace();
      }
    },
    request:(path, options) => options?.method === 'POST'
      ? post(path, JSON.parse(options.body), options.timeoutMs) : request(path, options)
  });
  window.addEventListener('pagehide',() => careerUpdates.setActive(false));
  window.addEventListener('pageshow',() => careerUpdates.setActive(document.body.dataset.view === 'settings'));
  const narrowExperienceToolbar = window.matchMedia('(max-width: 700px)');
  function orderExperienceToolbar() {
    const toolbar = $('experience-toolbar');
    const first = toolbar.querySelector(narrowExperienceToolbar.matches ? '.experience-switcher' : '.experience-toolbar-search');
    if (toolbar.firstElementChild === first) return;
    const focused = first.contains(document.activeElement) ? document.activeElement : null;
    toolbar.prepend(first);
    focused?.focus({preventScroll:true});
  }
  narrowExperienceToolbar.addEventListener('change',orderExperienceToolbar);
  orderExperienceToolbar();
  window.addEventListener('hashchange',() => { route(); tutorial.routeChanged(); }); route();
  if (new URLSearchParams(location.search).get('preview') === 'job-dialog') $('job-dialog').showModal();
  session().then(() => error('session',null)).catch(e => error('session',`세션 준비 실패: ${e.message}`));
  refresh(); setInterval(refresh,3000);
})();
