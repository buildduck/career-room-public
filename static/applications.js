'use strict';
(() => {
  // The parent owns routing and refreshes. render never starts an AI job or edits a draft.
  const pipelineLabels = { drafted:'아직 지원 전', applied:'지원함', document_passed:'서류 합격', interview:'면접', offer:'최종 합격 통보', hired:'입사 확정', rejected:'불합격', no_response:'무응답', withdrawn:'지원 취소' };
  const readerLabels = { unreviewed:'미검토', reviewed:'검토됨', needs_confirmation:'추가 확인 필요', stale:'재검토 필요', incomplete:'검토 미완료' };
  const writingLabels = { ready:'AI 내용 점검 완료', needs_confirmation:'확인 필요', unreviewed:'미검토', stale:'자료·답변 변경으로 재검토 필요', incomplete:'일부 문항 미검토' };
  const qualityCriteria = {
    question_fit:{label:'문항 요구 충족', kind:'required'},
    judgment_action:{label:'판단 이유와 구체적 행동', kind:'required'},
    role_boundary:{label:'개인·팀의 역할 구분', kind:'fact'},
    result_scope:{label:'결과·수치·기간의 범위', kind:'fact'},
    company_role_fit:{label:'회사·직무와의 연결', kind:'required'},
    episode_distinction:{label:'문항 간 사례·문장 중복', kind:'style'},
    korean_clarity:{label:'배경 설명과 한국어 문장', kind:'style'},
    source_scope:{label:'주장·정정·출처·개인정보 범위', kind:'fact'}
  };
  const views = new WeakMap();
  function pipelineTime(value) {
    const millis = Date.parse(value || '');
    if (Number.isNaN(millis)) return null;
    // Server timestamps include microseconds; Date.parse alone truncates them.
    const fraction = (String(value).match(/T\d{2}:\d{2}:\d{2}\.(\d+)/)?.[1] || '').padEnd(6, '0');
    return millis * 1000 + Number(fraction.slice(3, 6));
  }

  function render(ctx) {
    const { state, host, el, button, text, arr, formatDate, post, notify, action, draftMarkdown, statuses, submittedVersion, empty } = ctx;
    const applications = arr(state.applications);
    const query = new URLSearchParams(window.location.hash.split('?')[1] || '');
    const selected = query.get('application');
    const requestedVersion = query.get('version') || 'current';
    const isVersionView = requestedVersion !== 'current';
    const previous = views.get(host);
    const sameView = previous && previous.selected === selected;
    const activeApplication = selected === null ? null : applications.find(a => String(a.id) === selected);
    const signature = JSON.stringify([selected === null ? applications : activeApplication,
      selected === null ? state.jobs : arr(state.jobs).find(j => String(j.id) === String(activeApplication?.job_id)), window.location.hash]);
    // Async callbacks must redraw with the newest parent state, not their original snapshot.
    if (previous) previous.context = ctx;
    // Polls with identical content must leave focus, IME input and pending controls alone.
    if (sameView && previous.signature === signature) return;
    const viewState = previous || {documents:new Map(), forms:new Map(), histories:new Map(), pending:new Set()};
    viewState.context = ctx;
    viewState.pipelineStates ||= new Map();
    for (const application of applications) {
      const id = String(application.id);
      const status = application.pipeline_view?.status || application.pipeline || 'drafted';
      const at = pipelineTime(application.pipeline_view?.changed_at || application.pipeline_at);
      let saved = viewState.pipelineStates.get(id);
      if (!saved) {
        saved = {persisted:status, at, intent:null, error:'', busy:false, awaiting:false};
        viewState.pipelineStates.set(id, saved);
      } else {
        // A successful write may finish while an older /api/state request is in flight.
        // Without a timestamp, wait until a poll confirms the saved value.
        const older = at !== null && saved.at !== null && (at < saved.at || (at === saved.at && status !== saved.persisted));
        if (older || (saved.awaiting && (at === null || saved.at === null) && status !== saved.persisted)) continue;
        if (saved.awaiting) saved.awaiting = false;
        saved.persisted = status;
        if (at !== null) saved.at = at;
        if (saved.error && status === saved.intent) {
          saved.intent = null;
          saved.requestId = null;
          saved.error = '';
        }
      }
    }
    const previousQuestion = viewState.requestedQuestion;
    const previousVersion = viewState.requestedVersion;
    const expanded = new Set([...host.querySelectorAll('details[data-application-panel]')].filter(n => n.open).map(n => n.dataset.applicationPanel));
    if (previous?.selected != null) viewState.documents.get(previous.selected).openPanels = expanded;
    const documentState = viewState.documents.get(selected) || {};
    if (selected !== null) viewState.documents.set(selected, documentState);
    viewState.selected = selected;
    const openPanels = documentState.openPanels || (sameView ? expanded : new Set());
    const focused = sameView && host.contains(document.activeElement) ? document.activeElement : null;
    const focusKey = focused?.dataset.applicationControl;
    const selection = focused && typeof focused.selectionStart === 'number' ? [focused.selectionStart, focused.selectionEnd] : null;
    if (sameView && selected === null) viewState.listScroll = [...host.querySelectorAll('ul')].find(n => n.className === 'application-list')?.scrollTop || 0;
    const path = a => `/api/applications/${encodeURIComponent(a.id)}`;
    const company = a => arr(state.jobs).find(j => String(j.id) === String(a.job_id)) || a.job_snapshot || a;
    const companyName = a => company(a).company || a.company || '회사 미기록';
    const title = a => company(a).title || a.title || '저장된 지원서';
    const href = a => `#applications?application=${encodeURIComponent(a.id)}`;
    const number = value => Number(value).toLocaleString('ko-KR');
    const unit = limit => limit.unit === 'bytes' ? `바이트(UTF-8${limit.without_spaces ? ', 공백 제외' : ''})` : limit.without_spaces ? '자(공백 제외)' : '자(공백 포함)';
    let writingSummary;

    function control(node, key) {
      node.dataset.applicationControl = key;
      if (viewState.pending.has(key)) { node.disabled = true; node.dataset.applicationPending = 'true'; }
      return node;
    }
    async function runAction(key, node, run) {
      if (viewState.pending.has(key)) return;
      const restoreFocus = document.activeElement === node;
      viewState.pending.add(key);
      try {
        const pending = action(key, node, run);
        for (const current of host.querySelectorAll('[data-application-control]')) {
          if (current.dataset.applicationControl === key) { current.disabled = true; current.dataset.applicationPending = 'true'; }
        }
        await pending;
      }
      finally {
        viewState.pending.delete(key);
        for (const current of host.querySelectorAll('[data-application-control]')) {
          if (current.dataset.applicationControl === key && current.dataset.applicationPending === 'true') {
            current.disabled = current.dataset.applicationUnavailable === 'true';
            delete current.dataset.applicationPending;
          }
        }
        // Disabling the initiating button can move focus to body before run starts.
        if (restoreFocus && document.activeElement === document.body) {
          const current = [...host.querySelectorAll('[data-application-control]')].find(n => n.dataset.applicationControl === key && !n.disabled);
          current?.focus({preventScroll:true});
        }
      }
    }

    function link(label, target, cls = 'application-link text-link') {
      const node = el('a', cls, label); node.href = target; return node;
    }
    function details(label, key, ...children) {
      const node = el('details', 'application-details extra-panel');
      node.dataset.applicationPanel = key; node.open = openPanels.has(key);
      node.append(el('summary', '', label), ...children); return node;
    }
    function markdownDetails(label, key, markdown) {
      const panel = details(label, key); let loaded = false;
      const load = () => { if (panel.open && !loaded) { loaded = true; panel.append(draftMarkdown(markdown)); } };
      panel.addEventListener('toggle', load); load(); return panel;
    }
    async function copyText(value) {
      if (ctx.copyText) {
        const previousFocus = document.activeElement;
        try { await ctx.copyText(value); }
        finally {
          // The parent's textarea fallback removes its focused node after copying.
          if (document.activeElement === document.body && host.contains(previousFocus)) previousFocus.focus({preventScroll:true});
        }
        return;
      }
      if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(value); return; }
      const previousFocus = document.activeElement;
      const area = el('textarea', 'clipboard-fallback'); area.value = value;
      document.body.append(area); area.select();
      let copied;
      try { copied = document.execCommand('copy'); }
      finally { area.remove(); previousFocus?.focus({preventScroll:true}); }
      if (!copied) throw new Error('복사 권한을 확인하거나 본문을 직접 선택해 복사하세요.');
    }
    function copyButton(label, value, key, message) {
      const node = button(label, b => runAction(key, b, async () => {
        // Do not trim, render Markdown, or append metadata to a stored answer.
        await copyText(value); notify(message);
      }), 'button secondary answer-copy-button');
      return control(node, key);
    }
    function generation(a) {
      const label = { queued:'답변 작성 대기', pending:'답변 작성 대기', running:'답변 작성 중', processing:'답변 작성 중', completed:'답변 저장됨', complete:'답변 저장됨', done:'답변 저장됨', succeeded:'답변 저장됨', success:'답변 저장됨', failed:'답변 작성 실패', error:'답변 작성 오류' }[a.status];
      return label || (a.text || arr(a.answers).length ? '답변 저장됨' : `답변 상태 · ${statuses[a.status] || a.status || '미확인'}`);
    }
    function pipeline(a, editable = false) {
      const saved = viewState.pipelineStates.get(String(a.id));
      const status = saved.persisted;
      const current = a.pipeline_view || {};
      // Do not show deadline/waiting details from an older status snapshot.
      const v = (current.status || a.pipeline || 'drafted') === status ? current : {};
      const bar = el('div', 'application-pipeline');
      if (editable) {
        const key = `status-${a.id}`;
        const label = el('label', 'application-pipeline-select', '지원 진행 상태 · 직접 기록');
        const select = control(el('select'), key);
        for (const [key, name] of Object.entries(pipelineLabels)) {
          const option = el('option', '', name); option.value = key; select.append(option);
        }
        if (!Object.hasOwn(pipelineLabels, status)) {
          const option = el('option', '', '상태 미확인'); option.value = status; option.disabled = true; select.append(option);
        }
        select.value = saved.busy ? saved.intent : status;
        const redraw = () => { viewState.signature = null; render(viewState.context); };
        const save = (node, intent) => {
          if (node.disabled || viewState.pending.has(key)) return;
          if (saved.intent !== intent || !saved.requestId) saved.requestId = crypto.randomUUID();
          saved.intent = intent; saved.error = ''; saved.busy = true;
          const pending = runAction(key, node, async () => {
            let result;
            try {
              result = await post(`${path(a)}/status`, {status:intent,request_id:saved.requestId});
            } catch (error) {
              saved.busy = false;
              if (saved.persisted === intent) {
                saved.intent = null; saved.requestId = null;
                redraw();
                return;
              }
              saved.error = text(error?.message || '요청 중 오류가 발생했습니다.');
              redraw();
              // The parent action also reports errors and deliberately catches them.
              throw error;
            }
            const responseTime = pipelineTime(result?.pipeline_at);
            if (responseTime === null || saved.at === null || responseTime >= saved.at) {
              saved.persisted = intent;
              saved.at = responseTime;
              saved.awaiting = true;
            }
            saved.intent = null; saved.requestId = null; saved.error = ''; saved.busy = false;
            redraw();
            notify(`지원 진행 상태를 ‘${pipelineLabels[intent]}’(으)로 기록했어요.`);
          });
          redraw();
          return pending;
        };
        select.addEventListener('change', () => save(select, select.value));
        label.append(select); bar.append(label);
        if (saved.error && saved.intent) {
          const message = el('p', 'inline-error', `‘${pipelineLabels[saved.intent] || saved.intent}’ 상태를 저장하지 못했어요. 저장된 상태로 되돌렸습니다. ${saved.error}`);
          message.setAttribute('role', 'alert');
          const retry = control(button('상태 저장 다시 시도', b => save(b, saved.intent), 'button secondary small'), key);
          bar.append(message, retry);
        }
      } else bar.append(el('span', 'application-pipeline-status', `지원 진행 · ${pipelineLabels[status] || '상태 미확인'}`));
      if (v.urgent) bar.append(el('span', 'application-deadline pill warn', v.days_left === 0 ? '오늘 마감' : `마감까지 ${v.days_left}일`));
      if (v.deadline_passed) bar.append(el('span', 'application-deadline pill warn', '마감이 지났어요'));
      if (v.days_waiting != null && !v.final) bar.append(el('span', 'help', `지원 후 ${v.days_waiting}일째`));
      if (editable && v.follow_up_due) bar.append(el('p', 'help', '진행 상황 문의 초안이 필요하면 Codex에 요청하세요.'));
      return bar;
    }

    function answers(a) {
      const checks = arr(a.answer_checks);
      const structured = arr(a.answers);
      if (structured.length) return structured.map(answer => ({
        ...checks.find(c => String(c.number) === String(answer.number)),
        number:answer.number, question:answer.question, body:text(answer.text)
      }));
      // Match the legacy forms.answer_sections contract, including its pure-body cleanup.
      const sections = []; let current = null, fence = null;
      for (const rawLine of text(a.text).match(/[^\r\n]*(?:\r\n|\r|\n|$)/g) || []) {
        const line = rawLine.replace(/[\r\n]+$/, '');
        const marker = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
        if (fence) {
          if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].replace(/[ \t]/g, '')) fence = null;
          if (current) current.lines.push(rawLine);
          continue;
        }
        if (marker && (marker[1][0] === '~' || !marker[2].includes('`'))) {
          fence = marker[1];
          if (current) current.lines.push(rawLine);
          continue;
        }
        const heading = line.match(/^ {0,3}(#{1,6})[ \t]+(.+)$/);
        const title = heading ? heading[2].trim() : '';
        const match = title.match(/^(?:문항|질문|Q)\s*(\d+)/i);
        if (heading && (match || !current || heading[1].length <= current.level)) {
          current = match ? { number:Number(match[1]), question:title, level:heading[1].length, lines:[] } : null;
          if (current) sections.push(current);
        } else if (current) current.lines.push(rawLine);
      }
      const legacy = sections.map(s => ({...checks.find(c => String(c.number) === String(s.number)),
        number:s.number, question:s.question, body:s.lines.join('').replace(/\*\*([^*]+)\*\*/g, '$1')
          .replace(/^[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/gu, '')}));
      return legacy.length ? legacy : checks.map(c => ({...c, question:c.title, body:''}));
    }
    function withoutSpaces(body) {
      return body.replace(/[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/gu, '');
    }
    function questions(a) {
      const saved = answers(a);
      const missing = [...arr(a.missing_questions), ...arr(a.writing_quality?.missing_questions)];
      const items = [...saved];
      for (const item of missing) if (!items.some(q => String(q.number) === String(item.number))) {
        items.push({...item, question:item.question || item.title, body:'', missing:true});
      }
      return items.sort((x,y) => Number(x.number) - Number(y.number));
    }
    function progress(a) {
      const items = questions(a), saved = items.filter(q => q.body.trim()).length;
      return items.length ? `${items.length}문항 중 ${saved}문항 저장` : '문항 정보 미기록';
    }
    function measured(body) {
      // Python forms.count counts Unicode code points and removes Python's whitespace set.
      return {with_spaces:[...body].length, without_spaces:[...withoutSpaces(body)].length, bytes_utf8:new TextEncoder().encode(body).length};
    }
    function lengthState(answer) {
      const counts = measured(answer.body);
      const upper = Number.isFinite(answer.limit?.value) && answer.limit.value >= 0 ? answer.limit.value : null;
      const minimum = Number.isFinite(answer.limit?.minimum) && answer.limit.minimum >= 0 ? answer.limit.minimum : null;
      const unknownUnit = Boolean(answer.limit && !['chars','bytes'].includes(answer.limit.unit));
      const ambiguous = answer.limit?.ambiguous === true || unknownUnit || (upper !== null && minimum !== null && minimum > upper);
      const limit = upper !== null || minimum !== null || ambiguous ? answer.limit : null;
      let used = unknownUnit ? null : limit?.without_spaces ? counts.without_spaces : counts.with_spaces;
      if (limit?.unit === 'bytes') used = limit.without_spaces ? new TextEncoder().encode(withoutSpaces(answer.body)).length : counts.bytes_utf8;
      const state = ambiguous ? 'ambiguous' : upper !== null && used > upper ? 'over' : minimum !== null && used < minimum ? 'below_min' : limit ? 'ok' : 'no_limit';
      return {counts, limit, upper, minimum, used, state, unknownUnit};
    }
    function lengthLabel(count) {
      if (count.state !== 'ambiguous') return {over:'제한 초과', below_min:'최소 분량 미달', ok:count.minimum !== null ? '조건 충족' : '제한 안'}[count.state];
      const issues = arr(count.limit.issues).filter(issue => typeof issue === 'string' && issue.trim());
      return `${count.unknownUnit ? '분량 단위 확인 필요' : '조건 확인 필요'}${issues.length ? `: ${issues.join(' · ')}` : ''}`;
    }
    function lengthLine(count) {
      if (!count.limit) return `${number(count.counts.with_spaces)}자(공백 포함) · 제한 미기록`;
      if (count.unknownUnit) return lengthLabel(count);
      const suffix = unit(count.limit);
      const amount = count.minimum !== null && count.upper !== null ? `${number(count.used)} / 최소 ${number(count.minimum)}~최대 ${number(count.upper)}${suffix}` :
        count.minimum !== null ? `${number(count.used)}${suffix} · 최소 ${number(count.minimum)}${suffix}` :
        count.upper !== null ? `${number(count.used)} / ${number(count.upper)}${suffix}` : `${number(count.used)}${suffix}`;
      return `${amount} · ${lengthLabel(count)}`;
    }
    function questionTitle(answer) {
      return text(answer.question || answer.title).replace(/^(?:문항|질문|Q)\s*\d+\s*[.·:：-]?\s*/i, '') || '답변';
    }
    function renderAnswer(a, answer, index) {
      const key = `${a.id}-${answer.number}`;
      const count = lengthState(answer);
      const section = el('section', `answer-item application-answer answer-state-${count.state}`);
      section.id = `answer-${encodeURIComponent(a.id)}-${index + 1}`; section.tabIndex = -1;
      const heading = el('h3', 'answer-title', `문항 ${answer.number} · ${questionTitle(answer)}`);
      const body = el('p', 'answer-body application-answer-body draft-text', answer.body);
      const meta = el('div', 'answer-meta'); meta.append(el('p', 'answer-count', lengthLine(count)));
      const fullCounts = count.counts;
      const countDetails = details(count.unknownUnit ? '분량 조건 상세' : '글자 수 상세', `count-${key}`, el('p', 'help', count.unknownUnit ? lengthLabel(count) : `공백 포함 ${number(fullCounts.with_spaces)}자 · 공백 제외 ${number(fullCounts.without_spaces)}자 · UTF-8 ${number(fullCounts.bytes_utf8)}바이트`));
      countDetails.classList.add('answer-count-details');
      if (a.fitted?.[String(answer.number)]?.cut_first) countDetails.append(el('p', 'help', `더 줄여야 하면 먼저 뺄 문장: “${a.fitted[String(answer.number)].cut_first}”`));
      meta.append(countDetails);
      const controls = el('div', 'answer-actions application-toolbar');
      const copy = copyButton('답변 본문 복사', answer.body, `copy-${key}`, `문항 ${answer.number} 답변 본문을 복사했어요.`);
      copy.dataset.applicationUnavailable = String(!answer.body);
      copy.disabled = !answer.body || copy.disabled; controls.append(copy);
      const prompt = ['$career-room', `지원서 ID: ${text(a.id)}`, `회사: ${text(companyName(a))}`, `직무: ${text(title(a))}`, `수정할 문항: ${answer.number}. ${questionTitle(answer)}`, '', '수정 요청: [원하는 수정 내용과 이유를 적어 주세요.]', '', '이 지원서의 최신 저장본을 확인하고 지정한 문항만 수정해 주세요. 다른 문항의 본문은 그대로 보존해 주세요. 기존 근거를 사용하고 없는 경험·성과는 만들지 마세요. 수정된 문항을 검토·저장하고 저장된 최종 본문만 코드 블록으로 보여 주세요. 기존 버전과 실제 제출본·보관 기록은 변경하지 마세요.'].join('\n');
      controls.append(copyButton('이 문항 수정 요청 복사', prompt, `modify-${key}`, `문항 ${answer.number} 수정 요청문을 복사했어요. Codex에 붙여 넣고 수정 내용을 적어 주세요.`));
      const top = el('div', 'application-answer-heading');
      top.append(heading, controls);
      section.append(top, meta);
      if (answer.body) section.append(body);
      else section.append(el('p', 'help', '아직 작성 전이에요. 이 문항은 나중에 Codex에서 이어 쓸 수 있어요.'));
      return section;
    }

    function reviewData(a) {
      const review = a.review || {};
      const checks = review.checklist && typeof review.checklist === 'object' && !Array.isArray(review.checklist) ? Object.entries(review.checklist) : [];
      const fail = checks.filter(([,c]) => c?.status === 'fail').length;
      const check = checks.filter(([,c]) => c?.status === 'check').length;
      const unknown = checks.filter(([,c]) => !['pass','fail','check'].includes(c?.status)).length;
      const summary = !a.review ? '미검토' : !checks.length ? '검토 기록 없음' :
        [fail ? `고칠 곳 ${fail}개` : '', check ? `직접 확인 ${check}개` : '', unknown ? `미검토 ${unknown}개` : ''].filter(Boolean).join(' · ') || '기록된 항목 모두 통과';
      return {review, checks, summary:review.error ? '검토 미완료' : summary};
    }
    function readerStatus(a) {
      return !a.reader_review ? 'unreviewed' : Object.hasOwn(readerLabels, a.reader_review.status) ? a.reader_review.status : 'incomplete';
    }
    function writingStatus(a, quality = a.writing_quality || {}) {
      const reader = Object.hasOwn(readerLabels, quality.reader_status) ? quality.reader_status : readerStatus(a);
      const missing = [...new Set(arr(quality.missing_questions ?? a.missing_questions).map(q => q?.number)
        .filter(n => Number.isInteger(n) && n > 0))].sort((a,b) => a-b);
      const ready = !missing.length && quality.ready_to_use === true && quality.status === 'ready' && reader === 'reviewed';
      const answered = arr(quality.questions);
      const contentStatus = quality.answered_status || (missing.length && answered.length && answered.every(q => q.status === 'ready') ? 'ready' : quality.status);
      const preparedAnswers = contentStatus === 'ready' && reader === 'reviewed';
      const count = new Set(arr(a.answers).map(q => q?.number).filter(n => Number.isInteger(n) && n > 0)).size;
      const scope = missing.length && count ? `작성한 ${count}문항의 ` : '';
      const next = ready ? '두 검토 완료' : missing.length ? (preparedAnswers ? '나머지 문항 작성 필요' : '확인·검토 필요 · 나머지 문항 작성 필요') : '확인·검토 필요';
      return `${missing.length ? '미작성 · ' + missing.join('·') + '번 / ' : ''}${scope}내용·근거 검토 · ${writingLabels[contentStatus] || '미검토'} / 독자 관점 AI 검토 · ${readerLabels[reader]} / 사용 준비 · ${next}`;
    }
    function reviewWarnings(a, items) {
      const {review, checks, summary} = reviewData(a);
      const reader = a.reader_review || {}; const status = readerStatus(a);
      const box = el('section', 'application-warnings'); box.setAttribute('aria-label', '제출 전 확인');
      if (a.review || !a.writing_quality) {
        const label = a.writing_quality ? '이전 방식의 제출 점검' : '제출 전 점검';
        box.append(el('p', 'application-review-status', `${label} · ${summary}`));
      }
      writingSummary = el('p', 'application-review-status application-writing-status', writingStatus(a));
      box.append(writingSummary);
      const warnings = [];
      if (review.error) warnings.push(`검토를 끝내지 못했어요: ${text(review.error)}`);
      for (const [id,c] of checks) if (c?.status === 'fail' || c?.status === 'check') {
        warnings.push(`${review.labels?.[id] || '검토 항목'} · ${c.status === 'fail' ? '수정 필요' : '직접 확인'}${c.note ? `: ${text(c.note)}` : ''}`);
      }
      for (const answer of items) {
        const count = lengthState(answer);
        if (count.state === 'over') warnings.push(`문항 ${answer.number} · 분량 제한을 초과했어요.`);
        if (count.state === 'below_min') warnings.push(`문항 ${answer.number} · 최소 분량에 미달했어요.`);
        if (count.state === 'ambiguous') warnings.push(`문항 ${answer.number} · ${lengthLabel(count)}`);
      }
      if (status === 'stale') warnings.push('답변이나 검토 조건이 바뀌었어요. 현재 답변을 Codex에서 다시 검토하세요.');
      if (status === 'incomplete') warnings.push('독자 관점 검토가 미완료여서 남은 확인사항이 모두 표시되지 않을 수 있어요.');
      if (status === 'needs_confirmation' && !arr(reader.issues).length) warnings.push('독자 관점 검토에 추가 확인이 필요해요. Codex에서 확인하세요.');
      for (const issue of arr(reader.issues)) warnings.push(`문항 ${text(issue.number)} · ${status === 'stale' ? '이전 검토 · 재확인 필요: ' : ''}${text(issue.reason || issue.suggestion || '이해하기 어려운 부분을 확인하세요.')}`);
      if (arr(review.stretches).length) warnings.push(`면접에서 설명하기 어려울 수 있는 문장 ${review.stretches.length}곳이 있어요. 검토 상세에서 확인하세요.`);
      if (warnings.length) { const list = el('ul', 'application-warning-list'); warnings.forEach(w => list.append(el('li', '', w))); box.append(list); }
      return box;
    }
    function fullReviews(a) {
      const {review, checks, summary} = reviewData(a);
      const panel = details('검토 상세', 'reviews');
      if (a.review || !a.writing_quality) {
        panel.append(el('h3', '', a.writing_quality ? '이전 방식의 제출 점검' : '제출 전 점검'), el('p', '', summary));
      }
      if (review.at) panel.append(el('p', 'help', formatDate(review.at)));
      if (review.error) panel.append(el('p', 'inline-error', review.error));
      const list = el('ul', 'application-review-checks');
      for (const [id,c] of checks) list.append(el('li', '', `${review.labels?.[id] || id} · ${{pass:'통과',fail:'수정 필요',check:'직접 확인'}[c?.status] || '미검토'}${c?.note ? ` · ${text(c.note)}` : ''}`));
      panel.append(list);
      for (const x of arr(review.stretches)) panel.append(el('blockquote', '', x.quote), el('p', '', x.why), el('p', '', `완화안 · ${text(x.suggestion)}`));
      if (arr(review.stretches).length) panel.append(el('p', 'help', '그대로 둘지, 완화하거나 뺄지는 직접 정해 주세요.'));
      for (const x of arr(review.applied)) panel.append(el('p', 'application-edit-old', x.find), el('p', 'application-edit-new', x.replace), el('p', 'help', x.reason));
      const reader = a.reader_review || {};
      const mode = value => ({independent:'독립 문맥 검토',self:'자체 검토'}[value] || '방식 미기록');
      const rounds = value => `${Number.isInteger(value) && value >= 0 && value <= 2 ? value : '미확인'} / 2회`;
      panel.append(el('h3', '', `독자 관점 AI 검토 · ${readerLabels[readerStatus(a)]}`), el('p', 'help', `${mode(reader.mode)} · 답변만 읽어도 이해되는지 살핀 AI 기록입니다. 채용 평가·사실 검증이나 합격 보장이 아닙니다.`));
      if (reader.mode === 'independent') panel.append(el('p', 'help', '문항·직무·분량·본문만 읽은 것으로 기록했습니다. 독립 여부는 실행자의 보고입니다.'));
      if (reader.mode === 'self') panel.append(el('p', 'help', '작성한 AI가 다시 살핀 자체 검토입니다. 독립 문맥 검토는 수행하지 않았습니다.'));
      if (readerStatus(a) === 'unreviewed') panel.append(el('p', 'help', '저장된 독자 관점 검토가 없습니다.'));
      if (reader.rounds != null) panel.append(el('p', 'help', `검토 회차 · ${rounds(reader.rounds)}`));
      for (const q of arr(reader.questions)) panel.append(el('p', '', `문항 ${text(q.number)} · ${readerLabels[q.status] || '검토 미완료'} · ${mode(q.mode)} · ${rounds(q.rounds)}`));
      const category = value => ({unexplained_project:'프로젝트 설명',internal_term:'내부 용어',unclear_role:'본인 역할',vague_action:'행동 설명',unclear_result:'결과 설명',logic_gap:'설명 연결',missing_context:'배경 설명'}[value] || '이해 확인');
      for (const issue of arr(reader.issues)) {
        panel.append(el('h4', '', `문항 ${text(issue.number)} · ${category(issue.category)}`));
        if (issue.quote) panel.append(el('blockquote', '', issue.quote));
        if (issue.reason) panel.append(el('p', '', `이유 · ${text(issue.reason)}`));
        if (issue.suggestion) panel.append(el('p', '', `제안 · ${text(issue.suggestion)}`));
      }
      return panel;
    }

    function writingDetails(a) {
      const panel = details('경험 선택 이유 · 원문 근거 · 확인할 내용', 'writing-quality',
        el('p', 'help', '문항별로 왜 이 경험을 썼는지, 어떤 원문이 뒷받침하는지 확인하세요. 인용 일치 검사와 AI의 의미 판단이며 사실 진위·합격 효과의 검증은 아닙니다.'));
      const content = el('div', 'writing-quality-detail'); panel.append(content);
      const auditSignature = JSON.stringify([a.revision, a.text, a.answers, a.writing_quality, a.updated_at]);
      if (documentState.audit?.signature !== auditSignature) documentState.audit = {signature:auditSignature};
      const audit = documentState.audit;
      const draw = data => {
        const quality = data.writing_quality || {};
        if (writingSummary && documentState.audit === audit) writingSummary.textContent = writingStatus(a, quality);
        content.replaceChildren(el('p', 'application-review-status application-writing-status', writingStatus(a, quality)));
        if (quality.status === 'stale') content.append(el('p', 'help', '재검토가 필요한 문항의 이전 상세 기록은 표시하지 않아요. Codex에서 현재 자료로 다시 점검하세요.'));
        const rows = data.writing_quality_by_question || {};
        if (!Object.keys(rows).length) content.append(el('p', 'help', '현재 표시할 점검 상세가 없어요. Codex에 내용·근거 점검을 요청하세요.'));
        for (const [number, entry] of Object.entries(rows)) {
          if (!documentState.all && String(number) !== documentState.question) continue;
          const section = el('section', 'writing-quality-question');
          section.append(el('h4', '', `문항 ${number} · ${writingLabels[entry.status] || writingLabels[quality.status] || '미검토'}`));
          content.append(section);
          if (entry.status === 'stale') {
            section.append(el('p', 'help', '이 문항은 현재 자료로 다시 점검하면 상세가 표시돼요.'));
            continue;
          }
          const checks = arr(entry.quality_checks);
          if (checks.length) {
            section.append(el('h5', '', '작성 품질 점검'), el('p', 'help', '문체 권고는 선택해 반영할 수 있어요. 사실·근거 확인과 요구사항 보완은 별도로 확인하세요.'));
            const list = el('ul', 'application-review-checks writing-quality-checks');
            for (const check of checks) {
              const criterion = Object.hasOwn(qualityCriteria, check.criterion) ? qualityCriteria[check.criterion] : {label:'기타 점검', kind:'unknown'};
              const kind = {fact:'사실·근거', required:'문항 요구사항', style:'문체·구성', unknown:'검토 항목'}[criterion.kind];
              const revise = {fact:'사실·근거 확인 필요', required:'요구사항 보완 필요', style:'다듬기 권고', unknown:'확인 필요'}[criterion.kind];
              const status = {pass:'점검 통과', revise, not_applicable:'해당 없음'}[check.status] || '미검토';
              const finding = el('li', `writing-quality-check ${check.status === 'revise' && ['fact','required'].includes(criterion.kind) ? 'inline-error' : 'help'}`);
              const disclosure = el('details', 'writing-quality-check-details');
              disclosure.append(el('summary', '', `${criterion.label} · ${status}`), el('p', 'help', kind));
              if (check.quote) disclosure.append(el('blockquote', '', text(check.quote)));
              if (check.reason) disclosure.append(el('p', '', `이유 · ${text(check.reason)}`));
              finding.append(disclosure);
              if (check.status === 'revise' && check.reason) {
                const preview = [...text(check.reason).replace(/\s+/gu, ' ').trim()];
                finding.append(el('p', 'help writing-quality-check-preview', `이유 · ${preview.slice(0, 80).join('')}${preview.length > 80 ? '…' : ''}`));
              }
              list.append(finding);
            }
            section.append(list);
          }
          if (arr(entry.gaps).length) {
            section.append(el('h5', '', '필수 확인 정보'), el('p', 'help', '사용 준비를 마치기 전에 확인해야 하는 정보예요.'));
            for (const gap of arr(entry.gaps)) section.append(el('p', 'inline-error writing-quality-gap', `필수 확인 · ${text(gap)}`));
          }
          if (arr(entry.context_notes).length) {
            section.append(el('h5', '', '참고 사항'), el('p', 'help', '아래 내용은 필수 확인 정보가 아니에요.'));
            for (const note of arr(entry.context_notes)) section.append(el('p', 'help writing-quality-context-note', text(note)));
          }
          for (const episode of arr(entry.episodes)) section.append(el('p', '', `선택한 사례 · ${text(episode.episode)}`), el('p', 'help', `선택 이유 · ${text(episode.reason)}`));
          for (const claim of arr(entry.claims)) {
            section.append(el('blockquote', '', text(claim.quote)), el('p', 'help', `${{supported:'근거 연결',partial:'일부만 뒷받침',unsupported:'근거 부족',needs_confirmation:'확인 필요'}[claim.support] || '미검토'} · ${text(claim.reason)}`));
            for (const ref of arr(claim.refs)) {
              section.append(el('p', 'help', `원문 · ${text(ref.quote)} (${text(ref.evidence_id)})`));
              if (ctx.openEvidence) section.append(control(button('원문 근거 읽기', b => runAction(`evidence-${a.id}-${ref.evidence_id}`, b,
                () => ctx.openEvidence({application:a, question:number, ref})), 'button secondary'), `evidence-${a.id}-${ref.evidence_id}`));
            }
          }
          for (const issue of arr(entry.issues)) section.append(el('p', issue.severity === 'style' ? 'help' : 'inline-error', `${{style:'문체 권고',fact:'사실·근거 확인',required:'요구사항 보완'}[issue.severity] || '추가 확인'} · ${text(issue.reason)}`));
        }
      };
      audit.draw = draw;
      if (audit.data) draw(audit.data);
      const load = async () => {
        if (!panel.open || audit.loading || audit.data) return;
        audit.loading = true; content.replaceChildren(el('p', 'help', '저장된 점검 내용을 불러오고 있어요.'));
        try {
          const data = ctx.get ? await ctx.get(`${path(a)}/writing-quality`) : a;
          audit.data = data;
          if (documentState.audit === audit) audit.draw(data);
        } catch (error) {
          content.replaceChildren(el('p', 'inline-error', `점검 기록을 불러오지 못했어요. 접었다 다시 열면 재시도해요: ${text(error.message)}`));
        } finally { audit.loading = false; }
      };
      panel.addEventListener('toggle', load);
      return panel;
    }

    function storedDocument(a, label, markdown, at, key) {
      const panel = markdownDetails(`${label}${at ? ` · ${formatDate(at)}` : ''}`, key, markdown);
      panel.append(copyButton(`${label} 복사`, markdown, `copy-${key}-${a.id}`, `${label}를 복사했어요.`)); return panel;
    }
    function downloadButton(a) {
      return control(button('Markdown 다운로드', b => runAction(`download-${a.id}`, b, async () => {
        const response = await fetch(`${path(a)}/download`, {credentials:'same-origin'});
        if (!response.ok) throw new Error(`다운로드 실패 (HTTP ${response.status})`);
        const url = URL.createObjectURL(await response.blob()); const anchor = el('a');
        anchor.href = url; anchor.download = `application-${text(a.id).replace(/[^a-zA-Z0-9_-]/g, '_')}.md`;
        document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      }), 'button secondary application-download'), `download-${a.id}`);
    }
    function submitted(a) {
      return Boolean(a.latest_submitted_version_id || arr(a.versions).some(v => v.kind === 'submitted'));
    }
    function versionBadge(a) {
      return el('span', `application-version-badge${submitted(a) ? ' is-submitted' : ''}`, submitted(a) ? '제출본 보관됨' : '현재 초안');
    }
    function codexPrompt(a, interview = false) {
      return ['$career-room', `지원서 ID: ${text(a.id)}`, `회사: ${text(companyName(a))}`, `직무: ${text(title(a))}`, '',
        interview ? '실제 제출본이 있으면 그 본문을 기준으로 면접 질문과 답변 준비를 도와주세요. 초안이 기준이면 초안임을 구분해 주세요.' : '최신 저장본을 확인하고 아래 요청에 해당하는 문항만 수정해 주세요. 다른 문항과 기존 제출본·보관 기록은 보존해 주세요.',
        interview ? '등록된 근거만 사용하고, 직접 확인해야 할 내용은 구분해 주세요.' : '수정 요청: [문항 번호와 원하는 수정 내용·이유를 적어 주세요.]',
        '없는 경험·성과는 만들지 말고 결과를 검토·저장해 주세요.'].join('\n');
    }
    function goTo(node) {
      node.scrollIntoView({block:'start'}); node.focus({preventScroll:true});
    }
    function registration(a) {
      if (!viewState.forms.has(String(a.id))) viewState.forms.set(String(a.id), submittedVersion(a));
      return viewState.forms.get(String(a.id));
    }
    function navigateVersion(a, version, context = ctx) {
      const params = new URLSearchParams(window.location.hash.split('?')[1] || '');
      params.delete('application');
      if (!params.has('question') && documentState.question) params.set('question', documentState.question);
      if (version === 'current') params.delete('version');
      else params.set('version', version);
      const query = params.toString();
      const target = `${href(a)}${query ? '&' + query : ''}`;
      if (window.location.hash !== target) window.location.hash = target;
      viewState.signature = null; render(context);
    }
    function versionHistory(a) {
      const id = String(a.id);
      // Submission and draft writes change these markers; status updates do not.
      const inlineSource = JSON.stringify(a.versions);
      const source = JSON.stringify([a.versions, a.latest_submitted_version_id, a.current_version_id, a.revision, a.preserved_draft_version_id]);
      let history = viewState.histories.get(id);
      if (history) {
        history.application = a; history.context = ctx;
        if (history.source !== source) {
          history.source = source; history.loaded = false; history.listGeneration++;
          if (history.inlineSource !== inlineSource) history.versions = arr(a.versions);
          history.inlineSource = inlineSource; history.draw();
        } else if (history.selected === 'current') history.draw();
        history.syncRoute();
        return history.panel;
      }
      const panel = details('버전 보기 · 현재 초안 · 제출본 · 이전 버전', 'versions');
      const body = el('div', 'application-version-layout');
      panel.append(el('p', 'help', '제출본은 실제 제출한 내용을 직접 등록한 기록입니다. 초안 수정이나 지원 상태 변경으로 바뀌지 않아요.'), body);
      history = {panel, application:a, context:ctx, versions:arr(a.versions), source, inlineSource, listGeneration:0, selected:'current', cache:new Map(), reads:new Map(), errors:new Map()};
      viewState.histories.set(id, history);
      const draw = () => {
        if (!panel.open) return;
        const focusKey = panel.contains(document.activeElement) ? document.activeElement?.dataset.applicationControl : null;
        const current = history.application;
        const nav = el('nav', 'application-version-nav'); nav.setAttribute('aria-label', '지원서 버전');
        const content = el('section', 'application-version-content'); content.tabIndex = -1; content.dataset.applicationControl = `version-content-${id}`;
        const rows = [{id:'current',kind:'current'}, ...history.versions];
        if (!rows.some(row => String(row.id) === history.selected)) rows.push(history.cache.get(history.selected) || {id:history.selected,kind:'unknown'});
        for (const row of rows) {
          const label = row.kind === 'current' ? '현재 초안' : row.kind === 'unknown' ? '선택한 보관 버전' : `${row.kind === 'submitted' ? '제출본' : '이전 초안'}${row.version_number != null ? ` ${row.version_number}` : ''}`;
          const pick = control(button(label, async () => {
            navigateVersion(history.application, String(row.id), history.context);
            history.errors.delete(String(row.id)); draw();
            if (row.kind !== 'current') contentFocus();
            await read(String(row.id));
          }, 'button secondary application-version-option'), `version-${id}-${row.id}`);
          pick.setAttribute('aria-current', String(history.selected === String(row.id)));
          if (row.confirmed_at || row.captured_at) pick.append(el('span', 'help', formatDate(row.confirmed_at || row.captured_at)));
          nav.append(pick);
        }
        const selected = rows.find(row => String(row.id) === history.selected);
        if (!selected) content.append(el('p', 'help', '선택한 버전을 찾을 수 없어요. 현재 초안이나 다른 버전을 선택하세요.'));
        else {
          const version = history.cache.get(history.selected) || selected;
          content.append(el('h3', '', selected.kind === 'current' ? '현재 초안' : version.kind === 'submitted' ? '제출본 · 변경되지 않는 보관본' : version.kind === 'unknown' ? '선택한 보관 버전' : '이전 초안 · 보관본'));
          if (selected.kind === 'current') content.append(draftMarkdown(current.text || ''), el('p', 'help', '답변 수정은 Codex에서 이어가세요.'));
          else if (history.reads.has(history.selected)) content.append(el('p', 'help', '보관한 본문을 불러오고 있어요.'));
          else if (history.errors.has(history.selected)) {
            content.append(el('p', 'inline-error', history.errors.get(history.selected)), button('보관본 다시 불러오기', () => read(history.selected), 'button secondary'));
          }
          else if (typeof version.markdown === 'string') {
            content.append(draftMarkdown(version.markdown), copyButton('보관본 원문 복사', version.markdown, `copy-version-${id}-${version.id}`, '보관한 원문을 복사했어요.'));
            for (const answer of arr(version.answers)) content.append(el('h4', '', `문항 ${text(answer.number)} · ${text(answer.question)}`),
              copyButton(`문항 ${text(answer.number)} 본문 복사`, text(answer.text), `copy-version-${id}-${version.id}-${answer.number}`, '보관한 문항 본문을 복사했어요.'));
            content.append(control(button('보관본 Markdown 다운로드', b => runAction(`download-version-${id}-${version.id}`, b, async () => {
              const url = URL.createObjectURL(new Blob([version.markdown], {type:'text/markdown;charset=utf-8'}));
              const anchor = el('a'); anchor.href = url; anchor.download = `application-version-${text(version.id).replace(/[^a-zA-Z0-9_-]/g, '_')}.md`;
              document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
            }), 'button secondary'), `download-version-${id}-${version.id}`));
          } else content.append(el('p', 'help', history.context.readVersion ? '이 버전을 다시 선택해 본문을 불러오세요.' : '이 화면에 보관본 원문 조회가 연결되지 않았어요. Codex에서 버전 ID로 확인하세요.'), el('p', 'help', `버전 ID · ${text(selected.id)}`));
        }
        if (history.listError) nav.append(el('p', 'inline-error', history.listError));
        if (!history.versions.length) nav.append(el('p', 'help', history.loaded ? '보관된 이전 버전이 없어요.' : history.context.listVersions ? '버전 목록은 펼칠 때 불러와요.' : '이 화면에 이전 버전 조회가 연결되지 않았어요. Codex에서 보관 이력을 확인하세요.'));
        const register = button('새 제출본 등록', () => {
          const form = registration(current); form.open = true; panel.open = true;
          const management = [...host.querySelectorAll('details[data-application-panel]')].find(node => node.dataset.applicationPanel === 'management');
          if (management) management.open = true;
          goTo(form);
        }, 'button secondary');
        nav.append(register); body.replaceChildren(nav, content);
        if (focusKey) [...panel.querySelectorAll('[data-application-control]')].find(node => node.dataset.applicationControl === focusKey)?.focus({preventScroll:true});
      };
      const contentFocus = () => goTo(body.children[1]);
      const read = key => {
        if (key === 'current' || typeof history.versions.find(row => String(row.id) === key)?.markdown === 'string' || history.cache.has(key) || !history.context.readVersion) return Promise.resolve();
        if (history.reads.has(key)) return history.reads.get(key);
        history.errors.delete(key);
        const task = Promise.resolve().then(() => history.context.readVersion(history.application, key)).then(version => {
          if (!version || (version.id != null && String(version.id) !== key) ||
              (version.application_id != null && String(version.application_id) !== id)) throw new Error('선택한 지원서·버전과 다른 응답이에요.');
          history.cache.set(key, version);
        }).catch(e => { history.errors.set(key, `본문을 불러오지 못했어요. 다시 선택해 재시도하세요: ${text(e.message)}`); })
          .finally(() => { history.reads.delete(key); if (history.selected === key) draw(); });
        history.reads.set(key, task); draw(); return task;
      };
      history.draw = draw;
      history.load = () => {
        if (history.listPromise) {
          const generation = history.loadingGeneration;
          return history.listPromise.then(() => generation !== history.listGeneration ? history.load() : undefined);
        }
        if (history.loaded || !history.context.listVersions) return Promise.resolve();
        const generation = history.listGeneration; history.loadingGeneration = generation;
        history.listPromise = Promise.resolve().then(() => history.context.listVersions(history.application)).then(data => {
          if (generation !== history.listGeneration) return;
          history.versions = arr(data?.versions || data); history.loaded = true; history.listError = '';
        }).catch(e => { if (generation === history.listGeneration) history.listError = `버전 목록을 불러오지 못했어요. 다시 펼쳐 재시도하세요: ${text(e.message)}`; })
          .finally(() => { history.listPromise = null; draw(); });
        return history.listPromise;
      };
      history.syncRoute = () => {
        const params = new URLSearchParams(window.location.hash.split('?')[1] || '');
        const key = params.get('version') || 'current';
        const changed = history.routeVersion !== key;
        history.routeVersion = key; history.selected = key;
        if (key !== 'current') {
          panel.open = true;
          if (changed) history.errors.delete(key);
          history.load();
          if (changed || !history.errors.has(key)) read(key);
        }
        draw();
      };
      panel.addEventListener('toggle', async () => {
        draw(); if (!panel.open) return;
        await history.load(); await read(history.selected);
      });
      history.syncRoute(); return panel;
    }
    function management(a) {
      const panel = details('지원서 관리 · ID · 제출본', 'management', el('p', 'help', `지원서 ID · ${text(a.id)}`));
      if (a.revision != null) panel.append(el('p', 'help', `현재 수정 번호 · ${text(a.revision)}`));
      panel.append(pipeline(a, true), registration(a));
      const controls = el('div', 'application-actions button-row');
      controls.append(downloadButton(a));
      controls.append(control(button(a.hidden ? '되돌리기' : '숨기기', b => runAction(`hide-app-${a.id}`, b, async () => {
        await post(`${path(a)}/${a.hidden ? 'restore' : 'hide'}`);
        notify(a.hidden ? '다시 목록에 보이게 했어요.' : '지원서를 숨겼어요. 설정의 ‘숨긴 공고·지원서’에서 되돌릴 수 있어요.');
      }), 'button secondary'), `hide-app-${a.id}`), link('숨긴 지원서 되돌리기 · 설정', '#settings'));
      panel.append(controls); return panel;
    }
    function documentView(a) {
      const article = el('article', `application-document${isVersionView ? ' is-version-view' : ''}`); article.id = `application-${text(a.id)}`;
      article.append(link('← 지원서 목록', '#applications', 'application-back text-link'));
      const heading = el('h2', 'application-title', `${companyName(a)} · ${title(a)}`); heading.tabIndex = -1;
      const header = el('header', 'application-document-header');
      const identity = el('div', 'application-document-identity'); identity.append(heading, isVersionView ? el('span', 'application-version-badge', '보관 버전') : versionBadge(a));
      header.append(identity);
      if (!isVersionView) header.append(downloadButton(a));
      article.append(header);
      const status = el('div', 'application-document-status');
      status.hidden = isVersionView;
      status.append(el('p', 'application-generation-status', generation(a)), el('p', 'application-answer-progress', progress(a)), pipeline(a));
      article.append(status);
      if (a.error) article.append(el('p', 'inline-error', a.error));
      const items = questions(a);
      const layout = el('div', `application-reading-layout${items.length ? '' : ' without-questions'}`);
      layout.hidden = isVersionView;
      const content = el('div', 'application-reading-content');
      const nav = el('nav', 'answer-jump application-question-nav'); nav.setAttribute('aria-label', '문항 바로가기');
      const requestedQuestion = query.get('question');
      if (requestedQuestion && (!sameView || previousQuestion !== requestedQuestion)) documentState.question = requestedQuestion;
      documentState.question ||= String(items[0]?.number || '');
      const selectQuestion = item => {
        documentState.question = String(item.number); documentState.all = false;
        window.location.hash = `${href(a)}&question=${encodeURIComponent(item.number)}`;
        viewState.signature = null; render(ctx);
        const target = [...host.querySelectorAll('[data-application-control]')].find(n => n.dataset.applicationControl === `question-body-${a.id}-${item.number}`);
        if (target) goTo(target);
      };
      items.forEach((item, i) => {
        const jump = control(button(`${item.number}  ${questionTitle(item)} · ${item.body.trim() ? '저장됨' : '아직 작성 전'}`, () => selectQuestion(item), 'button secondary answer-jump-button'), `question-${a.id}-${item.number}`);
        jump.setAttribute('aria-controls', String(item.number) === documentState.question ? `answer-${encodeURIComponent(a.id)}-${i + 1}` : `application-question-content-${encodeURIComponent(a.id)}`);
        jump.setAttribute('aria-current', String(item.number) === documentState.question ? 'true' : 'false');
        nav.append(jump);
      });
      const all = control(button(documentState.all ? '한 문항씩 보기' : '전체 문항 보기', () => {
        documentState.all = !documentState.all; viewState.signature = null; render(ctx);
        [...host.querySelectorAll('[data-application-control]')].find(n => n.dataset.applicationControl === `all-questions-${a.id}`)?.focus({preventScroll:true});
      }, 'button secondary application-all-questions'), `all-questions-${a.id}`);
      all.setAttribute('aria-pressed', String(Boolean(documentState.all)));
      const sections = [];
      documentState.sections ||= new Map();
      items.forEach((item, i) => {
        if (isVersionView || (!documentState.all && String(item.number) !== documentState.question)) return;
        const key = `${item.number}-${i}`;
        const signature = JSON.stringify([item, a.fitted?.[String(item.number)], companyName(a), title(a)]);
        const cached = documentState.sections.get(key);
        const section = cached?.signature === signature ? cached.node : item.missing ? el('section', 'application-question-empty', `문항 ${item.number} · ${questionTitle(item)} · 아직 작성 전이에요. 이 문항은 나중에 Codex에서 이어 쓸 수 있어요.`) : renderAnswer(a, item, i);
        documentState.sections.set(key, {signature, node:section});
        section.id = `answer-${encodeURIComponent(a.id)}-${i + 1}`; section.tabIndex = -1;
        section.dataset.applicationControl = `question-body-${a.id}-${item.number}`;
        sections.push(section);
      });
      content.append(reviewWarnings(a, items));
      content.id = `application-question-content-${encodeURIComponent(a.id)}`;
      if (items.length) content.append(all);
      content.append(...sections);
      if (items.length && !sections.length) content.append(el('p', 'help', '선택한 문항을 찾을 수 없어요. 문항 목록에서 다시 선택하세요.'));
      const currentIndex = items.findIndex(item => String(item.number) === documentState.question);
      if (!documentState.all && currentIndex >= 0 && items[currentIndex + 1]) {
        const next = items[currentIndex + 1];
        content.append(control(button(`다음 문항: ${questionTitle(next)} →`, () => selectQuestion(next), 'button secondary application-next-question'), `next-question-${a.id}`));
      }
      if (!items.length) {
        content.append(el('p', 'help', a.text ? '문항별 본문을 구분하지 못했어요. 저장된 초안에서 확인하거나 Codex에 문항별 저장을 요청하세요.' : '저장된 답변이 없습니다. Codex에 작성 또는 작업 상태 확인을 요청하세요.'));
        if (a.text) content.append(markdownDetails('저장된 초안 보기', 'legacy', a.text));
      }
      const interview = el('section', 'application-interview-section'); interview.tabIndex = -1;
      interview.append(el('h3', '', '면접 준비'));
      if (a.interview_markdown) interview.append(storedDocument(a, '저장된 면접 준비 자료', a.interview_markdown, a.interview_at, 'interview'));
      else interview.append(el('p', 'help', '아직 저장된 면접 준비 자료가 없어요. 지원서와 근거를 바탕으로 Codex에서 준비하세요.'));
      interview.append(copyButton('Codex 면접 준비 요청문 복사', codexPrompt(a, true), `interview-request-${a.id}`, '면접 준비 요청문을 복사했어요. Codex에 붙여 넣어 이어가세요.'));
      const managementPanel = management(a); managementPanel.tabIndex = -1;
      const historyPanel = versionHistory(a); historyPanel.tabIndex = -1;
      const submittedForm = [...managementPanel.querySelectorAll('details')].find(n => n.className.split(/\s+/).includes('submitted-version'));
      if (submittedForm) submittedForm.tabIndex = -1;
      const tabs = el('nav', 'application-document-tabs'); tabs.setAttribute('aria-label', '지원서 내용');
      const answerTab = button('답변', () => { if (isVersionView) navigateVersion(a, 'current'); else goTo(sections[0] || content); }, 'application-tab');
      answerTab.setAttribute('aria-current', String(!isVersionView));
      content.tabIndex = -1;
      const submittedTab = button('버전 보기', async () => { historyPanel.open = true; viewState.histories.get(String(a.id)).draw(); goTo(historyPanel); await viewState.histories.get(String(a.id)).load(); }, 'application-tab');
      submittedTab.setAttribute('aria-current', String(isVersionView));
      const manageTab = button('제출본 · 관리', () => { managementPanel.open = true; goTo(managementPanel); }, 'application-tab');
      const interviewTab = button('면접 준비', () => goTo(interview), 'application-tab');
      tabs.append(answerTab, submittedTab, manageTab, interviewTab); article.append(tabs);
      const aside = el('aside', 'application-reading-aside'); aside.setAttribute('aria-label', '지원서 작업');
      const register = button('이 버전을 제출본으로 등록', () => {
        managementPanel.open = true;
        const form = [...managementPanel.querySelectorAll('details')].find(n => n.className.split(/\s+/).includes('submitted-version'));
        if (form) form.open = true;
        goTo(form || managementPanel);
      }, 'button secondary application-register');
      register.disabled = !a.text && !items.some(item => item.body);
      aside.append(register, copyButton('지원서 전체 수정 요청 복사', codexPrompt(a), `modify-application-${a.id}`, '수정 요청문을 복사했어요. Codex에 붙여 넣고 수정 내용을 적어 주세요.'),
        el('p', 'help', '실제 제출한 본문을 별도로 보관합니다. 회사에 전송되지 않아요.'));
      if (items.length) layout.append(nav);
      layout.append(content, aside); article.append(layout);
      const supporting = el('div', 'application-supporting');
      if (isVersionView) supporting.append(historyPanel);
      supporting.append(writingDetails(a), fullReviews(a));
      const judgement = text(a.text).match(/^#{1,3}\s*작성 판단[^\n]*\n([\s\S]*?)(?=^#{1,2}\s|(?![\s\S]))/m);
      if (a.analysis || a.emphasis || judgement?.[1].trim()) {
        const panel = details('작성 의도 · 직접 보강할 곳', 'judgement');
        if (a.emphasis) panel.append(el('p', 'help', `내 요청 · ${text(a.emphasis)}`));
        panel.append(draftMarkdown(judgement?.[1].trim() || a.analysis || '작성 의도 기록 없음')); supporting.append(panel);
      }
      if (a.text && items.length) supporting.append(markdownDetails('초안 전체 · 기업 조사 · 근거', 'draft', a.text));
      if (a.followup_markdown) supporting.append(storedDocument(a, '저장된 문의 메일 초안', a.followup_markdown, a.followup_at, 'followup'));
      if (isVersionView) for (const node of supporting.children) if (node !== historyPanel) node.hidden = true;
      if (!isVersionView) supporting.append(historyPanel);
      supporting.append(managementPanel, interview); article.append(supporting);
      const requestedSection = isVersionView ? (!sameView || previousVersion !== requestedVersion ? historyPanel : null) :
        (requestedQuestion && (!sameView || previousQuestion !== requestedQuestion || previousVersion !== requestedVersion)) ? sections.find(section => section.dataset.applicationControl === `question-body-${a.id}-${requestedQuestion}`) : null;
      viewState.requestedQuestion = requestedQuestion;
      viewState.requestedVersion = requestedVersion;
      return {node:article, heading:requestedSection || heading, requestedSection};
    }

    function listView() {
      const wrapper = el('div', 'applications-browser');
      const controls = el('div', 'applications-browser-controls');
      const searchLabel = el('label', 'applications-search');
      searchLabel.append(el('span','sr-only','지원서 검색'));
      const search = el('input'); search.type = 'search'; search.placeholder = '회사나 직무로 지원서 찾기';
      search.value = viewState.search || ''; search.dataset.applicationControl = 'application-search';
      searchLabel.append(search);
      const filters = el('div', 'applications-filters'); filters.setAttribute('role', 'group'); filters.setAttribute('aria-label', '제출본 기준');
      const filterButtons = [];
      for (const [value, label] of [['all','전체'], ['draft','제출본 없음'], ['submitted','제출본 있음']]) {
        const control = button(label, () => { viewState.filter = value; draw(); }, 'button secondary application-filter');
        control.dataset.applicationControl = `application-filter-${value}`;
        filterButtons.push([control, value]); filters.append(control);
      }
      wrapper.append(filters);
      const layout = el('div', 'applications-browser-layout');
      const collection = el('section', 'applications-collection');
      const top = el('div', 'applications-collection-heading');
      const count = el('h2'); count.setAttribute('role', 'status'); count.setAttribute('aria-live', 'polite');
      const sortLabel = el('label', 'applications-sort', '정렬'); const sort = el('select');
      for (const [value, label] of [['newest','최신순'], ['oldest','오래된순'], ['progress','진행순']]) {
        const option = el('option', '', label); option.value = value; sort.append(option);
      }
      sort.value = viewState.sort || 'newest'; sort.dataset.applicationControl = 'application-sort';
      sortLabel.append(sort); controls.append(searchLabel,sortLabel); wrapper.append(controls); top.append(count);
      const list = el('ul', 'application-list'); list.setAttribute('aria-label', '회사별 지원서');
      const preview = el('section', 'application-preview'); preview.setAttribute('aria-label', '선택한 지원서 문항');
      collection.append(top, list); layout.append(collection, preview); wrapper.append(layout);
      function draw() {
        const term = text(search.value).trim().toLocaleLowerCase('ko-KR');
        viewState.search = search.value;
        const filter = viewState.filter || 'all';
        filterButtons.forEach(([control, value]) => control.setAttribute('aria-pressed', String(value === filter)));
        const order = {drafted:0,applied:1,document_passed:2,interview:3,offer:4};
        const date = a => Date.parse(a.updated_at || a.created_at || '') || 0;
        const sorted = applications.filter(a => `${companyName(a)} ${title(a)}`.toLocaleLowerCase('ko-KR').includes(term)
          && (filter === 'all' || submitted(a) === (filter === 'submitted'))).sort((x,y) => {
          if (sort.value === 'oldest') return date(x) - date(y);
          if (sort.value === 'progress') return (x.pipeline_view?.final ? 1 : 0) - (y.pipeline_view?.final ? 1 : 0) || (y.pipeline_view?.urgent ? 1 : 0) - (x.pipeline_view?.urgent ? 1 : 0) || (order[y.pipeline_view?.status] ?? -1) - (order[x.pipeline_view?.status] ?? -1);
          return date(y) - date(x);
        });
        count.textContent = `지원서 ${number(sorted.length)}건`;
        const chosen = sorted.find(a => String(a.id) === viewState.preview) || sorted[0];
        if (chosen) viewState.preview = String(chosen.id);
        list.replaceChildren(); preview.replaceChildren();
        for (const a of sorted) {
          const entry = el('li', 'application-list-entry');
          const row = link('', href(a), 'application-list-item application-list-link');
          row.setAttribute('aria-current', String(a === chosen));
          row.dataset.applicationPreview = String(a.id);
          row.setAttribute('aria-label', `${companyName(a)} · ${title(a)} 문항 보기`);
          const identity = el('div', 'application-list-identity');
          identity.append(el('strong', '', companyName(a)), el('p', 'application-role', title(a)));
          const rowMeta = el('div','application-list-meta');
          rowMeta.append(pipeline(a),el('p','application-answer-progress',progress(a)));
          row.append(identity,versionBadge(a),rowMeta);
          if (!['done','complete','completed','succeeded','success'].includes(a.status) && !a.error)
            row.append(el('p','application-generation-status',generation(a)));
          if (a.error) row.append(el('p', 'inline-error', a.error));
          row.addEventListener('click', event => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            viewState.preview = String(a.id); viewState.returnFocus = `preview-${a.id}`;
            viewState.listScroll = list.scrollTop || 0;
            if (window.matchMedia?.('(max-width: 1020px)').matches) return;
            event.preventDefault(); viewState.preview = String(a.id); draw();
            [...list.children].find(n => n.children[0]?.dataset.applicationPreview === String(a.id))?.children[0]?.focus({preventScroll:true});
          });
          row.dataset.applicationControl = `preview-${a.id}`;
          entry.append(row); list.append(entry);
        }
        if (!chosen) {
          if (!sorted.length) list.append(el('li', 'applications-no-results', term ? '이 검색어와 일치하는 지원서가 없어요.' : filter === 'submitted' ? '등록한 제출본이 없어요.' : '해당하는 지원서가 없어요.'));
          preview.append(el('p', 'help', viewState.preview ? '표시할 지원서가 없어요.' : '목록에서 지원서를 선택하면 문항을 볼 수 있어요.')); return;
        }
        const header = el('header', 'application-preview-heading');
        const identity = el('div'); identity.append(el('h2', '', companyName(chosen)), el('p', 'application-role', title(chosen)));
        header.append(identity, versionBadge(chosen)); preview.append(header, el('h3', '', '지원서 문항'));
        const questionList = el('ol', 'application-preview-questions');
        for (const answer of questions(chosen)) {
          const entry = el('li'); const target = `${href(chosen)}&question=${encodeURIComponent(answer.number)}`;
          const row = link('', target, 'application-preview-question');
          row.append(el('span', 'application-question-number', text(answer.number)), el('span', 'application-question-title', questionTitle(answer)), el('span', 'application-question-open', answer.body.trim() ? '답변 보기 ›' : '아직 작성 전 ›'));
          row.addEventListener('click', () => { viewState.returnFocus = `preview-${chosen.id}`; viewState.listScroll = list.scrollTop || 0; });
          entry.append(row); questionList.append(entry);
        }
        preview.append(questionList);
        if (!questionList.children.length) preview.append(el('p', 'help', '문항별로 저장된 답변이 없어요. 저장된 초안과 작성 상태를 확인하세요.'));
        const open = link('지원서 열기 →', href(chosen), 'application-preview-open application-link text-link');
        open.addEventListener('click', () => { viewState.returnFocus = `preview-${chosen.id}`; viewState.listScroll = list.scrollTop || 0; });
        preview.append(open);
      }
      search.addEventListener('input', draw);
      sort.addEventListener('change', () => { viewState.sort = sort.value; draw(); });
      draw(); list.scrollTop = viewState.listScroll || 0; return wrapper;
    }

    let destination, requestedSection;
    if (selected !== null) {
      const application = applications.find(a => String(a.id) === selected);
      if (application) {
        const detail = documentView(application); host.replaceChildren(detail.node); destination = detail.heading; requestedSection = detail.requestedSection;
      } else host.replaceChildren(empty('지원서를 찾을 수 없어요', '숨긴 지원서는 설정에서 되돌릴 수 있어요.', [link('지원서 목록으로', '#applications'), link('숨긴 지원서 확인', '#settings')]));
    } else if (!applications.length) {
      const prompt = '$career-room\n공고: [링크 또는 본문]\n지원 문항과 글자 수 제한: [모든 문항]\n\n등록한 최신 취업 자료로 답변을 작성·검토하고 저장해 주세요. 없는 경험·성과는 만들지 마세요.';
      host.replaceChildren(empty('아직 저장된 지원서가 없어요', '공고와 지원 문항을 Codex에 전달하면 저장된 답변을 여기서 확인할 수 있어요.', [copyButton('Codex 작성 요청문 복사', prompt, 'application-start', '작성 요청문을 복사했어요. 공고와 문항을 넣어 Codex에 보내세요.')]));
    } else {
      host.replaceChildren(listView());
    }
    // Keep disclosures and keyboard focus when the parent's action refreshes this view.
    for (const node of host.querySelectorAll('[data-application-control]')) {
      if (viewState.pending.has(node.dataset.applicationControl)) { node.disabled = true; node.dataset.applicationPending = 'true'; }
      else if (node.dataset.applicationPending === 'true') {
        node.disabled = node.dataset.applicationUnavailable === 'true'; delete node.dataset.applicationPending;
      }
    }
    if (sameView && focused) {
      const target = host.contains(focused) ? focused : [...host.querySelectorAll('[data-application-control]')].find(n => n.dataset.applicationControl === focusKey);
      target?.focus({preventScroll:true});
      if (selection && target?.setSelectionRange) target.setSelectionRange(...selection);
    }
    else if (!sameView && selected === null && viewState.returnFocus) [...host.querySelectorAll('[data-application-control]')].find(n => n.dataset.applicationControl === viewState.returnFocus)?.focus({preventScroll:true});
    else if (previous && !sameView && destination) destination.focus({preventScroll:true});
    if (requestedSection) goTo(requestedSection);
    viewState.signature = signature; views.set(host, viewState);
  }

  window.CareerApplications = {render};
})();
