'use strict';
/*
 * Real-browser acceptance: arbitration done on the pages takes effect in the
 * team workflow (2.1.7).
 *
 * Real backend + real Chromium. Accounts, the task and the references are
 * prepared through the API; everything under test goes through the pages:
 * inviting members, screening decisions, pausing stages, the merge page
 * (load from the server, save, most recent record) and the blind arbitration
 * page (decide, revise, finish and archive).
 *
 * Run (the gate file build/tests/test_2_1_7_page_arbitration_browser.py
 * starts and stops an isolated server-mode instance and skips honestly when
 * Playwright is not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_PAGE_ARBITRATION_URL=http://127.0.0.1:19721 \
 *   node build/tests/test_2_1_7_page_arbitration_browser.cjs
 *
 * Covered:
 *  1) the owner invites three screeners; they decide through the screening
 *     page; the owner pauses every stage;
 *  2) merge page: votes that changed after the page was loaded -> the
 *     adjudication is saved but does not take effect, with a hint;
 *  3) merge page: load again and save again -> takes effect, hint gone;
 *  4) blind page: a decided item can be revised; finish and archive makes it
 *     final, the item shows the final note instead of "revise", the footer has
 *     no pending hint, also after a reload;
 *  5) the workflow status, the full-text queue and the most recent record;
 *  6) the English interface shows the new notes in English;
 *  7) an item a member has not screened yet: the archive succeeds with the
 *     pending hint;
 *  8) after that member votes, opening the page again seals it and the hint
 *     disappears;
 *  9) no uncaught page errors.
 *
 * Playwright 1.64 does not await async predicates in waitForFunction; every
 * wait below polls page.evaluate explicitly.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_PAGE_ARBITRATION_URL || '').replace(/\/$/, '');
const ARTIFACTS = process.env.REVIEWFLOW_PAGE_ARBITRATION_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'page-arbitration', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER) {
  console.error('REVIEWFLOW_PAGE_ARBITRATION_URL (isolated server-mode instance) is missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const RIS = `TY  - JOUR
TI  - Study One
AU  - Ada
DO  - 10.9999/p217b.1
PY  - 2020
ER  -

TY  - JOUR
TI  - Study Two
AU  - Bob
DO  - 10.9999/p217b.2
PY  - 2021
ER  -

TY  - JOUR
TI  - Study Three
AU  - Cal
DO  - 10.9999/p217b.3
PY  - 2022
ER  -
`;
const ARTICLE_COUNT = 3;

const FINAL_NOTE_ZH = '该条目的仲裁已生效，不能改判。';
const MERGE_CHANGED_ZH = '裁决已保存，但还没有在团队流程里生效';
const PENDING_ZH = '条已归档的仲裁暂未在流程里生效';
const FINAL_NOTE_EN = 'The adjudication of this reference has taken effect and cannot be revised.';
const REVISE_ZH = '修改裁决';

const failures = [];
let checks = 0;

async function check(name, fn) {
  try {
    await fn();
    checks += 1;
    console.log('PASS', name);
  } catch (error) {
    failures.push({ name, message: (error && error.stack) || String(error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 12).join('\n'));
  }
}

function cjk(text) {
  return /[\u3400-\u9fff\uf900-\ufaff]/.test(String(text || ''));
}

/* ---------- HTTP preparation (accounts, task, references) ---------- */

async function http(base, route, { method = 'GET', token, body } = {}) {
  const headers = {};
  if (token) headers.Authorization = 'Bearer ' + token;
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  const response = await fetch(base + route, { method, headers, body: payload });
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data, text };
}

async function requireOk(base, route, options) {
  const result = await http(base, route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 400)}`);
  }
  return result.data;
}

async function registerOrLogin(base, username) {
  const registered = await http(base, '/api/auth/register', {
    method: 'POST', body: { username, password: PASSWORD },
  });
  if (registered.status >= 200 && registered.status < 300) return registered.data;
  const logged = await http(base, '/api/auth/login', {
    method: 'POST', body: { username, password: PASSWORD },
  });
  if (logged.status !== 200) throw new Error(`cannot register or log in ${username}: ${logged.status} ${logged.text.slice(0, 300)}`);
  return logged.data;
}

async function createTask(base, token, taskName) {
  const task = await requireOk(base, '/api/tasks', { method: 'POST', token, body: { name: taskName } });
  const taskId = task.task_id;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'page-arbitration.ris');
  await requireOk(base, `/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
  let keys = [];
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const articles = await requireOk(base, `/api/tasks/${taskId}/articles`, { token });
    keys = (articles.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= ARTICLE_COUNT) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(keys.length, ARTICLE_COUNT, 'the isolated task must hold exactly three synthetic references');
  return { taskId, keys };
}

