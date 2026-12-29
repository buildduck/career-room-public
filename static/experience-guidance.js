'use strict';
(() => {
  const count = value => Number.isInteger(value) && value >= 0 ? value : 0;
  const el = (tag, cls, text) => {const n=document.createElement(tag); if(cls)n.className=cls; if(text!=null)n.textContent=text; return n;};
  const activeJob = job => ['queued','running','processing'].includes(job.status);
  // A zero result is a completed analysis, not an invitation to repeat the same AI call.
  function describe(data) {
    if (!data || !Number.isInteger(data.documents)) return {kind:data?.request_error?'unavailable':'loading'};
    const pipeline=data.pipeline, jobs=Array.isArray(data.jobs)?data.jobs:[];
    const active=jobs.some(activeJob) || count(data.active)>jobs.filter(j=>j.status==='prepared').length || ['queued','running'].includes(pipeline?.status);
    if (data.request_error) return {kind:'unavailable'};
    if (active) return {kind:'running'};
    if (count(data.errors) || (pipeline?.status==='error' && pipeline.phase==='experiences')) return {kind:'error'};
    if (jobs.some(j=>j.status==='prepared') || pipeline?.status==='prepared') return {kind:'prepared'};
    if (count(data.pending)) return {kind:count(data.completed)||count(data.memories)?'partial':'invite'};
    if (count(data.completed)) return {kind:count(data.memories)?'ready':'zero'};
    return {kind:'empty'};
  }
  function hash(text) {let h=2166136261; for(const c of text)h=Math.imul(h^c.charCodeAt(0),16777619); return (h>>>0).toString(16);}
  function mount(hosts, {experiences, addMaterials, addNote, notify=()=>{}, storage}) {
    if(storage===undefined)try{storage=window.localStorage;}catch{}
    let state={}, data=null, alive=true, hadWork=false, lastCompletion='', dismissal='';
    const cards=hosts.map(host => {
      const card=el('section','experience-guidance');card.setAttribute('aria-label','자료에서 경험 정리');card.hidden=true;
      const badge=el('p','experience-guidance-badge'),title=el('h3',''),description=el('p','experience-guidance-description');
      const status=el('p','experience-guidance-status');status.setAttribute('role','status');status.setAttribute('aria-atomic','true');
      const actions=el('div','button-row');
      const primary=el('button','button');primary.type='button';
      const secondary=el('a','text-link'), next=el('a','text-link'), later=el('button','link-button','나중에');later.type='button';
      const extra=el('details','experience-guidance-extra'); extra.append(el('summary','','정리 안내'),status,secondary,next);
      actions.append(primary,later);card.append(badge,title,description,extra,actions);host.replaceChildren(card);
      primary.addEventListener('click',() => {
        if(primary.disabled)return;
        const kind=describe(data).kind;
        if(kind==='unavailable')return experiences.refresh();
        if(['invite','partial','prepared','error'].includes(kind))return experiences.analyze();
        if(kind==='zero')return addNote();
        if(kind==='empty')return addMaterials();
      });
      later.addEventListener('click',()=>{
        const current=fingerprint();
        dismissal=dismissal===current?'':current;
        try {if(dismissal)storage?.setItem(storageKey(),dismissal);else storage?.removeItem(storageKey());}catch{}
        render();
      });
      return {card,badge,title,description,status,primary,secondary,next,later,extra};
    });
    const storageKey=()=>`careerroom.experience-guidance.v1.${hash(state.workspace?.path||'local')}`;
    function fingerprint() {
      // No filenames, original text, or one key per update are stored in browser preferences.
      return hash(JSON.stringify([state.workspace?.path,
        (state.materials?.documents||[]).map(d=>[d.id,d.sha256,d.status,d.scope]),
        data?.pending,(data?.jobs||[]).map(j=>[j.id,j.status])]));
    }
    function render() {
      if(!alive)return;
      const kind=describe(data).kind,pipeline=data?.pipeline,n=count(data?.pending),memories=count(data?.memories);
      const shared=count(state.materials?.counts?.shared);
      const catalog=state.experience_catalog;
      const catalogSummary=Number.isInteger(catalog?.representatives)&&catalog.representatives>=0&&Number.isInteger(catalog?.claims)&&catalog.claims>=0
        ?`경험 ${catalog.representatives}개 · 세부 내용 ${catalog.claims}개`:null;
      const titles={invite:'자료를 경험별로 모아볼까요?',partial:'새 자료를 경험에 반영할 수 있어요',
        running:'자료를 정리하고 다음 준비를 이어가고 있어요',prepared:'준비해 둔 경험 정리를 이어갈 수 있어요',
        error:'멈춘 경험 정리를 이어갈 수 있어요',ready:catalogSummary||`경험 ${memories}개가 원문 근거와 연결됐어요`,
        zero:'자료를 읽었지만 활용할 경험을 찾지 못했어요',empty:'경험을 정리할 취업 자료를 추가해 주세요',unavailable:'경험 정리 상태를 확인해 주세요'};
      const descriptions={invite:`자료 ${n}개를 경험별로 묶고 원문과 연결해요.`,
        partial:`미정리 자료 ${n}개를 반영해요. 이미 정리한 경험과 직접 고친 내용은 유지해요.`,
        running:'다른 화면에서 작업해도 계속돼요. 원문과 직접 고친 내용은 보존해요.',
        prepared:'Codex에서 준비한 작업을 이어서 실행해요. 기존 정리 결과와 원문은 유지해요.',
        error:'원문과 기존 결과는 보존돼 있어요. 미완료 자료부터 다시 확인해요.',
        ready:'자료에서 정리한 내용이에요. 필요한 내용만 원문과 대조해 수정하고 지원서에 활용하세요.',
        zero:'본인이 한 일이 드러나는 기록이 필요해요. 기억나는 활동을 대략 몇 줄만 추가해도 괜찮아요.',
        empty:'이력서·이전 자소서·프로젝트 기록을 넣어 주세요. 공고나 AI가 만든 예시는 실제 경험으로 정리하지 않아요.',
        unavailable:'원문 저장 실패를 뜻하지 않아요. 상태를 다시 확인하면 다음 행동을 안내해요.'};
      const collapsed=['invite','partial'].includes(kind)&&dismissal===fingerprint();
      for(const c of cards) {
        c.card.hidden=state.product_mode==='space'||kind==='loading'||(kind==='empty'&&!shared);
        c.card.dataset.state=kind;c.card.classList.toggle('is-collapsed',collapsed);c.card.setAttribute('aria-busy',String(!!data?.busy));
        c.badge.hidden=!['invite','partial'].includes(kind)||collapsed;
        c.badge.textContent=kind==='invite'?'경험 정리':'새 자료 반영';
        c.title.textContent=collapsed?`미정리 자료 ${n}개 · 경험 정리 가능`:titles[kind]||'';
        c.description.textContent=descriptions[kind]||'';c.description.hidden=collapsed;
        c.extra.hidden=collapsed||['zero','empty'].includes(kind);
        c.extra.open=['error','unavailable'].includes(kind);
        c.status.textContent=kind==='running'?({experiences:'경험과 근거 정리 중',keywords:'경험 정리 완료 · 강점·직무 키워드 정리 중',jobs:'경험·키워드 정리 완료 · 맞춤 공고 찾는 중'}[pipeline?.phase]||'경험과 원문 근거를 정리하고 있어요.')
          : kind==='error'?data?.jobs?.find(j=>j.status==='error')?.error||pipeline?.error||''
          : kind==='unavailable'?data?.request_error||''
          : ['invite','partial','prepared','error'].includes(kind)?'기존 Codex 로그인과 사용량을 사용해요. 정리 후 키워드·공고 추천으로 이어져요.'
          : kind==='ready'&&pipeline?.status==='waiting'&&pipeline.phase==='preferences'?'추천 조건을 확인하면 맞춤 공고 찾기까지 이어져요.':'';
        c.status.hidden=!c.status.textContent||collapsed;
        c.primary.hidden=['ready','running','loading'].includes(kind);
        c.primary.disabled=!!data?.busy||data?.read_only===true;
        c.primary.textContent=data?.busy?'상태 확인 중…':({invite:'자료에서 경험 정리하기',partial:'새 자료 반영하기',prepared:'경험 정리 이어가기',error:'이어서 정리하기',zero:'기억나는 활동 적기',empty:'자료 가져오기',unavailable:'정리 상태 다시 확인'}[kind]||'');
        c.secondary.hidden=!['ready','running','invite','partial','prepared','error'].includes(kind);
        c.secondary.href='#profile?tab=keywords';
        c.secondary.textContent=kind==='ready'?'경험·근거 보기':kind==='running'?'정리 진행 보기':'경험 정리 화면 보기';
        c.next.hidden=kind!=='ready';
        const needsPreferences=pipeline?.status==='waiting'&&pipeline.phase==='preferences';
        c.next.href=needsPreferences?'#jobs':'#profile?tab=keywords';
        c.next.textContent=needsPreferences?'추천 조건 확인하기':'중요한 경험 고르기';
        c.later.hidden=!['invite','partial'].includes(kind);c.later.textContent=collapsed?'다시 펼치기':'나중에';
        if(data?.read_only===true){c.status.hidden=false;c.status.textContent=data.note||'데모에서는 AI 작업을 실행하지 않아요.';}
      }
    }
    const unsubscribe=experiences.subscribe(next=>{
      data=next;
      if(describe(data).kind==='running')hadWork=true;
      if(hadWork&&['ready','zero'].includes(describe(data).kind)) {
        const key=JSON.stringify([data.completed,data.memories,data.pipeline?.generation]);
        if(lastCompletion!==key){lastCompletion=key;notify(count(data.memories)?`경험 ${data.memories}개를 정리했어요. 내 자료의 ‘경험’에서 원문 근거를 확인하세요.`:'자료 읽기를 마쳤어요. 경험이 드러나는 활동 기록을 추가할 수 있어요.');}
        hadWork=false;
      }
      render();
    });
    return {update(next){state=next;try{dismissal=storage?.getItem(storageKey())||'';}catch{}render();},unmount(){alive=false;unsubscribe();}};
  }
  window.CareerExperienceGuidance={mount,describe};
})();
