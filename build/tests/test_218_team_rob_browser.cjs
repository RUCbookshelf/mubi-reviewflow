'use strict';
/*
 * Real-browser gate of the team consensus review of risk of bias (the shell of its page):
 *  - a task that is not a team task: the analysis page does not list the review and does not count
 *    it, the address of the review leads to the personal tool (the address in the window follows),
 *    the personal tool has no notice, the step of the home page opens the personal tool;
 *  - a team task: the review is listed right after the personal tool; the coder sees the banner of a
 *    coder and one tab; the adjudicator sees the banner of an adjudicator and six tabs; the owner
 *    without a role sees the banner of the owner and six tabs, and the banner of the adjudicator
 *    once the owner takes that role; a member with no role is told so and has no tab;
 *  - the personal tool of a team task says on top that its records are personal, its sensitivity
 *    analysis says whose judgements it uses, and its button opens the review;
 *  - the appraisal workspace offers the button of the review in a team task and not in another task;
 *  - no script error; the same on an English interface; the name of the review in Arabic;
 *  - an older server whose /api/runtime has no item for the switch shows the review;
 *  - the coder's assessments: the list of the coder's own, the form of a new assessment (what is
 *    left empty is marked red, nothing is sent), saving (revision 1), revising from the list
 *    (revision 2, which the adjudicator's account is answered), one assessment per result scope and
 *    tool, the mark of an older version of the result and the update to the current one, the draft
 *    put back after a reload, the same on an English interface.
 *  - the blind review: the first coder records an assessment whose rationale holds a word of its
 *    own; on the page of a second coder neither that word nor that record is to be found (not in
 *    what the card shows, not in what the fields hold, not in what the browser storage keeps, not
 *    in the answers the review routes gave the page), the second coder has no tab of the
 *    adjudicator, and in the second coder's own session every route of the adjudicator answers 403
 *    while the routes of the personal tool answer nothing of the team's records; while the page of
 *    the second coder is open the first coder writes again and the server pushes a change of the
 *    team to that page, and when the page comes back to the review and asks everything again,
 *    neither word is in anything the server answered that page nor in anything it pushed to it;
 *    the adjudicator's session is answered the first coder's assessment with the word.
 *
 * With REVIEWFLOW_TEAM_ROB_OFF=1 (the instance was started with the switch off): nothing of the
 * review is offered on a team task and the address leads to the personal tool.
 *
 * The accounts and the tasks are prepared through the API; everything under test goes through the
 * page. Run (build/tests/test_218_team_rob_browser.py starts and stops an isolated server-mode
 * instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_TEAM_ROB_URL=http://127.0.0.1:<port> REVIEWFLOW_TEAM_ROB_DATA=<scratch data folder> \
 *   node build/tests/test_218_team_rob_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_TEAM_ROB_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_TEAM_ROB_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_TEAM_ROB_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'team-rob', 'artifacts');
/* A folder to copy the screenshots to, so that they outlive the run. */
const KEEP = process.env.REVIEWFLOW_TEAM_ROB_KEEP || '';
/* The instance was started with the switch off. */
const OFF = process.env.REVIEWFLOW_TEAM_ROB_OFF === '1';
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_TEAM_ROB_URL and REVIEWFLOW_TEAM_ROB_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const TITLES = ['Team review report on rivers', 'Team review report on mountains', 'Team review report on deserts'];
const CARD = '#anJumpTeamRob';
const PERSONAL = '#anJumpRob';
const ITEM = '#anMethodCatalog [data-catalog-tool="team-rob"]';
const BANNER = '#anTeamRobBanner';
const TABS = '#anTeamRobTabs [role="tab"]';
const SENTENCES = {
  zh: {
    coder: '你是编码者：先独立完成自己的评估。你看不到别人的评估，别人也看不到你的；核对员汇总后才会并排比较。',
    adjudicator: '你是核对员：可以看所有人的评估，并排比较后录一份共识。',
    owner: '你是负责人，可以查看全部进展、出图、做敏感性分析和导出。要录共识或写评估，请先在成员管理里给自己选对应角色。',
    noRole: '你在这个团队里还没有角色。请找负责人在成员管理里给你选「编码者」或「核对员」。',
    mine: '我的评估',
    view: ['进展总览', '并排核对', '共识记录', '图表', '敏感性分析', '导出'],
    name: '团队共评',
    personal: '偏倚风险评价',
    notice: '个人记录：只保存在你自己的工作库里，团队其他人看不到，团队的分析也不用它。',
    go: '去团队共评',
    legacy: '打开分析页偏倚风险摘要',
    sensitivity: '这里用的是你个人的旧版判断。要用团队共识做排除，请到「团队共评」的敏感性分析。',
  },
  en: {
    adjudicator: 'You are the adjudicator: you can see everyone\'s assessments, compare them side by side and record a consensus.',
    view: ['Progress', 'Compare side by side', 'Consensus records', 'Charts', 'Sensitivity analysis', 'Export'],
    name: 'Team consensus review',
    personal: 'Risk of bias assessment',
    notice: 'Personal records: they live only in your own workspace, other members cannot see them, and team analyses do not use them.',
    go: 'Open team consensus review',
  },
  ar: {name: 'مراجعة التوافق في الفريق'},
};

const results = [];

async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 14).join('\n'));
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}