async function prepareInstance(base, { owner, taskName }) {
  const account = await registerOrLogin(base, owner);
  const token = account.token;
  const userId = account.user && account.user.id;
  const created = await createTask(base, token, taskName);
  if ((await requireOk(base, '/api/runtime')).mode === 'server') {
    await requireOk(base, `/api/tasks/${created.taskId}/collaboration/business-role/${userId}`, {
      method: 'PUT', token, body: { business_role: 'reconciler' },
    });
  }
  return { token, userId, taskId: created.taskId, keys: created.keys };
}

/* ---------- browser helpers ---------- */

async function waitFor(page, predicate, label, { timeout = 20000, interval = 150, arg } = {}) {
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

/* The page does nothing while a request that counts as a write is still on its way (it only says
   "wait for the current save or upload to finish"): act in a quiet moment. */
async function quiet(page) {
  await waitFor(page, () => apiPendingWrites === 0 && !screenSaving && !window.WorkflowControls?.refreshing(),
    'the page is idle');
}

async function openAs(browser, base, token, hash, { language = null, taskId = null } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  const pageErrors = [];
  page.pageErrors = pageErrors;
  page.on('pageerror', error => pageErrors.push(error.message));
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(base + '/#' + hash);
  await page.waitForFunction(() => typeof S !== 'undefined' && S.task, null, { timeout: 25000 });
  await page.waitForTimeout(1200);
  if (taskId && (await page.evaluate(() => S.task.task_id)) !== taskId) await pickTaskIn(page, taskId);
  return page;
}

async function pickTaskIn(page, taskId) {
  /* The page refreshes its task list every 30 s, so a task created through the
     API is unknown to it until the next refresh: refresh the list first. The
     page's own refresh can overtake one attempt, so retry until the task is listed. */
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) {
      await loadTasks();
    }
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(800);
}

async function nav(page, destination, { timeout = 20000 } = {}) {
  /* go() returns false without navigating while the refresh guard defers it;
     retry until the target section is shown. */
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(target => go(target), destination);
    if (last === true) {
      const visible = await waitFor(page, section => {
        const node = document.querySelector(`section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `target page visible (${destination})`, { timeout: 5000, arg: destination }).catch(() => false);
      if (visible) return true;
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`navigation failed (go()=${JSON.stringify(last)}): ${destination}`);
}

async function goHomeTab(page, tab) {
  await page.locator(`#wf-tab-${tab}`).click();
  await page.waitForTimeout(400);
}

async function inviteMember(page, username, role) {
  await page.locator('#teamInviteName').fill(username);
  await page.locator('#teamInviteRole').selectOption(role);
  await quiet(page);
  const [response] = await Promise.all([
    page.waitForResponse(item => item.url().includes('/collaboration/invite')
      && item.request().method() === 'POST', { timeout: 15000 }),
    page.locator('#teamInviteBtn').click(),
  ]);
  assert.ok([200, 201].includes(response.status()),
    `inviting ${username} failed: ${response.status()} ${(await response.text()).slice(0, 200)}`);
  await waitFor(page, name => Array.from(document.querySelectorAll('#teamList .team-member'))
    .some(row => row.textContent.includes(name)), `member ${username} listed`, { timeout: 15000, arg: username });
}

async function openTeamPanel(page) {
  await nav(page, 'home');
  await goHomeTab(page, 'tasks');
  await waitFor(page, () => {
    const panel = document.getElementById('teamPanel');
    return panel && !panel.hidden;
  }, 'team panel visible');
}

async function setStageModes(page, modes) {
  await nav(page, 'home');
  await goHomeTab(page, 'tasks');
  await waitFor(page, () => document.querySelectorAll('#wf-policy select[aria-label]').length >= 3,
    'stage selects shown', { timeout: 20000 });
  const selects = page.locator('#wf-policy select[aria-label]');
  for (let index = 0; index < modes.length; index += 1) {
    await selects.nth(index).selectOption(modes[index]);
  }
  await quiet(page);
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/workflow-settings')
      && item.request().method() === 'PUT', { timeout: 15000 }),
    page.getByRole('button', { name: '保存当前任务的流程设置' }).click(),
  ]);
  assert.equal(response.status(), 200,
    `saving the stage modes failed: ${response.status()} ${(await response.text()).slice(0, 200)}`);
}

/* Decide the reference shown now; waits until the page has recorded it. */
async function screenDecide(page, kind, key) {
  if (kind === 'exclude') await page.locator('#excReason').selectOption('人群不符');
  await quiet(page);
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/decisions')
      && item.request().method() === 'POST', { timeout: 15000 }),
    page.locator(kind === 'include' ? '#btnInc' : '#btnExc').click(),
  ]);
  assert.equal(response.status(), 200,
    `saving the decision (${kind}) failed: ${response.status()} ${(await response.text()).slice(0, 200)}`);
  await waitFor(page, target => !!(S.decisions || {})[target] && !screenSaving,
    `the decision is recorded (${key})`, { timeout: 15000, arg: key });
}

