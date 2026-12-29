'use strict';
// Local folder graph. The server owns relationships; this view never infers a fact.
(() => {
  const NS = 'http://www.w3.org/2000/svg';
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));
  const types = {root:'내 자료',experience:'경험',collection:'자료 묶음',document:'원문 자료'};
  const importanceNames = ['가볍게','보조','기본','중요','대표'];
  function snapshot(value) {
    if(!value||!Array.isArray(value.nodes)||!Array.isArray(value.edges)||!Number.isInteger(value.revision)||!value.stats)
      throw new Error('지도 응답을 확인할 수 없어요. 목록 보기를 이용하거나 앱을 업데이트해 주세요.');
    return value;
  }
  function node(tag, cls, value) {
    const n = document.createElement(tag); if (cls) n.className = cls;
    if (value != null) n.textContent = String(value); return n;
  }
  function svg(tag, attrs = {}) {
    const n = document.createElementNS(NS, tag);
    for (const [key,value] of Object.entries(attrs)) n.setAttribute(key,String(value)); return n;
  }
  function button(label, run, cls = 'button secondary') {
    const n = node('button',cls,label); n.type = 'button'; n.addEventListener('click',run); return n;
  }
  function folder(kind, importance) {
    const icon=node('span','map-folder-icon');icon.setAttribute('aria-hidden','true');
    icon.append(node('span','map-folder-shadow'),node('span','map-folder-back'));
    for(let i=0;i<3;i++){const paper=node('span','map-folder-paper');paper.append(node('span'),node('span'),node('span'));icon.append(paper);}
    icon.append(node('span','map-folder-front'));
    if(importance>=4)icon.append(node('span','map-folder-star','✦'));
    return icon;
  }
  const LENS_RADIUS = 190;
  const smooth = value => {const t=clamp(value,0,1);return t*t*(3-2*t);};
  // Magnification is a continuous field around the pointer, never a nearest-node toggle.
  // Only the title uses a small 8px hysteresis so an equal-distance boundary is quiet.
  function focusProfile(items,camera,pointer,keyboard,previousTitle,spread=new Map()) {
    const candidates=items.map(n=>{const offset=spread.get(n.id);return {...n,sx:n.x*camera.scale+camera.x+(offset?.dx||0),sy:n.y*camera.scale+camera.y+(offset?.dy||0),offset};});
    for(const n of candidates)n.distance=pointer?Math.hypot(n.sx-pointer.x,n.sy-pointer.y):Infinity;
    let primary=pointer?candidates.reduce((best,n)=>n.distance<(best?.distance??Infinity)?n:best,null):candidates.find(n=>n.id===keyboard);
    if(pointer&&primary?.distance>=LENS_RADIUS)primary=null;
    const previous=pointer&&candidates.find(n=>n.id===previousTitle);
    if(primary&&previous&&previous.distance<LENS_RADIUS&&previous.distance<=primary.distance+8)primary=previous;
    return candidates.map(n=>{
      const landmark=n.kind==='root'||n.kind==='collection'||n.importance>=4;
      const base=n.kind==='root'?.92:landmark?.8:.62;
      const influence=pointer?smooth(1-n.distance/LENS_RADIUS):Number(n.id===keyboard);
      const strength=influence,focused=n.id===primary?.id;
      const peak=Math.max(base,clamp(1/camera.scale,.8,3.7));
      const overviewLabel=n.kind==='root'?.8:n.kind==='collection'?.8*smooth((camera.scale-.45)/.3):n.importance>=4?.8*smooth((camera.scale-.8)/.4):0;
      return {id:n.id,focus:focused?'primary':influence>0?'near':'none',strength,base,iconWidth:59+(n.importance||3)*16,
        scale:n.offset?.scale??base+(peak-base)*strength,
        label:focused?Math.max(overviewLabel,influence):pointer?0:overviewLabel,
        dx:n.offset?.dx||0,dy:n.offset?.dy||0,
        tiltX:pointer?clamp((pointer.y-n.sy)/12,-6,6)*strength:0,
        tiltY:pointer?clamp((pointer.x-n.sx)/12,-8,8)*strength:0};
    });
  }
  // A continuous radial lens, evaluated at every pointer position. No selected
  // neighborhood, nearest-N membership, frozen expansion floor, or seat search.
  // A short deterministic relaxation only clears magnified folders; distant
  // overview folders may overlap each other. These offsets are never saved.
  function spreadFolders(items,camera,anchor,bounds,pin=null) {
    if(!anchor)return new Map();
    const all=items.map((n,index)=>{
      const bx=n.x*camera.scale+camera.x,by=n.y*camera.scale+camera.y;
      const vx=bx-anchor.x,vy=by-anchor.y,d=Math.hypot(vx,vy);
      // r -> r + 2.8*r*exp(-r/45) is monotone: folders retain their
      // radial order. The field decays continuously, without a region boundary.
      const stretch=2.8*Math.exp(-d/45);
      return {id:n.id,index,bx,by,x:bx+vx*stretch,y:by+vy*stretch};
    });
    const offsets=new Map(all.map(n=>[n.id,{dx:n.x-n.bx,dy:n.y-n.by}]));
    const profile=focusProfile(items,camera,anchor,null,null,offsets);
    for(let i=0;i<all.length;i++){
      const n=all[i],p=profile[i],w=p.iconWidth*camera.scale*p.scale;
      n.scale=p.scale;n.strength=p.strength;n.rx=Math.max(22,w/2+4);n.ry=Math.max(22,w*.36365+4);
      n.mobility=.015+(1-p.strength)**4;
      if(n.id===pin?.id){n.x=pin.x;n.y=pin.y;n.scale=Math.max(p.base,clamp(1/camera.scale,.8,3.7));n.strength=1;n.mobility=0;
        const width=p.iconWidth*camera.scale*n.scale;n.rx=Math.max(22,width/2+4);n.ry=Math.max(22,width*.36365+4);}
    }
    // Fixed iteration/order and continuous pair corrections avoid the discrete
    // greedy seat switches. No simulation runs after the pointer settles.
    const pairs=[];
    for(let i=0;i<all.length;i++)for(let j=i+1;j<all.length;j++){
      const a=all[i],b=all[j],weight=1-(1-a.strength)*(1-b.strength);
      if(weight>=.00001)pairs.push({a,b,weight,i,j});
    }
    for(let pass=0;pass<10;pass++){
      const moves=all.map(()=>({x:0,y:0,count:0}));
      for(const {a,b,weight,i,j} of pairs){
        const angle=i*2.399963+j*.618034;
        const vx=b.x-a.x+Math.cos(angle)*.02,vy=b.y-a.y+Math.sin(angle)*.02;
        const distance=Math.max(Math.abs(vx)/(a.rx+b.rx+8),Math.abs(vy)/(a.ry+b.ry+8));
        if(distance>=1)continue;
        const push=(1-distance)/Math.max(.3,distance)*Math.min(1,weight*12),sum=a.mobility+b.mobility;
        const ax=vx*push*a.mobility/sum,ay=vy*push*a.mobility/sum;
        moves[i].x-=ax;moves[i].y-=ay;moves[i].count+=smooth(1-distance);
        moves[j].x+=vx*push-ax;moves[j].y+=vy*push-ay;moves[j].count+=smooth(1-distance);
      }
      for(let i=0;i<all.length;i++){
        const m=moves[i],divisor=Math.max(1,m.count);
        all[i].x+=m.x/divisor*.8;all[i].y+=m.y/divisor*.8;
      }
    }
    // The hovered folder is immovable. Finish its clearance explicitly so a
    // small overview folder cannot remain under its icon or its click area.
    const fixed=all.find(n=>n.id===pin?.id);
    if(fixed)for(const n of all){
      if(n===fixed)continue;
      const angle=n.index*2.399963;
      const vx=n.x-fixed.x+Math.cos(angle)*.02,vy=n.y-fixed.y+Math.sin(angle)*.02;
      const distance=Math.max(Math.abs(vx)/(fixed.rx+n.rx+8),Math.abs(vy)/(fixed.ry+n.ry+8));
      if(distance<1){const grow=1/Math.max(.00001,distance)-1;n.x+=vx*grow;n.y+=vy*grow;}
    }
    const settled=new Map(all.map(n=>[n.id,{dx:n.x-n.bx,dy:n.y-n.by}]));
    const visible=focusProfile(items,camera,anchor,null,null,settled);
    // Clearance can move a neighbor out of the lens. It must shrink there,
    // rather than retaining a large size at the old pointer location.
    // A broader, softer lens keeps several neighbors legible. Do not push an
    // entire dense cluster farther and farther just to preserve its initial size.
    // Cap each expansion to the room left after relaxation. This only shrinks
    // folders; min/max and smoothstep keep changes continuous under the pointer.
    const sizes=all.map((n,i)=>n.id===pin?.id?n.scale:Math.min(n.scale,visible[i].scale));
    for(let pass=0;pass<3;pass++)for(let i=0;i<all.length;i++){
      if(all[i].id===pin?.id||sizes[i]===profile[i].base)continue;
      const n=all[i],p=profile[i],unit=p.iconWidth*camera.scale;
      let allowed=sizes[i];
      for(let j=0;j<all.length;j++){
        if(i===j)continue;
        const b=all[j],w=profile[j].iconWidth*camera.scale*sizes[j];
        const dx=Math.abs(n.x-b.x),dy=Math.abs(n.y-b.y);
        const byX=(dx-Math.max(22,w/2)-2)/(unit/2);
        const byY=(dy-Math.max(22,w*.36365)-2)/(unit*.36365);
        const room=Math.max(byX,byY);
        allowed=Math.min(allowed,p.base+Math.max(0,room-p.base)*smooth((Math.max(dx,dy)-44)/8));
      }
      sizes[i]=Math.max(p.base,allowed);
    }
    return new Map(all.map((n,i)=>[n.id,{dx:n.x-n.bx,dy:n.y-n.by,scale:sizes[i]}]));
  }
  // All animated values advance on the same clock. No CSS transition restarts on mousemove.
  function advanceLens(current,target,dt,immediate=false) {
    const blend=immediate?1:1-Math.exp(-clamp(dt,1,100)/65),next={};
    for(const key of ['scale','label','tiltX','tiltY','strength','dx','dy']) {
      const end=target[key]||0,value=(current[key]||0)+(end-(current[key]||0))*blend;
      next[key]=Math.abs(value-end)<(key==='dx'||key==='dy'?.05:.001)?end:value;
    }
    return next;
  }
  // Prefer the normal caption below the folder, then try the other sides.
  // A title must not cover the very neighbor the user is trying to select.
  function captionSeat(items,camera,targets,id,bounds) {
    const byId=new Map(targets.map(n=>[n.id,n]));
    const boxes=items.map(n=>{const p=byId.get(n.id),w=p.iconWidth*camera.scale*p.scale;
      // Captions ignore pointer events, so the transparent 44px hit box is
      // safe to cross; reserve the visible folder rather than that empty area.
      return {id:n.id,x:n.x*camera.scale+camera.x+p.dx,y:n.y*camera.scale+camera.y+p.dy,rx:w/2,ry:w*.36365};});
    const p=boxes.find(n=>n.id===id);if(!p)return {x:0,y:0};
    const options=[{x:0,y:p.ry+8},{x:0,y:-p.ry-72},{x:p.rx+92,y:-32},{x:-p.rx-92,y:-32}];
    const area=(a,b)=>Math.max(0,Math.min(a.r,b.r)-Math.max(a.l,b.l))*Math.max(0,Math.min(a.b,b.b)-Math.max(a.t,b.t));
    let best=options[0],score=Infinity;
    for(const choice of options){const option={x:clamp(p.x+choice.x,92,Math.max(92,bounds.width-92))-p.x,y:clamp(p.y+choice.y,8,Math.max(8,bounds.height-120))-p.y};
      const r={l:p.x+option.x-84,r:p.x+option.x+84,t:p.y+option.y,b:p.y+option.y+64};
      const inside=area(r,{l:8,r:bounds.width-8,t:8,b:bounds.height-56});
      const overlap=boxes.reduce((sum,n)=>sum+area(r,{l:n.x-n.rx-4,r:n.x+n.rx+4,t:n.y-n.ry-4,b:n.y+n.ry+4})*(n.id===id?4:1),0);
      const cost=overlap+(168*64-inside)*4;
      if(cost<score){best=option;score=cost;}if(cost===0)break;
    }
    return best;
  }
  // Deterministic, bounded layout. One relaxation pass on data changes, no perpetual simulation.
  function layout(nodes, edges, previous = new Map()) {
    const points = new Map(), adjacency = new Map(nodes.map(n=>[n.id,[]]));
    for (const e of edges) {adjacency.get(e.source)?.push(e.target);adjacency.get(e.target)?.push(e.source);}
    const primary=nodes.filter(n=>n.kind==='experience'||n.kind==='collection');
    for (const n of nodes) {
      if(n.kind==='root'){points.set(n.id,{x:0,y:0,fixed:true});continue;}
      const saved=n.position || previous.get(n.id);
      if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y)) {points.set(n.id,{x:saved.x,y:saved.y,fixed:!!n.position});continue;}
      const parent=primary.indexOf(n);
      if(parent>=0){const angle=-Math.PI/2+parent*Math.PI*2/Math.max(1,primary.length);points.set(n.id,{x:Math.cos(angle)*285,y:Math.sin(angle)*230});}
    }
    for (const n of nodes) if(!points.has(n.id)) {
      const parent=(adjacency.get(n.id)||[]).find(id=>points.has(id)&&id!=='root') || 'root';
      const p=points.get(parent)||{x:0,y:0}, siblings=(adjacency.get(parent)||[]).filter(id=>nodes.find(n=>n.id===id)?.kind==='document');
      const i=Math.max(0,siblings.indexOf(n.id)),angle=Math.atan2(p.y,p.x)+(i-(siblings.length-1)/2)*.65;
      points.set(n.id,{x:p.x+Math.cos(angle)*210,y:p.y+Math.sin(angle)*185});
    }
    const ids=nodes.map(n=>n.id);
    for(let tick=0;tick<110;tick++) {
      const force=new Map(ids.map(id=>[id,{x:0,y:0}]));
      for(let i=0;i<ids.length;i++)for(let j=i+1;j<ids.length;j++) {
        const a=points.get(ids[i]),b=points.get(ids[j]);let dx=b.x-a.x,dy=b.y-a.y;
        if(Math.abs(dx)+Math.abs(dy)<.1){dx=(j-i)*.3;dy=.7;}
        const d=Math.max(50,Math.hypot(dx,dy)),collision=Math.abs(dx)<165&&Math.abs(dy)<160;
        const strength=collision?12:Math.min(6,15000/(d*d));const x=dx/d*strength,y=dy/d*strength;
        force.get(ids[i]).x-=x;force.get(ids[i]).y-=y;force.get(ids[j]).x+=x;force.get(ids[j]).y+=y;
      }
      for(const e of edges) {
        const a=points.get(e.source),b=points.get(e.target);if(!a||!b)continue;
        const dx=b.x-a.x,dy=b.y-a.y,d=Math.max(1,Math.hypot(dx,dy));const preferred=e.source==='root'?275:215;
        const f=(d-preferred)*.025;
        force.get(e.source).x+=dx/d*f;force.get(e.source).y+=dy/d*f;force.get(e.target).x-=dx/d*f;force.get(e.target).y-=dy/d*f;
      }
      for(const id of ids){const p=points.get(id),f=force.get(id);if(!p.fixed){p.x+=clamp(f.x,-18,18);p.y+=clamp(f.y,-18,18);}}
    }
    return points;
  }
  function mount(host,{post,notify,addMaterials,openMemory,onExperienceSelection=()=>{},compactToolbar=()=>false,compactSlots=null}) {
    const root=node('section','experience-map');root.setAttribute('aria-label','경험과 자료 관계 지도');host.append(root);
    let active=false,graph=null,signature='',loading=false,epoch=0,includePersonal=false,selected=null,reloadNeeded=false;
    let positions=new Map(),nodeEls=new Map(),edgeEls=[],camera={x:0,y:0,scale:1},hasCamera=false,query='',paused=false,showDocuments=false,viewMode='experience';
    let queue=Promise.resolve(),pending=0,drag=null,suppressClick=0,readEpoch=0,focusAfterRefresh=null,lastLayoutKey='',saveError='';
    let pointer=null,keyboardFocus=null,lensFrame=false,lensDirty=true,lensLast=0,titleFocus=null,lensTargets=[],lensValues=new Map(),searchEpoch=0,navigationEpoch=0,searchTimer=null,searchResults=[],searchTotal=0,searchPending=null,focusTarget=null;
    let hoverPin=null,lensItems=[],paintScale=0,edgePoints=new Map(),dragFrozen=false,captionSeats=new Map();
    const paintedLens=new WeakMap();
    let lensMetrics={frames:[],work:[],last:0};
    const pointers=new Map();const reduced=matchMedia('(prefers-reduced-motion: reduce)'), coarsePointer=matchMedia('(pointer: coarse)');
    const header=node('div','map-header');
    const intro=node('div','map-heading');
    const headline=node('p','map-summary','저장된 자료로 지도를 준비하고 있어요.');intro.append(headline);
    const headerActions=node('div','map-header-actions');const create=button('＋ 경험 묶기',()=>openGroup());headerActions.append(create);header.append(intro,headerActions);
    const toolbar=node('div','map-toolbar');const searchLabel=node('label','map-search');searchLabel.append(node('span','sr-only','지도에서 경험·자료 찾기'));
    const search=node('input');search.type='search';search.maxLength=200;search.placeholder='경험이나 자료 이름으로 찾기';searchLabel.append(search);
    const privacy=node('label','map-scope');const checkbox=node('input');checkbox.type='checkbox';privacy.append(checkbox,node('span','','개인 보관도 보기'));
    const expandLabel=node('label','map-scope');const expand=node('input');expand.type='checkbox';expandLabel.append(expand,node('span','','원문 폴더 펼치기'));
    const viewSwitch=node('div','map-view-switch');viewSwitch.setAttribute('role','group');viewSwitch.setAttribute('aria-label','지도 보기');
    const experienceView=button('경험 중심',()=>changeView('experience')),allView=button('원문 자료까지',()=>changeView('all'));viewSwitch.append(experienceView,allView);
    const viewNote=node('p','map-view-note');viewNote.setAttribute('aria-live','polite');
    const motion=button('움직임 멈추기',()=>{paused=!paused;setMotion();},'map-toggle-motion');motion.setAttribute('aria-pressed','false');
    toolbar.append(viewSwitch,searchLabel,expandLabel,privacy,motion);
    const options=node('details','map-options');
    const advanced=node('div','map-advanced-options');
    options.append(node('summary','','지도 옵션'),advanced);
    const layoutEl=node('div','map-layout');const viewport=node('div','map-viewport');viewport.tabIndex=0;viewport.setAttribute('role','group');viewport.setAttribute('aria-label','경험 지도. 폴더를 눌러 선택하고, 화살표 키로 옮길 수 있어요.');
    const world=node('div','map-world');const lines=svg('svg',{class:'map-edges',width:1,height:1,'aria-hidden':'true'});world.append(lines);viewport.append(world);
    const controls=node('div','map-controls');
    const plus=button('＋',()=>zoom(1.2)),minus=button('−',()=>zoom(1/1.2)),fitButton=button('전체 보기',()=>{pointer=null;keyboardFocus=null;if(selected)closeInspector();else fit();});plus.setAttribute('aria-label','지도 확대');minus.setAttribute('aria-label','지도 축소');
    const zoomLabel=node('span','map-zoom-label','100%');controls.append(plus,minus,zoomLabel,fitButton);
    controls.addEventListener('pointerdown',e=>e.stopPropagation());viewport.append(controls);
    const hint=node('p','map-canvas-hint','가까이 가면 크게 · 클릭하면 상세 · 드래그로 이동');viewport.append(hint);
    const inspector=node('aside','map-inspector');inspector.hidden=true;inspector.setAttribute('aria-label','선택한 폴더 상세');
    layoutEl.append(viewport,inspector);
    const legend=node('div','map-legend');for(const [kind,label] of [['experience','경험'],['collection','자료 유형'],['document','보관한 원문']]){const item=node('span','');item.dataset.kind=kind;item.append(node('i'),document.createTextNode(label));legend.append(item);}
    legend.append(node('span','map-legend-note','선택하면 연결 이유가 보여요. 큰 폴더는 직접 지정한 중요도를 뜻해요.'));
    const status=node('p','map-status');status.setAttribute('role','status');status.setAttribute('aria-live','polite');
    const limitNote=node('p','map-limit-note');limitNote.hidden=true;
    const searchPanel=node('div','map-search-panel map-browse');searchPanel.hidden=true;searchPanel.setAttribute('aria-label','전체 자료 검색 결과');
    root.append(header,toolbar,viewNote,searchPanel,layoutEl,legend,limitNote,status);
    function syncToolbar(){
      const compact=compactToolbar();
      if (compact === (root.dataset.compact === 'true')) return;
      root.dataset.compact=String(compact);
      if(compact){
        advanced.append(viewSwitch,expandLabel,privacy,motion,headerActions,viewNote);
        if(compactSlots){
          compactSlots.search.append(searchLabel);
          compactSlots.options.append(options);
          toolbar.hidden=true;
        }else toolbar.replaceChildren(searchLabel,options);
        layoutEl.after(header);
      }else{
        toolbar.hidden=false;
        toolbar.replaceChildren(viewSwitch,searchLabel,expandLabel,privacy,motion);
        header.append(headerActions);
        root.prepend(header);
        toolbar.after(viewNote);
      }
    }
    function changeView(value){viewMode=value;pointer=null;keyboardFocus=null;if(graph){paint(graph,true);requestAnimationFrame(()=>selected?moveViewTo(selected):fit());}}
    function setMotion(){root.dataset.motion=paused||reduced.matches?'paused':'running';motion.textContent=paused?'움직임 켜기':'움직임 멈추기';motion.setAttribute('aria-pressed',String(paused));refreshLens();}
    reduced.addEventListener?.('change',setMotion);setMotion();
    function setStatus(value,isError=false){status.textContent=value;status.classList.toggle('map-inline-error',isError);}
    function transform(){if(paintScale!==camera.scale){paintScale=camera.scale;root.style.setProperty('--map-zoom',camera.scale);for(const el of nodeEls.values())el.style.width=el.style.height=(44/camera.scale)+'px';}world.style.transform=`translate(${camera.x}px,${camera.y}px) scale(${camera.scale})`;zoomLabel.textContent=Math.round(camera.scale*100)+'%';hoverPin=null;captionSeats.clear();refreshLens();}
    function zoom(factor,anchor){const rect=viewport.getBoundingClientRect(),a=anchor||{x:rect.width/2,y:rect.height/2};const old=camera.scale;camera.scale=clamp(old*factor,.3,2.5);camera.x=a.x-(a.x-camera.x)*camera.scale/old;camera.y=a.y-(a.y-camera.y)*camera.scale/old;transform();}
    function fit(){if(!graph?.nodes.length||!viewport.clientWidth)return;const all=[...nodeEls.keys()].map(id=>positions.get(id));const minX=Math.min(...all.map(p=>p.x))-100,maxX=Math.max(...all.map(p=>p.x))+100,minY=Math.min(...all.map(p=>p.y))-90,maxY=Math.max(...all.map(p=>p.y))+110;
      camera.scale=clamp(Math.min((viewport.clientWidth-48)/(maxX-minX),(viewport.clientHeight-100)/(maxY-minY)),.3,1.15);camera.x=viewport.clientWidth/2-(minX+maxX)/2*camera.scale;camera.y=(viewport.clientHeight-34)/2-(minY+maxY)/2*camera.scale;hasCamera=true;transform();}
    function moveViewTo(id){const p=positions.get(id);if(!p)return;camera.x=viewport.clientWidth/2-p.x*camera.scale;camera.y=viewport.clientHeight/2-p.y*camera.scale;transform();}
    function drawEdges(){for(const item of edgeEls){const {edge,path,label}=item,a=positions.get(edge.source),b=positions.get(edge.target);if(!a||!b)continue;
      const ao=edgePoints.get(edge.source)||{dx:0,dy:0},bo=edgePoints.get(edge.target)||{dx:0,dy:0};
      const ax=a.x+ao.dx/camera.scale,ay=a.y+ao.dy/camera.scale,bx=b.x+bo.dx/camera.scale,by=b.y+bo.dy/camera.scale;
      const key=[ax,ay,bx,by].map(v=>Math.round(v*camera.scale*2)).join(',');if(item.pointKey===key)continue;item.pointKey=key;
      const bend=(bx-ax)*.38;path.setAttribute('d',`M${ax},${ay} C${ax+bend},${ay} ${bx-bend},${by} ${bx},${by}`);
      label.setAttribute('x',String((ax+bx)/2));label.setAttribute('y',String((ay+by)/2-9));}}
    function refreshLens(){lensDirty=true;scheduleLens();}
    function animateLens(time){
      lensFrame=false;if(!active||!graph||!nodeEls.size){lensLast=0;return;}
      const started=typeof performance==='object'?performance.now():0;
      if(!lensLast)lensMetrics={frames:[],work:[],last:time};
      if(Number.isFinite(time)&&Number.isFinite(lensMetrics.last)&&time>lensMetrics.last)lensMetrics.frames.push(time-lensMetrics.last);
      lensMetrics.last=time;
      if(lensDirty){
        const items=lensItems.map(n=>({...n,...positions.get(n.id)}));
        if(!dragFrozen){
          if(!pointer||drag){hoverPin=null;captionSeats.clear();}
          const offsets=pointer&&!drag?spreadFolders(items,camera,pointer,{width:viewport.clientWidth,height:viewport.clientHeight},hoverPin):new Map();
          lensTargets=focusProfile(items,camera,pointer,keyboardFocus,titleFocus,offsets);
          if(hoverPin)for(const target of lensTargets){target.focus=target.id===hoverPin.id?'primary':target.strength>0?'near':'none';target.label=Number(target.id===hoverPin.id);}
          const primary=lensTargets.find(n=>n.focus==='primary');
          if(primary?.id!==titleFocus)captionSeats.clear();
          if(pointer&&primary){if(!captionSeats.has(primary.id))captionSeats.set(primary.id,captionSeat(items,camera,lensTargets,primary.id,{width:viewport.clientWidth,height:viewport.clientHeight}));primary.caption=captionSeats.get(primary.id);}
          for(const target of lensTargets)if(captionSeats.has(target.id))target.caption=captionSeats.get(target.id);
        }
        titleFocus=pointer?lensTargets.find(p=>p.focus==='primary')?.id:null;lensDirty=false;
        root.dataset.mode=lensTargets.some(p=>p.focus==='primary')?'focused':'overview';
        hint.textContent=coarsePointer.matches ? (selected ? '폴더 선택됨' : '폴더를 눌러 상세 보기')
          : (selected ? '상세 선택 중 · 마우스 주변 확대 · Esc로 닫기' : '가까이 가면 크게 · 클릭하면 상세 · 드래그로 이동');
      }
      const now=Number.isFinite(time)?time:(lensLast?lensLast+16:16),dt=lensLast?Math.max(1,now-lensLast):16;lensLast=now;
      let moving=false,edgeMoved=false;
      for(const target of lensTargets){const el=nodeEls.get(target.id);if(!el)continue;
        const initial={scale:target.base,label:0,tiltX:0,tiltY:0,strength:0,dx:0,dy:0};
        const current=lensValues.get(target.id)||initial;
        const next=advanceLens(current,target,dt,paused||reduced.matches);
        lensValues.set(target.id,next);if(el.dataset.focus!==target.focus)el.dataset.focus=target.focus;
        const detail=String(target.focus==='primary'||next.scale*camera.scale>.55);
        if(el.dataset.detail!==detail)el.dataset.detail=detail;
        const painted=paintedLens.get(el),zoomChanged=!painted||painted.zoom!==camera.scale;
        const face=el._mapFace,caption=el._mapCaption,floating=el._mapFloat;
        if(!painted||painted.scale!==next.scale)face.style.transform=`scale(${next.scale})`;
        const captionAlpha=target.id===selected||target.id===keyboardFocus?1:next.label;
        if(!painted||painted.captionAlpha!==captionAlpha)caption.style.opacity=String(captionAlpha);
        // Caption lives outside the scaled face. Font size/wrapping never changes on hover.
        const captionX=target.caption?.x||0,captionY=target.caption?.y??(target.iconWidth*.36365*next.scale*camera.scale+8);
        if(zoomChanged||painted.captionX!==captionX||painted.captionY!==captionY)caption.style.transform=`translate(calc(-50% + ${captionX/camera.scale}px),${captionY/camera.scale}px) scale(${1/camera.scale})`;
        if(zoomChanged||painted.dx!==next.dx||painted.dy!==next.dy){
          el.style.transform=`translate(calc(-50% + ${next.dx/camera.scale}px), calc(-50% + ${next.dy/camera.scale}px))`;
          edgePoints.set(target.id,{dx:next.dx,dy:next.dy});edgeMoved=true;
        }
        const tiltX=paused||reduced.matches?0:next.tiltX,tiltY=paused||reduced.matches?0:next.tiltY;
        if(detail==='true'&&(!painted||painted.tiltX!==tiltX||painted.tiltY!==tiltY||painted.detail!==detail))floating.style.transform=`perspective(700px) rotateX(${tiltX}deg) rotateY(${tiltY}deg)`;
        if(detail==='false'&&painted?.detail!==detail)floating.style.transform='none';
        // The active caption's folder stays in front even in a densely overlapping cluster.
        const zIndex=String((target.focus==='primary'?1000:target.id===selected?200:2)+Math.round(next.strength*100));
        if(el.style.zIndex!==zIndex)el.style.zIndex=zIndex;
        paintedLens.set(el,{...next,zoom:camera.scale,tiltX,tiltY,detail,captionAlpha,captionX,captionY});
        if(Object.keys(next).some(key=>next[key]!== (target[key]||0)))moving=true;
      }
      if(edgeMoved)drawEdges();
      root.dataset.lensAnimating=String(moving);
      if(started)lensMetrics.work.push(performance.now()-started);
      if(lensMetrics.frames.length>240)lensMetrics.frames.shift();if(lensMetrics.work.length>240)lensMetrics.work.shift();
      if(moving)scheduleLens();else{lensLast=0;const percentile=(xs,p)=>xs.length?[...xs].sort((a,b)=>a-b)[Math.floor((xs.length-1)*p)]:0;
        root.dataset.lensMetrics=JSON.stringify({frames:lensMetrics.work.length,workP95:percentile(lensMetrics.work,.95),workMax:percentile(lensMetrics.work,1),frameP50:percentile(lensMetrics.frames,.5),frameP95:percentile(lensMetrics.frames,.95)});}
    }
    function scheduleLens(){if(lensFrame||!active)return;lensFrame=true;requestAnimationFrame(animateLens);}
    function updateHighlight(){const adjacent=new Set([selected]);for(const e of graph?.edges||[])if(e.source===selected||e.target===selected){adjacent.add(e.source);adjacent.add(e.target);}
      for(const n of graph?.nodes||[]){const element=nodeEls.get(n.id);if(!element)continue;const match=!query||n.label.toLocaleLowerCase().includes(query);element.classList.toggle('is-dimmed',query?!match&&n.id!==selected:!!selected&&!adjacent.has(n.id));element.setAttribute('aria-pressed',String(n.id===selected));}
      for(const {edge,path,label} of edgeEls){const related=selected&&(edge.source===selected||edge.target===selected);path.classList.toggle('is-selected',!!related);path.classList.toggle('is-dimmed',!!selected&&!related);label.style.display=related?'':'none';}
      refreshLens();
    }
    function renderSearch(){searchPanel.replaceChildren();searchPanel.hidden=!query;if(!query)return;
      searchPanel.append(node('p','map-browse-status',searchTotal?`전체 보관 자료에서 ${searchTotal}개를 찾았어요.`:'일치하는 자료가 없어요. 다른 이름으로 찾아보세요.'));
      for(const item of searchResults){const result=button('',()=>select(item.id),'map-browse-result');result.append(node('strong','',item.label),node('span','help',`${types[item.kind]||'자료'}${item.scope==='personal'?' · 개인 보관':''}`));searchPanel.append(result);}
      if(searchResults.length<searchTotal)searchPanel.append(button('더 보기',()=>searchAll(true),'button secondary map-browse-more'));
    }
    async function searchAll(append=false){
      const value=query,scope=includePersonal,current=++searchEpoch,offset=append?searchResults.length:0;
      if(!value){searchResults=[];searchTotal=0;searchPanel.hidden=true;return;}
      searchPanel.hidden=false;if(!append)searchPanel.replaceChildren(node('p','map-browse-status','전체 자료에서 찾고 있어요…'));
      const job=(async()=>{try{const result=await post('/api/materials/map',{action:'search',query:value,offset,limit:30,include_personal:scope});
        if(current!==searchEpoch||scope!==includePersonal||value!==query||!active)return;
        if(!Array.isArray(result.matches))throw new Error('전체 검색은 앱을 업데이트한 뒤 사용할 수 있어요.');
        searchResults=append?[...searchResults,...result.matches]:result.matches;searchTotal=result.total;renderSearch();
      }catch(e){if(current!==searchEpoch)return;searchPanel.replaceChildren(node('p','map-inline-error',e.message),button('검색 다시 시도',()=>searchAll()));}})();
      searchPending=job;await job;if(searchPending===job)searchPending=null;
    }
    function paint(next,presentationOnly=false){graph=next;
      const hasExperiences=next.nodes.some(n=>n.kind==='experience')||next.stats.experiences>0,experienceCentered=viewMode==='experience'&&hasExperiences;
      root.dataset.view=experienceCentered?'experience':'all';experienceView.disabled=!hasExperiences;
      experienceView.setAttribute('aria-pressed',String(experienceCentered));allView.setAttribute('aria-pressed',String(!experienceCentered));expandLabel.hidden=experienceCentered;
      viewNote.textContent=!hasExperiences?'자료 유형별로 보여요. 경험 정리를 하면 이곳에 경험 폴더가 생겨요.':experienceCentered?'경험을 먼저 보여요. 경험을 선택하면 연결된 원문이 펼쳐져요. ‘원문 자료까지’를 누르면 파일 분류도 함께 보여요.':'자료 유형과 경험을 함께 보여요. 폴더를 선택하면 연결된 원문이 펼쳐져요.';
      const primary=next.nodes.filter(n=>n.kind!=='document'&&(!experienceCentered||n.kind==='root'||n.kind==='experience')).sort((a,b)=>Number(b.id==='root')-Number(a.id==='root')+(query?Number(b.label.toLocaleLowerCase().includes(query))-Number(a.label.toLocaleLowerCase().includes(query)):0)),visible=new Set(primary.slice(0,80).map(n=>n.id));
      // User groups and stored experiences share the same kind; keep every
      // experience in the server's bounded snapshot, including custom groups.
      for(const n of primary)if(n.kind==='experience')visible.add(n.id);
      const connected=new Set();for(const e of next.edges)if(e.source===selected||e.target===selected){connected.add(e.source);connected.add(e.target);}
      let opened=next.nodes.filter(n=>n.kind==='document'&&((showDocuments&&!experienceCentered)||n.id===selected||(query&&n.label.toLocaleLowerCase().includes(query))||connected.has(n.id)));
      const limited=opened.length>80||primary.some(n=>!visible.has(n.id));opened=opened.slice(0,80);for(const n of opened)visible.add(n.id);if(selected)visible.add(selected);
      const nodes=next.nodes.filter(n=>visible.has(n.id)),edges=next.edges.filter(e=>visible.has(e.source)&&visible.has(e.target));
      const layoutKey=JSON.stringify([nodes.map(n=>n.id),edges.map(e=>[e.source,e.target])]);
      if(layoutKey!==lastLayoutKey){
        if(!presentationOnly||nodes.some(n=>!positions.has(n.id))){const placed=layout(nodes,edges,positions);if(presentationOnly)for(const [id,p] of positions)placed.set(id,p);positions=placed;}
        lastLayoutKey=layoutKey;
      }
      for(const n of nodes)if(n.position)positions.set(n.id,{...n.position,fixed:true});
      const focused=document.activeElement?.dataset?.nodeId;
      nodeEls=new Map();edgeEls=[];world.replaceChildren(lines);lines.replaceChildren();
      const liveIds=new Set(nodes.map(n=>n.id));for(const id of lensValues.keys())if(!liveIds.has(id))lensValues.delete(id);
      lensItems=nodes;hoverPin=null;captionSeats.clear();paintScale=0;edgePoints=new Map();
      for(const edge of edges){if(!positions.has(edge.source)||!positions.has(edge.target))continue;const path=svg('path',{class:'map-edge',fill:'none'}),label=svg('text',{class:'map-edge-label','text-anchor':'middle'});label.textContent=edge.label;lines.append(path,label);edgeEls.push({edge,path,label});}
      for(const n of nodes){const b=button('',()=>{if(Date.now()>suppressClick)select(n.id);},'map-node');b.dataset.nodeId=n.id;b.dataset.kind=n.kind;b.dataset.scope=n.scope;b.style.setProperty('--importance',n.importance||2);b.style.setProperty('--phase',`${-nodeEls.size*.63}s`);
        const face=node('span','map-node-face'),caption=node('span','map-node-caption'),floating=node('span','map-float');b._mapFace=face;b._mapCaption=caption;b._mapFloat=floating;floating.append(folder(n.kind,n.importance||2));face.setAttribute('aria-hidden','true');face.append(floating);caption.append(node('span','map-node-label',n.label));b.append(face,caption);b.style.width=b.style.height=(44/camera.scale)+'px';
        b.classList.toggle('is-landmark',n.kind==='root'||n.kind==='collection'||n.importance>=4);
        const related=n.document_count??next.edges.filter(e=>e.source===n.id&&e.target!==n.id).length;
        if(related&&n.kind!=='document')floating.append(node('span','map-cluster-count',related));
        const note=n.scope==='personal'?'개인 보관':n.kind==='document'?'보관한 원문':n.kind==='experience'?`${related}개 자료 연결`:n.kind==='root'?`${next.stats?.documents||0}개 자료`:`${related}개 자료`;
        caption.append(node('span','map-node-note',note));
        const p=positions.get(n.id);b.style.left=p.x+'px';b.style.top=p.y+'px';
        b.addEventListener('keydown',e=>{pointer=null;keyboardFocus=n.id;refreshLens();const delta={ArrowLeft:[-24,0],ArrowRight:[24,0],ArrowUp:[0,-24],ArrowDown:[0,24]}[e.key];if(delta&&n.kind!=='root'){e.preventDefault();nudge(n.id,...delta);}if(e.key==='Escape'){e.stopPropagation();closeInspector();}});
        b.addEventListener('focus',()=>{if(!pointer)keyboardFocus=n.id;refreshLens();});b.addEventListener('blur',()=>{if(keyboardFocus===n.id)keyboardFocus=null;refreshLens();});world.append(b);nodeEls.set(n.id,b);
      }
      drawEdges();headline.textContent=next.stats?.experiences?`경험 ${next.stats.experiences}개와 자료 ${next.stats?.documents||0}개가 모였어요.`:`자료 ${next.stats?.documents||0}개가 준비됐어요. 관련 자료를 경험별로 묶어 보세요.`;
      limitNote.hidden=!next.truncated&&!limited;limitNote.textContent='자료가 많으면 묶음부터 보여 줘요. 폴더를 눌러 안의 자료를 보거나 전체 자료에서 검색해 보세요.';
      create.disabled=!(next.stats.documents>0);
      if(!next.nodes.some(n=>n.id===selected)){selected=null;inspector.hidden=true;}else if(!presentationOnly)renderDetails();
      updateHighlight();if(!hasCamera)requestAnimationFrame(fit);else transform();
      if(focusAfterRefresh||focused){nodeEls.get(focusAfterRefresh||focused)?.focus({preventScroll:true});focusAfterRefresh=null;}
      let empty=root.querySelector('.map-empty');if(!(next.stats?.documents||next.stats?.experiences)){if(!empty){empty=node('div','map-empty');empty.append(node('h3','','첫 경험이 지도의 시작이에요.'),node('p','','이력서나 프로젝트 기록을 가져오면 이곳에 폴더가 생겨요.'),button('자료 가져오기',addMaterials,'button'));viewport.append(empty);}}else empty?.remove();
    }
    async function load(force=false){if(!active)return;if(loading||drag||pending){if(force)reloadNeeded=true;return;}loading=true;const current=++epoch;if(!graph)setStatus('저장된 자료를 불러오고 있어요.');
      try{const next=snapshot(await post('/api/materials/map',{action:focusTarget&&focusTarget===selected?'focus':'read',...(focusTarget&&focusTarget===selected?{node_id:selected}:{}),include_personal:includePersonal}));if(current!==epoch||!active||(graph&&next.revision<graph.revision))return;
        const fresh=JSON.stringify(next);if(force||fresh!==signature){signature=fresh;paint(next);}root.querySelector('.map-load-retry')?.remove();setStatus(saveError,!!saveError);
      }catch(e){if(current!==epoch)return;setStatus(`지도를 불러오지 못했어요. ${e.message}`,true);if(!root.querySelector('.map-load-retry')){const retry=button('다시 불러오기',()=>{retry.remove();load(true);},'button secondary map-load-retry');status.after(retry);}}
      finally{loading=false;if(reloadNeeded){reloadNeeded=false;load(true);}}
    }
    function save(payload,onSuccess,receipt={}){const id=receipt.id||(receipt.id=crypto.randomUUID()),scope=includePersonal;epoch++;pending++;saveError='';setStatus('지도 변경을 저장하고 있어요.');
      const work=async()=>{try{if(!graph)throw new Error('현재 지도를 먼저 불러와 주세요.');const representative=payload.action==='importance'&&graph.nodes.find(n=>n.id===payload.node_id)?.representative_id;const request=receipt.request||(receipt.request={...payload,request_id:id,revision:graph.revision,include_personal:scope});const next=snapshot(await post('/api/materials/map',request));if(scope===includePersonal&&(!graph||next.revision>=graph.revision)){signature=JSON.stringify(next);paint(next);setStatus('지도 변경을 저장했어요.');}onSuccess?.(next);if(representative)window.dispatchEvent(new CustomEvent('careerroom:experience-catalog-changed',{detail:{revision:next.revision,source:'map'}}));return next;}
        catch(e){if(e.status===409){delete receipt.request;delete receipt.id;}saveError=e.status===409?'다른 화면에서 지도가 바뀌었어요. 최신 지도를 불러왔어요. 변경을 다시 확인해 주세요.':`저장하지 못했어요. ${e.message} 변경 내용을 확인하고 다시 시도하세요.`;setStatus(saveError,true);reloadNeeded=true;throw e;}
        finally{pending--;if(!pending&&reloadNeeded){reloadNeeded=false;load(true);}}};
      const result=queue.then(work);queue=result.catch(()=>{});return result;
    }
    async function select(id){if(!graph)return;
      const target=graph.nodes.find(n=>n.id===id),available=new Set(graph.edges.filter(e=>e.source===id&&e.target.startsWith('document:')).map(e=>e.target)).size;
      // An overview can contain the folder while omitting most of its children.
      if(!target||(target.kind==='experience'&&available<(target.document_count||0))){const current=++navigationEpoch,scope=includePersonal;setStatus('선택한 자료를 지도에 펼치고 있어요.');
        try{const next=snapshot(await post('/api/materials/map',{action:'focus',node_id:id,include_personal:scope}));if(current!==navigationEpoch||scope!==includePersonal||!active||(graph&&next.revision<graph.revision))return;focusTarget=id;selected=id;signature=JSON.stringify(next);paint(next);setStatus('');}
        catch(e){if(current===navigationEpoch)setStatus(e.message,true);return;}
      }else{navigationEpoch++;if(selected!==id)focusTarget=graph.truncated?id:null;selected=id;paint(graph);}
      const representative = graph.nodes.find(node => node.id === id)?.representative_id;
      if (representative) onExperienceSelection(representative);
      requestAnimationFrame(()=>moveViewTo(id));
    }
    function clearExperienceFocus(){
      titleFocus=null;readEpoch++;navigationEpoch++;inspector.hidden=true;selected=null;focusTarget=null;pointer=null;keyboardFocus=null;
      if(graph)paint(graph);else if(active)load(true);
      requestAnimationFrame(fit);
    }
    function closeInspector(){clearExperienceFocus();onExperienceSelection(null);viewport.focus({preventScroll:true});}
    function nudge(id,dx,dy){const p=positions.get(id);if(!p||pending||id==='root')return;const x=clamp(p.x+dx,-5000,5000),y=clamp(p.y+dy,-5000,5000);positions.set(id,{x,y});nodeEls.get(id).style.left=x+'px';nodeEls.get(id).style.top=y+'px';drawEdges();focusAfterRefresh=id;save({action:'position',node_id:id,x,y}).catch(()=>{});}
    function renderDetails(){const n=graph.nodes.find(n=>n.id===selected);if(!n)return;const token=++readEpoch;inspector.hidden=false;inspector.replaceChildren();
      const head=node('div','map-detail-head');const title=node('h3','',n.label);const close=button('×',closeInspector);close.setAttribute('aria-label','폴더 상세 닫기');
      const toolbar=node('div','map-detail-toolbar');
      if(n.kind==='experience'&&n.representative_id)toolbar.append(button('경험 상세 열기',event=>window.dispatchEvent(new CustomEvent('careerroom:experience-open',{detail:{id:n.representative_id,include_personal:includePersonal,returnFocus:event.currentTarget}})),'button map-open-experience'));
      toolbar.append(close);head.append(title,toolbar);
      const body=node('div','map-detail-body');body.append(node('p','map-detail-meta',`${types[n.kind]||'자료'}${n.scope==='personal'?' · 개인 보관':' · 지원서에 활용'}`));
      if(n.description&&!n.id.startsWith('group:'))body.append(node('p','',n.description));
      if(n.kind==='collection')body.append(node('p','help','같은 유형의 원문을 모아 보여 줘요. 경험이나 성과가 확인됐다는 뜻은 아니에요.'));
      if(n.kind==='experience')body.append(node('p','help',n.id.startsWith('group:')?'직접 묶은 경험이에요. 연결한 자료의 주장은 원문에서 확인하세요.':'저장된 경험 기록이에요. 본인 역할과 근거는 원문에서 확인하세요.'));
      if(n.kind!=='root'){
        const importance=node('div','map-importance');importance.setAttribute('role','group');importance.setAttribute('aria-label','폴더 중요도');importance.append(node('p','','폴더 크기 · 중요도'));
        for(let i=1;i<=5;i++){const label=`${importanceNames[i-1]} · 중요도 ${i}`;const choice=button(String(i),()=>{save({action:'importance',node_id:n.id,value:i}).then(()=>{if(selected===n.id)inspector.querySelector(`[aria-label="${label}"]`)?.focus({preventScroll:true});}).catch(()=>{});});choice.setAttribute('aria-label',label);choice.setAttribute('aria-pressed',String(n.importance===i&&(!n.representative_id||n.importance_source==='user')));importance.append(choice);}
        importance.append(node('small','help',n.importance_source==='user'?`직접 지정 · ${importanceNames[(n.importance||2)-1]}`:n.importance_source==='conflict'?'중요도 확인 필요 · 합치기 전 선택이 달라요.':'중요도 미설정 · 보통 크기예요. 중요한 경험을 직접 크게 표시하세요.'));body.append(importance);
      }
      const related=graph.edges.filter(e=>e.source===n.id||e.target===n.id),list=node('div','map-detail-links');list.append(node('h4','','연결된 폴더'));
      for(const e of related){const other=graph.nodes.find(candidate=>candidate.id===(e.source===n.id?e.target:e.source));if(!other)continue;const row=node('div','map-related-item');row.append(button(other.label,()=>{select(other.id);moveViewTo(other.id);}),node('span','help',`${e.label} · ${e.origin==='user'?'직접 연결':e.origin==='grouping'?'자료 분류':'저장된 관계'}`));
        if(e.origin==='user'&&e.id.startsWith('edge:')){const remove=button('연결 해제',()=>save({action:'unlink',edge_id:e.id}).catch(()=>{}),'map-unlink');row.append(remove);}list.append(row);}
      if(!related.length)list.append(node('p','help','아직 연결한 자료가 없어요.'));if(n.kind==='experience'||n.kind==='document')body.append(list);
      if(n.kind==='collection'||n.kind==='root'||(n.kind==='experience'&&new Set(related.filter(e=>e.source===n.id&&e.target.startsWith('document:')).map(e=>e.target)).size<(n.document_count||0)))browseChildren(body,n,token);
      const actions=node('div','map-detail-actions');
      if(n.kind==='document')actions.append(button('원문 읽기',async e=>{const b=e.currentTarget;b.disabled=true;const reading=node('div','map-reading'),pre=node('pre');reading.append(pre);body.append(reading);let index=0,more;
        const read=async()=>{try{const result=await post('/api/materials/read',{document_id:n.document_id,chunk_index:index,include_personal:includePersonal});if(token!==readEpoch)return;pre.textContent+=(index?'\n':'')+result.text;index++;more?.remove();if(index<result.chunk_count){more=button(`다음 내용 읽기 (${index}/${result.chunk_count})`,read);reading.append(more);}}
          catch(err){reading.append(node('p','map-inline-error',err.message));b.disabled=false;}};await read();}));
      if(n.memory_id)actions.append(button('경험 기록 열기',()=>openMemory(n.memory_id)));
      if(n.kind==='experience'&&!n.representative_id)actions.append(button('자료 연결하기',()=>openLink(n)));
      if(n.kind!=='root'){const move=node('details','map-move-options');move.append(node('summary','','드래그 없이 옮기기'));const row=node('div','button-row');for(const [label,dx,dy] of [['←',-30,0],['↑',0,-30],['↓',0,30],['→',30,0]]){const b=button(label,()=>nudge(n.id,dx,dy));b.setAttribute('aria-label','폴더 '+({'←':'왼쪽','↑':'위','↓':'아래','→':'오른쪽'}[label])+'으로 옮기기');row.append(b);}move.append(row);actions.append(move);}
      body.append(actions);inspector.append(head,body);requestAnimationFrame(()=>{transform();});
    }
    function browseChildren(body,parent,token){
      const browsing=node('div','map-browse');body.append(browsing);let offset=0,busy=false;
      const read=async()=>{if(busy)return;busy=true;const more=browsing.querySelector('.map-browse-more');if(more)more.disabled=true;
        try{const result=await post('/api/materials/map',{action:'search',query:'',parent_id:parent.id,offset,limit:20,include_personal:includePersonal});if(token!==readEpoch)return;
          if(!Array.isArray(result.matches))return;
          more?.remove();if(!offset)browsing.append(node('h4','',`안에 있는 자료 ${result.total}개`));
          for(const item of result.matches)browsing.append(button(item.label,()=>select(item.id),'map-browse-result'));
          offset+=result.matches.length;if(result.has_more)browsing.append(button('자료 더 보기',read,'button secondary map-browse-more'));
        }catch(e){if(token===readEpoch)browsing.append(node('p','map-inline-error',e.message));}finally{busy=false;if(more)more.disabled=false;}
      };read();
    }
    function dialog(title){const d=node('dialog','map-group-dialog');const form=node('form');const head=node('div','map-detail-head');head.append(node('h3','',title),button('×',()=>d.close()));head.lastChild.setAttribute('aria-label','창 닫기');form.append(head);d.append(form);root.append(d);d.addEventListener('close',()=>d.remove(),{once:true});return {d,form};}
    function documentChoices(dialog, list, appendChoice, scope, emptyMessage, parent=null) {
      const listed = new Set();
      const excluded = new Set(graph.edges.filter(edge=>edge.source===parent?.id&&edge.target.startsWith('document:')).map(edge=>edge.target));
      let linksRead = !parent || !(parent.document_count > excluded.size);
      const isCurrent = () => dialog.open && active;
      const append = candidates => {
        for (const item of candidates) {
          if (item.kind !== 'document' || typeof item.document_id !== 'string' ||
              (!scope && item.scope === 'personal') || excluded.has(item.id) || listed.has(item.id)) continue;
          listed.add(item.id);
          appendChoice(item);
        }
      };
      if (linksRead) append(graph.nodes);
      if (graph.mode !== 'representative' && !graph.truncated && linksRead) {
        if (!listed.size) list.append(node('p','help',emptyMessage));
        return;
      }
      // The map draws only the current neighborhood. Pickers browse all permitted documents.
      let offset = 0;
      const status = node('p','help');
      status.setAttribute('role','status');
      const more = button('자료 더 보기',load,'button secondary small');
      list.after(status);
      status.after(more);
      const searchPage = async (pageOffset, parentId) => {
        const result = await post('/api/materials/map',{action:'search',query:'',offset:pageOffset,limit:60,
          include_personal:scope,...(parentId ? {parent_id:parentId} : {})});
        if (!Array.isArray(result.matches) || (result.has_more && !result.matches.length)) throw new Error('자료 목록을 확인하지 못했어요.');
        return result;
      };
      async function load() {
        more.disabled = true;
        status.textContent = '자료 목록을 불러오고 있어요.';
        try {
          if (!linksRead) {
            // A focused graph can omit attached documents after reaching its display limit.
            let connectedOffset = 0, result;
            do {
              result = await searchPage(connectedOffset,parent.id);
              if (!isCurrent()) return;
              for (const item of result.matches) excluded.add(item.id);
              connectedOffset += result.matches.length;
            } while (result.has_more);
            linksRead = true;
            append(graph.nodes);
          }
          const result = await searchPage(offset);
          if (!isCurrent()) return;
          append(result.matches);
          offset += result.matches.length;
          more.textContent = '자료 더 보기';
          more.hidden = !result.has_more;
          status.textContent = !result.has_more && !listed.size ? emptyMessage : '';
        } catch (error) {
          if (!isCurrent()) return;
          status.textContent = error.message || '자료 목록을 불러오지 못했어요.';
          more.textContent = '자료 목록 다시 불러오기';
        } finally {
          more.disabled = false;
        }
      }
      void load();
    }
    function openGroup(){if(!graph)return;const {d,form}=dialog('하나의 경험으로 묶기');const label=node('label','','경험 이름');const input=node('input');input.required=true;input.maxLength=80;input.placeholder='예: 도서관 좌석 예약 프로젝트';label.append(input);form.append(label,node('p','help','같은 경험을 설명하는 자료를 골라 주세요. 원문과 기존 경험 기록은 그대로 보존돼요.'));
      const choices=node('div','map-group-documents');
      const documentChoice = doc => {
        const item=node('label'),check=node('input');check.type='checkbox';check.value=doc.document_id;check.dataset.scope=doc.scope;
        item.append(check,node('span','',doc.label+(doc.scope==='personal'?' · 개인 보관':'')));choices.append(item);
      };
      const err=node('p','map-inline-error');err.setAttribute('role','alert');const submit=node('button','button','경험 폴더 만들기');submit.type='submit';const actions=node('div','map-dialog-actions');actions.append(button('취소',()=>d.close()),submit);form.append(choices,err,actions);
      let receipt={},lastPayload='';
      form.addEventListener('submit',async e=>{e.preventDefault();const chosen=[...choices.querySelectorAll('input:checked')];if(!chosen.length){err.textContent='연결할 자료를 하나 이상 선택하세요.';return;}if(chosen.length>40){err.textContent='한 번에 자료 40개까지 묶을 수 있어요.';return;}submit.disabled=true;err.textContent='';
        try{const title=input.value.trim(),payload={action:'create_group',title,document_ids:chosen.map(c=>c.value),scope:chosen.some(c=>c.dataset.scope==='personal')?'personal':'shared'};const key=JSON.stringify(payload);if(key!==lastPayload){receipt={};lastPayload=key;}const next=await save(payload,null,receipt);d.close();const created=next.nodes.find(n=>n.id.startsWith('group:')&&n.label===title);if(created&&graph?.nodes.some(n=>n.id===created.id))select(created.id);fit();}
        catch(e){err.textContent=e.message;submit.disabled=false;}});d.showModal();
      documentChoices(d,choices,documentChoice,includePersonal,'묶을 원문 자료가 없어요.');
      input.focus();
    }
    function openLink(experience) {
      const {d,form}=dialog('이 경험에 자료 연결하기');
      const list=node('div','map-group-documents'),message=node('p','map-inline-error');
      const documentChoice=doc=>list.append(button(doc.label,async event=>{
        const control=event.currentTarget;
        control.disabled=true;
        try {await save({action:'link',source_id:experience.id,target_id:doc.id});d.close();}
        catch (error) {message.textContent=error.message;control.disabled=false;}
      }));
      message.setAttribute('role','alert');
      form.append(node('p','help','자료를 연결해도 개인 사실이나 성과로 자동 확정하지 않아요.'),list,message);
      d.showModal();
      documentChoices(d,list,documentChoice,includePersonal&&experience.scope==='personal','새로 연결할 자료가 없어요.',experience);
    }
    search.addEventListener('input',()=>{query=search.value.trim().toLocaleLowerCase();searchEpoch++;navigationEpoch++;searchResults=[];searchTotal=0;clearTimeout(searchTimer);
      if(graph)paint(graph,true);if(!query){searchPanel.hidden=true;searchPanel.replaceChildren();return;}searchTimer=setTimeout(()=>searchAll(),180);
    });
    search.addEventListener('keydown',async e=>{if(e.key==='Escape'){search.value='';query='';searchEpoch++;clearTimeout(searchTimer);searchPanel.hidden=true;if(graph)paint(graph,true);search.focus();}
      if(e.key==='Enter'&&query){e.preventDefault();clearTimeout(searchTimer);const value=query;await searchAll();if(value!==query)return;const first=searchResults[0]||graph?.nodes.find(n=>n.label.toLocaleLowerCase().includes(query));if(first){await select(first.id);nodeEls.get(first.id)?.focus({preventScroll:true});}}
    });
    expand.addEventListener('change',()=>{showDocuments=expand.checked;if(graph){paint(graph);requestAnimationFrame(fit);}});
    function resetScope(value){includePersonal=value;checkbox.checked=value;epoch++;searchEpoch++;navigationEpoch++;clearTimeout(searchTimer);searchResults=[];searchTotal=0;searchPanel.replaceChildren();searchPanel.hidden=true;pointer=null;keyboardFocus=null;titleFocus=null;lensValues.clear();focusTarget=null;selected=null;readEpoch++;inspector.replaceChildren();inspector.hidden=true;graph=null;positions=new Map();lastLayoutKey='';nodeEls.clear();edgeEls=[];world.replaceChildren(lines);lines.replaceChildren();signature='';hasCamera=false;search.value='';query='';headline.textContent='선택한 범위의 자료를 불러오고 있어요.';document.querySelectorAll('.map-group-dialog').forEach(d=>d.close());}
    function setPersonalVisibility(value){
      if(value===includePersonal)return;
      resetScope(value);load(true);
    }
    checkbox.addEventListener('change',()=>{setPersonalVisibility(checkbox.checked);onExperienceSelection(null);});
    viewport.addEventListener('wheel',e=>{if(!active||!graph)return;e.preventDefault();const rect=viewport.getBoundingClientRect();zoom(Math.exp(clamp(-e.deltaY*.0015,-.25,.25)),{x:e.clientX-rect.left,y:e.clientY-rect.top});},{passive:false});
    viewport.addEventListener('pointerdown',e=>{if(e.button!==0||e.target.closest('.map-controls,.map-empty'))return;keyboardFocus=null;if(e.pointerType==='touch')pointer=null;pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});viewport.setPointerCapture(e.pointerId);
      if(pointers.size===2){if(drag?.id){nodeEls.get(drag.id)?.classList.remove('is-dragging');if(drag.type==='node'&&drag.point){positions.set(drag.id,drag.point);nodeEls.get(drag.id).style.left=drag.point.x+'px';nodeEls.get(drag.id).style.top=drag.point.y+'px';drawEdges();}}const [a,b]=[...pointers.values()];drag={type:'pinch',distance:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))};return;}
      const id=e.target.closest('[data-node-id]')?.dataset.nodeId;if(e.pointerType==='touch')keyboardFocus=id;const p=positions.get(id),view=lensValues.get(id);dragFrozen=true;drag={type:id&&id!=='root'?'node':'pan',id,start:{x:e.clientX,y:e.clientY},camera:{...camera},point:p?{...p}:null,viewOffset:{x:(view?.dx||0)/camera.scale,y:(view?.dy||0)/camera.scale},moved:false};if(id)nodeEls.get(id).classList.add('is-dragging');});
    viewport.addEventListener('pointerleave',()=>{pointer=null;hoverPin=null;refreshLens();});
    viewport.addEventListener('pointermove',e=>{if(!pointers.has(e.pointerId)||!drag){if(e.target.closest?.('.map-controls,.map-empty')){pointer=null;hoverPin=null;refreshLens();return;}if(e.pointerType!=='touch'){const r=viewport.getBoundingClientRect();pointer={x:e.clientX-r.left,y:e.clientY-r.top};
        // Stabilize only the folder actually under the cursor, inside its own
        // hit area. Everything around it keeps following the continuous field.
        if(hoverPin&&(Math.abs(pointer.x-hoverPin.x)>hoverPin.rx||Math.abs(pointer.y-hoverPin.y)>hoverPin.ry))hoverPin=null;
        // Overlapping transparent 44px overview hit areas must not steal the
        // visually closest folder just because they appear later in the DOM.
        if(!hoverPin){let hit=null,distance=Infinity;for(const n of lensItems){const p=positions.get(n.id),value=lensValues.get(n.id);if(!value)continue;
            const x=p.x*camera.scale+camera.x+value.dx,y=p.y*camera.scale+camera.y+value.dy,width=(59+(n.importance||3)*16)*camera.scale*value.scale,d=Math.hypot(pointer.x-x,pointer.y-y);
            if(Math.abs(pointer.x-x)<=Math.max(22,width/2)&&Math.abs(pointer.y-y)<=Math.max(22,width*.36365)&&d<distance){distance=d;hit={n,x,y};}}
          if(hit){const width=(59+(hit.n.importance||3)*16)*camera.scale*clamp(1/camera.scale,.8,3.7);
            hoverPin={id:hit.n.id,x:hit.x,y:hit.y,rx:Math.max(22,width/2)+4,ry:Math.max(22,width*.36365)+4};}}
        // A lens can otherwise push a tiny overview folder away before the
        // pointer reaches it. Its original 28px approach area remains usable.
        if(!hoverPin){let closest=null,distance=14;for(const n of lensItems){const point=positions.get(n.id),x=point.x*camera.scale+camera.x,y=point.y*camera.scale+camera.y,d=Math.hypot(pointer.x-x,pointer.y-y);
            if(d<distance){distance=d;closest={n,x,y};}}
          if(closest){const width=(59+(closest.n.importance||3)*16)*camera.scale*clamp(1/camera.scale,.8,3.7);
            hoverPin={id:closest.n.id,x:closest.x,y:closest.y,rx:Math.max(22,width/2)+4,ry:Math.max(22,width*.36365)+4};}}
        keyboardFocus=null;refreshLens();}return;}pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});if(drag.type==='pinch'&&pointers.size===2){const [a,b]=[...pointers.values()],d=Math.max(1,Math.hypot(a.x-b.x,a.y-b.y)),rect=viewport.getBoundingClientRect();zoom(d/drag.distance,{x:(a.x+b.x)/2-rect.left,y:(a.y+b.y)/2-rect.top});drag.distance=d;return;}
      const dx=e.clientX-drag.start.x,dy=e.clientY-drag.start.y;if(Math.hypot(dx,dy)>4)drag.moved=true;
      if(drag.type==='node'&&drag.point){const x=clamp(drag.point.x+dx/camera.scale,-5000,5000),y=clamp(drag.point.y+dy/camera.scale,-5000,5000);positions.set(drag.id,{x,y});nodeEls.get(drag.id).style.left=x+'px';nodeEls.get(drag.id).style.top=y+'px';drawEdges();refreshLens();}
      else if(drag.type==='pan'){camera.x=drag.camera.x+dx;camera.y=drag.camera.y+dy;transform();}});
    function release(e,canceled=false){pointers.delete(e.pointerId);if(pointers.size){const remaining=[...pointers.values()][0];drag={type:'pan',start:{...remaining},camera:{...camera},moved:true};return;}const ended=drag;drag=null;dragFrozen=false;if(!ended)return;nodeEls.get(ended.id)?.classList.remove('is-dragging');suppressClick=Date.now()+100;
      if(ended.type==='node'&&canceled&&ended.point){positions.set(ended.id,ended.point);nodeEls.get(ended.id).style.left=ended.point.x+'px';nodeEls.get(ended.id).style.top=ended.point.y+'px';drawEdges();}
      else if(ended.type==='node'&&ended.moved){const original=positions.get(ended.id),p={x:clamp(original.x+ended.viewOffset.x,-5000,5000),y:clamp(original.y+ended.viewOffset.y,-5000,5000)};
        positions.set(ended.id,p);nodeEls.get(ended.id).style.left=p.x+'px';nodeEls.get(ended.id).style.top=p.y+'px';
        const value=lensValues.get(ended.id);if(value){value.dx=0;value.dy=0;}edgePoints.delete(ended.id);hoverPin=null;
        if(e.pointerType!=='touch'&&Number.isFinite(e.clientX)&&Number.isFinite(e.clientY)){const r=viewport.getBoundingClientRect();pointer={x:e.clientX-r.left,y:e.clientY-r.top};titleFocus=ended.id;}
        save({action:'position',node_id:ended.id,x:p.x,y:p.y}).catch(()=>{});
      }else if(ended.id&&!ended.moved&&!canceled)select(ended.id);refreshLens();}
    viewport.addEventListener('pointerup',e=>release(e));viewport.addEventListener('pointercancel',e=>release(e,true));viewport.addEventListener('keydown',e=>{if(e.target!==viewport)return;const pan={ArrowLeft:[40,0],ArrowRight:[-40,0],ArrowUp:[0,40],ArrowDown:[0,-40]}[e.key];if(pan){e.preventDefault();camera.x+=pan[0];camera.y+=pan[1];transform();}if(e.key==='+'||e.key==='='){e.preventDefault();zoom(1.2);}if(e.key==='-'){e.preventDefault();zoom(1/1.2);}if(e.key==='0'){e.preventDefault();fit();}if(e.key==='Escape')closeInspector();});
    let previousWidth=0;
    new ResizeObserver(()=>{const width=viewport.clientWidth;if(!active||!width)return;if(width!==previousWidth){previousWidth=width;if(selected&&hasCamera)moveViewTo(selected);else fit();}}).observe(viewport);
    setInterval(()=>{if(active&&!pending&&!drag&&!document.querySelector('.map-group-dialog[open]'))load();},15000);
    let stateFingerprint='';
    async function focusExperience(id, {include_personal = false} = {}) {
      if (!active || pending || typeof id !== 'string' || typeof include_personal !== 'boolean') return;
      resetScope(include_personal); reloadNeeded = false;
      const current = ++navigationEpoch, scope = includePersonal;
      setStatus('경험을 지도에서 찾고 있어요.');
      try {
        const next = snapshot(await post('/api/materials/map',{action:'focus',node_id:'experience:'+id,include_personal:scope}));
        if (!active || current !== navigationEpoch || scope !== includePersonal || (graph && next.revision < graph.revision)) return;
        focusTarget = selected = 'experience:'+id; signature = JSON.stringify(next); paint(next); setStatus('');
        requestAnimationFrame(()=>moveViewTo(selected));
      } catch (error) {if (current === navigationEpoch) setStatus(error.message,true);}
    }
    return {focusExperience,clearExperienceFocus,hasSelection:()=>!!selected,setPersonalVisibility,isPersonalVisible:()=>includePersonal,setActive(value){const became=value&&!active;active=value;if(!value){pointer=null;searchEpoch++;navigationEpoch++;clearTimeout(searchTimer);root.querySelectorAll('.map-group-dialog[open]').forEach(d=>d.close());}root.dataset.active=String(value);if(became){syncToolbar();load();requestAnimationFrame(()=>{if(!hasCamera)fit();});}},update(state){const stamp=JSON.stringify([state.materials?.documents?.map(d=>[d.id,d.status,d.scope,d.sha256]),state.memories?.map(m=>[m.id,m.status,m.scope,m.content])]);if(stamp!==stateFingerprint){stateFingerprint=stamp;if(active)load();}},refresh(){return load(true);}};
  }
  window.CareerExperienceMap={mount,layout,focusProfile,spreadFolders,advanceLens,captionSeat};
})();
