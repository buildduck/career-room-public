'use strict';
(() => {
  const endpoint = '/api/updates';
  const defaultMaxBytes = 128 * 1024 * 1024;
  const labels = {
    idle:'확인됨', available:'새 버전 있음', verified:'검증 완료',
    not_configured:'제품 배포 준비 미완료', not_published:'정식 게시 미완료',
    feed_error:'업데이트 확인 실패', unsupported_platform:'지원 파일 없음',
    current:'현재 설치 버전 확인됨', offline:'온라인 확인 불가', rate_limited:'조회 재시도 대기',
    invalid_index:'배포 목록 확인 실패', compatible_version_unavailable:'호환 업데이트 없음',
    waiting_for_idle:'작업 종료 대기', backed_up:'복구 지점 저장됨', applying:'적용 중', validating:'설치 결과 확인 중', complete:'설치 완료',
    partial:'일부 적용', rolled_back:'이전 버전으로 복구됨', error:'업데이트 오류', recovery_required:'복구 확인 필요'
  };
  const feedMessages = {
    not_configured:'제품의 배포 준비가 완료되지 않았어요. 공식 배포 주소와 운영 공개키가 포함된 전환 배포본이 필요해요.',
    not_published:'공식 업데이트가 아직 게시되지 않았어요. 정식 게시가 끝난 뒤 다시 확인하세요.',
    expired:'업데이트 목록의 유효 기간이 지났어요. 갱신된 공식 배포 목록을 기다려 주세요.',
    withdrawn:'이 업데이트는 배포가 철회됐어요. 새 공식 배포를 기다려 주세요.',
    signature_invalid:'업데이트 목록의 서명을 확인하지 못했어요. 공식 배포가 정정된 뒤 다시 확인하세요.',
    network:'공식 업데이트 서버에 연결하지 못했어요. 네트워크 연결을 확인한 뒤 다시 시도하세요.',
    network_error:'공식 업데이트 서버에 연결하지 못했어요. 네트워크 연결을 확인한 뒤 다시 시도하세요.',
    offline:'온라인 배포 상태를 확인하지 못했어요. 연결을 확인하거나 제공받은 공식 서명 업데이트 ZIP을 검증하세요.',
    rate_limited:'업데이트 조회 요청 한도에 도달했어요. 재시도 가능 시각 이후 다시 확인하세요.',
    unsupported_platform:'현재 운영체제나 CPU에 맞는 공식 업데이트 파일이 없어요. 지원되는 배포본을 확인하세요.',
    invalid_index:'업데이트 목록 형식을 확인하지 못했어요. 정정된 공식 배포 목록을 기다려 주세요.',
    compatible_version_unavailable:'현재 설치 버전에 호환되는 공식 업데이트가 없어요. 호환되는 전환 배포본을 확인하세요.',
    incompatible:'현재 설치 버전에 호환되는 공식 업데이트가 없어요. 호환되는 전환 배포본을 확인하세요.',
    revoked:'업데이트 서명에 사용한 신뢰 공개키가 철회됐어요. 새 공개키가 포함된 공식 전환 버전이 필요해요.',
    key_transition_required:'새 운영 공개키를 포함한 공식 전환 버전이 필요해요.',
    rollback:'이전에 확인한 배포 목록보다 오래되거나 변경된 목록이에요. 정상 공식 목록을 기다려 주세요.',
    repository_mismatch:'업데이트 목록이나 파일의 공식 배포 출처가 일치하지 않아요. 정정된 공식 배포를 기다려 주세요.'
  };
  const sourceStatuses = ['idle','available','current','not_configured','not_published','feed_error','offline','rate_limited',
    'invalid_index','unsupported_platform','compatible_version_unavailable'];
  const publicationLabels = {
    not_configured:'제품 배포 준비 미완료', prepared_not_published:'비공개 배포 준비 · 정식 게시 미완료',
    not_published:'정식 게시 미완료', published:'정식 게시됨', verified:'공식 배포 목록 검증됨', unknown:'게시 여부 미확인',
    available:'정식 배포 확인됨', current:'정식 배포 목록 확인됨',
    offline:'게시 여부 확인 불가', rate_limited:'조회 재시도 대기', invalid_index:'배포 목록 확인 실패',
    compatible_version_unavailable:'호환 업데이트 없음'
  };
  const pending = data => ['waiting_for_idle','backed_up','applying','validating'].includes(data?.status);
  const restartMessage = '업데이트 적용을 위해 앱을 다시 시작하고 있어요. 자동으로 열리지 않으면 앱을 다시 열어 설치 결과를 확인하세요.';
  const connectionFailure = error => error?.status != null ? [502,503,504].includes(error.status)
    : ['TypeError','AbortError'].includes(error?.name) || /응답 시간이 초과|Failed to fetch|Load failed|NetworkError|연결.*(?:끊|종료|실패)/i.test(text(error?.message));
  const text = value => value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value);
  const el = (tag, cls, value) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value != null) node.textContent = text(value);
    return node;
  };
  const version = value => text(value) ? `v${text(value).replace(/^v/i,'')}` : '버전 미확인';
  const timestamp = value => value == null ? '확인 기록 없음' : new Date(value * 1000).toLocaleString('ko-KR');
  function snapshot(value) {
    if (!value || typeof value !== 'object' || !Object.hasOwn(labels,value.status)
        || !value.installed || typeof value.installed.version !== 'string' || !value.installed.version
        || typeof value.installed.kind !== 'string'
        || !['enabled','feed_configured','signature_configured','can_apply'].every(key => typeof value[key] === 'boolean')
        || !['retryable','online_available'].every(key => value[key] === undefined || typeof value[key] === 'boolean')
        || !['next_action','source_state','publication_state'].every(key => value[key] === undefined || typeof value[key] === 'string')
        || (value.feed_error_code !== undefined && value.feed_error_code !== null && typeof value.feed_error_code !== 'string')
        || !['checked_at','retry_after'].every(key => value[key] == null || (Number.isFinite(value[key]) && value[key] >= 0))
        || (value.index_sequence != null && (!Number.isSafeInteger(value.index_sequence) || value.index_sequence < 0))
        || (value.max_offline_bytes !== undefined && (!Number.isSafeInteger(value.max_offline_bytes) || value.max_offline_bytes <= 0))
        || (value.available !== null && (!value.available || typeof value.available !== 'object'))
        || (value.transaction !== null && (!value.transaction || typeof value.transaction !== 'object'))) {
      throw new Error('업데이트 상태 응답을 읽을 수 없어요. 상태를 다시 확인하세요.');
    }
    return value;
  }

  function mountCareerUpdates({root, request, notify = () => {}, onConnectionRestored = () => {}}) {
    let active = false, disposed = false, epoch = 0, data = null, fresh = false;
    let busy = null, timer = null, reader = null, failure = '';
    let restartExpected = false, restarting = false, restartPolls = 0, notifiedCompletion = null;
    const heading = el('div','section-heading');
    const title = el('h2','','버전 및 업데이트'); title.id = 'updates-heading';
    const badge = el('span','pill','확인 전');
    heading.append(title,badge);
    root.classList.add('career-updates'); root.setAttribute('aria-labelledby',title.id);
    const installed = el('p','updates-installed');
    const installedVersion = el('strong','','확인 전');
    installed.append(el('span','help','설치된 버전'),installedVersion);
    const runtime = el('p','help updates-runtime');
    const mcp = el('p','help updates-mcp');
    const message = el('p','updates-message','설정 화면을 열면 설치 상태를 확인해요.');
    message.setAttribute('role','status'); message.setAttribute('aria-live','polite');
    const configuration = el('p','help');
    const feedWarning = el('p','help updates-feed-warning'); feedWarning.hidden = true;
    const nextAction = el('p','help updates-next-action'); nextAction.hidden = true;
    const lastCheck = el('p','help updates-last-check'); lastCheck.hidden = true;
    const limitation = el('p','help updates-limitation');
    const signature = el('p','help updates-signature');
    const failureBox = el('p','inline-error'); failureBox.setAttribute('role','alert'); failureBox.hidden = true;
    const controls = el('div','button-row updates-controls');
    function button(label, run, cls = 'button secondary') {
      const node = el('button',cls,label); node.type = 'button';
      node.addEventListener('click',run); return node;
    }
    const check = button('업데이트 확인',() => load('check'));
    const download = button('업데이트 내려받기',() => load('download')); download.hidden = true;
    const choose = button('업데이트 ZIP 선택',() => {if (active && !disposed && !busy && !pending(data) && !restarting) file.click();});
    const retry = button('상태 다시 확인',() => load('status')); retry.hidden = true;
    const file = el('input'); file.type = 'file'; file.accept = '.zip,application/zip'; file.hidden = true;
    file.setAttribute('aria-label','서명된 업데이트 ZIP');
    const fileHelp = el('p','help');
    const release = el('div','updates-release'); release.hidden = true;
    const releaseTitle = el('h3');
    const releaseSummary = el('p','updates-summary');
    release.append(releaseTitle,releaseSummary);
    const applyHelp = el('p','help'); applyHelp.id = 'updates-apply-help';
    const nativeWarning = el('p','updates-warning'); nativeWarning.hidden = true;
    nativeWarning.textContent = '적용하면 앱이 닫히거나 다시 시작될 수 있어요. 진행 중인 Codex 작업이 끝나면 적용돼요.';
    const apply = button('업데이트 적용',() => load('apply'),'button');
    apply.setAttribute('aria-describedby','updates-apply-help');
    const recover = button('복구 확인',() => load('recover')); recover.hidden = true;
    const applyControls = el('div','button-row'); applyControls.append(apply,recover);
    const preservation = el('details','updates-preserved'); preservation.hidden = true;
    const preservationTitle = el('summary'), preservationHelp = el('p','help');
    const preservationList = el('ul');
    preservation.append(preservationTitle,preservationHelp,preservationList);
    const reconnect = el('p','updates-reconnect'); reconnect.hidden = true;
    const details = el('details','updates-details'); details.hidden = true;
    const metadata = el('dl','updates-metadata');
    details.append(el('summary','','설치·업데이트 상세 정보'),metadata);
    controls.append(check,download,choose,retry,file);
    root.replaceChildren(heading,installed,runtime,mcp,message,configuration,feedWarning,nextAction,lastCheck,limitation,signature,controls,fileHelp,
      failureBox,release,nativeWarning,applyControls,applyHelp,preservation,reconnect,details);

    function stopTimer() {if (timer != null) clearTimeout(timer); timer = null;}
    function sourceCheckout() {return ['source','source_checkout','checkout'].includes(data?.installed.kind);}
    function nativeApp() {return !!data && data.enabled && !sourceCheckout() && data.installed.kind !== 'skill';}
    function releaseInfo() {return data?.transaction?.manifest || data?.available;}
    function sourceIssue() {
      if (!data) return '';
      if (!data.feed_configured || !data.signature_configured) return 'not_configured';
      if (data.feed_error_code) return data.feed_error_code;
      if (Object.hasOwn(feedMessages,data.source_state)) return data.source_state;
      if (sourceStatuses.includes(data.status) && Object.hasOwn(feedMessages,data.status)) return data.status;
      if (['prepared_not_published','not_published'].includes(data.publication_state)) return 'not_published';
      return data.feed_error || data.status === 'feed_error' ? 'feed_error' : '';
    }
    function checkRetryAt() {
      if (data?.retry_after != null) return data.retry_after;
      return data?.checked_at != null && !sourceIssue() ? data.checked_at + 15 : null;
    }
    function retryDelay() {const after = checkRetryAt(); return fresh && after != null ? Math.max(0,after * 1000 - Date.now()) : 0;}
    function offlineLimit() {return data?.max_offline_bytes ?? defaultMaxBytes;}
    function offlineLimitLabel() {return `${Number((offlineLimit() / (1024 * 1024)).toFixed(2))}MiB`;}
    function mayDownload() {
      return active && !disposed && !busy && !restarting && fresh && !pending(data)
        && data.enabled && data.feed_configured && data.signature_configured
        && data.online_available === true && !data.feed_error && !sourceIssue()
        && typeof data.available?.url === 'string' && !!data.available.url.trim();
    }
    function verifiedTransaction() {
      return data?.status === 'verified' && data.transaction?.status === 'verified'
        && typeof data.transaction.id === 'string' && !!data.transaction.id.trim()
        && typeof releaseInfo()?.version === 'string' && !!releaseInfo().version.trim();
    }
    function mayApply() {
      return active && !disposed && !busy && !restarting && fresh && verifiedTransaction()
        && data.can_apply === true && data.enabled === true && data.signature_configured === true
        && !sourceCheckout();
    }
    function render() {
      if (disposed) return;
      root.setAttribute('aria-busy',String(!!busy));
      installedVersion.textContent = data ? version(data.installed.version) : '확인 전';
      const issue = sourceIssue();
      const sourceStatus = Object.hasOwn(labels,issue) && sourceStatuses.includes(issue) ? issue : issue ? 'feed_error' : data?.status;
      const shownStatus = sourceStatuses.includes(data?.status) ? sourceStatus : data?.status;
      const feedMessage = feedMessages[issue] || (issue
        ? `공식 업데이트를 확인하지 못했어요. ${data?.retryable === true ? '나중에 다시 확인하세요.' : '공식 배포 안내를 확인하세요.'}` : '');
      feedWarning.hidden = !fresh || !issue;
      feedWarning.textContent = feedMessage ? `${sourceStatuses.includes(data.status) ? '' : `${feedMessage} `}기존 자료 작업은 계속할 수 있어요.` : '';
      nextAction.hidden = !fresh || !data?.next_action;
      nextAction.textContent = data?.next_action ? `다음 행동 · ${data.next_action}` : '';
      lastCheck.hidden = !fresh;
      lastCheck.textContent = `마지막 온라인 확인 · ${timestamp(data?.checked_at)}${data?.retry_after != null || retryDelay() > 0 ? ` · 재시도 가능 시각 · ${timestamp(checkRetryAt())}` : ''}`;
      runtime.hidden = mcp.hidden = !data || !fresh;
      runtime.textContent = data?.runtime?.version
        ? `현재 실행 버전 · ${version(data.runtime.version)} · ${data.runtime_matches_installed === true ? '설치 버전과 일치' : data.runtime_matches_installed === false ? '설치 버전과 다름. 앱을 다시 열어 확인하세요.' : '일치 여부 미확인'}`
        : '현재 실행 버전은 아직 확인되지 않았어요.';
      mcp.textContent = data?.mcp_version_verified === true && data.reconnect_required !== true
        ? 'Codex MCP 연결 버전 · 설치 버전과 일치 확인됨'
        : 'Codex MCP 연결 버전은 아직 확인되지 않았어요.';
      root.dataset.runtimeMatch = String(data?.runtime_matches_installed);
      badge.textContent = restarting ? '앱 재시작 중' : busy ? ({status:'상태 확인 중',check:'확인 중',download:'내려받아 검증 중',prepare:'파일 검증 중',apply:'적용 요청 중',recover:'복구 확인 중'})[busy]
        : failure ? '상태 확인 필요' : fresh ? labels[shownStatus] : '확인 전';
      root.dataset.status = restarting ? 'restarting' : fresh ? data.status : 'unknown';
      root.dataset.sourceState = data?.source_state || '';
      message.textContent = restarting ? restartMessage : fresh && sourceStatuses.includes(data.status) && issue ? feedMessage : fresh ? text(data.message) || ({
        idle:'설치 상태를 확인했어요.', current:'현재 설치 버전에 사용할 새 업데이트가 없어요.', available:'변경 내용을 확인한 뒤 업데이트 ZIP을 선택해 검증하세요.',
        verified:'파일 검증이 끝났어요. 적용 버튼을 누르면 업데이트를 시작해요.',
        waiting_for_idle:'진행 중인 작업이 끝나기를 기다리고 있어요.', applying:'업데이트를 적용하고 있어요.',
        backed_up:'복구 지점을 저장했어요. 업데이트를 계속 적용하고 있어요.', validating:'설치 결과와 자료 접근을 확인하고 있어요.',
        complete:'업데이트 설치가 완료됐어요.', partial:'일부 항목이 적용되지 않았어요. 보존된 파일과 상세 정보를 확인하세요.',
        rolled_back:'이전 버전으로 복구됐어요. 업데이트가 완료된 상태는 아니에요.',
        error:'업데이트 중 오류가 발생했어요. 상세 내용을 확인하세요.', recovery_required:'중단된 업데이트의 복구 상태를 확인하세요.'
      })[data.status] : busy ? '업데이트 상태를 확인하고 있어요.' : '최신 상태를 확인한 뒤 업데이트를 적용할 수 있어요.';
      configuration.hidden = !fresh || !['not_configured','not_published'].includes(issue);
      configuration.textContent = !data?.signature_configured
        ? '공식 배포 준비 중. 운영 공개키가 포함된 전환 버전이 필요해요.'
        : issue === 'not_published' ? '운영 공개키를 포함한 비공개 배포 준비 단계예요. 일반 사용자용 정식 게시는 아직 완료되지 않았어요.'
        : '공식 배포 준비 중. 제품의 공식 배포 주소 설정이 필요해요.';
      signature.hidden = !data || data.signature_configured;
      signature.textContent = '운영 공개키가 없어 파일의 서명을 검증하거나 적용할 수 없어요. 운영 공개키가 포함된 전환 버전을 사용하세요.';
      limitation.hidden = !data || (!sourceCheckout() && data.enabled);
      limitation.textContent = sourceCheckout()
        ? '소스 체크아웃에서 실행 중이에요. 이 경로에서는 업데이트 파일을 검증하거나 적용할 수 없어요. 전환 배포본을 사용하세요.'
        : '소스 체크아웃 또는 전환 전 설치에서는 파일 검증과 적용이 지원되지 않아요. 전환 배포본을 사용하세요.';
      const tx = fresh ? data.transaction : null;
      const transactionError = typeof tx?.error === 'string' && tx.error.trim() ? tx.error
        : typeof tx?.error_code === 'string' ? tx.error_code : '';
      failureBox.hidden = !failure && !transactionError; failureBox.textContent = failure || transactionError;
      const locked = !active || !!busy || pending(data) || restarting;
      choose.disabled = file.disabled = locked;
      check.disabled = locked || retryDelay() > 0;
      download.hidden = !(data?.enabled && data.feed_configured && data.signature_configured && data.available?.url);
      download.disabled = !mayDownload();
      download.textContent = busy === 'download' ? '내려받아 검증 중…' : '업데이트 내려받기';
      retry.hidden = !failure && !restarting; retry.disabled = !active || !!busy;
      check.textContent = busy === 'check' ? '업데이트 확인 중…' : '업데이트 확인';
      choose.textContent = busy === 'prepare' ? '파일 검증 중…' : '업데이트 ZIP 선택';
      fileHelp.textContent = !data?.signature_configured
        ? '현재 버전에는 운영 공개키가 없어 ZIP을 검증할 수 없어요.'
        : !data.enabled ? '이 실행 환경에서는 업데이트 ZIP을 받아들일 수 없어요.'
        : `제공받은 서명된 업데이트 ZIP을 선택하세요. 이 화면의 업로드 한도는 ${offlineLimitLabel()}예요. Codex MCP·helper의 로컬 파일 경로는 최대 512MiB까지 검증할 수 있어요. 검증 후 직접 적용하세요.${issue || data.online_available !== true ? ' 오프라인 파일만으로는 최신 배포 철회 여부를 확인할 수 없어요.' : ''}`;
      const candidate = releaseInfo();
      release.hidden = !fresh || !candidate;
      const cachedRelease = candidate && candidate === data?.available && (data.online_available !== true || issue || data.feed_error);
      releaseTitle.textContent = candidate ? `${fresh && data.status === 'verified' ? '검증한 버전' : cachedRelease ? '이전에 확인한 버전' : '업데이트 버전'} · ${version(candidate.version)}` : '';
      releaseSummary.textContent = text(candidate?.summary) || '제공된 변경 요약이 없어요.';
      nativeWarning.hidden = !fresh || !nativeApp();
      apply.disabled = !mayApply();
      apply.textContent = busy === 'apply' ? '적용 요청 중…' : '업데이트 적용';
      applyHelp.textContent = restarting ? '앱이 다시 열리면 설치 결과를 확인하세요. 적용 요청을 다시 보내지 않아요.'
        : !fresh ? '최신 상태와 파일 검증 결과를 확인해야 적용할 수 있어요.'
        : sourceCheckout() ? '소스 실행 환경에서는 업데이트를 직접 적용할 수 없어요.'
        : !data.signature_configured ? '서명 확인 설정이 준비되어야 적용할 수 있어요.'
        : pending(data) ? '업데이트 진행 상태를 확인하고 있어요. 중복으로 적용하지 마세요.'
        : !data.enabled || !data.can_apply ? '서버에서 현재 업데이트 적용을 허용하지 않아요.'
        : verifiedTransaction() ? '변경 내용을 확인한 뒤 직접 적용하세요.'
        : '서명된 ZIP을 검증한 뒤 적용할 수 있어요.';
      recover.hidden = !fresh || data.status !== 'recovery_required'; recover.disabled = !active || !!busy;
      const preserved = Array.isArray(tx?.preserved_files) ? tx.preserved_files : [];
      preservation.hidden = preserved.length === 0;
      const beforeApply = fresh && ['available','verified','waiting_for_idle'].includes(data.status);
      preservationTitle.textContent = `${beforeApply ? '사용자 수정 파일' : '사용자 수정 유지'} · ${preserved.length}개`;
      preservationHelp.textContent = beforeApply
        ? '아래 파일에는 직접 수정한 내용이 있어요. 적용할 때 기존 파일을 유지하며, 새 버전의 반영 여부를 따로 확인해야 해요.'
        : '직접 수정한 파일은 유지했어요. 아래 항목은 새 버전이 모두 반영된 상태가 아니므로 Codex에서 내용을 확인하세요.';
      preservationList.replaceChildren(...preserved.map(name => el('li','',name)));
      const needsReconnect = typeof data?.reconnect_required === 'boolean' ? data.reconnect_required : tx?.reconnect_required === true;
      reconnect.hidden = !fresh || !needsReconnect;
      reconnect.textContent = `${beforeApply || fresh && data.status === 'applying' ? '적용 후 ' : ''}Codex 재연결이 필요해요. Codex에서 이 프로젝트를 다시 열고, 새 채팅 또는 커넥터 재연결 후 버전과 자료 조회를 확인하세요.`;
      details.hidden = !fresh;
      metadata.replaceChildren();
      if (fresh) for (const [label,value] of [
        ['배포 ID',data.installed.release_id],['도구 계약 버전',data.installed.contract_version],
        ['자료 형식',data.installed.data_schema],['설치 유형',data.installed.kind],['설치 위치',data.installed.path],
        ['현재 실행 배포 ID',data.runtime?.release_id],['현재 실행 위치',data.runtime?.runtime_path],
        ['온라인 출처 상태',labels[data.source_state] || data.source_state],
        ['정식 게시 상태',publicationLabels[data.publication_state] || data.publication_state],
        ['온라인 오류 코드',data.feed_error_code],['마지막 온라인 확인',timestamp(data.checked_at)],
        ['재시도 가능',typeof data.retryable === 'boolean' ? data.retryable ? '예' : '아니요' : null],
        ['재시도 가능 시각',checkRetryAt() == null ? null : timestamp(checkRetryAt())],
        ['온라인 다운로드 가능',data.online_available === true ? '예' : '아니요'],
        ['배포 목록 순번',data.index_sequence],['화면 ZIP 업로드 한도',offlineLimitLabel()],
        ['업데이트 ID',tx?.id],['업데이트 상태',tx ? labels[tx.status] || tx.status : null],
        ['업데이트 안내',tx?.message],['업데이트 오류',transactionError],['업데이트 오류 코드',tx?.error_code],['복구 지점',tx?.backup_path],
        ['앱이 열리지 않을 때 실행할 복구 파일',tx?.recovery_path],['보존한 파일의 새 제안본',tx?.proposals_path]
      ]) if (value != null && value !== '') metadata.append(el('dt','',label),el('dd','',value));
    }
    function schedule() {
      stopTimer();
      if (active && !disposed && !busy && ((fresh && pending(data)) || (restarting && restartPolls < 30))) {
        timer = setTimeout(() => {timer = null; return load('status');},restarting ? 3000 : 2000);
      } else if (active && !disposed && !busy && fresh && retryDelay() > 0) {
        // Re-enable the manual check after the server deadline without polling the feed.
        timer = setTimeout(() => {timer = null; render(); schedule();},Math.min(retryDelay(),2147483647));
      }
    }
    function readFile(selected) {
      return new Promise((resolve,reject) => {
        const current = new FileReader(); reader = current;
        current.onload = () => {
          const result = current.result;
          if (typeof result !== 'string' || !result.includes(';base64,')) reject(new Error('업데이트 파일을 읽을 수 없어요.'));
          else resolve(result.slice(result.indexOf(',') + 1));
        };
        current.onerror = () => reject(new Error('업데이트 파일을 읽을 수 없어요. 파일을 다시 선택하세요.'));
        current.onabort = () => reject(new Error('파일 읽기가 중단됐어요.'));
        current.readAsDataURL(selected);
      });
    }
    async function load(action, selected) {
      if (!active || disposed || busy) return;
      if (action === 'apply' && !mayApply()) return;
      if (action === 'download' && !mayDownload()) return;
      if (action === 'check' && retryDelay() > 0) return;
      if (action === 'recover' && (!fresh || data?.status !== 'recovery_required')) return;
      if (['check','prepare','download'].includes(action) && (pending(data) || restarting)) return;
      const ticket = epoch, transactionId = data?.transaction?.id, previous = data?.status;
      if (action === 'apply' && nativeApp()) restartExpected = true;
      stopTimer(); busy = action; fresh = false; failure = ''; render();
      try {
        let payload = {};
        if (action === 'prepare') {
          if (!selected || !/\.zip$/i.test(selected.name) || !Number.isSafeInteger(selected.size) || selected.size <= 0) {
            throw new Error('내용이 있는 ZIP 파일을 선택하세요.');
          }
          if (selected.size > offlineLimit()) throw new Error(`이 화면에서는 업데이트 ZIP을 최대 ${offlineLimitLabel()}까지 선택할 수 있어요. 더 큰 파일은 Codex MCP·helper의 로컬 파일 경로로 검증하세요(최대 512MiB).`);
          const content = await readFile(selected);
          if (!active || disposed || ticket !== epoch) return;
          payload = {filename:selected.name.split(/[\\/]/).pop(),content_base64:content};
        } else if (action === 'apply') payload = {transaction_id:transactionId};
        const result = await request(action === 'status' ? endpoint : `${endpoint}/${action}`,action === 'status'
          ? (restartExpected ? {timeoutMs:5000} : {}) : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),timeoutMs:60000});
        if (!active || disposed || ticket !== epoch) return;
        const wasRestartExpected = restartExpected;
        const connectionRestored = restarting;
        data = snapshot(result); fresh = true;
        restarting = false; restartPolls = 0;
        if (connectionRestored) onConnectionRestored();
        restartExpected = nativeApp() && (pending(data) || (restartExpected && data.runtime_matches_installed === false && ['complete','partial'].includes(data.status)));
        const completionId = data.transaction?.id || data.installed.release_id || data.installed.version;
        if (data.status === 'complete' && completionId !== notifiedCompletion
            && (wasRestartExpected || action === 'apply' || action === 'recover' || pending({status:previous}))) {
          notifiedCompletion = completionId;
          notify('업데이트 설치가 완료됐어요.');
        }
      } catch (e) {
        if (active && !disposed && ticket === epoch) {
          if (restartExpected && connectionFailure(e)) {restarting = true; restartPolls++;}
          else {
            restartExpected = restarting = false;
            failure = `${text(e?.message) || '요청 결과를 확인할 수 없어요.'} 상태를 다시 확인한 뒤 진행하세요.`;
          }
        }
      } finally {
        reader = null; busy = null;
        if (active && !disposed && ticket !== epoch) load('status');
        else if (!disposed) {render(); schedule();}
      }
    }
    file.addEventListener('change',() => {
      const selected = file.files?.[0]; file.value = '';
      if (selected) return load('prepare',selected);
    });
    render();
    return {
      connectionNotice(error) {
        if (disposed || !restartExpected || !connectionFailure(error)) return '';
        if (!restarting) {restarting = true; failure = ''; render(); schedule();}
        return restartMessage;
      },
      setActive(value) {
        if (disposed || active === !!value) return;
        active = !!value; epoch++; stopTimer(); fresh = false; failure = '';
        if (!active) {if (reader?.readyState === 1) reader.abort(); file.value = ''; render();}
        else {render(); load('status');}
      },
      unmount() {
        if (disposed) return;
        active = false; disposed = true; restartExpected = restarting = false; epoch++; stopTimer();
        if (reader?.readyState === 1) reader.abort();
        root.replaceChildren();
      }
    };
  }
  window.CareerUpdates = {mount:mountCareerUpdates};
})();