/* Decide the references named in the plan through the page, whatever the queue
   order is and also when a reference was decided before: it is reopened the way
   a reader reopens it from the history. */
async function decideScreenPlan(page, plan) {
  const remaining = new Set(Object.keys(plan));
  await waitFor(page, count => typeof S !== 'undefined' && Array.isArray(S.articles)
    && S.articles.length >= count, 'screening queue loaded', { timeout: 25000, arg: remaining.size });
  for (let guard = 0; guard < 16 && remaining.size; guard += 1) {
    const target = remaining.values().next().value;
    const shown = await page.evaluate(() => ({
      key: ((S.articles || [])[S.scrIdx] || {}).zotero_key || '',
      buttons: !!document.querySelector('#btnInc'),
    }));
    if (shown.key !== target || !shown.buttons) {
      /* The page opens nothing while a request that counts as a write is still on its way
         (it says "wait for the current save or upload to finish"): wait for a quiet moment and
         keep trying, as a reader who clicks again does. */
      await quiet(page);
      await waitFor(page, key => openReadingArticle('screen', key),
        `the reference must open for a decision: ${target}`, { timeout: 20000, arg: target });
      await page.waitForTimeout(300);
    }
    await screenDecide(page, plan[target], target);
    remaining.delete(target);
  }
  assert.equal(remaining.size, 0, 'every reference of the plan must be decided through the page');
}

/* One screener opens the screening page, decides the plan and leaves. */
async function voteAs(browser, account, plan, { taskId = null } = {}) {
  const page = await openAs(browser, SERVER, account.token, 'workspace/screen', { taskId });
  const errors = page.pageErrors;
  try {
    await decideScreenPlan(page, plan);
  } finally {
    await page.context().close();
  }
  return errors;
}

/* ---------- merge page helpers ---------- */

async function serverLoad(page, { screeners } = {}) {
  await page.locator('#mergeServerLoad').click();
  await page.waitForTimeout(150);
  await waitFor(page, () => typeof mergeBusy !== 'undefined' && mergeBusy === false
    && (document.querySelector('#mergeSaveStatus') || {}).textContent.trim().length > 0,
    'load from the server finished', { timeout: 20000 });
  const status = await page.locator('#mergeSaveStatus').innerText();
  if (screeners) assert.ok(status.includes(`已从服务器加载 ${screeners} 位筛选员的决策`), status);
  return status;
}

function conflictRow(page, key) {
  return page.locator('#confBody tr', { hasText: key });
}

async function mergeSave(page) {
  await quiet(page);
  const [response] = await Promise.all([
    page.waitForResponse(item => /\/screening-arbitrations\/(server-save)?$/.test(new URL(item.url()).pathname)
      && item.request().method() === 'POST', { timeout: 20000 }),
    page.locator('#mergeSave').click(),
  ]);
  assert.equal(response.status(), 201,
    `saving the arbitration failed: ${response.status()} ${(await response.text()).slice(0, 300)}`);
  await page.waitForTimeout(300);
  return { body: await response.json(), status: await page.locator('#mergeSaveStatus').innerText() };
}