/* ---------- HTTP ---------- */
async function http(route, { method = 'GET', token, body } = {}) {
  const headers = {};
  if (token) headers.Authorization = 'Bearer ' + token;
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  const response = await fetch(SERVER + route, { method, headers, body: payload });
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data, text };
}
async function must(route, options) {
  const result = await http(route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 400)}`);
  }
  return result.data;
}
const hex = size => crypto.randomBytes(size).toString('hex');
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function account(username) {
  /* Five registrations a minute are allowed for one address: the limit is waited out. */
  let made = { status: 0 };
  for (let attempt = 0; attempt < 4 && !(made.status >= 200 && made.status < 300); attempt += 1) {
    if (attempt) await sleep(62000);
    made = await http('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } });
  }
  assert.ok(made.status >= 200 && made.status < 300, `registering ${username}: ${made.status} ${made.text.slice(0, 200)}`);
  const me = await must('/api/auth/me', { token: made.data.token });
  return { username, token: made.data.token, userId: me.user_id };
}

/* A task with three reports whose source is active. */
async function newTask(token, label) {
  const ris = TITLES.map((title, index) => [
    'TY  - JOUR', `ID  - TEAM${index + 1}`, `TI  - ${title}`, 'AU  - Open, Author',
    `DO  - 10.9999/team-review.${index + 1}`, 'PY  - 2024', 'ER  - ', ''].join('\n')).join('\n');
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'team-review-' + label + '-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([ris], { type: 'text/plain' }), 'team-review.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 30000;
  let articles = [];
  while (Date.now() < deadline) {
    articles = (await must(base + '/articles', { token })).articles || [];
    if (articles.length >= TITLES.length) break;
    await sleep(200);
  }
  assert.equal(articles.length, TITLES.length, 'the task must hold the synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'team-review.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  return { taskId: task.task_id, base };
}

/* A team task through the product's own interfaces: the owner takes no role, ``coder`` and
 * ``adjudicator`` are invited and given their role. ``norole`` holds both grants (coder and
 * adjudicator) and no choice between them: the server derives no role from that, the team panel
 * asks the owner to choose one, and the catalog of the review refuses the account. */
async function teamTask(owner, members) {
  const task = await newTask(owner.token, 'team');
  await must(task.base + '/team-progress', { token: owner.token });
  for (const member of [members.coder, members.adjudicator, members.norole]) {
    await must(task.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: member.username, role: 'coder' } });
    if (member.business) {
      await must(task.base + '/collaboration/business-role/' + member.userId, { method: 'PUT', token: owner.token, body: { business_role: member.business } });
    } else {
      await must(task.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: member.username, role: 'reconciler' } });
    }
    await must('/api/tasks?include_archived=true', { token: member.token });
    await must(task.base + '/team-progress', { token: member.token });
  }
  return task;
}

/* ---------- browser helpers ---------- */
async function waitFor(page, predicate, label, { timeout = 25000, interval = 120, arg } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    try {
      last = await page.evaluate(predicate, arg);
      if (last) return last;
    } catch (error) { last = 'evaluate: ' + error.message; }
    await page.waitForTimeout(interval);
  }
  throw new Error(`timed out (${label}): ${JSON.stringify(last)}`);
}
async function shot(page, name) {
  const file = path.join(ARTIFACTS, name + '.png');
  await page.screenshot({ path: file });
  if (KEEP) {
    fs.mkdirSync(KEEP, { recursive: true });
    fs.copyFileSync(file, path.join(KEEP, name + '.png'));
  }
  console.log('shot', name);
}
/* ``beforeGoto`` gets the context before the page is opened: the test can change what a route
 * answers on the way. */
async function open(browser, token, { language = null, width = 1440, height = 1000, beforeGoto = null } = {}) {
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.requests = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.on('request', request => page.requests.push(new URL(request.url()).pathname));
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  if (beforeGoto) await beforeGoto(context);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
  return page;
}
async function pickTheTask(page, task) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, task.taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, task.taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
}
/* What the page learned about the task on screen; waits for the server's word. */
async function learned(page) {
  await waitFor(page, () => !!window.AnalysisRobShared && window.AnalysisRobShared.teamTask() != null,
    'the page knows whether this is a team task');
  return page.evaluate(() => ({ team: window.AnalysisRobShared.teamTask(), on: window.AnalysisRobShared.isOn(),
    entry: window.AnalysisRobShared.teamEntry() }));
}
/* The coding page with the appraisal workspace open on the first report of the task (the way the
 * page opens it from the coding queue). Returns the keys of the reports. */
async function appraisalWorkspace(page, task, token) {
  const keys = (await must(task.base + '/articles', { token })).articles;
  await page.evaluate(key => go('bench'), keys[0].zotero_key);
  await waitFor(page, () => S.page === 'bench' && !document.getElementById('cbForms').hidden, 'the coding page is shown');
  await page.evaluate(article => {
    window.AppraisalWorkspace.setArticle(article, 'personal');
    return window.AppraisalWorkspace.open();
  }, keys[0]);
  await waitFor(page, () => !!document.querySelector('#rfAppraisal [data-appraisal-focus="tool"]'), 'the appraisal workspace is drawn');
}
/* Opens a route of the analysis page the way the menus do, and waits for the page. */
async function go(page, route, { address = null } = {}) {
  if (address) await page.goto(SERVER + '/' + address);
  else await page.evaluate(where => window.RFWorkspaceShell.navigate(where), route);
  await waitFor(page, () => {
    const node = document.querySelector('#appMain section.page[data-p="analysis"]');
    return !!(node && node.classList.contains('on')) && S.page === 'analysis';
  }, 'the analysis page is shown');
  await page.waitForTimeout(400);
}
const shown = (page, selector) => page.locator(selector).isVisible();
const hashIs = (page, tool) => page.evaluate(() => location.hash).then(hash => hash === '#workspace/analysis/data/' + tool);
/* Opens the review and waits for its card; returns what it shows. */
async function review(page) {
  await go(page, { page: 'analysis', group: 'data', tool: 'team-rob' });
  await waitFor(page, selector => {
    const node = document.querySelector(selector);
    return !!(node && !node.classList.contains('an-view-hidden'));
  }, 'the card of the review is shown', { arg: CARD });
  await waitFor(page, selector => {
    const banner = document.querySelector(selector);
    return !!(banner && !banner.hidden && banner.textContent);
  }, 'the card says who the one who asks is', { arg: BANNER });
  return page.evaluate(([banner, tabs]) => ({
    banner: document.querySelector(banner).textContent,
    tabs: [...document.querySelectorAll(tabs)].map(tab => tab.textContent),
    role: window.AnalysisRobShared.role(),
    status: document.getElementById('anTeamRobStatus').textContent,
    panelHidden: document.getElementById('anTeamRobPanel').hidden,
    hash: location.hash,
  }), [BANNER, TABS]);
}
async function catalog(page) {
  await go(page, { page: 'analysis' });
  await page.locator('#anMethodCatalog').waitFor({ state: 'visible', timeout: 8000 });
  await page.waitForTimeout(300);
  return page.evaluate(() => ({
    count: document.getElementById('anCatalogCount').textContent,
    offered: window.RFNavigation.offered(window.RFNavigation.tools).length,
    tools: window.RFNavigation.tools.length,
  }));
}
/* Waits until the card is settled: it says the role the server gave to the one who asks (words in
 * the banner are not enough: the card is drawn again once its own role is known, and in between the
 * banner is empty for a moment), and the analysis page finished loading its core data (when they
 * arrive the card is drawn once more, so what was read before may be on its way out). */
/* Waits until the card says the role the server gave to the one who asks. */
const roleIs = (page, role) => waitFor(page, role => window.AnalysisRobShared.role() === role, 'the role the server gave', { arg: role });
async function settled(page, role) {
  await roleIs(page, role);
  await waitFor(page, () => document.getElementById('anLoadStatus')?.hidden === true
    && document.querySelector('.page[data-p="analysis"]')?.getAttribute('aria-busy') !== 'true',
    'the analysis page finished loading its core data');
  await roleIs(page, role);
}
async function closePages(pages) {
  for (const opened of pages) await opened.context().close().catch(() => {});
}
/* What the page was answered, as the network panel of the browser shows it: method, route, status
 * and the text of the answer. By default the routes of the review only; with every: true every
 * route under /api/ except the stream of events (a stream has no end to read up to; what it
 * pushes is caught by the page itself, see recordPushes). settle() waits until every answer sent
 * was read. */
function watchAnswers(page, { every = false } = {}) {
  const answers = [], pending = new Set();
  page.on('response', response => {
    const route = new URL(response.url()).pathname;
    if (every) {
      if (!route.includes('/api/') || String(response.headers()['content-type'] || '').includes('text/event-stream')) return;
    } else if (!route.includes('/risk-of-bias/v2/shared')) return;
    const job = (async () => {
      let text;
      try { text = await response.text(); } catch (error) { text = 'not read: ' + error.message; }
      answers.push({ method: response.request().method(), route, status: response.status(), text });
    })();
    pending.add(job);
    job.finally(() => pending.delete(job));
  });
  /* Waits until every answer sent was read, but no longer than ten seconds: an answer that never
   * ends must not hold the gate until it counts as hung. */
  return { answers, settle: async () => {
    const deadline = Date.now() + 10000;
    while (pending.size && Date.now() < deadline) await Promise.race([Promise.all([...pending]), sleep(500)]);
  } };
}
/* Before the page is opened: every event the server pushes to it is kept as it arrives. The page
 * listens for its events by their type, so every type it listens for is listened for here too. */
function recordPushes(context) {
  return context.addInitScript(() => {
    const Source = window.EventSource;
    window.__pushes = [];
    window.EventSource = class extends Source {
      addEventListener(type, ...rest) {
        super.addEventListener(type, event => { window.__pushes.push({ type, data: String(event.data ?? '') }); });
        return super.addEventListener(type, ...rest);
      }
    };
  });
}
/* Is a word anywhere on the page: in its markup, in what its fields hold, in what the browser
 * storage of this tab keeps. */
const wordOnPage = (page, word) => page.evaluate(word => ({
  markup: document.documentElement.innerHTML.includes(word),
  fields: [...document.querySelectorAll('input, textarea')].some(node => String(node.value || '').includes(word)),
  storage: Object.keys(sessionStorage).some(key => String(sessionStorage.getItem(key) || '').includes(word)),
}), word);

/* ---------- the checks ---------- */
async function main() {
  const browser = await chromium.launch();
  const run = '-' + hex(3);
  const owner = await account('team-owner' + run);
  const coder = Object.assign(await account('team-coder' + run), { business: 'coder' });
  const adjudicator = Object.assign(await account('team-adjudicator' + run), { business: 'reconciler' });
  const norole = await account('team-norole' + run);
  const team = await teamTask(owner, { coder, adjudicator, norole });
  const solo = await newTask(owner.token, 'solo');
  const pages = [];

  try {
    if (OFF) {
      let page;
      await check('with the switch off nothing of the review is offered on a team task, and its address leads to the personal tool', async () => {
        const runtime = await must('/api/runtime', { token: coder.token });
        assert.equal(runtime.team_rob_page, false);
        page = await open(browser, coder.token);
        pages.push(page);
        await pickTheTask(page, team);
        const word = await learned(page);
        note('what the page knows with the switch off', word);
        assert.equal(word.on, false);
        assert.equal(word.entry, false);
        const list = await catalog(page);
        assert.equal(await shown(page, ITEM), false, 'the review is not listed');
        assert.equal(list.count, `共 ${list.tools - 1} 个方法入口`);
        assert.equal(await page.locator('.an-jump [data-an-tool="team-rob"]').first().isVisible(), false, 'not in the list on the side');
        await go(page, { page: 'analysis', group: 'data', tool: 'team-rob' });
        assert.equal(await shown(page, PERSONAL), true, 'the personal tool is shown');
        assert.equal(await shown(page, CARD), false, 'the review is not shown');
        assert.equal(await hashIs(page, 'risk-of-bias'), true, 'the address in the window leads to the personal tool');
        assert.equal(await shown(page, '#anRobTeamNotice'), false, 'no notice on the personal tool');
        assert.equal(page.requests.filter(url => url.includes('/risk-of-bias/v2/shared/')).length, 0, 'nothing is asked of the review');
        await shot(page, 'team-rob-switch-off-personal-tool');
      });
      await check('no script error on the way', async () => {
        assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
      });
    } else {

    let page;
    await check('a task that is not a team task does not list the review, does not count it, and the address of the review leads to the personal tool', async () => {
      const runtime = await must('/api/runtime', { token: owner.token });
      assert.equal(runtime.team_rob_page, true, 'the server reports the switch');
      page = await open(browser, owner.token);
      pages.push(page);
      await pickTheTask(page, solo);
      const word = await learned(page);
      note('what the page knows about the task that is not a team task', word);
      assert.deepEqual(word, { team: false, on: true, entry: false });
      const list = await catalog(page);
      assert.equal(list.offered, list.tools - 1, 'the review is not among the tools offered');
      assert.equal(list.count, `共 ${list.tools - 1} 个方法入口`);
      assert.equal(await shown(page, ITEM), false, 'the review is not listed');
      assert.equal(await page.locator('.an-jump [data-an-tool="team-rob"]').first().isVisible(), false, 'not in the list on the side');
      await shot(page, 'team-rob-1-solo-catalog');
      await go(page, { page: 'analysis', group: 'data', tool: 'team-rob' });
      assert.equal(await shown(page, PERSONAL), true, 'the personal tool is shown');
      assert.equal(await shown(page, CARD), false, 'the review is not shown');
      assert.equal(await hashIs(page, 'risk-of-bias'), true, 'the address in the window leads to the personal tool');
      assert.equal(await shown(page, '#anRobTeamNotice'), false, 'no notice on the personal tool');
      /* The sensitivity analysis of the personal tool is a tool of its own in the analysis page. */
      await go(page, { page: 'analysis', group: 'sensitivity', tool: 'risk-exclusion' });
      assert.equal(await shown(page, '#anRobSensitivityPanel'), true, 'the sensitivity analysis is shown');
      assert.equal(await shown(page, '#anRobTeamSensitivityNote'), false, 'no sentence in the sensitivity analysis');
      assert.equal(await shown(page, '#anRobTeamNotice'), false, 'no notice above it either');
      assert.equal(page.requests.filter(url => url.includes('/risk-of-bias/v2/shared/')).length, 0, 'nothing is asked of the review');
      await shot(page, 'team-rob-2-solo-address-leads-to-personal');
    });
    await check('a link to the review typed into the window of a task that is not a team task lands on the personal tool', async () => {
      await go(page, null, { address: '#workspace/analysis/data/team-rob' });
      await waitFor(page, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the personal tool is shown', { arg: PERSONAL });
      assert.equal(await hashIs(page, 'risk-of-bias'), true, 'the address in the window follows');
      assert.equal(await shown(page, CARD), false);
    });
    await check('the step of the home page opens the personal tool on a task that is not a team task', async () => {
      await page.evaluate(() => go('home'));
      await page.locator('.page[data-p="home"] .steps .step').nth(8).click();
      await waitFor(page, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the personal tool is shown', { arg: PERSONAL });
      assert.equal(await shown(page, CARD), false);
    });
    await check('the appraisal workspace of a task that is not a team task has no button of the review', async () => {
      await appraisalWorkspace(page, solo, owner.token);
      assert.equal(await page.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go }).count(), 0);
      await shot(page, 'team-rob-2b-solo-appraisal-workspace');
      await page.evaluate(() => go('analysis'));
    });

    let coderPage;
    await check('the coder of a team task: the review is listed right after the personal tool, the banner of a coder, one tab', async () => {
      coderPage = await open(browser, coder.token);
      pages.push(coderPage);
      await pickTheTask(coderPage, team);
      const word = await learned(coderPage);
      note('what the page knows about the team task', word);
      assert.deepEqual(word, { team: true, on: true, entry: true });
      const list = await catalog(coderPage);
      assert.equal(list.offered, list.tools);
      assert.equal(list.count, `共 ${list.tools} 个方法入口`);
      assert.equal(await shown(coderPage, ITEM), true, 'the review is listed');
      const order = await coderPage.evaluate(() => [...document.querySelectorAll('#anMethodCatalog [data-catalog-tool]')]
        .filter(item => !item.hidden).map(item => item.textContent.trim()));
      assert.deepEqual(order.slice(0, 4), ['研究与报告', '研究特征', '偏倚风险评价', SENTENCES.zh.name], 'right after the personal tool');
      await shot(coderPage, 'team-rob-3-team-catalog');
      await coderPage.locator(ITEM + ' a').click();
      const seen = await review(coderPage);
      note('the coder sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.coder);
      assert.deepEqual(seen.tabs, [SENTENCES.zh.mine]);
      assert.equal(seen.role, 'coder');
      assert.equal(seen.hash, '#workspace/analysis/data/team-rob');
      await shot(coderPage, 'team-rob-4-coder-wide');
      await coderPage.setViewportSize({ width: 700, height: 900 });
      await coderPage.waitForTimeout(400);
      assert.equal(await shown(coderPage, BANNER), true);
      await shot(coderPage, 'team-rob-5-coder-narrow');
      await coderPage.setViewportSize({ width: 1440, height: 1000 });
    });
    await check('the personal tool of a team task says on top that its records are personal, and its button opens the review', async () => {
      await go(coderPage, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.equal(await shown(coderPage, PERSONAL), true);
      const notice = coderPage.locator('#anRobTeamNotice');
      assert.equal(await notice.isVisible(), true, 'the notice is on the personal tool');
      assert.equal(await notice.locator('span').textContent(), SENTENCES.zh.notice);
      const first = await coderPage.evaluate(() => {
        const card = document.getElementById('anJumpRob');
        return [...card.children].indexOf(document.getElementById('anRobTeamNotice'));
      });
      assert.equal(first, 1, 'right after the heading of the card');
      await shot(coderPage, 'team-rob-6-personal-tool-notice');
      /* The sensitivity analysis of the personal tool is a tool of its own in the analysis page. */
      await go(coderPage, { page: 'analysis', group: 'sensitivity', tool: 'risk-exclusion' });
      assert.equal(await shown(coderPage, '#anRobSensitivityPanel'), true, 'the sensitivity analysis is shown');
      assert.equal(await shown(coderPage, '#anRobTeamSensitivityNote'), true, 'the sentence of the sensitivity analysis');
      assert.equal(await coderPage.locator('#anRobTeamSensitivityNote').textContent(), SENTENCES.zh.sensitivity);
      await shot(coderPage, 'team-rob-6b-sensitivity-sentence');
      await go(coderPage, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.equal(await shown(coderPage, PERSONAL), true);
      await coderPage.locator('#anRobTeamOpen').click();
      await waitFor(coderPage, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the review is shown', { arg: CARD });
      assert.equal(await hashIs(coderPage, 'team-rob'), true);
    });
    await check('the coder sees no tab of the adjudicator and the page asks the catalog of the review once it is on screen', async () => {
      const again = await review(coderPage);
      assert.deepEqual(again.tabs, [SENTENCES.zh.mine], 'one tab, the coder\'s own');
      const asked = coderPage.requests.filter(url => url.endsWith('/analysis/risk-of-bias/v2/shared/catalog')).length;
      assert.ok(asked >= 1, 'the catalog of the review was asked');
      assert.equal(await coderPage.locator(TABS).count(), 1);
    });

    let adjudicatorPage;
    await check('the adjudicator of the team sees the banner of an adjudicator and six tabs', async () => {
      adjudicatorPage = await open(browser, adjudicator.token);
      pages.push(adjudicatorPage);
      await pickTheTask(adjudicatorPage, team);
      await learned(adjudicatorPage);
      const seen = await review(adjudicatorPage);
      note('the adjudicator sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.adjudicator);
      assert.deepEqual(seen.tabs, SENTENCES.zh.view);
      assert.equal(seen.role, 'reconciler');
      assert.equal(await shown(adjudicatorPage, '#anTeamRobOwnerHint'), false);
      await shot(adjudicatorPage, 'team-rob-7-adjudicator-wide');
    });

    let ownerPage;
    await check('the owner without a role sees the banner of the owner and six tabs, and the banner of the adjudicator once the owner takes that role', async () => {
      ownerPage = await open(browser, owner.token);
      pages.push(ownerPage);
      await pickTheTask(ownerPage, team);
      await learned(ownerPage);
      const seen = await review(ownerPage);
      note('the owner without a role sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.owner);
      assert.deepEqual(seen.tabs, SENTENCES.zh.view, 'no tab of the owner\'s own assessments without the role');
      assert.equal(seen.role, 'owner');
      await shot(ownerPage, 'team-rob-8-owner-wide');
      await must(team.base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
      /* The page is opened again, as the owner would after changing the role in another window. */
      await ownerPage.context().close();
      ownerPage = await open(browser, owner.token);
      pages.push(ownerPage);
      await pickTheTask(ownerPage, team);
      await learned(ownerPage);
      const after = await review(ownerPage);
      note('the owner with the role of the adjudicator sees', after);
      assert.equal(after.banner, SENTENCES.zh.adjudicator);
      assert.equal(after.role, 'reconciler');
    });

    let norolePage;
    await check('a member with no role is told so and has no tab', async () => {
      norolePage = await open(browser, norole.token);
      pages.push(norolePage);
      await pickTheTask(norolePage, team);
      await learned(norolePage);
      const seen = await review(norolePage);
      note('the member with no role sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.noRole);
      assert.deepEqual(seen.tabs, []);
      assert.equal(seen.role, 'none');
      assert.equal(seen.panelHidden, true);
      await shot(norolePage, 'team-rob-9-no-role');
    });

    await check('the appraisal workspace of a team task has the button of the review, next to the way to the personal tool', async () => {
      await appraisalWorkspace(coderPage, team, coder.token);
      const button = coderPage.locator('#rfAppraisal button', { hasText: SENTENCES.zh.go });
      assert.equal(await button.count(), 1, 'one button of the review');
      assert.equal(await button.isVisible(), true);
      const order = await coderPage.evaluate(([text, legacyText]) => {
        const buttons = [...document.querySelectorAll('#rfAppraisal button')];
        const legacy = buttons.findIndex(node => node.textContent.trim() === legacyText);
        const teamButton = buttons.findIndex(node => node.textContent.trim() === text);
        return { legacy, teamButton };
      }, [SENTENCES.zh.go, SENTENCES.zh.legacy]);
      note('where the button sits', order);
      assert.ok(order.legacy >= 0 && order.teamButton === order.legacy + 1, 'right after the way to the personal tool');
      await button.click();
      await waitFor(coderPage, selector => !document.querySelector(selector).classList.contains('an-view-hidden'),
        'the review is shown', { arg: CARD });
      assert.equal(await hashIs(coderPage, 'team-rob'), true);
    });

    /* ---- the coder writes assessments (the list of the coder's own, the form, the draft, the mark
     * of an older version of the result, one assessment per result scope and tool) ---- */
    const RECORDS = '/analysis/risk-of-bias/v2/shared';
    const field = name => `[data-an-team-field="${name}"]`;
    const listRows = page => page.evaluate(() => [...document.querySelectorAll('#anTeamRobMine tbody tr')]
      .map(row => [...row.querySelectorAll('td')].slice(0, 3).map(cell => cell.textContent.trim())));
    /* The saves the page sends to the records of the review, in order. */
    const sentWrites = page => {
      const sent = [];
      page.on('request', request => {
        if (request.method() !== 'GET' && new URL(request.url()).pathname.includes(RECORDS)) sent.push(request.method());
      });
      return sent;
    };
    async function confirmDialog(page) {
      await page.locator('#rf-confirm-dialog .b-exc').waitFor({ state: 'visible', timeout: 8000 });
      await page.locator('#rf-confirm-dialog .b-exc').click();
    }
    const DOMAINS = ['randomization process', 'deviations from intended interventions', 'missing outcome data', 'measurement of outcome', 'selection of reported result'];
    async function fillJudgements(page) {
      for (const key of DOMAINS) {
        await page.locator(field('domain:' + key)).selectOption('low');
        await page.locator(field('rationale:' + key)).fill('Allocation was concealed and matched between the arms.');
      }
      await page.locator(field('overall')).selectOption('low');
      await page.locator(field('overall_rationale')).fill('No domain raises a concern.');
    }
    const openFormOfRow = async (page, action) => {
      await page.locator('#anTeamRobAct-0-' + action).click();
      await waitFor(page, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the assessment');
    };
    /* The page is reloaded and the review opened again, as the coder would after a while. */
    const openAgain = async (page, task) => {
      await page.reload();
      await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
      await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
      await pickTheTask(page, task);
      await learned(page);
      await review(page);
    };
    /* Two studies with one result each in one result scope, made through the API as the owner: the
     * catalog of the review reads the owner's library, so these are what a coder may assess. */
    async function reviewResults(task, token) {
      const keys = (await must(task.base + '/articles', { token })).articles.map(article => article.zotero_key);
      const studies = (await must(task.base + '/analysis/studies', { token })).studies;
      for (const [id, label, at] of [['TR-S1', 'River study', 0], ['TR-S2', 'Mountain study', 1]]) {
        if (!studies.some(study => study.id === id)) {
          await must(task.base + '/analysis/studies', { method: 'POST', token, body: { id, label, reports: [keys[at]] } });
        }
      }
      const effect = (study, at, estimate) => ({ study_id: study, comparison: 'Treatment vs control', outcome: 'Mortality', timepoint: '12 months',
        measure: 'MD', estimate, se: 0.2, source_key: keys[at], effect_direction: 'first_vs_second' });
      for (const [study, at, estimate] of [['TR-S1', 0, 1.0], ['TR-S2', 1, 1.5]]) await must(task.base + '/analysis/effects', { method: 'POST', token, body: effect(study, at, estimate) });
      return { keys, effect };
    }

    let mine, seeded;
    await check('the coder sees the list of the coder\'s own assessments: the result scope, every study of it, and the form of a new assessment', async () => {
      seeded = await reviewResults(team, owner.token);
      mine = await open(browser, coder.token);
      pages.push(mine);
      await pickTheTask(mine, team);
      await learned(mine);
      await review(mine);
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder\'s own assessments');
      assert.deepEqual(await mine.evaluate(() => [...document.querySelectorAll('#anTeamRobMine th')].map(cell => cell.textContent)), ['研究', '评价工具', '状态', '操作']);
      assert.deepEqual(await listRows(mine), [['River study', '—', '未评'], ['Mountain study', '—', '未评']]);
      assert.equal(await mine.locator('#anTeamRobScope option:checked').textContent(), 'Treatment vs control · Mortality · 12 months');
      await shot(mine, 'team-rob-13-mine-list');
      await openFormOfRow(mine, 'start');
      assert.equal(await mine.locator(field('study')).inputValue(), 'TR-S1', 'the study of the row is chosen');
      assert.equal(await mine.evaluate(() => document.activeElement === document.querySelector('[data-an-team-field="study"]')), true, 'the focus falls on the first field');
      assert.equal(await mine.locator(field('source')).inputValue(), seeded.keys[0], 'the one report of the study is cited');
      assert.equal(await mine.locator('#anTeamRobForm input[type="checkbox"]').first().isChecked(), true, 'the result is linked at its current version');
      assert.match(await mine.locator(field('links')).textContent(), /结果 \d+（当前版本：第 1 版） · MD · River study/);
      await shot(mine, 'team-rob-14-mine-form-new');
    });

    await check('what is left empty is marked red and nothing is sent; filled in, the assessment is saved and listed as revision 1', async () => {
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.querySelector('[data-an-team-field="tool"]').getAttribute('aria-invalid') === 'true', 'the tool is marked');
      assert.equal(await mine.locator('#anTeamRobFormStatus').textContent(), '请填写：评估工具和版本');
      assert.equal(await mine.evaluate(() => document.activeElement === document.querySelector('[data-an-team-field="tool"]')), true, 'the focus is on the field that is wrong');
      await mine.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobForm [aria-invalid="true"]').length >= 12, 'every empty judgement is marked');
      assert.equal(await mine.locator('#anTeamRobForm [aria-invalid="true"]').count(), 12, 'five domains, five rationales, the overall judgement and its basis');
      assert.equal(await mine.evaluate(() => document.activeElement === document.querySelector('[data-an-team-field="domain:randomization process"]')), true,
        'the focus jumps to the first field that is wrong');
      const said = await mine.locator('#anTeamRobFormStatus').textContent();
      note('what is said about the first empty field', said);
      assert.match(said, /^请选择「.+」的判定。$/);
      await shot(mine, 'team-rob-15-mine-form-red');
      await fillJudgements(mine);
      await mine.locator(field('locator')).fill('Table 2, page 5');
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden && document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent === '第 1 版', 'the assessment is saved and listed');
      assert.deepEqual(sent, ['POST'], 'one request, and none while a field was empty');
      assert.deepEqual(await listRows(mine), [['River study', 'RoB 2 · 2019-08-22 · 分配效应', '第 1 版'], ['Mountain study', '—', '未评']]);
      assert.equal(await mine.locator('#anTeamRobMineStatus').textContent(), '评估已保存；可在下方核对已存内容。');
      const own = await must(team.base + RECORDS, { token: coder.token });
      note('what the list of the records answers the coder', own.records.map(row => [row.revision, row.reviewer_id, row.framework, row.result_links.length]));
      assert.equal(own.records.length, 1);
      assert.equal(own.records[0].revision, 1);
      assert.equal(own.records[0].reviewer_id, coder.username);
      assert.equal(typeof own.records[0].result_links[0].effect_version_id, 'string', 'the version of a link is text, as the contract asks');
      assert.equal(own.records[0].source.locator, 'Table 2, page 5');
      await shot(mine, 'team-rob-16-mine-list-saved');
    });

    await check('the coder revises it from the list: the form comes filled, the change is saved as revision 2, and the adjudicator\'s account is answered revision 2', async () => {
      const sent = sentWrites(mine);
      await openFormOfRow(mine, 'edit');
      assert.equal(await mine.locator(field('study')).count(), 0, 'the study is no field of a revision');
      assert.match(await mine.locator('#anTeamRobForm').textContent(), /研究: River study/);
      assert.equal(await mine.locator(field('rationale:randomization process')).inputValue(), 'Allocation was concealed and matched between the arms.');
      await mine.locator(field('rationale:deviations from intended interventions')).fill('Revised after a second look at the protocol.');
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden && document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent === '第 2 版', 'the revision is listed');
      assert.deepEqual(sent, ['PATCH'], 'a revision, not another assessment');
      await shot(mine, 'team-rob-17-mine-list-revised');
      const seen = await must(team.base + RECORDS, { token: adjudicator.token });
      note('what the list of the records answers the adjudicator', seen.records.map(row => [row.revision, row.reviewer_id, row.domains['deviations from intended interventions'].rationale]));
      assert.equal(seen.records.length, 1);
      assert.equal(seen.records[0].revision, 2);
      assert.equal(seen.records[0].reviewer_id, coder.username);
      assert.equal(seen.records[0].domains['deviations from intended interventions'].rationale, 'Revised after a second look at the protocol.');
    });

    await check('one assessment per person per result scope and tool: the form says so and sends nothing', async () => {
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobNew').click();
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form of a new assessment');
      await mine.locator(field('study')).selectOption({ label: 'River study' });
      await mine.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      await mine.locator('#anTeamRobAct-0-clash').waitFor({ state: 'visible', timeout: 8000 });
      assert.match(await mine.locator('#anTeamRobAct-0-clash').evaluate(button => button.parentElement.textContent), /^你在这个范围、这个工具下已经有一份评估。要改内容请点「修改」。/);
      await fillJudgements(mine);
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobFormStatus').textContent.includes('已经有一份评估'), 'the form says the assessment is there');
      assert.deepEqual(sent, [], 'no second assessment is sent');
      assert.equal(await mine.locator(field('tool')).getAttribute('aria-invalid'), 'true');
      await shot(mine, 'team-rob-18-mine-one-per-scope');
      /* Cancel: what was typed is given up only on the owner's word. */
      await mine.locator('#anTeamRobCancel').click();
      await confirmDialog(mine);
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden, 'the form folds');
      assert.equal((await must(team.base + RECORDS, { token: coder.token })).records.length, 1);
    });

    await check('an assessment linked to an older version of its result says so, and is updated to the current version as its next revision', async () => {
      /* The owner saves the same result again: a second, current version of it (the catalog numbers
       * versions across every result, so the current one is read from the catalog). */
      await must(team.base + '/analysis/effects', { method: 'POST', token: owner.token, body: seeded.effect('TR-S1', 0, 1.1) });
      const catalog = await must(team.base + '/analysis/risk-of-bias/v2/shared/catalog', { token: coder.token });
      const current = catalog.strata.flatMap(stratum => stratum.results).find(item => item.study_id === 'TR-S1' && item.is_current);
      assert.ok(current, 'the catalog knows the current version of the result');
      const now = String(current.effect_version_id);
      assert.notEqual(now, '1', 'the result has a newer version than the assessment links');
      await go(mine, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      await go(mine, { page: 'analysis', group: 'data', tool: 'team-rob' });
      await waitFor(mine, () => document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent.includes('关联的是旧版本'), 'the list says the assessment is behind');
      assert.equal(await mine.locator('#anTeamRobMine tbody tr:first-child .an-team-rob-state').textContent(), `第 2 版 关联的是旧版本（第 1 版，当前第 ${now} 版）`);
      await shot(mine, 'team-rob-19-mine-stale');
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobAct-0-relink').click();
      await waitFor(mine, () => document.querySelector('#anTeamRobMine tbody tr .an-team-rob-state').textContent === '第 3 版', 'updated, and listed as its next revision');
      assert.deepEqual(sent, ['PATCH']);
      const own = await must(team.base + RECORDS, { token: coder.token });
      assert.equal(own.records[0].revision, 3);
      assert.equal(String(own.records[0].result_links[0].effect_version_id), now, 'linked to the current version');
    });

    await check('a form that was not saved is put back on screen after the page is reloaded, and can be given up', async () => {
      await openFormOfRow(mine, 'edit');
      await mine.locator(field('rationale:missing outcome data')).fill('Typed, then the page was reloaded.');
      await openAgain(mine, team);
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form is back');
      assert.equal(await mine.locator(field('rationale:missing outcome data')).inputValue(), 'Typed, then the page was reloaded.');
      assert.equal(await mine.locator('#anTeamRobMineStatus').textContent(), '已恢复当前任务和账号的未保存评估。');
      assert.equal(await mine.locator('#anTeamRobDiscard').isVisible(), true);
      await shot(mine, 'team-rob-20-mine-draft-restored');
      await mine.locator('#anTeamRobDiscard').click();
      await confirmDialog(mine);
      await waitFor(mine, () => document.querySelector('[data-an-team-field="rationale:missing outcome data"]').value === 'Allocation was concealed and matched between the arms.',
        'the draft is given up and the form is what was saved');
      assert.equal(await mine.locator('#anTeamRobDiscard').isVisible(), false);
      assert.equal(await mine.evaluate(() => Object.keys(sessionStorage).filter(key => key.startsWith('rf_team_rob_draft:')).length), 0, 'no draft is left');
      await mine.locator('#anTeamRobCancel').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden, 'the form folds without a question');
    });

    await check('the same on an English interface: the list and the form of a revision speak English', async () => {
      const englishMine = await open(browser, coder.token, { language: 'en' });
      pages.push(englishMine);
      await pickTheTask(englishMine, team);
      await learned(englishMine);
      await review(englishMine);
      await waitFor(englishMine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder\'s own assessments');
      assert.deepEqual(await englishMine.evaluate(() => [...document.querySelectorAll('#anTeamRobMine th')].map(cell => cell.textContent)), ['Study', 'Appraisal tool', 'Status', 'Actions']);
      assert.deepEqual(await listRows(englishMine), [['River study', 'RoB 2 · 2019-08-22 · Assignment effect', 'Revision 3'], ['Mountain study', '—', 'Not assessed']]);
      await openFormOfRow(englishMine, 'edit');
      assert.equal(await englishMine.locator('#anTeamRobSave').textContent(), 'Save');
      assert.equal(await englishMine.locator('#anTeamRobCancel').textContent(), 'Cancel');
      await shot(englishMine, 'team-rob-21-english-mine-form');
    });

    await check('no script error on the way', async () => {
      for (const opened of pages) assert.deepEqual(opened.pageErrors, [], opened.pageErrors.join('\n'));
    });

    let english;
    await check('the same on an English interface', async () => {
      english = await open(browser, adjudicator.token, { language: 'en' });
      pages.push(english);
      await pickTheTask(english, team);
      await learned(english);
      const seen = await review(english);
      note('the adjudicator sees in English', seen);
      assert.equal(seen.banner, SENTENCES.en.adjudicator);
      assert.deepEqual(seen.tabs, SENTENCES.en.view);
      await shot(english, 'team-rob-10-english-adjudicator');
      await go(english, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      assert.equal(await english.locator('#anRobTeamNotice span').textContent(), SENTENCES.en.notice);
      assert.equal(await english.locator('#anRobTeamOpen').textContent(), SENTENCES.en.go);
      await shot(english, 'team-rob-11-english-personal-tool');
    });

    let arabic;
    await check('the name of the review is in Arabic on an Arabic interface', async () => {
      arabic = await open(browser, coder.token, { language: 'ar' });
      pages.push(arabic);
      await pickTheTask(arabic, team);
      await learned(arabic);
      await catalog(arabic);
      assert.equal((await arabic.locator(ITEM).textContent()).trim(), SENTENCES.ar.name);
      await shot(arabic, 'team-rob-12-arabic-catalog');
    });

    let older;
    await check('an older server whose answer has no item for the switch shows the review', async () => {
      older = await open(browser, coder.token, { beforeGoto: async context => {
        await context.route('**/api/runtime', async route => {
          const response = await route.fetch();
          const json = await response.json();
          delete json.team_rob_page;
          await route.fulfill({ response, json });
        });
      } });
      pages.push(older);
      await pickTheTask(older, team);
      const word = await learned(older);
      assert.equal(word.on, true, 'not told otherwise: the review is shown');
      const list = await catalog(older);
      assert.equal(await shown(older, ITEM), true);
      assert.equal(list.count, `共 ${list.tools} 个方法入口`);
      const seen = await review(older);
      assert.equal(seen.banner, SENTENCES.zh.coder);
    });

    /* ---- the blind review: what one coder wrote is nowhere for another coder ----
     * A second coder is invited to the team. The first coder (``coder``) records an assessment whose
     * rationale holds a word of its own; the second coder records one of the second coder's own with
     * another word. Then: on the second coder's page neither the first coder's word nor the first
     * coder's record is to be found, the answers the review routes gave that page hold the second
     * coder's own assessment and nothing of anyone else's, and there is no tab of the adjudicator;
     * while that page is open the first coder writes again and the page is told of a change in the
     * team, and nothing of the new word reaches it either; in the second coder's own session (the
     * token of that page) every route of the adjudicator refuses the coder and the routes of the
     * personal tool answer nothing of the team; the adjudicator's session is answered the first
     * coder's assessment with the word. */
    const other = Object.assign(await account('team-coder2' + run), { business: 'coder' });
    const wordOf = name => name + '-' + hex(6);
    const wordA = wordOf('Aurora'), wordB = wordOf('Borealis');
    await must(team.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: other.username, role: 'coder' } });
    await must(team.base + '/collaboration/business-role/' + other.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
    await must('/api/tasks?include_archived=true', { token: other.token });
    await must(team.base + '/team-progress', { token: other.token });
    /* The word of a run is put in the rationale of one domain and in the basis of the overall judgement. */
    async function fillWithWord(page, word) {
      await page.locator(field('tool')).selectOption({ label: 'RoB 2 · 2019-08-22 · 分配效应' });
      for (const key of DOMAINS) {
        await page.locator(field('domain:' + key)).selectOption('low');
        await page.locator(field('rationale:' + key)).fill('Judged on the coder\'s own reading of the report.');
      }
      await page.locator(field('rationale:missing outcome data')).fill('Outcome data were complete in both arms; see ' + word + '.');
      await page.locator(field('overall')).selectOption('low');
      await page.locator(field('overall_rationale')).fill('No domain raises a concern (' + word + ').');
    }
    const startSecondStudy = async page => {
      await settled(page, 'coder');
      await page.locator('#anTeamRobAct-1-start').click();
      await waitFor(page, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the assessment');
      assert.equal(await page.locator(field('study')).inputValue(), 'TR-S2', 'the form is for the study of the second row');
    };
    const secondSaved = page => waitFor(page, () => document.getElementById('anTeamRobForm').hidden
      && document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state').textContent === '第 1 版',
      'the assessment of the Mountain study is saved and listed as revision 1');

    let recordA;
    /* What the list of the records answers an account (the API, not the page): the assessment of
     * one study by one coder, or null. */
    const listedTo = async (token, study, whose) => (await must(team.base + RECORDS, { token })).records
      .find(row => row.study_id === study && row.reviewer_id === whose) || null;
    await check('the first coder records an assessment whose rationale holds a word of its own', async () => {
      await review(mine);
      await settled(mine, 'coder');
      await waitFor(mine, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the coder\'s own assessments');
      await startSecondStudy(mine);
      await fillWithWord(mine, wordA);
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobSave').click();
      await secondSaved(mine);
      assert.deepEqual(sent, ['POST'], 'one request records it');
      recordA = await listedTo(coder.token, 'TR-S2', coder.username);
      assert.ok(recordA, 'the assessment is in the list its own coder is answered');
      assert.ok(JSON.stringify(recordA).includes(wordA), 'with the word');
      await shot(mine, 'team-rob-22-blind-first-coder-word');
    });

    let pageB, recordB, everything;
    await check('the second coder\'s page holds nothing of the first coder\'s assessment: not the word, not the record in the answers the page got, and no tab of the adjudicator', async () => {
      /* The owner keeps a legacy personal record of the same result scope: the adjudicator's answer
       * has it, so a coder's empty list of legacy records is a real answer and not an empty task. */
      const legacy = await must(team.base + '/analysis/risk-of-bias', { method: 'PUT', token: owner.token, body: {
        study_id: 'TR-S2', comparison: 'Treatment vs control', outcome: 'Mortality', timepoint: '12 months', framework: 'RoB 2',
        domains: Object.fromEntries(DOMAINS.map(key => [key, {judgement: 'low', rationale: 'The owner\'s legacy personal record.'}])),
        overall: 'low', overall_rationale: 'The owner\'s legacy personal record.', source_key: seeded.keys[1] } });
      assert.equal(legacy.assessments.length, 1, 'the owner\'s legacy record is kept');
      pageB = await open(browser, other.token, { beforeGoto: recordPushes });
      pages.push(pageB);
      const network = watchAnswers(pageB);
      /* From here on everything the server answers this page is kept as well. */
      everything = watchAnswers(pageB, { every: true });
      await pickTheTask(pageB, team);
      await learned(pageB);
      const seen = await review(pageB);
      await settled(pageB, 'coder');
      note('the second coder sees', seen);
      assert.equal(seen.banner, SENTENCES.zh.coder);
      assert.deepEqual(seen.tabs, [SENTENCES.zh.mine],
        'no tab of the adjudicator: no progress, comparison, consensus, chart, sensitivity analysis or export');
      await waitFor(pageB, () => document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the list of the second coder\'s own assessments');
      assert.deepEqual(await listRows(pageB), [['River study', '—', '未评'], ['Mountain study', '—', '未评']],
        'the first coder\'s assessment of the Mountain study is not a row of the second coder\'s list');
      await shot(pageB, 'team-rob-23-blind-second-coder-list');
      /* The second coder records an assessment of the same study, with a word of the second coder's own,
       * and the page is opened again as after a while. */
      await startSecondStudy(pageB);
      await fillWithWord(pageB, wordB);
      await pageB.locator('#anTeamRobSave').click();
      await secondSaved(pageB);
      await openAgain(pageB, team);
      await settled(pageB, 'coder');
      await waitFor(pageB, () => document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state')?.textContent === '第 1 版', 'the list of the second coder after the reload');
      await pageB.locator('#anTeamRobAct-1-edit').click();
      await waitFor(pageB, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the second coder\'s own assessment');
      await network.settle();
      /* The word of the first coder is nowhere; the second coder's own word is where it belongs (in the
       * form of the second coder's own assessment), so the search is a real one. */
      const nowhere = await wordOnPage(pageB, wordA), ownWord = await wordOnPage(pageB, wordB);
      note('the words on the page of the second coder', {firstCodersWord: nowhere, secondCodersWord: ownWord});
      assert.deepEqual(nowhere, {markup: false, fields: false, storage: false}, 'the word of the first coder is nowhere on the page');
      assert.deepEqual(ownWord, {markup: false, fields: true, storage: false}, 'the second coder\'s own word is in the second coder\'s own form');
      /* What the review routes answered this page. */
      const routes = [...new Set(network.answers.map(answer => answer.route.slice(answer.route.indexOf('/risk-of-bias/v2/shared') + '/risk-of-bias/v2/shared'.length)))].sort();
      note('the routes of the review the second coder\'s page was answered by', routes);
      assert.deepEqual(routes, ['', '/catalog'], 'the page of a coder asks the catalog and the list of the records, and no other route of the review');
      const listed = network.answers.filter(answer => answer.method === 'GET' && answer.route.endsWith(RECORDS));
      assert.ok(listed.length >= 2, 'the list was asked for before the assessment and again after the reload');
      const last = JSON.parse(listed.at(-1).text);
      note('what the list of the records answered the second coder', last.records.map(row => [row.reviewer_id, row.study_id, row.revision]));
      assert.deepEqual(last.records.map(row => [row.reviewer_id, row.study_id, row.revision]), [[other.username, 'TR-S2', 1]],
        'the second coder\'s own assessment, and nobody else\'s');
      recordB = last.records[0];
      assert.ok(last.records[0].domains['missing outcome data'].rationale.includes(wordB), 'with the second coder\'s own word');
      assert.deepEqual(last.legacy_pending, [], 'no legacy record is given to a coder');
      for (const answer of network.answers) {
        assert.equal(answer.text.includes(wordA), false, `the answer of ${answer.method} ${answer.route.slice(-24)} holds the word of the first coder`);
        assert.equal(answer.text.includes(recordA.record_id), false, `the answer of ${answer.method} ${answer.route.slice(-24)} holds the first coder\'s record`);
      }
      const catalogAnswer = JSON.parse(network.answers.filter(answer => answer.route.endsWith('/catalog')).at(-1).text);
      assert.equal(catalogAnswer.me.can_submit, true);
      assert.equal(catalogAnswer.me.can_reconcile, false, 'the catalog tells the coder the coder may not read everything');
      assert.deepEqual(catalogAnswer.assessors, [], 'a coder is not told who the assessors are');
      assert.equal(catalogAnswer.assessor_count, 2, 'only how many there are');
      await shot(pageB, 'team-rob-24-blind-second-coder-own-form');
    });

    await check('while the page of the second coder is open, the first coder writes again: nothing of it reaches that page, neither through the answers nor through what the server pushes', async () => {
      const later = wordOf('Aurora');
      /* The first coder revises the assessment: another word goes in. */
      await review(mine);
      await settled(mine, 'coder');
      await mine.locator('#anTeamRobAct-1-edit').click();
      await waitFor(mine, () => !document.getElementById('anTeamRobForm').hidden, 'the form of the first coder\'s assessment');
      await mine.locator(field('rationale:selection of reported result')).fill('The report followed its plan; see ' + later + '.');
      const sent = sentWrites(mine);
      await mine.locator('#anTeamRobSave').click();
      await waitFor(mine, () => document.getElementById('anTeamRobForm').hidden
        && document.querySelector('#anTeamRobMine tbody tr:nth-child(2) .an-team-rob-state').textContent === '第 2 版', 'the revision is saved and listed');
      assert.deepEqual(sent, ['PATCH']);
      recordA = await listedTo(coder.token, 'TR-S2', coder.username);
      assert.ok(JSON.stringify(recordA).includes(later), 'the second word is in the revision');
      /* Something the server does push to the team: a role is given to the member who had none. The
       * page of the second coder is told of it (the card does not ask the review again for that: it
       * listens for another word, which only the owner's own page says). Then, as the one who asks
       * would after a while, the card is left and come back to: the review is asked again, and what
       * is looked at below is read once the list of the records was answered once more. */
      const lists = () => everything.answers.filter(answer => answer.method === 'GET' && answer.route.endsWith(RECORDS)).length;
      const listsBefore = lists(), answeredBefore = everything.answers.length;
      await must(team.base + '/collaboration/business-role/' + norole.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
      await waitFor(pageB, () => (window.__pushes || []).some(push => push.data.includes('team-role-changed')),
        'the page of the second coder is told of the team', { timeout: 15000 });
      await go(pageB, { page: 'analysis', group: 'data', tool: 'risk-of-bias' });
      await go(pageB, { page: 'analysis', group: 'data', tool: 'team-rob' });
      let again = { lists: lists() };
      for (let attempt = 0; attempt < 100 && again.lists <= listsBefore; attempt++) { await sleep(150); again.lists = lists(); }
      assert.ok(again.lists > listsBefore, `the page asked the list of the records again (${JSON.stringify(again)})`);
      await everything.settle();
      await waitFor(pageB, () => window.AnalysisRobShared.role() === 'coder'
        && document.querySelectorAll('#anTeamRobMine tbody tr').length >= 2, 'the card of the second coder is back with its list');
      await settled(pageB, 'coder');
      /* A moment of quiet, then what was answered in it is read to the end. */
      await pageB.waitForTimeout(800);
      await everything.settle();
      const pushed = await pageB.evaluate(() => window.__pushes);
      const answered = everything.answers.slice(answeredBefore);
      note('what the server answered and pushed to the page of the second coder meanwhile',
        { pushed: pushed.map(push => push.type + ' ' + push.data), answered: [...new Set(answered.map(answer => answer.route.replace(/^.*\/api\//, '/api/')))].sort() });
      assert.ok(pushed.length >= 1, 'events do reach this page: the search of what was pushed is a real one');
      assert.ok(answered.length >= 2, 'the page asked again: the search of what was answered is a real one');
      /* Everything the server ever answered this page since it was opened, and everything it pushed. */
      const words = [wordA, later], ids = [recordA.record_id];
      for (const text of [...pushed.map(push => push.data), ...everything.answers.map(answer => answer.text)]) {
        for (const word of words) assert.equal(text.includes(word), false, 'neither word of the first coder is pushed or answered to the second coder');
        for (const id of ids) assert.equal(text.includes(id), false, 'the record of the first coder is neither');
      }
      assert.deepEqual(await listRows(pageB), [['River study', '—', '未评'], ['Mountain study', 'RoB 2 · 2019-08-22 · 分配效应', '第 1 版']],
        'the list of the second coder is what it was');
      assert.deepEqual(await wordOnPage(pageB, wordA), { markup: false, fields: false, storage: false });
      await shot(pageB, 'team-rob-25-blind-second-coder-after-push');
    });

    await check('the second coder, in the coder\'s own session, is refused by every route of the adjudicator: 403 on the first coder\'s record, the chart, the consensus, the sensitivity analysis and the saved analyses', async () => {
      /* Each check stands on its own: when an earlier one stopped early, its records are read here. */
      recordA = recordA || await listedTo(coder.token, 'TR-S2', coder.username);
      recordB = recordB || await listedTo(other.token, 'TR-S2', other.username);
      const tried = await pageB.evaluate(async ({ taskId, record, own, word }) => {
        const call = async (route, options = {}) => {
          const response = await fetch('/api/tasks/' + taskId + '/analysis/risk-of-bias/v2/shared' + route, { ...options,
            headers: { Authorization: 'Bearer ' + sessionStorage.getItem('rf_token'), 'Content-Type': 'application/json' } });
          let body = null;
          try { body = await response.json(); } catch (_) {}
          /* A refusal carries its code under "detail", as the host wraps every HTTPException. */
          return { status: response.status, code: body?.error_code || body?.detail?.error_code || null, body };
        };
        const copy = value => JSON.parse(JSON.stringify(value));
        const post = body => ({ method: 'POST', body: JSON.stringify(body) });
        const ref = { result_id: own.result_links[0].result_id, effect_version_id: Number(own.result_links[0].effect_version_id) };
        const scope = { study_id: own.study_id, comparison: own.comparison, outcome: own.outcome, timepoint: own.timepoint,
          framework: own.framework, tool_version: own.tool_version, variant: own.variant };
        const domains = copy(record.domains);
        domains['missing outcome data'].rationale = 'Rewritten by another coder (' + word + ').';
        const assessment = { record_kind: 'consensus', consensus_set_id: 'tried-by-a-coder', consensus_rationale: 'tried by a coder',
          ...scope, result_links: copy(own.result_links), domains: copy(own.domains), overall: copy(own.overall) };
        /* The routes of the personal tool (no "shared" in their address) read the library of the one
         * who asks; in a team task that is not the owner's library the team's records live in. */
        const personal = async route => {
          const response = await fetch('/api/tasks/' + taskId + route,
            { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('rf_token') } });
          let body = null;
          try { body = await response.json(); } catch (_) {}
          return { status: response.status, body };
        };
        return {
          list: await call(''),
          firstCodersRecord: await call('/' + encodeURIComponent(record.record_id) + '?expected_revision=' + record.revision,
            { method: 'PATCH', body: JSON.stringify({ domains }) }),
          chart: await call('/chart', post({ ...scope, result_refs: [ref], selector: { kind: 'consensus', consensus_set_id: 'none' }, statistical_unit: 'study' })),
          consensus: await call('/consensus', post({ source_record_ids: [record.record_id, own.record_id], assessment })),
          consensusRevision: await call('/consensus/none?expected_revision=1', { method: 'PATCH',
            body: JSON.stringify({ source_record_ids: [record.record_id, own.record_id], assessment }) }),
          sensitivity: await call('/sensitivity', post({ ...scope, result_refs: [ref], selector: { kind: 'consensus', consensus_set_id: 'none' },
            judgement_target: 'overall', exclude_judgements: ['high'], model: 'random', ci_method: 'normal' })),
          savedAnalyses: await call('/runs'),
          savedAnalysis: await call('/runs/none'),
          export: await call('/runs/none/export?format=csv'),
          personalLegacy: await personal('/analysis/risk-of-bias'),
          personalRecords: await personal('/analysis/risk-of-bias/v2'),
        };
      }, { taskId: team.taskId, record: recordA, own: recordB, word: wordB });
      note('what the routes answer the second coder', Object.fromEntries(Object.entries(tried)
        .map(([name, answer]) => [name, answer.status + ' ' + (answer.code ?? '')])));
      assert.equal(tried.list.status, 200, 'the list is answered to a coder');
      assert.deepEqual(tried.list.body.records.map(row => row.reviewer_id), [other.username], 'with the coder\'s own assessments only: the read of everyone\'s records is filtered, not refused');
      assert.equal(JSON.stringify(tried.list.body).includes(wordA), false);
      assert.equal(tried.firstCodersRecord.status, 403, 'another coder\'s record cannot be revised');
      assert.equal(tried.firstCodersRecord.code, 'reviewer_forbidden');
      for (const name of ['chart', 'consensus', 'consensusRevision', 'sensitivity', 'savedAnalyses', 'savedAnalysis', 'export']) {
        assert.equal(tried[name].status, 403, name + ' is refused to a coder');
        assert.equal(tried[name].code, 'rob_access_denied', name + ' is refused before anything is read');
      }
      for (const name of ['personalLegacy', 'personalRecords']) {
        assert.equal(tried[name].status, 200, name + ' is answered');
        assert.equal(JSON.stringify(tried[name].body).includes(wordA), false, name + ' holds nothing of the first coder\'s assessment');
        assert.equal(JSON.stringify(tried[name].body).includes(recordA.record_id), false, name + ' holds nothing of the first coder\'s record');
      }
      assert.deepEqual(tried.personalRecords.body.records, [], 'the personal records of the second coder hold nothing of the team');
      assert.deepEqual(tried.personalRecords.body.legacy_pending, []);
      assert.equal(tried.personalLegacy.body.assessments.length, 0, 'and the owner\'s legacy record is not there either');
    });

    await check('the adjudicator\'s session is answered the first coder\'s assessment with its word, the second coder\'s, and the legacy record of the owner', async () => {
      recordA = recordA || await listedTo(coder.token, 'TR-S2', coder.username);
      recordB = recordB || await listedTo(other.token, 'TR-S2', other.username);
      const answered = await adjudicatorPage.evaluate(async taskId => {
        const response = await fetch('/api/tasks/' + taskId + '/analysis/risk-of-bias/v2/shared',
          { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('rf_token') } });
        return { status: response.status, body: await response.json() };
      }, team.taskId);
      assert.equal(answered.status, 200);
      const by = name => answered.body.records.filter(row => row.reviewer_id === name);
      note('what the list of the records answers the adjudicator', answered.body.records.map(row => [row.reviewer_id, row.study_id, row.revision]));
      assert.ok(by(coder.username).some(row => row.record_id === recordA.record_id && JSON.stringify(row).includes(wordA)),
        'the first coder\'s assessment, with the word');
      assert.ok(by(other.username).some(row => row.record_id === recordB.record_id && JSON.stringify(row).includes(wordB)),
        'the second coder\'s assessment, with its word');
      assert.equal(answered.body.legacy_pending.length, 1, 'and the legacy record of the owner');
      await review(adjudicatorPage);
      await settled(adjudicatorPage, 'reconciler');
      await shot(adjudicatorPage, 'team-rob-26-blind-adjudicator');
    });
    await check('no script error on the way either', async () => {
      for (const opened of pages) assert.deepEqual(opened.pageErrors, [], opened.pageErrors.join('\n'));
    });
    }
  } finally {
    await closePages(pages);
    await browser.close();
  }
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, results }));
  if (results.some(result => result.ok === false)) process.exit(1);
}

main().catch(error => {
  console.error(String((error && error.stack) || error));
  const failed = results.filter(result => result.ok === false).length;
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, failed,
    results: [...results, { name: 'the run itself', ok: false, message: String(error) }] }));
  process.exit(1);
});
