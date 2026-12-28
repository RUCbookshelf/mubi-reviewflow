'use strict';
/*
 * Real-browser gate of the small page entries of 2.1.8 over real endpoints:
 *  - a coding dimension gets a description (coding scheme page) and it survives
 *    a reload; the description dialog speaks English with an English interface;
 *  - a work assignment is revoked from the assignment history, behind a
 *    confirmation that says what a revocation does; cancelling sends nothing;
 *  - the search strategy appendix is gated on final strategies (disabled with a
 *    reason) and, once one exists, downloads the file the server names;
 *  - the appraisal team card shows the reviewer agreement (real kappa with two
 *    raters, the too-few-raters note with one) and the export saves a CSV;
 *  - a member removed from one of two tasks of the same name is told so and
 *    only that task leaves their list (the notice goes by the task id).
 *
 * Accounts, tasks, roles, finalized strategies and appraisal records are
 * prepared through the API; everything under test goes through the pages.
 *
 * Run (build/tests/test_218_small_page_entries_browser.py starts and stops an
 * isolated server-mode instance and skips honestly when Playwright is not
 * configured):
 *   REVIEWFLOW_SMALL_ENTRIES_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_SMALL_ENTRIES_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_small_page_entries_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_SMALL_ENTRIES_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_SMALL_ENTRIES_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_SMALL_ENTRIES_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'small-entries', 'artifacts');
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_SMALL_ENTRIES_URL and REVIEWFLOW_SMALL_ENTRIES_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const RIS = `TY  - JOUR
TI  - Study One
AU  - Ada
DO  - 10.9999/small-entries.1
PY  - 2020
ER  -

TY  - JOUR
TI  - Study Two
AU  - Bob
DO  - 10.9999/small-entries.2
PY  - 2021
ER  -
`;

const results = [];
const errors = [];

async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 12).join('\n'));
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}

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
async function register(prefix) {
  const username = prefix + hex(3);
  const account = await must('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } });
  return { username, token: account.token, user_id: (account.user || {}).id ?? account.user_id };
}
async function createTask(token, name, { references = true } = {}) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name } });
  if (!references) return task.task_id;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'step2.ris');
  await must(`/api/tasks/${task.task_id}/import`, { method: 'POST', token, body: form });
  const deadline = Date.now() + 20000;
  let keys = [];
  while (Date.now() < deadline) {
    const listing = await must(`/api/tasks/${task.task_id}/articles`, { token });
    keys = (listing.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= 2) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(keys.length, 2, 'the task must hold the two synthetic references');
  return task.task_id;
}
async function articleKeys(token, taskId) {
  const listing = await must(`/api/tasks/${taskId}/articles`, { token });
  return (listing.articles || []).map(item => item.zotero_key).sort();
}
async function passBothStages(owner, member, taskId, keys) {
  // A team write waits until every member has decided the item upstream, so the
  // first stage runs for both accounts before any second stage.
  for (const token of [owner.token, member.token]) {
    for (const key of keys) {
      await must(`/api/tasks/${taskId}/decisions`, {
        method: 'POST', token, body: { zotero_key: key, decision: 'include', reason: '', notes: '' } });
    }
  }
  for (const token of [owner.token, member.token]) {
    for (const key of keys) {
      await must(`/api/tasks/${taskId}/stage2/decisions`, {
        method: 'POST', token, body: { zotero_key: key, decision: 'include', reason: '', notes: '' } });
    }
  }
}
async function grantRole(owner, member, taskId, role = 'coder') {
  const invitation = await must(`/api/tasks/${taskId}/collaboration/invite`, {
    method: 'POST', token: owner.token,
    body: { username: member.username, role },
  });
  /* Team writes run through the business-role gate; both participants need one. */
  const owner_id = (await must('/api/auth/me', { token: owner.token })).user_id;
  await must(`/api/tasks/${taskId}/collaboration/business-role/${owner_id}`, {
    method: 'PUT', token: owner.token, body: { business_role: 'coder' },
  });
  await must(`/api/tasks/${taskId}/collaboration/business-role/${member.user_id}`, {
    method: 'PUT', token: owner.token, body: { business_role: role },
  });
  return invitation;
}
async function rateArticle(token, taskId, key, tool, option) {
  const responses = {};
  for (const item of tool.items || []) responses[item.id] = option;
  return must(`/api/tasks/${taskId}/appraisal/${encodeURIComponent(key)}`, {
    method: 'PUT', token,
    body: { tool: tool.id, responses, comments: {}, note: '' },
  });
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
async function clickAgreementUntil(page, marker, timeout) {
  const deadline = Date.now() + timeout;
  let last = '';
  while (Date.now() < deadline) {
    last = await page.evaluate(() => (document.querySelector('#rfAppraisal') || {}).textContent || '');
    if (last.includes(marker)) return;
    await page.evaluate(() => {
      const button = [...document.querySelectorAll('#rfAppraisal button')]
        .find(node => node.textContent.includes('双评一致性'));
      if (button) button.click();
    });
    await page.waitForTimeout(1500);
  }
  throw new Error('timed out (agreement shows ' + JSON.stringify(last.slice(-300)) + ')');
}
async function shot(page, name) {
  await page.screenshot({ path: path.join(ARTIFACTS, name + '.png') });
  console.log('shot', name);
}
async function open(browser, token, { language = null } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  await page.addInitScript(() => {
    window.__toasts = [];
    const collect = () => {
      const box = document.getElementById('toasts');
      if (!box) return;
      for (const node of box.querySelectorAll('.toast')) {
        if (!window.__toasts.includes(node.textContent)) window.__toasts.push(node.textContent);
      }
    };
    new MutationObserver(collect).observe(document, { childList: true, subtree: true, characterData: true });
  });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks) && S.tasks.length > 0,
    'the session and task list are loaded');
  await page.waitForTimeout(800);
  return page;
}
async function openTasksTab(page) {
  await page.evaluate(() => go('home'));
  await page.locator('#wf-tab-tasks').click();
  await page.waitForTimeout(500);
}
async function pick(page, taskId) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
}
async function nav(page, destination) {
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const ok = await page.evaluate(target => go(target), destination);
    if (ok === true) {
      const shown = await waitFor(page, section => {
        const node = document.querySelector(`#appMain section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `page shown (${destination})`, { timeout: 5000, arg: destination }).catch(() => false);
      if (shown) { await page.waitForTimeout(500); return; }
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`navigation failed: ${destination}`);
}
const dialog = page => page.locator('#rf-confirm-dialog[open]');
const confirmButton = page => dialog(page).locator('.rf-confirm-actions button:last-child');
const cancelButton = page => dialog(page).locator('.rf-confirm-actions button:first-child');

/* ---------- the checks ---------- */
async function main() {
  const browser = await chromium.launch();
  const owner = await register('small-owner-');
  const member = await register('small-mate-');
  const openTasks = [];

  try {
    /* ===== coding scheme: description ===== */
    const schemeTask = await createTask(owner.token, 'small-scheme-' + hex(2), { references: false });
    await check('scheme: a dimension gets a description and keeps it after a reload', async () => {
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, schemeTask);
      await nav(page, 'scheme');
      await page.locator('#dimName').fill('人口');
      await page.locator('#dimOpts').fill('老年,青年');
      await page.locator('#addDimBtn').click();
      await waitFor(page, () => document.querySelectorAll('#dimBody tr').length === 1, 'the new dimension row');
      await page.locator('#dimBody tr button', { hasText: '描述' }).click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      assert.equal(await page.locator('#rf-confirm-title').textContent(), '编辑描述');
      assert.equal(await page.locator('#rf-confirm-message').textContent(), '维度的描述：');
      assert.equal(await dialog(page).locator('input').inputValue(), '');
      await dialog(page).locator('input').fill('60 岁以上人群');
      await confirmButton(page).click();
      await waitFor(page, () => document.getElementById('rf-confirm-dialog') === null, 'the dialog is closed');
      await waitFor(page, () => (document.querySelector('#dimBody tr td .hint') || {}).textContent === '60 岁以上人群',
        'the description is shown under the dimension');
      await shot(page, 'small-1-description');
      await page.reload();
      await waitFor(page, () => typeof S !== 'undefined' && Array.isArray(S.tasks) && S.tasks.length > 0, 'reload');
      await pick(page, schemeTask);
      await nav(page, 'scheme');
      await waitFor(page, () => (document.querySelector('#dimBody tr td .hint') || {}).textContent === '60 岁以上人群',
        'the description survives the reload');
    });
    await check('scheme: the description dialog speaks English on an English interface', async () => {
      const page = await open(browser, owner.token, { language: 'en' });
      openTasks.push(page);
      await pick(page, schemeTask);
      await nav(page, 'scheme');
      await waitFor(page, () => document.querySelectorAll('#dimBody tr').length === 1, 'the dimension row');
      await page.locator('#dimBody tr button', { hasText: 'Description' }).click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      assert.equal(await page.locator('#rf-confirm-title').textContent(), 'Edit description');
      assert.equal(await dialog(page).locator('input').inputValue(), '60 岁以上人群');
      await shot(page, 'small-2-english');
      await cancelButton(page).click();
      await waitFor(page, () => document.getElementById('rf-confirm-dialog') === null, 'the dialog is closed');
    });

    /* ===== work assignment: revoke behind a confirmation ===== */
    const teamTask = await createTask(owner.token, 'small-team-' + hex(2));
    await grantRole(owner, member, teamTask);
    const sources = (await must(`/api/tasks/${teamTask}/sources`, { token: owner.token })).sources.filter(s => s.active);
    assert.ok(sources.length >= 1, 'the team task needs an active source');
    await check('assignment: revoking asks, cancelling sends nothing, confirming revokes', async () => {
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, teamTask);
      await openTasksTab(page);
      const shell = page.locator('#rfAssignments');
      await shell.locator('summary').click();
      await waitFor(page, () => !!document.querySelector('#rfAssignmentsBody button'), 'the assignment form');
      await page.locator('#rfAssignmentsBody select').first().selectOption(String(member.user_id));
      await page.locator('#rfAssignmentsBody select').nth(2).selectOption('sources');
      await page.locator('#rfAssignmentsBody select').nth(3).selectOption(sources[0].id);
      await page.locator('#rfAssignmentsBody button', { hasText: '预览分配' }).click();
      await page.locator('#rfAssignmentsBody button', { hasText: '确认分配' }).waitFor({ timeout: 15000 });
      await page.locator('#rfAssignmentsBody button', { hasText: '确认分配' }).click();
      console.log('NOTE assignment body', JSON.stringify(await page.evaluate(
        () => document.getElementById('rfAssignmentsBody').textContent)));
      await waitFor(page, () => [...document.querySelectorAll('#rfAssignmentsBody .hint')]
        .some(node => node.textContent.includes('回执修订号')), 'the assignment receipt');
      await page.locator('#rfAssignmentsBody button', { hasText: '查看分配记录' }).click();
      await waitFor(page, () => !!Array.from(document.querySelectorAll('#rfAssignmentsBody button'))
        .find(node => node.textContent === '撤销分配'), 'the revoke button');
      await shot(page, 'small-3-assignment');
      const revoke = page.locator('#rfAssignmentsBody button', { hasText: '撤销分配' });
      await revoke.click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      const asked = await page.locator('#rf-confirm-message').textContent();
      assert.ok(asked.includes('撤销分配后'), 'the confirmation says what a revocation does: ' + asked);
      await cancelButton(page).click();
      await waitFor(page, () => document.getElementById('rf-confirm-dialog') === null, 'the dialog is closed');
      await page.waitForTimeout(400);
      assert.ok(await page.locator('#rfAssignmentsBody p', { hasText: '有效' }).count(), 'cancel keeps the assignment active');
      await revoke.click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      await confirmButton(page).click();
      await waitFor(page, () => document.getElementById('rf-confirm-dialog') === null, 'the dialog is closed');
      await waitFor(page, () => !!Array.from(document.querySelectorAll('#rfAssignmentsBody p'))
        .find(node => node.textContent.startsWith('已撤销')), 'the history shows the revocation');
      await shot(page, 'small-4-revoked');
    });

    /* ===== search strategy appendix ===== */
    const strategyTask = await createTask(owner.token, 'small-strategy-' + hex(2), { references: false });
    await check('appendix: without a final strategy the buttons are disabled and say why', async () => {
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, strategyTask);
      await openTasksTab(page);
      await page.locator('#rfSearchStrategy button', { hasText: '检索式管理' }).first().click();
      await page.locator('#rfSearchStrategy button', { hasText: '检索式库' }).click();
      await waitFor(page, () => !!document.querySelector('#rfSearchStrategy'), 'the strategy panel');
      const text = page.locator('#rfSearchStrategy button', { hasText: '导出检索式附录 TXT' });
      const csv = page.locator('#rfSearchStrategy button', { hasText: '导出检索式附录 CSV' });
      await text.waitFor({ timeout: 15000 });
      assert.equal(await text.isDisabled(), true, 'TXT disabled');
      assert.equal(await csv.isDisabled(), true, 'CSV disabled');
      assert.ok(await page.locator('#rfSearchStrategy p', { hasText: '请至少定稿一条检索式' }).count(),
        'the reason is shown next to the buttons');
      await shot(page, 'small-5-appendix-gated');
    });
    await check('appendix: with a final strategy the download follows the server name', async () => {
      const strategy = await must(`/api/tasks/${strategyTask}/search-strategy/strategies`, {
        method: 'POST', token: owner.token,
        body: { title: 'PubMed 主检索', database: 'pubmed', query_text: '(aging OR aged)', syntax_note: '', note: '' },
      });
      const id = strategy.strategy?.id || strategy.id || (strategy.strategies && strategy.strategies[0].id);
      await must(`/api/tasks/${strategyTask}/search-strategy/strategies/${id}/finalize`, {
        method: 'POST', token: owner.token,
        body: { hit_count: 12, hit_source: 'manual', note: '' },
      });
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, strategyTask);
      await openTasksTab(page);
      await page.locator('#rfSearchStrategy button', { hasText: '检索式管理' }).first().click();
      await page.locator('#rfSearchStrategy button', { hasText: '检索式库' }).click();
      const csv = page.locator('#rfSearchStrategy button', { hasText: '导出检索式附录 CSV' });
      await csv.waitFor({ timeout: 15000 });
      await waitFor(page, () => [...document.querySelectorAll('#rfSearchStrategy button')]
        .find(node => node.textContent.includes('CSV'))?.disabled === false, 'the CSV button is enabled');
      // A plain locator click can stall on panel inertness; click the node itself.
      await page.evaluate(() => [...document.querySelectorAll('#rfSearchStrategy button')]
        .find(node => node.textContent.includes('CSV')).click());
      const [appendixReply] = await Promise.all([
        page.waitForResponse(item => item.url().includes('/appendix'), { timeout: 20000 }),
      ]);
      console.log('NOTE appendix response', appendixReply.status(),
        JSON.stringify((appendixReply.headers() || {})['content-disposition']));
      const download = await page.waitForEvent('download', { timeout: 20000 });
      assert.equal(download.suggestedFilename(), 'search-strategy-appendix.csv');
      const file = path.join(ARTIFACTS, 'small-6-appendix.csv');
      await download.saveAs(file);
      const content = fs.readFileSync(file, 'utf8');
      assert.ok(content.includes('(aging OR aged)'), 'the appendix holds the query');
      await shot(page, 'small-6-appendix');
    });

    /* ===== appraisal: agreement, insufficient raters, export ===== */
    const keys = await articleKeys(owner.token, teamTask);
    await passBothStages(owner, member, teamTask, keys);
    const registry = await must(`/api/tasks/${teamTask}/appraisal/tools`, { token: owner.token });
    assert.ok(registry.available && registry.tools.length >= 2, 'appraisal tools are offered');
    const ratable = registry.tools.filter(tool => (tool.item_count || 0) >= 1);
    assert.ok(ratable.length >= 2, 'two ratable tools are needed');
    // The registry summary carries no item bodies; read them from a record.
    const recordPath = '/api/tasks/' + teamTask + '/appraisal/' + encodeURIComponent(keys[0])
      + '?tool=' + encodeURIComponent(ratable[0].id);
    const tool = { ...(await must(recordPath, { token: owner.token })).tool, id: ratable[0].id };
    const option = tool.response_options?.[0] ?? tool.items[0].response_options?.[0];
    assert.ok(option, 'the tool offers response options');
    await check('appraisal: one rater is told raters are too few; two raters see the kappa', async () => {
      await rateArticle(owner.token, teamTask, keys[0], tool, option);
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, teamTask);
      await nav(page, 'bench');
      await waitFor(page, () => !!document.querySelector('#rfAppraisal, .rf-assessment-tabs'), 'the bench');
      await page.evaluate(key => window.RFCodingWorklist.openRecord(key), keys[0]);
      await waitFor(page, () => !!document.querySelector('.rf-assessment-tabs:not([hidden])'), 'the appraisal tab bar');
      await page.locator('.rf-assessment-tabs button', { hasText: '文献评价' }).click();
      await page.locator('#rfAppraisal select.input').first().selectOption(tool.id);
      await waitFor(page, () => !!Array.from(document.querySelectorAll('#rfAppraisal button'))
        .find(node => node.textContent.includes('双评一致性')), 'the team card');
      await clickAgreementUntil(page, '至少需要两名评价人', 45000);
      await shot(page, 'small-7-too-few-raters');
      await rateArticle(member.token, teamTask, keys[0], tool, option);
      await rateArticle(owner.token, teamTask, keys[1], tool, option);
      await rateArticle(member.token, teamTask, keys[1], tool, option);
      /* The card binds to the task version it loaded under; reload so it is
         rebuilt against the version the new ratings belong to. */
      await page.reload();
      await waitFor(page, () => typeof S !== 'undefined' && !!S.user && (S.tasks || []).length > 0, 'reload');
      await pick(page, teamTask);
      await nav(page, 'bench');
      await page.evaluate(key => window.RFCodingWorklist.openRecord(key), keys[0]);
      await waitFor(page, () => !!document.querySelector('.rf-assessment-tabs:not([hidden])'), 'the appraisal tab bar');
      await page.locator('.rf-assessment-tabs button', { hasText: '文献评价' }).click();
      await page.locator('#rfAppraisal select.input').first().selectOption(tool.id);
      await waitFor(page, () => !!Array.from(document.querySelectorAll('#rfAppraisal button'))
        .find(node => node.textContent.includes('双评一致性')), 'the team card again');
      await clickAgreementUntil(page, 'Cohen', 45000);
      const text = await page.locator('#rfAppraisal').textContent();
      assert.ok(!text.includes('至少需要两名评价人'), 'the note is gone once two raters exist');
      await shot(page, 'small-8-agreement');
    });
    await check('appraisal: the export button saves the CSV the server names', async () => {
      const page = openTasks[openTasks.length - 1];
      const exportButton = page.locator('#rfAppraisal button', { hasText: '下载评价 CSV' });
      const [download] = await Promise.all([page.waitForEvent('download'), exportButton.click()]);
      assert.equal(download.suggestedFilename(), `appraisal-${teamTask}-${tool.id}.csv`);
      const file = path.join(ARTIFACTS, 'small-9-appraisal.csv');
      await download.saveAs(file);
      const content = fs.readFileSync(file, 'utf8');
      assert.ok(content.includes(tool.id) && content.includes(keys[0]), 'the CSV holds the ratings');
    });

    /* ===== membership notice: two tasks of the same name ===== */
    // A server refuses a second task of the same name, so the duplicate is made in
    // the scratch data folder the way old data can look: the member's personal task
    // is given the team task's name.
    const sameName = '同名任务-' + hex(2);
    const taskA = await createTask(owner.token, sameName, { references: false });
    await grantRole(owner, member, taskA);
    const taskB = await createTask(member.token, sameName + '-personal', { references: false });
    const manifest = path.join(DATA, 'tasks', taskB, 'task.json');
    const record = JSON.parse(fs.readFileSync(manifest, 'utf8'));
    record.display_name = sameName;
    fs.writeFileSync(manifest, JSON.stringify(record));
    await check('notice: removed from one of two same-named tasks, only that one leaves', async () => {
      const page = await open(browser, member.token);
      openTasks.push(page);
      await waitFor(page, name => (S.tasks || []).filter(task => task.name === name).length === 2,
        'both same-named tasks are listed', { arg: sameName });
      await page.waitForTimeout(2500);   // let the event stream of the page connect
      await must(`/api/tasks/${taskA}/collaboration/roles/${member.user_id}/coder`, { method: 'DELETE', token: owner.token });
      await waitFor(page, name => (window.__toasts || []).some(text => text.includes('你已被移出团队任务“' + name + '”')),
        'the removal notice', { arg: sameName });
      await waitFor(page, name => (S.tasks || []).filter(task => task.name === name).map(task => task.task_id),
        'only the revoked task left the list', { arg: sameName });
      const rest = await page.evaluate(name => (S.tasks || []).filter(task => task.name === name).map(task => task.task_id), sameName);
      assert.deepEqual(rest, [taskB], 'the task that stays listed is the other one');
      await shot(page, 'small-10-notice');
    });

    /* ===== follow-ups: refused edits keep text, 409 refreshes, wrappers ===== */
    await check('scheme: a too-long description is refused without losing the text', async () => {
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, schemeTask);
      await nav(page, 'scheme');
      await waitFor(page, () => document.querySelectorAll('#dimBody tr').length === 1, 'the dimension row');
      await page.locator('#dimBody tr button', { hasText: '描述' }).click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      await dialog(page).locator('input').fill('长'.repeat(2001));
      await confirmButton(page).click();
      // The dialog reopens carrying the typed text and the server reason.
      await waitFor(page, () => {
        const box = document.getElementById('rf-confirm-dialog');
        return box && box.open && box.querySelector('input').value.length === 2001
          && box.querySelector('#rf-confirm-message').textContent.includes('描述 太长：最多 2000 个字符');
      }, 'the dialog is reopened with the text and the reason');
      const message = await page.locator('#rf-confirm-message').textContent();
      assert.ok(message.includes('维度的描述：'), 'the dialog keeps its prompt: ' + JSON.stringify(message));
      assert.ok(!/description/.test(message), 'no raw field name on the Chinese interface: ' + JSON.stringify(message));
      await shot(page, 'small-11-refusal-keeps-text');
      await dialog(page).locator('input').fill('长'.repeat(2000));
      await confirmButton(page).click();
      await waitFor(page, () => document.getElementById('rf-confirm-dialog') === null, 'the corrected save closes the dialog');
      await waitFor(page, value => (document.querySelector('#dimBody tr td .hint') || {}).textContent === value,
        'the corrected description is saved', { arg: '长'.repeat(2000) });
    });

    await check('scheme: the refusal names Description on an English interface', async () => {
      const page = await open(browser, owner.token, { language: 'en' });
      openTasks.push(page);
      await pick(page, schemeTask);
      await nav(page, 'scheme');
      await waitFor(page, () => document.querySelectorAll('#dimBody tr').length === 1, 'the dimension row');
      await page.locator('#dimBody tr button', { hasText: 'Description' }).click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      await dialog(page).locator('input').fill('x'.repeat(2001));
      await confirmButton(page).click();
      await waitFor(page, () => (document.querySelector('#rf-confirm-message') || {}).textContent?.includes('too long'),
        'the English refusal message');
      const message = await page.locator('#rf-confirm-message').textContent();
      assert.ok(message.includes('Description is too long: at most 2000 characters'),
        'the field carries its page name: ' + JSON.stringify(message));
      assert.equal(await page.locator('#rf-confirm-dialog input').inputValue().then(v => v.length), 2001,
        'the typed text is kept on the English interface too');
      await shot(page, 'small-12-refusal-english');
      await cancelButton(page).click();
      await waitFor(page, () => document.getElementById('rf-confirm-dialog') === null, 'the dialog is closed');
    });

    await check('korean: the two description words no longer collide', async () => {
      const page = await open(browser, owner.token, { language: 'ko' });
      openTasks.push(page);
      await pick(page, schemeTask);
      await nav(page, 'scheme');
      const words = await page.evaluate(() => ({
        description: window.RFLang.t('描述'), note: window.RFLang.t('说明') }));
      assert.notEqual(words.description, words.note, JSON.stringify(words));
      assert.equal(words.description, '상세 설명', JSON.stringify(words));
      await waitFor(page, () => !!Array.from(document.querySelectorAll('#dimBody tr button'))
        .find(node => node.textContent === '상세 설명'), 'the scheme row button in Korean');
      await page.locator('#dimBody tr button', { hasText: '상세 설명' }).click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      assert.equal(await page.locator('#rf-confirm-title').textContent(), '설명 편집');
      await shot(page, 'small-13-korean');
      await cancelButton(page).click();
      await waitFor(page, () => document.getElementById('rf-confirm-dialog') === null, 'the dialog is closed');
    });

    await check('assignment: a 409 refusal refreshes the row to the server state', async () => {
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, teamTask);
      await openTasksTab(page);
      const shell = page.locator('#rfAssignments');
      await shell.locator('summary').click();
      await waitFor(page, () => !!document.querySelector('#rfAssignmentsBody button'), 'the assignment form');
      await page.locator('#rfAssignmentsBody select').first().selectOption(String(member.user_id));
      await page.locator('#rfAssignmentsBody select').nth(2).selectOption('sources');
      await page.locator('#rfAssignmentsBody select').nth(3).selectOption(sources[0].id);
      await page.locator('#rfAssignmentsBody button', { hasText: '预览分配' }).click();
      await page.locator('#rfAssignmentsBody button', { hasText: '确认分配' }).waitFor({ timeout: 15000 });
      await page.locator('#rfAssignmentsBody button', { hasText: '确认分配' }).click();
      await waitFor(page, () => [...document.querySelectorAll('#rfAssignmentsBody .hint')]
        .some(node => node.textContent.includes('回执修订号')), 'the assignment receipt');
      await page.locator('#rfAssignmentsBody button', { hasText: '查看分配记录' }).click();
      await waitFor(page, () => !!Array.from(document.querySelectorAll('#rfAssignmentsBody button'))
        .find(node => node.textContent === '撤销分配'), 'the revoke button');
      // Somebody else revokes the same assignment behind our back.
      const history = await must(`/api/tasks/${teamTask}/work-assignments?stage=screen&recipient=${member.user_id}`,
        { token: owner.token });
      const latest = history.events.at(-1);
      assert.equal(latest.event, 'assign', 'the fresh assignment is there');
      await must(`/api/tasks/${teamTask}/work-assignments/${latest.assignment_id}/revoke`, {
        method: 'POST', token: owner.token, body: { expected_revision: latest.revision } });
      const revoke = page.locator('#rfAssignmentsBody button', { hasText: '撤销分配' });
      await revoke.click();
      await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
      await confirmButton(page).click();
      await waitFor(page, () => {
        const lines = [...document.querySelectorAll('#rfAssignmentsBody p')].map(node => node.textContent);
        return lines.some(text => text.startsWith('已撤销')) && !lines.some(text => text.startsWith('有效'));
      }, 'the row follows the server after the 409');
      console.log('NOTE stale revoke status', JSON.stringify(await page.evaluate(() =>
        [...document.querySelectorAll('#rfAssignmentsBody .hint')].map(node => node.textContent))));
      assert.equal(await revoke.count(), 0, 'the stale revoke button is gone');
      await shot(page, 'small-14-revoke-409');
    });

    await check('appendix: a 409 after losing the final refreshes buttons and card', async () => {
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, strategyTask);
      await openTasksTab(page);
      await page.locator('#rfSearchStrategy button', { hasText: '检索式管理' }).first().click();
      await page.locator('#rfSearchStrategy button', { hasText: '检索式库' }).click();
      await waitFor(page, () => [...document.querySelectorAll('#rfSearchStrategy button')]
        .find(node => node.textContent.includes('CSV'))?.disabled === false, 'the CSV button is enabled');
      // From now on the appendix refuses (the final vanished) and the listing says so.
      await page.route('**/search-strategy/appendix*', route => route.fulfill({
        status: 409, contentType: 'application/json',
        body: JSON.stringify({ error_code: 'no_final_strategies', message_key: 'search_strategy.no_final_strategies', params: {} }) }));
      await page.route('**/search-strategy/strategies*', route => route.fulfill({
        status: 200, contentType: 'application/json', body: JSON.stringify({ strategies: [], can_manage: true }) }));
      await page.evaluate(() => [...document.querySelectorAll('#rfSearchStrategy button')]
        .find(node => node.textContent.includes('CSV')).click());
      await waitFor(page, () => {
        const csv = [...document.querySelectorAll('#rfSearchStrategy button')]
          .find(node => node.textContent.includes('CSV'));
        return csv && csv.disabled === true;
      }, 'the CSV button is disabled again after the 409');
      const text = await page.locator('#rfSearchStrategy').textContent();
      assert.ok(text.includes('请至少定稿一条检索式再导出附录。'), 'the notice stays: ' + JSON.stringify(text.slice(-160)));
      assert.equal(await page.locator('#rfSearchStrategy .rf-strategy-card').count(), 0,
        'the strategy card is gone after the refresh');
      await shot(page, 'small-15-appendix-409');
    });

    await check('export page: hidden cards stay hidden and booleans keep their meaning', async () => {
      const page = await open(browser, owner.token);
      openTasks.push(page);
      await pick(page, strategyTask);
      await nav(page, 'export');
      await waitFor(page, () => document.querySelectorAll('[data-export-group]').length === 7, 'the export cards');
      const state = await page.evaluate(() => {
        const wrapper = window.ImportExportWorkspace.node;
        const unchecked = wrapper('input', null, { type: 'checkbox', checked: false });
        const checked = wrapper('input', null, { type: 'checkbox', checked: true });
        const visible = wrapper('div', null, { hidden: false });
        return {
          cards: [...document.querySelectorAll('[data-export-group]')].map(card => ({
            group: card.dataset.exportGroup, hidden: card.hidden })),
          unchecked: { prop: unchecked.checked, attr: unchecked.hasAttribute('checked') },
          checkedTrue: { prop: checked.checked, attr: checked.hasAttribute('checked') },
          hiddenFalse: { prop: visible.hidden, attr: visible.hasAttribute('hidden') },
        };
      });
      const byGroup = Object.fromEntries(state.cards.map(card => [card.group, card.hidden]));
      assert.equal(byGroup.screen, false, 'the screening cards are visible');
      assert.equal(byGroup.code, true, 'the coding cards are hidden');
      assert.equal(byGroup.notes, true, 'the notes cards are hidden');
      assert.deepEqual(state.unchecked, { prop: false, attr: false }, 'checked:false leaves the box unchecked');
      assert.deepEqual(state.checkedTrue, { prop: true, attr: true }, 'checked:true leaves the box checked');
      assert.deepEqual(state.hiddenFalse, { prop: false, attr: false }, 'hidden:false leaves the node visible');
      await page.locator('#io-export-tab-code').click();
      await waitFor(page, () => [...document.querySelectorAll('[data-export-group=code]')].every(card => !card.hidden)
        && [...document.querySelectorAll('[data-export-group=screen]')].every(card => card.hidden),
        'the tab switch flips exactly the right cards');
      await shot(page, 'small-16-export-cards');
    });

    await check('no page errors on any opened page', async () => {
      const problems = [];
      for (const page of openTasks) for (const message of page.pageErrors) problems.push(message);
      assert.deepEqual(problems, []);
    });
  } finally {
    await browser.close();
  }

  const failed = results.filter(result => result.ok === false);
  console.log(JSON.stringify({ checks: results.filter(r => r.ok !== null).length, failed: failed.length,
    names: results.map(result => ({ name: result.name, ok: result.ok })) }));
  if (failed.length) process.exit(1);
}

main().catch(error => { console.error(error); process.exit(1); });
