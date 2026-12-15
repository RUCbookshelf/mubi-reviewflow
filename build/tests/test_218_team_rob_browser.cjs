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
 *  - an older server whose /api/runtime has no item for the switch shows the review.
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
async function closePages(pages) {
  for (const opened of pages) await opened.context().close().catch(() => {});
}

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