/* ---------- blind arbitration page helpers ---------- */

async function openReader(page) {
  await nav(page, 'arbitration');
  await waitFor(page, () => {
    const footer = document.querySelector('#rf-arbitration-footer');
    return !!footer && !footer.hidden;
  }, 'the arbitration page shows its footer', { timeout: 25000 });
}

const readerStatus = page => page.locator('#rf-arbitration-footer').innerText();
const readerPosition = page => page.evaluate(() =>
  document.querySelector('#rf-arbitration-reader .rf-reader-pagination')?.textContent || '');

/* Decide every undecided item of the queue with "include"; returns the keys. */
async function readerDecideEvery(page) {
  const decided = [];
  for (let guard = 0; guard < 20; guard += 1) {
    if (await page.locator('#rf-arbitration-include').count()) {
      await quiet(page);
      await page.locator('#rf-arbitration-include').click();
      const [response] = await Promise.all([
        page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/screening-arbitrations/session/item')
          && item.request().method() === 'POST', { timeout: 20000 }),
        page.locator('#rf-arbitration-confirm').click(),
      ]);
      assert.equal(response.status(), 200,
        `deciding an item failed: ${response.status()} ${(await response.text()).slice(0, 300)}`);
      decided.push((await response.json()).item.zotero_key);
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-body[aria-busy="false"]')
        && !!document.querySelector('#rf-arbitration-reveal, #rf-arbitration-include'), 'the next pending decision or the last reveal is ready',
        { timeout: 15000 });
      continue;
    }
    const next = page.locator('#rf-arbitration-next');
    if (!(await next.count()) || await next.isDisabled()) break;
    await next.click();
    await page.waitForTimeout(300);
  }
  return decided;
}

async function readerArchive(page) {
  await quiet(page);
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/screening-arbitrations/session/finish')
      && item.request().method() === 'POST', { timeout: 30000 }),
    page.locator('#rf-arbitration-footer button', { hasText: '完成并归档仲裁' }).click(),
  ]);
  assert.equal(response.status(), 200,
    `finishing the arbitration failed: ${response.status()} ${(await response.text()).slice(0, 300)}`);
  await waitFor(page, () => (document.querySelector('#rf-arbitration-footer')?.textContent || '').includes('仲裁已归档'),
    'the footer reports the archive', { timeout: 15000 });
  return response.json();
}

const reviseButtons = page => page.locator('#rf-arbitration-card .arb-commit #rf-arbitration-revise', { hasText: REVISE_ZH }).count();

async function keyedStatus(token, taskId, keys) {
  const payload = await requireOk(SERVER, `/api/tasks/${taskId}/work-items/screen/keyed`,
    { method: 'POST', token, body: { zotero_keys: keys } });
  return Object.fromEntries(Object.entries(payload.items_by_key).map(([key, item]) => [key, item.stage_status.status]));
}

/* ---------- main flow ---------- */

