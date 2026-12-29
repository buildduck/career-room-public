'use strict';
(() => {
  const sections = {
    identity:{title:'기본 정보',fields:['name','status']},
    preferences:{title:'희망 조건과 실제 경력',fields:['role','location','preferences','career_level','experience_months']},
    work:{title:'일하는 방식',fields:['dealbreakers','culture','energizing','draining']},
    resume:{title:'기존 이력서 원문',fields:['resume']}
  };
  const labels = {name:'이름',status:'현재 상태',role:'희망 직무',location:'희망 지역',preferences:'선호 조건',
    career_level:'실제 직무 경력',experience_months:'총 직무 경력 (개월, 선택)',dealbreakers:'절대 안 되는 조건',
    culture:'잘 맞는 조직 분위기',energizing:'에너지가 나는 일',draining:'지치는 일',resume:'이력서 전체 원문'};
  const levels = {unknown:'미확인',entry:'신입',experienced:'경력'};
  const text = value => Array.isArray(value) ? value.join(', ') : typeof value === 'string' ? value : '';
  const node = (tag,cls,value) => {
    const n = document.createElement(tag); if (cls) n.className = cls;
    if (value != null) n.textContent = String(value); return n;
  };
  const button = (label,fn,cls='button secondary') => {
    const b = node('button',cls,label); b.type = 'button'; b.addEventListener('click',fn); return b;
  };
  const clone = value => JSON.parse(JSON.stringify(value));
  const normalizedResume = value => value.replace(/\r\n?/g,'\n');
  // Textareas normalize CRLF. Keep untouched original characters, including
  // mixed line endings; a no-op edit must never send a normalized replacement.
  function editedResume(original,edited) {
    const normalized = normalizedResume(original); if (edited === normalized) return original;
    let start=0,end=0;
    while (start < normalized.length && start < edited.length && normalized[start] === edited[start]) start++;
    while (end < normalized.length-start && end < edited.length-start && normalized[normalized.length-1-end] === edited[edited.length-1-end]) end++;
    const offsets=[0];
    for (let i=0;i<original.length;i++) { if (original[i] === '\r' && original[i+1] === '\n') i++; offsets.push(i+1); }
    let inserted=edited.slice(start,edited.length-end);
    if (original.includes('\r\n') && !original.replace(/\r\n/g,'').includes('\n')) inserted=inserted.replace(/\n/g,'\r\n');
    return original.slice(0,offsets[start])+inserted+original.slice(offsets[normalized.length-end]);
  }
  let sequence=0;
  function mount(host,{post,notify=()=>{},onSaved=()=>{}}={}) {
    let profile={revision:0},preferences=null,preferenceVersion=0,profileLoaded=false,loading=null,loadError='',active=null,returnFocus=null;
    const drafts=new Map(),cards=new Map(),prefix=`career-profile-${++sequence}`;
    const root=node('div','profile-summary'),loadStatus=node('p','profile-summary-note');
    loadStatus.setAttribute('role','status');
    const dialog=node('dialog','profile-summary-dialog'); dialog.setAttribute('aria-labelledby',`${prefix}-title`);
    const form=node('form','profile-summary-form'),heading=node('h2','', ''); heading.id=`${prefix}-title`;
    const explanation=node('p','profile-summary-note'),differences=node('div','profile-summary-differences');
    const fields=node('div','profile-summary-fields'),message=node('p','profile-summary-status'); message.setAttribute('role','status');
    const conflictValues=node('dl','profile-summary-conflict-values'),actions=node('div','profile-summary-actions');
    // Submission is owned by the form (including Enter).
    const save=node('button','button','저장'); save.type='submit';
    const retry=button('같은 요청으로 저장 확인',()=>submit(),'button');
    const rebase=button('최신 저장본을 확인했고 다시 저장할게요',()=>rebaseDraft());
    const cancel=button('취소',()=>close(true)),closeButton=button('닫기',()=>close(false));
    actions.append(cancel,closeButton,rebase,retry,save);
    form.append(heading,explanation,differences,fields,conflictValues,message,actions); dialog.append(form);
    document.body.append(dialog);
    const inputs=new Map();
    function pair(dl,label,value,empty='미입력') {
      dl.append(node('dt','',label),node('dd',value === '' || value == null ? 'profile-summary-empty' : '',value === '' || value == null ? empty : value));
    }
    function careerSummary() {
      if (!preferences) return '미확인';
      const level=levels[preferences.career_level] || '미확인',months=preferences.experience_months;
      return `${level}${Number.isInteger(months) && preferences.career_level !== 'entry' ? ` · 총 ${months}개월` : ''}`;
    }
    function mismatchContent(target,baseProfile=profile,basePreferences=preferences) {
      target.replaceChildren(); if (!basePreferences) return;
      for (const key of ['role','location']) if (text(baseProfile[key]) !== text(basePreferences[key])) {
        const dl=node('dl',''); pair(dl,`${labels[key]} · 작성용`,text(baseProfile[key]));
        pair(dl,`${labels[key]} · 추천용`,text(basePreferences[key])); target.append(dl);
      }
      if (target.children.length) target.append(node('p','profile-summary-note','작성용과 추천용이 달라요. 직접 바꾼 직무·지역만 두 곳에 함께 적용해요.'));
    }
    function renderSummary() {
      for (const [section,card] of cards) {
        card.edit.disabled=!profileLoaded || !preferences;
        const key=JSON.stringify(section === 'identity' ? [profile.name,profile.status,preferences?.career_level,preferences?.experience_months,preferences?.career_source] :
          section === 'preferences' ? [profile.role,profile.location,profile.preferences,preferences?.role,preferences?.location] :
          sections[section].fields.map(name=>profile[name]));
        if (key === card.key) continue;
        card.key=key;
        const content=card.content; content.replaceChildren();
        const dl=node('dl','profile-summary-values');
        if (section === 'identity') {
          pair(dl,'이름',text(profile.name)); pair(dl,'현재 상태',text(profile.status));
          pair(dl,'실제 직무 경력',careerSummary(),'미확인'); content.append(dl);
          if (preferences?.career_source && preferences.career_source !== '미확인') content.append(node('p','profile-summary-note',`확인 출처: ${preferences.career_source}`));
        } else if (section === 'preferences') {
          pair(dl,'희망 직무 · 작성용',text(profile.role)); pair(dl,'희망 지역 · 작성용',text(profile.location));
          pair(dl,'선호 조건',text(profile.preferences)); content.append(dl);
          const mismatch=node('div','profile-summary-differences'); mismatchContent(mismatch); content.append(mismatch);
          if (preferences && ['role','location'].every(k=>text(profile[k]) === text(preferences[k])) && (text(profile.role) || text(profile.location)))
            content.append(node('p','profile-summary-note','작성과 추천에 같은 희망 조건을 사용해요.'));
          content.append(node('p','profile-summary-note','희망 조건은 실제 경력과 구분해요.'));
        } else if (section === 'work') {
          for (const key of sections.work.fields) pair(dl,labels[key],text(profile[key])); content.append(dl);
        } else if (text(profile.resume)) {
          const details=node('details','profile-summary-reader'),pre=node('pre','',text(profile.resume));
          details.open=!!card.reader?.open; pre.scrollTop=card.pre?.scrollTop || 0;
          details.append(node('summary','','전체 원문 보기'),pre); content.append(details); card.reader=details; card.pre=pre;
        } else content.append(node('p','profile-summary-empty','저장한 이력서 원문이 없어요.'));
      }
      loadStatus.textContent=loadError || (loading ? '추천 조건을 확인하고 있어요.' : '');
      root.setAttribute('aria-busy',loading ? 'true' : 'false');
      reload.hidden=!loadError;
    }
    function sourceValues(section,context) {
      const result={};
      for (const key of sections[section].fields) {
        if (['career_level','experience_months'].includes(key)) result[key]=preferences?.[key] ?? (key === 'career_level' ? 'unknown' : null);
        else if (context === 'jobs' && ['role','location'].includes(key)) result[key]=text(preferences?.[key]);
        else result[key]=text(profile[key]);
      }
      return result;
    }
    function changed(draft) {
      return Object.fromEntries(Object.keys(draft.values).filter(k=>draft.values[k] !== draft.base[k]).map(k=>[k,draft.values[k]]));
    }
    function isDirty() { return [...drafts.values()].some(d=>d.pending || d.conflict || Object.keys(changed(d)).length); }
    function update(state={}) {
      if (state.profile && Number.isInteger(state.profile.revision) && state.profile.revision >= profile.revision) { profile=clone(state.profile); profileLoaded=true; }
      const incoming=state.discovery_preferences || state.preferences;
      if (incoming && Number.isInteger(incoming.revision) && (!preferences || incoming.revision >= preferences.revision)) { preferences=clone(incoming); preferenceVersion++; }
      for (const draft of drafts.values()) {
        if (!draft.pending && (draft.profile_revision !== profile.revision || draft.revision !== preferences?.revision)) {
          if (draft === active || Object.keys(changed(draft)).length) draft.conflict=true;
          else if (preferences) {
            draft.base=sourceValues(draft.section,draft.context); draft.values={...draft.base};
            draft.profile_revision=profile.revision; draft.revision=preferences.revision;
          }
        }
      }
      renderSummary(); renderStatus();
      if (profileLoaded && !preferences && !loading && !loadError) void loadPreferences();
    }
    async function loadPreferences() {
      if (loading) return loading;
      if (typeof post !== 'function') { loadError='추천 조건을 불러올 수 없어요.'; renderSummary(); return; }
      const version=preferenceVersion;
      loading=(async()=>{
        try {
          const data=await post('/api/career-discovery',{action:'preferences'});
          if (!data || !Number.isInteger(data.revision) || data.revision < 0 || !Object.hasOwn(levels,data.career_level) ||
              !(data.experience_months === null || Number.isInteger(data.experience_months) && data.experience_months >= 0 && data.experience_months <= 600) ||
              typeof data.role !== 'string' || typeof data.location !== 'string') throw new Error('추천 조건을 읽지 못했어요. 다시 불러와 주세요.');
          if (!preferences || data.revision > preferences.revision || version === preferenceVersion) update({preferences:data});
          loadError='';
        }
        catch(e) { loadError=e.message || '추천 조건을 불러오지 못했어요.'; }
        finally { loading=null; renderSummary(); }
      })(); renderSummary(); return loading;
    }
    function syncInputs() {
      if (!active) return;
      for (const [key,input] of inputs) {
        input.disabled=!!active.pending || active.busy;
        if (key === 'experience_months') input.disabled ||= active.values.career_level !== 'experienced';
      }
    }
    function renderStatus() {
      if (!active) return;
      const d=active; syncInputs();
      save.hidden=!!d.pending; save.disabled=d.busy || d.conflict || !Object.keys(changed(d)).length;
      retry.hidden=!d.pending; retry.disabled=d.busy;
      rebase.hidden=!d.conflict || !!d.pending; rebase.disabled=d.busy;
      conflictValues.hidden=!d.conflict;
      conflictValues.replaceChildren();
      if (d.conflict) {
        const current=sourceValues(d.section,d.context);
        for (const key of Object.keys(changed(d))) pair(conflictValues,`${labels[key]} · 최신 저장값`,key === 'career_level' ? levels[current[key]] : current[key]);
      }
      message.textContent=d.busy ? '저장하고 있어요. 닫아도 요청은 유지돼요.' : d.error || (d.pending ? '저장 응답을 확인하지 못했어요. 같은 요청으로 확인해 주세요.' : d.conflict ? '다른 화면에서 변경됐어요. 입력은 유지했어요. 최신 저장값을 확인해 주세요.' : '');
      form.setAttribute('aria-busy',d.busy ? 'true' : 'false');
    }
    function buildEditor() {
      fields.replaceChildren(); inputs.clear(); const d=active;
      heading.textContent=sections[d.section].title;
      explanation.textContent=d.section === 'resume' ? '전체 원문을 직접 수정해요. 저장할 때 공백과 내용을 임의로 줄이거나 AI로 바꾸지 않아요.' : d.section === 'preferences' ? '직접 바꾼 희망 직무·지역만 작성과 추천에 함께 적용해요. 실제 경력은 추천 조건에만 저장해요.' : '수정한 항목만 저장해요.';
      mismatchContent(differences); differences.hidden=d.section !== 'preferences';
      for (const key of sections[d.section].fields) {
        const input=node(key === 'career_level' ? 'select' : key === 'resume' ? 'textarea' : 'input');
        input.id=`${prefix}-${key}`; input.name=key;
        if (key === 'career_level') for (const [value,label] of Object.entries(levels)) { const option=node('option','',label); option.value=value; input.append(option); }
        else if (key === 'experience_months') { input.type='number'; input.min='0'; input.max='600'; input.step='1'; input.placeholder='미확인'; input.inputMode='numeric'; }
        else if (key === 'resume') input.rows=18;
        else input.type='text';
        if (key === 'name') input.autocomplete='name';
        const value=d.values[key]; input.value=key === 'resume' ? normalizedResume(value) : value == null ? '' : String(value);
        // Keep controls outside their labels: select option text otherwise
        // becomes part of label.textContent and breaks exact label lookup.
        const label=node('label','',labels[key]); label.htmlFor=input.id;
        const field=node('div','profile-summary-field'); field.append(label,input); fields.append(field); inputs.set(key,input);
        input.addEventListener(key === 'career_level' ? 'change' : 'input',()=>{
          if (d.pending || d.busy) return;
          if (key === 'experience_months') d.values[key]=input.value === '' ? null : /^\d+$/.test(input.value) ? Number(input.value) : input.value;
          else if (key === 'resume') d.values[key]=editedResume(d.base.resume,input.value);
          else d.values[key]=input.value;
          if (key === 'career_level') {
            d.values.experience_months=input.value === 'entry' ? 0 : input.value === 'unknown' ? null : d.values.experience_months === 0 ? null : d.values.experience_months;
            inputs.get('experience_months').value=d.values.experience_months == null ? '' : String(d.values.experience_months);
          }
          d.error=''; renderStatus();
        });
      }
      renderStatus();
    }
    async function edit(section='identity',context='profile') {
      if (!Object.hasOwn(sections,section) || !['profile','jobs'].includes(context)) throw new Error('수정할 정보 영역을 확인해 주세요.');
      if (!preferences) { loadError=''; await loadPreferences(); }
      if (!profileLoaded || !preferences) { notify(loadError || '기본 정보를 불러온 뒤 다시 열어 주세요.'); return; }
      // One draft per section: reopening from another entry never replaces it.
      let d=drafts.get(section);
      if (d && !d.pending && !d.conflict && !Object.keys(changed(d)).length) {
        const base=sourceValues(section,context); d.context=context; d.base=base; d.values={...base};
        d.profile_revision=profile.revision; d.revision=preferences.revision;
      }
      if (!d) {
        const base=sourceValues(section,context);
        d={section,context,base,values:{...base},profile_revision:profile.revision,revision:preferences.revision,pending:null,busy:false,conflict:false,error:''}; drafts.set(section,d);
      }
      active=d; returnFocus=document.activeElement; buildEditor();
      if (!dialog.open) dialog.showModal();
      inputs.values().next().value?.focus();
    }
    function close(discard) {
      if (active && discard && !active.pending && !active.busy && !active.conflict) drafts.delete(active.section);
      if (dialog.open) dialog.close();
      active=null; returnFocus?.focus?.();
    }
    function rebaseDraft() {
      const d=active; if (!d || d.pending || d.busy) return;
      const edits=changed(d),base=sourceValues(d.section,d.context);
      d.base=base; d.values={...base,...edits}; d.profile_revision=profile.revision; d.revision=preferences.revision;
      d.conflict=false; d.error=''; buildEditor();
    }
    async function submit() {
      const d=active; if (!d || d.busy || d.conflict || (!d.pending && !Object.keys(changed(d)).length)) return;
      if (!d.pending) {
        const changes=changed(d);
        for (const [key,value] of Object.entries(changes)) {
          const max=key === 'resume' ? 200000 : ['role','location'].includes(key) ? 200 : 10000;
          if (key === 'experience_months') {
            if (value !== null && (!Number.isInteger(value) || value < 0 || value > 600)) { d.error='실제 직무 경력은 0~600개월 또는 미확인으로 입력해 주세요.'; renderStatus(); return; }
          } else if (typeof value !== 'string' || Array.from(value).length > max) { d.error=`${labels[key]}은 ${max}자 이내로 입력해 주세요.`; renderStatus(); return; }
        }
        d.pending={payload:{action:'save_common',request_id:crypto.randomUUID(),profile_revision:d.profile_revision,revision:d.revision,changes}};
      }
      const pending=d.pending; d.busy=true; d.error=''; renderStatus();
      let result;
      try {
        result=await post('/api/career-discovery',clone(pending.payload));
      if (!result?.profile || !result?.preferences || !Number.isInteger(result.profile.revision) || !Number.isInteger(result.preferences.revision) || result.profile.revision < pending.payload.profile_revision || result.preferences.revision < pending.payload.revision) throw new Error('저장 응답을 확인하지 못했어요. 같은 요청으로 다시 확인해 주세요.');
      } catch(e) {
        const status=e.status;
        if (status === 409) { d.pending=null; d.conflict=true; if (e.data?.current_state) update(e.data.current_state); }
        else if (status >= 400 && status < 500 && ![408,429].includes(status)) d.pending=null;
        d.error=e.message || '저장 응답을 확인하지 못했어요.'; d.busy=false; renderStatus(); return;
      }
      d.busy=false; d.pending=null;
      drafts.delete(d.section);
      // A late response acknowledges this request, but cannot roll newer state back.
      update(result);
      if (active === d) close(false);
      notify('정보를 저장했어요.');
      // Integration refresh errors must not turn a committed save into a retry.
      try { await onSaved(result); } catch(e) { notify(`저장은 완료했어요. 화면 갱신을 다시 확인해 주세요. ${e.message || ''}`); }
    }
    form.addEventListener('submit',event=>{event.preventDefault(); void submit();});
    dialog.addEventListener('cancel',event=>{event.preventDefault(); close(false);});
    dialog.addEventListener('close',()=>{if (!dialog.open) active=null;});
    for (const [section,config] of Object.entries(sections)) {
      const card=node('section',`profile-summary-card profile-summary-${section}`),header=node('div','profile-summary-heading');
      const title=node('h3','',section === 'preferences' ? '희망 조건' : config.title),editButton=button('수정',()=>edit(section));
      editButton.setAttribute('aria-label',`${config.title} 수정`); const content=node('div','profile-summary-content');
      header.append(title,editButton); card.append(header,content); root.append(card); cards.set(section,{content,edit:editButton});
    }
    const reload=button('추천 조건 다시 불러오기',()=>{loadError=''; void loadPreferences();});
    root.append(loadStatus,reload); host.replaceChildren(root);
    renderSummary();
    return {update,edit,isDirty};
  }
  window.CareerProfileSummary={mount};
})();
