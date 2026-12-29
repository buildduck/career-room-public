// Invoked by test_career_journey_browser.py against a real CareerApp + LocalServer.
// The ordinary tests/*.cjs glob must not launch an unconfigured browser helper.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function journey() {
  const {chromium} = require('playwright');
  const base = process.env.CAREER_JOURNEY_BASE_URL;
  assert.equal(new URL(base).hostname, '127.0.0.1');
  const phase = process.env.CAREER_JOURNEY_PHASE;
  assert(['journey','restart'].includes(phase));
  const fixture = JSON.parse(process.env.CAREER_JOURNEY_FIXTURE);
  const dir = process.env.CAREER_JOURNEY_REPORT_DIR;
  const channel = process.env.CAREER_JOURNEY_CHANNEL || 'chrome';
  const report = {status:'failed',phase,playwright:require('playwright/package.json').version,channel,checks:[]};
  const browser = await chromium.launch({headless:true,...(channel === 'chromium' ? {} : {channel})});
  const context = await browser.newContext({viewport:{width:1280,height:1000},serviceWorkers:'block'});
  const page = await context.newPage();
  const errors = [], external = [], requests = [], resourceFailures = [], consoleErrors = [], scriptResponses = [];
  page.setDefaultTimeout(20000);
  page.on('pageerror',error => errors.push(error.stack || error.message));
  page.on('console',message => { if (message.type() === 'error') consoleErrors.push(message.text()); });
  page.on('requestfailed',request => resourceFailures.push({url:request.url(),error:request.failure()?.errorText}));
  page.on('response',response => {
    if (response.status() >= 400) resourceFailures.push({url:response.url(),status:response.status()});
    if (response.request().resourceType() === 'script') scriptResponses.push({url:response.url(),
      status:response.status(),content_type:response.headers()['content-type'] || ''});
  });
  page.on('dialog',dialog => dialog.accept());
  page.on('request',request => {
    const url = new URL(request.url());
    if (url.origin === base && request.method() === 'POST') requests.push({path:url.pathname,body:request.postDataJSON()});
  });
  // Never fulfill/mutate app requests. All HTML, JS, state and writes hit real HTTP.
  await context.route('**/*',route => {
    if (new URL(route.request().url()).origin === base) return route.continue();
    external.push(route.request().url()); return route.abort();
  });
  const keywords = page.locator('#profile-career-keywords');
  const discovery = page.locator('#career-discovery');
  const start = () => discovery.getByRole('button',{name:/^맞춤 공고 (다시 )?찾기$/});
  const starts = () => requests.filter(r => r.path === '/api/career-discovery' && r.body.action === 'start').length;
  const state = async () => {
    const response = await page.request.get(base + '/api/state'); assert.equal(response.status(),200); return response.json();
  };
  async function readOriginal() {
    const token = await (await page.request.get(base + '/api/session')).json();
    const response = await page.request.post(base + '/api/materials/read',{
      headers:{'X-Career-Token':token.token,Origin:base},data:{document_id:fixture.document_id}});
    assert.equal(response.status(),200); assert.equal((await response.json()).text,fixture.body);
  }
  async function go(view) { await page.locator(`a[data-view="${view}"]`).first().click(); }
  async function openKeywordDetails() {
    if (!await keywords.isVisible()) {
      await go('jobs');
      await discovery.getByRole('link',{name:/^(추천 키워드 고르기|키워드 수정)$/}).click();
    }
    await keywords.waitFor();
  }
  async function tab(priority) {
    const label = {high:'우선',normal:'보통',excluded:'제외'}[priority];
    await keywords.getByRole('tab',{name:new RegExp('^'+label+' ')}).click();
  }
  async function choose(term, from, to) {
    await tab(from); await keywords.getByLabel(term+' 우선순위',{exact:true}).selectOption(to);
  }
  async function saveKeywords() {
    await keywords.getByRole('button',{name:'키워드 저장',exact:true}).click();
    await keywords.getByRole('status').filter({hasText:'저장본과 같아요.'}).waitFor();
  }
  async function assertChoices(revised) {
    const saved = (await state()).keyword_preferences;
    assert.equal(saved.items.length,16);
    const values = Object.fromEntries(saved.items.map(i => [i.term,i.priority]));
    assert.equal(values['업무 절차 개선'],'high'); assert.equal(values['고객 상담'],'excluded');
    assert.equal(values['문서 작성'],revised ? 'high' : 'normal');
    assert.equal(values['자료 검토'],revised ? 'excluded' : 'high');
    for (const [term,priority] of [['업무 절차 개선','high'],['고객 상담','excluded'],['문서 작성',values['문서 작성']],['자료 검토',values['자료 검토']]]) {
      await tab(priority); assert.equal(await keywords.getByLabel(term+' 우선순위',{exact:true}).inputValue(),priority);
    }
    return saved;
  }
  async function openPreferences() {
    await discovery.getByRole('button',{name:'조건 수정',exact:true}).click();
    const dialog = page.getByRole('dialog',{name:'희망 조건과 실제 경력',exact:true});
    await dialog.waitFor();
    return dialog;
  }
  async function completed(count) {
    // The visual summary shows the stage. The status node retains the fetched count
    // even for a zero-result search that keeps the previous recommendations.
    await discovery.locator('.career-discovery-status').filter({hasText:`공고 검색 완료 · ${count}개`}).waitFor({state:'attached'});
    if (count) {
      await discovery.locator('.group-match .career-recommendation').first().waitFor();
      assert.equal(await discovery.locator('.career-recommendation').count(),count);
    } else {
      await discovery.getByText(/이번 검색에서 확인한 새 공고가 없어요/).waitFor();
    }
  }
  async function assertRanking() {
    const jobs = (await state()).jobs;
    assert.equal(jobs.length,3); assert.equal(jobs[0].company,'합성 신입서울 회사');
    assert.equal(jobs[0].recommendation.eligibility.status,'match');
    for (const company of ['합성 경력필수 회사','합성 부산 회사']) {
      assert.equal(jobs.find(j => j.company === company).recommendation.eligibility.status,'mismatch');
    }
    assert.match(await discovery.locator('.group-match').innerText(),/합성 신입서울 회사/);
    const mismatch = discovery.locator('.group-mismatch');
    if (!await mismatch.evaluate(el => el.open)) await mismatch.locator(':scope > summary').click();
    assert.match(await mismatch.innerText(),/합성 경력필수 회사/); assert.match(await mismatch.innerText(),/합성 부산 회사/);
    const order = await discovery.locator('.career-recommendation .company').allTextContents();
    assert.equal(order[0],'합성 신입서울 회사');
    const criteria = (await state()).discovery_preferences;
    for (const [key,value] of Object.entries({career_level:'entry',experience_months:0,role:'서비스 운영',location:'서울'})) assert.equal(criteria[key],value);
  }
  try {
    report.browser_version = browser.version();
    await page.goto(base + '/#profile?tab=keywords');
    if (phase === 'journey') {
      // The first visit uses the inline setup form. Later edits open a dialog.
      await go('jobs');
      await discovery.getByRole('button',{name:'추천 조건 확인',exact:true}).click();
      const editor = discovery.locator('#jobs-view-conditions');
      await editor.locator('select[name=career_level]').selectOption('entry');
      await editor.getByLabel('희망직무',{exact:true}).fill('고객 지원');
      await editor.getByLabel('희망지역',{exact:true}).fill('서울');
      await editor.getByRole('button',{name:'추천 조건 저장',exact:true}).click();
      await editor.waitFor({state:'hidden'});
      assert.equal((await state()).discovery_preferences.role,'고객 지원');
    }
    await openKeywordDetails();
    await keywords.getByRole('button',{name:'Codex로 강점·직무 분석',exact:true}).waitFor();
    if (phase === 'journey') {
      await keywords.getByRole('button',{name:'Codex로 강점·직무 분석',exact:true}).click();
      await keywords.locator('.career-keywords-result').filter({hasText:'분석 제안 16개'}).waitFor();
      await tab('normal'); await keywords.getByRole('button',{name:/키워드 \d+개 더 보기/}).click();
      assert.equal(await keywords.locator('[role=tabpanel]:visible .career-keywords-card').count(),16);
      await keywords.locator('[role=tabpanel]:visible details').first().locator('summary').click();
      assert(fixture.body.includes(await keywords.locator('[role=tabpanel]:visible blockquote').first().innerText()));
      await choose('업무 절차 개선','normal','high'); await choose('자료 검토','normal','high');
      await choose('문서 작성','normal','high'); await choose('문서 작성','high','normal');
      await choose('고객 상담','normal','excluded'); await saveKeywords();
      await page.reload(); await openKeywordDetails(); await keywords.getByRole('status').filter({hasText:'저장본과 같아요.'}).waitFor();
      await assertChoices(false); await readOriginal(); report.checks.push('16_valid_candidates_priority_save_reload');
      await go('jobs');
      const editor = await openPreferences();
      await editor.getByLabel('희망 직무',{exact:true}).fill('서비스 운영');
      const before = starts();
      // The focused modal keeps its draft while real state polling continues.
      // No background search is clicked through the modal; only saved criteria
      // become recommendation inputs after the user's explicit Save.
      await page.waitForResponse(r => new URL(r.url()).pathname === '/api/state');
      assert.equal(starts(),before);
      assert.equal(await editor.getByLabel('희망 직무',{exact:true}).inputValue(),'서비스 운영');
      assert.equal((await state()).discovery_preferences.role,'고객 지원');
      await editor.getByRole('button',{name:'저장',exact:true}).click();
      await editor.waitFor({state:'hidden'});
      await start().click(); await completed(3); await assertRanking();
      await page.screenshot({path:path.join(dir,'recommendations.png'),fullPage:true});
      report.checks.push('focused_criteria_draft_preserved_then_save_entry_zero_months_seoul_ranking');
      await go('profile'); await page.getByRole('tab',{name:'정리한 경험',exact:true}).click(); await openKeywordDetails();
      await choose('자료 검토','high','excluded'); await choose('문서 작성','normal','high'); await saveKeywords();
      await page.reload(); await openKeywordDetails(); await keywords.getByRole('status').filter({hasText:'저장본과 같아요.'}).waitFor();
      const selected = await assertChoices(true); await go('jobs');
      const previousIds = (await state()).jobs.map(j => j.id).sort();
      await start().click(); await discovery.getByRole('alert').filter({hasText:'합성 공개 검색 일시 오류'}).waitFor();
      assert.deepEqual((await state()).jobs.map(j => j.id).sort(),previousIds);
      assert.deepEqual((await state()).keyword_preferences,selected); await readOriginal();
      await start().click(); await completed(3); await assertRanking();
      report.checks.push('revised_priorities_transient_failure_retry_original_and_choices_preserved');
      await start().click(); await completed(0);
      assert.deepEqual((await state()).jobs.map(j => j.id).sort(),previousIds);
      await start().click(); await completed(3); await assertRanking();
      report.checks.push('honest_zero_results_preserve_previous_jobs_then_search_again');
      assert.equal(starts(),5);
      assert(requests.some(r => r.path === '/api/career-keywords' && r.body.action === 'analysis'));
      assert(requests.some(r => r.path === '/api/career-discovery' && r.body.action === 'status'));
    } else {
      await keywords.getByRole('status').filter({hasText:'저장본과 같아요.'}).waitFor();
      await assertChoices(true); await readOriginal(); await go('jobs');
      await completed(3); await assertRanking();
      await page.reload(); await completed(3); await assertRanking();
      assert.equal(starts(),0);
      assert(!requests.some(r => r.path === '/api/career-keywords' && r.body.action === 'analyze'));
      report.checks.push('same_database_server_restart_reload_preserves_selection_criteria_and_jobs');
    }
    assert.deepEqual(errors,[]); assert.deepEqual(external,[]);
    report.status = 'passed'; report.http_posts = requests; report.page_errors = errors;
  } catch (error) {
    report.error = error.stack; report.http_posts = requests; report.page_errors = errors;
    report.resource_failures = resourceFailures; report.console_errors = consoleErrors; report.script_responses = scriptResponses;
    report.startup = await page.evaluate(() => ({hash:location.hash, view:document.body.dataset.view,
      modules:['CareerKeywords','CareerDiscovery','CareerExperiences','CareerExperienceCatalog'].map(name =>
        ({name,loaded:!!window[name]}))})).catch(() => null);
    await page.screenshot({path:path.join(dir,phase+'-failure.png'),fullPage:true}).catch(()=>{});
    throw error;
  } finally {
    fs.writeFileSync(path.join(dir,phase+'-browser.json'),JSON.stringify(report,null,2),'utf8');
    await browser.close();
  }
}

if (require.main === module) {
  if (process.env.CAREER_JOURNEY_BROWSER === '1' && process.env.CAREER_JOURNEY_BASE_URL) {
    journey().catch(error => {console.error(error.stack); process.exitCode = 1;});
  } else {
    require('node:test').test('real HTTP Chromium journey runs through Python opt-in fixture',
      {skip:'CAREER_JOURNEY_BROWSER=1 python -m unittest discover -s tests -p test_career_journey_browser.py'},()=>{});
  }
}