(async () => {
  const owner = await prepareInstance(SERVER, { owner: 'p217bowner', taskName: 'page-arbitration-browser' });
  const s1 = await registerOrLogin(SERVER, 'p217bs1');
  const s2 = await registerOrLogin(SERVER, 'p217bs2');
  const s3 = await registerOrLogin(SERVER, 'p217bs3');
  const [K0, K1, K2] = owner.keys;
  const browser = await chromium.launch({ headless: true });
  const kept = [];
  const pageErrors = [];
  try {
    const ownerPage = kept[0] = await openAs(browser, SERVER, owner.token, 'workspace/home');

    await check('1 the owner invites three screeners through the page', async () => {
      await openTeamPanel(ownerPage);
      for (const name of ['p217bs1', 'p217bs2', 'p217bs3']) await inviteMember(ownerPage, name, 'coder');
      assert.equal(await ownerPage.locator('#teamList .team-member').count(), 4, 'owner + three screeners');
    });

    await check('1 three screeners decide through the page; the owner pauses every stage', async () => {
      for (const [account, plan] of [
        [s1, { [K0]: 'include', [K1]: 'include', [K2]: 'include' }],
        [s2, { [K0]: 'exclude', [K1]: 'include', [K2]: 'exclude' }],
        [s3, { [K0]: 'include', [K1]: 'include', [K2]: 'exclude' }],
      ]) {
        pageErrors.push(...await voteAs(browser, account, plan));
      }
      await setStageModes(ownerPage, ['paused', 'paused', 'paused']);
      const settings = await requireOk(SERVER, `/api/tasks/${owner.taskId}/workflow-settings`, { token: owner.token });
      assert.deepEqual(['screen', 'fulltext', 'coding'].map(stage => settings.stages[stage].mode),
        ['paused', 'paused', 'paused']);
    });

    let firstMergeRecord = 0;
    await check('2 merge page: votes changed after the page was loaded -> saved, not in effect, with a hint', async () => {
      await nav(ownerPage, 'merge');
      await ownerPage.locator('#mergeStage').selectOption('stage1');
      await ownerPage.waitForTimeout(300);
      await serverLoad(ownerPage, { screeners: 3 });
      assert.equal(await ownerPage.locator('#confBody select').count(), 2, 'two conflicts at stage 1');

      /* The loaded table stays as it is while one screener changes a vote. */
      await setStageModes(ownerPage, ['all', 'all', 'all']);
      pageErrors.push(...await voteAs(browser, s2, { [K2]: 'include' }));
      await setStageModes(ownerPage, ['paused', 'paused', 'paused']);
      await nav(ownerPage, 'merge');

      await conflictRow(ownerPage, K2).locator('select').selectOption('exclude');
      await conflictRow(ownerPage, K2).locator('input').fill('证据不足，按排除处理');
      const saved = await mergeSave(ownerPage);
      firstMergeRecord = saved.body.id;
      assert.ok(firstMergeRecord > 0, 'the record is saved');
      assert.deepEqual(saved.body.workflow.sealed, []);
      assert.deepEqual(saved.body.workflow.pending, { [K2]: 'votes_changed' });
      assert.ok(saved.status.includes('已保存'), saved.status);
      assert.ok(saved.status.includes(MERGE_CHANGED_ZH), 'the page must say why it is not in effect: ' + saved.status);
      const status = await keyedStatus(owner.token, owner.taskId, owner.keys);
      assert.equal(status[K2], 'awaiting_arbitration', 'a decision made on outdated votes must not take effect');
      await ownerPage.screenshot({ path: path.join(ARTIFACTS, 'merge-saved-not-in-effect.png'), fullPage: true });
    });

    await check('3 merge page: load again and save again -> in effect, the hint is gone', async () => {
      await serverLoad(ownerPage, { screeners: 3 });
      await conflictRow(ownerPage, K2).locator('select').selectOption('include');
      const saved = await mergeSave(ownerPage);
      assert.ok(saved.body.id > firstMergeRecord, 'a new record is written');
      assert.deepEqual(saved.body.workflow.sealed, [K2]);
      assert.deepEqual(saved.body.workflow.pending, {});
      assert.match(saved.status, /仲裁记录 #\d+ 已保存；1 条仍待仲裁/);
      assert.ok(!saved.status.includes(MERGE_CHANGED_ZH) && !saved.status.includes(PENDING_ZH), saved.status);
      assert.equal((await keyedStatus(owner.token, owner.taskId, owner.keys))[K2], 'final_include');
      /* The most recent record is the complete one the page wrote. */
      await ownerPage.locator('#mergeLatest').click();
      await waitFor(ownerPage, () => document.querySelector('#mergeSaveStatus').textContent.includes('最近记录'),
        'the most recent record is shown');
      assert.match(await ownerPage.locator('#mergeSaveStatus').innerText(),
        new RegExp(`最近记录 #${saved.body.id}：3 条，1 条待仲裁`));
    });

    await check('4 blind page: a decided item can be revised; finish and archive makes it final', async () => {
      await openReader(ownerPage);
      await waitFor(ownerPage, () => !!document.querySelector('#rf-arbitration-card'), 'the item is shown');
      assert.ok((await readerPosition(ownerPage)).includes('1 / 1'),
        'only the conflict that is not in effect yet is queued: ' + await readerPosition(ownerPage));
      assert.deepEqual(await readerDecideEvery(ownerPage), [K0]);
      assert.equal(await reviseButtons(ownerPage), 1, 'a decided item can be revised before the archive');
      assert.ok(!(await ownerPage.locator('#rf-arbitration-reveal').innerText()).includes(FINAL_NOTE_ZH));
      const archived = await readerArchive(ownerPage);
      assert.equal(archived.status, 'completed');
      assert.deepEqual(archived.workflow.sealed, [K0]);
      assert.deepEqual(archived.workflow.pending, {});
      assert.equal(archived.items[0].finalized, true);
    });

    await check('4 after the archive the item shows the final note and the footer has no pending hint', async () => {
      assert.ok((await ownerPage.locator('#rf-arbitration-reveal').innerText()).includes(FINAL_NOTE_ZH),
        'the final note replaces the revise button');
      assert.equal(await reviseButtons(ownerPage), 0, 'a final item cannot be revised');
      const footer = await readerStatus(ownerPage);
      assert.ok(footer.includes('仲裁已归档'), footer);
      assert.ok(!footer.includes(PENDING_ZH), footer);
      await ownerPage.screenshot({ path: path.join(ARTIFACTS, 'blind-page-archived.png'), fullPage: true });
      /* After a reload the item is still shown as decided and final. */
      await nav(ownerPage, 'home');
      await openReader(ownerPage);
      await waitFor(ownerPage, () => !!document.querySelector('#rf-arbitration-reveal'), 'the decided item is shown again');
      assert.ok((await ownerPage.locator('#rf-arbitration-reveal').innerText()).includes(FINAL_NOTE_ZH));
      assert.equal(await reviseButtons(ownerPage), 0);
    });

    await check('5 workflow status, full-text queue and the most recent record', async () => {
      assert.deepEqual(await keyedStatus(owner.token, owner.taskId, owner.keys),
        { [K0]: 'final_include', [K1]: 'final_include', [K2]: 'final_include' });
      const queue = await requireOk(SERVER, `/api/tasks/${owner.taskId}/work-queue/fulltext`, { token: owner.token });
      assert.deepEqual(queue.queue.map(item => item.key).sort(), owner.keys,
        'every included reference reaches the full-text queue');
      const latest = await requireOk(SERVER,
        `/api/tasks/${owner.taskId}/screening-arbitrations/latest?stage=stage1`, { token: owner.token });
      assert.deepEqual(latest.records.map(row => row.zotero_key).sort(), owner.keys,
        'the most recent record is the complete archive');
      assert.equal(latest.records.find(row => row.zotero_key === K0).final_decision, 'include');
      assert.equal(latest.records.find(row => row.zotero_key === K2).final_decision, 'include');
    });

    await check('6 the English interface shows the new notes in English', async () => {
      const enPage = kept[1] = await openAs(browser, SERVER, owner.token, 'workspace/home', { language: 'en' });
      await openReader(enPage);
      await waitFor(enPage, () => !!document.querySelector('#rf-arbitration-reveal'), 'the decided item is shown');
      const reveal = await enPage.locator('#rf-arbitration-reveal').innerText();
      assert.ok(reveal.includes(FINAL_NOTE_EN), reveal);
      /* What a screener wrote as the reason is that screener's own text and stays as it was written
         in every interface; the words of the page around it are what must be English here. */
      const reasons = await enPage.locator('#rf-arbitration-reveal .rf-arbitration-screener-reason').allInnerTexts();
      assert.ok(reasons.length > 0, 'the reasons of the screeners are shown under their lines: ' + reveal);
      const words = await enPage.evaluate(() => {
        const copy = document.querySelector('#rf-arbitration-reveal').cloneNode(true);
        copy.querySelectorAll('.rf-arbitration-screener-reason').forEach(node => node.remove());
        return copy.textContent;
      });
      assert.ok(!cjk(words), 'no Chinese left in the words of the note: ' + words);
      const footer = await readerStatus(enPage);
      assert.match(footer, /Arbitration archived · Record #\d+/);
      assert.ok(!cjk(footer), 'no Chinese left in the footer: ' + footer);
      await enPage.context().close();
      kept[1] = null;
    });

    /* ----- a second task: one member has not screened the conflicts yet ----- */
    let second = null;
    await check('7 an item a member has not screened yet: the archive succeeds with the pending hint', async () => {
      second = await createTask(SERVER, owner.token, 'page-arbitration-pending-browser');
      await requireOk(SERVER, `/api/tasks/${second.taskId}/collaboration/business-role/${owner.userId}`, {
        method: 'PUT', token: owner.token, body: { business_role: 'reconciler' },
      });
      await pickTaskIn(ownerPage, second.taskId);
      await openTeamPanel(ownerPage);
      for (const name of ['p217bs1', 'p217bs2', 'p217bs3']) await inviteMember(ownerPage, name, 'coder');
      for (const [account, plan] of [
        [s1, { [K0]: 'include', [K1]: 'include', [K2]: 'include' }],
        [s2, { [K0]: 'exclude', [K1]: 'include', [K2]: 'exclude' }],
      ]) {
        pageErrors.push(...await voteAs(browser, account, plan, { taskId: second.taskId }));
      }
      await setStageModes(ownerPage, ['paused', 'paused', 'paused']);
      await openReader(ownerPage);
      await waitFor(ownerPage, () => !!document.querySelector('#rf-arbitration-include'), 'the decision buttons appear');
      assert.deepEqual((await readerDecideEvery(ownerPage)).sort(), [K0, K2]);
      const archived = await readerArchive(ownerPage);
      assert.equal(archived.status, 'completed', 'the archive is not blocked');
      assert.deepEqual(archived.workflow.sealed, []);
      assert.deepEqual(archived.workflow.pending, { [K0]: 'pending_screening', [K2]: 'pending_screening' });
      const footer = await readerStatus(ownerPage);
      assert.ok(footer.includes('有 2 ' + PENDING_ZH), footer);
      await ownerPage.screenshot({ path: path.join(ARTIFACTS, 'blind-page-pending.png'), fullPage: true });
      const status = await keyedStatus(owner.token, second.taskId, second.keys);
      assert.notEqual(status[K0], 'final_include');
      assert.notEqual(status[K2], 'final_include');
    });

    await check('8 after that member votes, opening the page again seals the items and the hint disappears', async () => {
      await setStageModes(ownerPage, ['all', 'all', 'all']);
      pageErrors.push(...await voteAs(browser, s3,
        { [K0]: 'include', [K1]: 'include', [K2]: 'exclude' }, { taskId: second.taskId }));
      await setStageModes(ownerPage, ['paused', 'paused', 'paused']);
      await openReader(ownerPage);
      await waitFor(ownerPage, pending => {
        const footer = document.querySelector('#rf-arbitration-footer')?.textContent || '';
        return footer.includes('仲裁已归档') && !footer.includes(pending)
          && !!document.querySelector('#rf-arbitration-reveal');
      }, 'archived, sealed and no pending hint', { timeout: 25000, arg: PENDING_ZH });
      assert.ok((await ownerPage.locator('#rf-arbitration-reveal').innerText()).includes(FINAL_NOTE_ZH));
      assert.equal(await reviseButtons(ownerPage), 0);
      assert.deepEqual(await keyedStatus(owner.token, second.taskId, second.keys),
        { [K0]: 'final_include', [K1]: 'final_include', [K2]: 'final_include' });
    });

    await check('9 no uncaught page errors', async () => {
      const errors = [...pageErrors, ...kept.filter(Boolean).flatMap(page => page.pageErrors || [])];
      assert.deepEqual(errors, [], 'pages must not throw: ' + errors.join(' | '));
    });
  } finally {
    for (const page of kept) if (page) await page.context().close().catch(() => {});
    await browser.close();
  }

  console.log(`Page arbitration browser acceptance: ${failures.length ? 'FAIL' : 'PASS'} (${checks} checks)`);
  console.log(JSON.stringify({ checks, errors: failures.length }));
  if (failures.length) {
    for (const failure of failures) console.log('FAILED', failure.name, '\n', failure.message.split('\n').slice(0, 6).join('\n'));
    process.exit(1);
  }
})().catch(error => {
  console.error('Page arbitration browser acceptance: CRASH');
  console.error(error && error.stack || error);
  console.log(JSON.stringify({ checks, errors: failures.length + 1 }));
  process.exit(1);
});
