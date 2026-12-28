'use strict';
/*
 * Real-browser gate of three page changes of 2.1.8:
 *  - a task that has no owner on record offers a past participant of the task to
 *    register as its owner (team panel);
 *  - a coding dimension can be renamed (coding scheme page), and a name another
 *    dimension already has is refused in the language of the interface;
 *  - a member removed from a task is told so, also when another task of the same
 *    name stays listed (membership notice goes by the task id).
 *
 * Real backend + real Chromium. Accounts, tasks and references are prepared
 * through the API; everything under test goes through the pages.
 *
 * Run (the gate file build/tests/test_218_missing_page_entries_browser.py starts
 * and stops an isolated server-mode instance and skips honestly when Playwright
 * is not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_PAGE_ENTRIES_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_PAGE_ENTRIES_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_missing_page_entries_browser.cjs
 *
 * The data folder is the instance's own scratch folder: two states are made
 * there that the API does not offer (a task that lost its owner record the way
 * the product's recovery test makes it, and two tasks of exactly the same name).
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_PAGE_ENTRIES_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_PAGE_ENTRIES_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_PAGE_ENTRIES_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'page-entries', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_PAGE_ENTRIES_URL and REVIEWFLOW_PAGE_ENTRIES_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const RIS = `TY  - JOUR
TI  - Study One
AU  - Ada
DO  - 10.9999/page-entries.1
PY  - 2020
ER  -

TY  - JOUR
TI  - Study Two
AU  - Bob
DO  - 10.9999/page-entries.2
PY  - 2021
ER  -

TY  - JOUR
TI  - Study Three
AU  - Cal
DO  - 10.9999/page-entries.3
PY  - 2022
ER  -
`;

const results = [];

async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 10).join('\n'));
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}

/* ---------- HTTP preparation ---------- */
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
  return { username, ...(await must('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } })) };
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
    if (keys.length >= 3) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(keys.length, 3, 'the task must hold the three synthetic references');
  return task.task_id;
}
async function articleKeys(token, taskId) {
  const listing = await must(`/api/tasks/${taskId}/articles`, { token });
  return (listing.articles || []).map(item => item.zotero_key).sort();
}
/* The task loses its owner record the way the product's own recovery test makes
   it: the collaboration store is damaged and then repaired (it is rebuilt empty). */
async function loseOwnerRecord(token, taskId) {
  const store = path.join(DATA, 'tasks', taskId, 'collaboration.db');
  // After a repair the store is only rebuilt by the next write, so it may be missing.
  if (fs.existsSync(store)) fs.writeFileSync(store, 'not-a-sqlite-database-anymore');
  const repaired = await must(`/api/tasks/${taskId}/collaboration/repair`, { method: 'POST', token });
  assert.equal(repaired.repaired, true);
  const progress = await http(`/api/tasks/${taskId}/team-progress`, { token });
  assert.equal(progress.status, 409);
  assert.equal(progress.data?.detail?.message_key, 'coding.collaboration_owner_unset');
}

/* ---------- browser helpers ---------- */
async function waitFor(page, predicate, label, { timeout = 20000, interval = 120, arg } = {}) {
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
  await page.screenshot({ path: path.join(ARTIFACTS, name + '.png') });
  console.log('shot', name);
}
async function open(browser, token, { language = null } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  page.writes = [];
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.on('request', request => {
    if (request.method() !== 'GET') page.writes.push([request.method(), new URL(request.url()).pathname, request.postData()]);
  });
  /* Every toast the page shows is kept, also after it faded. */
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
    document.addEventListener('DOMContentLoaded', collect);
  });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => Array.isArray(S.tasks) && S.tasks.length > 0, 'the task list is loaded');
  await page.waitForTimeout(800);
  return page;
}
async function pick(page, taskId) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, taskId);
  try {
    await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  } catch (error) {
    console.log('PICK STATE', JSON.stringify(await page.evaluate(() => ({
      task: S.task && S.task.task_id, tasks: (S.tasks || []).map(item => item.task_id), page: S.page,
      hash: location.hash, dialog: !!document.getElementById('rf-confirm-dialog')}))));
    throw error;
  }
  await page.waitForTimeout(800);
}
async function nav(page, destination) {
  const deadline = Date.now() + 20000;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(target => go(target), destination);
    if (last === true) {
      const shown = await waitFor(page, section => {
        const node = document.querySelector(`#appMain section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `page shown (${destination})`, { timeout: 5000, arg: destination }).catch(() => false);
      if (shown) { await page.waitForTimeout(500); return; }
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`navigation failed (go()=${JSON.stringify(last)}): ${destination}`);
}
async function openTasksTab(page) {
  await nav(page, 'home');
  await page.locator('#wf-tab-tasks').click();
  await page.waitForTimeout(500);
}
const dialog = page => page.locator('#rf-confirm-dialog[open]');
const confirmButton = page => dialog(page).locator('.rf-confirm-actions button:last-child');
const cancelButton = page => dialog(page).locator('.rf-confirm-actions button:first-child');
/* The confirm button is always the last one; its colour depends on the kind of action. */
async function answerDialog(page, which) {
  await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
  await (which === 'confirm' ? confirmButton(page) : cancelButton(page)).click();
  await waitFor(page, () => !document.getElementById('rf-confirm-dialog'), 'the dialog is closed');
}
async function noDialogLeft(page) {
  if (await page.locator('#rf-confirm-dialog').count()) await page.keyboard.press('Escape');
  await waitFor(page, () => !document.getElementById('rf-confirm-dialog'), 'no dialog is left open');
}
const panelState = page => page.evaluate(() => {
  const box = document.getElementById('teamRepair');
  return {
    button: Array.from(box.querySelectorAll('button')).map(node => node.textContent),
    repairHidden: box.hidden,
    message: document.getElementById('teamMessage').textContent,
    inviteHidden: document.getElementById('teamInvite').hidden,
    rows: document.querySelectorAll('#teamList .team-member').length,
    listText: document.getElementById('teamList').textContent.replace(/\s+/g, ' ').slice(0, 300),
  };
});

(async () => {
  const browser = await chromium.launch();

  /* ================= owner: a task without an owner on record ================= */
  const owner = await register('own');
  let taskId = null, page = null;
  await check('owner: the button appears with the error while the open task has no owner on record', async () => {
    taskId = await createTask(owner.token, 'owner-record-lost-' + hex(2));
    page = await open(browser, owner.token);
    await pick(page, taskId);
    await openTasksTab(page);
    await waitFor(page, () => !document.getElementById('teamPanel').hidden, 'team panel visible');
    await loseOwnerRecord(owner.token, taskId);
    await page.evaluate(() => refreshTeam());
    await waitFor(page, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('button');
    }, 'the re-register button is shown');
    const state = await panelState(page);
    assert.deepEqual(state.button, ['重新登记负责人']);
    assert.equal(state.message, '此任务尚未登记负责人，暂时无法在服务器上管理。');
    assert.equal(state.inviteHidden, true);
    assert.equal(state.rows, 0);
    await shot(page, 'owner-1-button-with-error');
  });
  await check('owner: cancelling the question sends nothing and keeps the button', async () => {
    await noDialogLeft(page);
    const before = page.writes.length;
    await page.locator('#teamRepair button').click();
    await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
    const asked = await page.locator('#rf-confirm-message').textContent();
    assert.equal(asked, '此任务创建于团队功能推出前，尚未登记负责人。登记后，你将成为任务负责人，可管理任务和成员。原有参与者需经你重新邀请才能再次访问此任务。是否继续登记？');
    await shot(page, 'owner-2-question');
    await answerDialog(page, 'cancel');
    assert.equal(page.writes.length, before, 'nothing must be sent');
    assert.deepEqual((await panelState(page)).button, ['重新登记负责人']);
  });
  await check('owner: confirming registers the owner: the task is listed again and the team panel recovers', async () => {
    await noDialogLeft(page);
    await page.evaluate(() => { window.__toasts.length = 0; });
    await page.locator('#teamRepair button').click();
    await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
    const [response] = await Promise.all([
      page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/collaboration/rebind')
        && item.request().method() === 'POST', { timeout: 15000 }),
      confirmButton(page).click(),
    ]);
    assert.equal(response.status(), 200, (await response.text()).slice(0, 300));
    await waitFor(page, id => (S.tasks || []).some(task => task.task_id === id)
      && !document.getElementById('teamPanel').hidden
      && document.querySelectorAll('#teamList .team-member').length === 1, 'the team panel shows the owner again', { arg: taskId });
    await waitFor(page, () => window.__toasts.includes('已重新登记负责人。'), 'the confirmation toast');
    const state = await panelState(page);
    assert.equal(state.repairHidden, true);
    assert.equal(state.inviteHidden, false);
    assert.ok(state.listText.includes(owner.username) && state.listText.includes('任务负责人'), state.listText);
    await page.waitForTimeout(700);
    await shot(page, 'owner-3-recovered');
    const progress = await http(`/api/tasks/${taskId}/team-progress`, { token: owner.token });
    assert.equal(progress.status, 200, progress.text.slice(0, 200));
    assert.equal(progress.data.can_manage, true);
    assert.equal(progress.data.owner_user_id, owner.user.id);
    const listed = await must('/api/tasks', { token: owner.token });
    assert.ok(listed.tasks.some(task => task.task_id === taskId), 'the task is in the list again');
  });
  await check('owner: the English interface shows the button and the question in English', async () => {
    // The page must be open before the record is lost: this group looks at the
    // button inside the team panel. That such a task turns up on the home page
    // as a card to recover is checked in the group after this one.
    const english = await open(browser, owner.token, { language: 'en' });
    try {
      await pick(english, taskId);
      await openTasksTab(english);
      await loseOwnerRecord(owner.token, taskId);
      await english.evaluate(() => refreshTeam());
      await waitFor(english, () => {
        const box = document.getElementById('teamRepair');
        return !box.hidden && !!box.querySelector('button');
      }, 'the re-register button is shown (English)');
      const state = await panelState(english);
      assert.deepEqual(state.button, ['Register as task owner']);
      assert.equal(state.message, 'This task has no owner on record, so it cannot be managed on the server yet.');
      await english.locator('#teamRepair button').click();
      await dialog(english).waitFor({ state: 'visible', timeout: 6000 });
      const asked = await english.locator('#rf-confirm-message').textContent();
      assert.equal(asked, 'This task was created before team features existed and has no owner. Once registered, you become its owner and can manage its members and the task; others who took part in it can use it again only after you invite them back. Continue?');
      await shot(english, 'owner-4-english');
      await answerDialog(english, 'cancel');
    } finally { await english.context().close(); }
    // Put the task back in the normal state for the later groups.
    const back = await http(`/api/tasks/${taskId}/collaboration/rebind`, { method: 'POST', token: owner.token, body: { confirm: true } });
    assert.equal(back.status, 200, back.text.slice(0, 200));
  });
  await check('owner: no uncaught page error', async () => {
    assert.deepEqual(page.pageErrors, []);
  });
  if (page) await page.context().close();

  /* ===== recover: an old task is offered on the home page to a past participant ===== */
  const past = await register('past');
  let oldTask = null, recoverPage = null;
  const recoverCard = (target, name) => target.locator('#hubGrid .hubcard[data-owner-record="owner_missing"]', { hasText: name });
  await check('recover: a past participant is offered the old task on the home page, only to recover it', async () => {
    const name = 'old-task-to-recover-' + hex(2);
    oldTask = await createTask(past.token, name);
    await loseOwnerRecord(past.token, oldTask);
    recoverPage = await open(browser, past.token);
    await openTasksTab(recoverPage);
    await waitFor(recoverPage, id => (S.tasks || []).some(task => task.task_id === id && task.owner_record === 'owner_missing'),
      'the old task is listed as a card to recover', { arg: oldTask });
    const card = recoverCard(recoverPage, name);
    await card.waitFor({ state: 'visible', timeout: 6000 });
    assert.equal(await card.locator('.recover-mark').textContent(), '待找回');
    assert.ok((await card.textContent()).includes('此任务创建于团队功能推出前，尚未登记负责人。'));
    assert.deepEqual(await card.locator('button').allTextContents(), ['重新登记负责人']);
    // It cannot be opened before an owner is registered: it is not among the tasks to choose.
    const offered = await recoverPage.evaluate(id => ({
      options: Array.from(document.querySelectorAll('#taskSel option')).map(node => node.value),
      current: S.task && S.task.task_id,
      openable: openableTasks().map(task => task.task_id),
    }), oldTask);
    assert.ok(!offered.options.includes(oldTask), JSON.stringify(offered));
    assert.equal(offered.current, null);
    assert.deepEqual(offered.openable, []);
    await shot(recoverPage, 'recover-1-card');
  });
  await check('recover: an account that never took part in the task does not get the card', async () => {
    const outsider = await open(browser, owner.token);
    try {
      const listed = await outsider.evaluate(id => (S.tasks || []).some(task => task.task_id === id), oldTask);
      assert.equal(listed, false);
      assert.equal(await outsider.locator('#hubGrid .hubcard[data-owner-record="owner_missing"]').count(), 0);
    } finally { await outsider.context().close(); }
  });
  await check('recover: cancelling the question sends nothing and keeps the card', async () => {
    await noDialogLeft(recoverPage);
    const before = recoverPage.writes.length;
    await recoverCard(recoverPage, 'old-task-to-recover-').locator('button').click();
    await dialog(recoverPage).waitFor({ state: 'visible', timeout: 6000 });
    assert.equal(await recoverPage.locator('#rf-confirm-message').textContent(),
      '此任务创建于团队功能推出前，尚未登记负责人。登记后，你将成为任务负责人，可管理任务和成员。原有参与者需经你重新邀请才能再次访问此任务。是否继续登记？');
    await answerDialog(recoverPage, 'cancel');
    assert.equal(recoverPage.writes.length, before, 'nothing must be sent');
    assert.equal(await recoverCard(recoverPage, 'old-task-to-recover-').locator('button').isDisabled(), false);
  });
  await check('recover: confirming registers the owner: the card becomes an ordinary task that opens', async () => {
    await noDialogLeft(recoverPage);
    await recoverPage.evaluate(() => { window.__toasts.length = 0; });
    await recoverCard(recoverPage, 'old-task-to-recover-').locator('button').click();
    await dialog(recoverPage).waitFor({ state: 'visible', timeout: 6000 });
    const [response] = await Promise.all([
      recoverPage.waitForResponse(item => new URL(item.url()).pathname.endsWith('/collaboration/rebind')
        && item.request().method() === 'POST', { timeout: 15000 }),
      confirmButton(recoverPage).click(),
    ]);
    assert.equal(response.status(), 200, (await response.text()).slice(0, 300));
    await waitFor(recoverPage, () => window.__toasts.includes('已重新登记负责人。'), 'the confirmation toast');
    const state = await recoverPage.evaluate(id => ({
      recoverable: (S.tasks || []).filter(task => task.owner_record === 'owner_missing').map(task => task.task_id),
      marked: (S.tasks || []).some(task => task.task_id === id && task.owner_record),
      options: Array.from(document.querySelectorAll('#taskSel option')).map(node => node.value),
      cards: document.querySelectorAll('#hubGrid .hubcard[data-owner-record="owner_missing"]').length,
    }), oldTask);
    assert.deepEqual(state, { recoverable: [], marked: false, options: [oldTask], cards: 0 });
    const ordinary = recoverPage.locator('#hubGrid .hubcard', { hasText: 'old-task-to-recover-' });
    assert.ok((await ordinary.locator('button').allTextContents()).includes('进入'));
    await ordinary.locator('button', { hasText: '进入' }).click();
    await waitFor(recoverPage, id => !!S.task && S.task.task_id === id && S.page === 'screen',
      'the recovered task opens', { arg: oldTask });
    await shot(recoverPage, 'recover-2-opened');
  });
  await check('recover: the English interface shows the card in English', async () => {
    const name = 'old-task-english-' + hex(2);
    const task = await createTask(past.token, name);
    await loseOwnerRecord(past.token, task);
    const english = await open(browser, past.token, { language: 'en' });
    try {
      await openTasksTab(english);
      const card = recoverCard(english, name);
      await card.waitFor({ state: 'visible', timeout: 6000 });
      assert.equal(await card.locator('.recover-mark').textContent(), 'To be recovered');
      assert.ok((await card.textContent()).includes('Created before team features existed, this task has no owner.'));
      assert.deepEqual(await card.locator('button').allTextContents(), ['Register as task owner']);
      await shot(english, 'recover-3-english');
    } finally { await english.context().close(); }
  });
  await check('recover: no uncaught page error', async () => {
    assert.deepEqual(recoverPage.pageErrors, []);
  });
  if (recoverPage) await recoverPage.context().close();

  /* ================= rename: a coding dimension ================= */
  let dimensionTask = null, renamePage = null, dimensionId = null;
  await check('rename: a dimension row offers rename before delete', async () => {
    dimensionTask = await createTask(owner.token, 'dimension-rename-' + hex(2));
    renamePage = await open(browser, owner.token);
    await pick(renamePage, dimensionTask);
    await nav(renamePage, 'scheme');
    await waitFor(renamePage, () => document.getElementById('dimBody'), 'the dimension table');
    await renamePage.locator('#dimName').fill('人口');
    await renamePage.locator('#dimOpts').fill('老年,青年');
    await renamePage.locator('#addDimBtn').click();
    await waitFor(renamePage, () => document.querySelectorAll('#dimBody tr').length === 1
      && document.querySelector('#dimBody tr td b')?.textContent === '人口', 'the new dimension row');
    const buttons = await renamePage.locator('#dimBody tr td:last-child button').allTextContents();
    /* rename comes first, then the description editor, then delete */
    assert.deepEqual(buttons, ['改名', '描述', '删除']);
    const dimensions = (await must(`/api/tasks/${dimensionTask}/coding/dimensions`, { token: owner.token })).dimensions;
    assert.equal(dimensions.length, 1);
    dimensionId = dimensions[0].id;
    await shot(renamePage, 'rename-1-row');
  });
  let coded = null, codedBefore = null;
  await check('rename: cancelling keeps the name and sends nothing', async () => {
    // A coding value saved before the rename must still be there afterwards. Coding
    // opens for a record only after it passed both screening stages.
    const keys = await articleKeys(owner.token, dimensionTask);
    coded = keys[0];
    const vote = { zotero_key: coded, decision: 'include', reason: '', notes: '' };
    const first = await http(`/api/tasks/${dimensionTask}/decisions`, { method: 'POST', token: owner.token, body: vote });
    const second = first.status === 200
      ? await http(`/api/tasks/${dimensionTask}/stage2/decisions`, { method: 'POST', token: owner.token, body: vote }) : first;
    const saved = second.status === 200
      ? await http(`/api/tasks/${dimensionTask}/coding/values`, { method: 'POST', token: owner.token, body: { zotero_key: coded, dim_id: dimensionId, value: '老年' } })
      : second;
    note('saving a coding value before the rename', { first: first.status, second: second.status, saved: saved.status, answer: saved.text.slice(0, 200) });
    if (saved.status === 200) {
      codedBefore = (await http(`/api/tasks/${dimensionTask}/coding/values/${encodeURIComponent(coded)}`, { token: owner.token })).data;
    }
    const before = renamePage.writes.length;
    await renamePage.locator('#dimBody tr td:last-child button').first().click();
    await dialog(renamePage).waitFor({ state: 'visible', timeout: 6000 });
    assert.equal(await renamePage.locator('#rf-confirm-title').textContent(), '重命名');
    assert.equal(await renamePage.locator('#rf-confirm-message').textContent(), '新的维度名称：');
    assert.equal(await dialog(renamePage).locator('input').inputValue(), '人口');
    await shot(renamePage, 'rename-2-question');
    await answerDialog(renamePage, 'cancel');
    assert.equal(renamePage.writes.length, before, 'nothing must be sent');
    assert.equal(await renamePage.locator('#dimBody tr td b').first().textContent(), '人口');
  });
  await check('rename: keeping the same name sends nothing', async () => {
    const before = renamePage.writes.length;
    await renamePage.locator('#dimBody tr td:last-child button').first().click();
    await dialog(renamePage).waitFor({ state: 'visible', timeout: 6000 });
    await confirmButton(renamePage).click();
    await waitFor(renamePage, () => !document.getElementById('rf-confirm-dialog'), 'the dialog is closed');
    await renamePage.waitForTimeout(600);
    assert.equal(renamePage.writes.length, before, 'nothing must be sent');
    assert.equal(await renamePage.locator('#dimBody tr td b').first().textContent(), '人口');
  });
  await check('rename: a name another dimension already has is refused and the name stays', async () => {
    await renamePage.locator('#dimName').fill('干预');
    await renamePage.locator('#dimType').selectOption('text');
    await renamePage.locator('#addDimBtn').click();
    await waitFor(renamePage, () => document.querySelectorAll('#dimBody tr').length === 2, 'the second dimension row');
    const row = renamePage.locator('#dimBody tr', { has: renamePage.locator('b', { hasText: '人口' }) });
    await renamePage.evaluate(() => { window.__toasts.length = 0; });
    await row.locator('td:last-child button').first().click();
    await dialog(renamePage).waitFor({ state: 'visible', timeout: 6000 });
    await dialog(renamePage).locator('input').fill('干预');
    const [response] = await Promise.all([
      renamePage.waitForResponse(item => item.request().method() === 'PUT'
        && new URL(item.url()).pathname.endsWith(`/coding/dimensions/${dimensionId}`), { timeout: 15000 }),
      confirmButton(renamePage).click(),
    ]);
    assert.equal(response.status(), 400, (await response.text()).slice(0, 200));
    assert.deepEqual(Object.keys(response.request().postDataJSON()), ['name']);
    await waitFor(renamePage, () => window.__toasts.includes('维度名称已存在：干预（请改用其他名称）'), 'the refusal is shown');
    await waitFor(renamePage, () => document.querySelectorAll('#dimBody tr').length === 2
      && Array.from(document.querySelectorAll('#dimBody tr td b')).map(node => node.textContent).join(',') === '人口,干预',
      'both names are unchanged');
    await shot(renamePage, 'rename-3-refused');
    const answer = await response.json();
    assert.equal(answer.detail.message_key, 'coding.dimension_name_taken');
    assert.deepEqual(answer.detail.params, {name: '干预'});
  });
  await check('rename: a new name is saved, announced, keeps its coding values and is still there after a reload', async () => {
    await renamePage.evaluate(() => { window.__toasts.length = 0; });
    const row = renamePage.locator('#dimBody tr', { has: renamePage.locator('b', { hasText: '人口' }) });
    await row.locator('td:last-child button').first().click();
    await dialog(renamePage).waitFor({ state: 'visible', timeout: 6000 });
    await dialog(renamePage).locator('input').fill('研究对象');
    const [response] = await Promise.all([
      renamePage.waitForResponse(item => item.request().method() === 'PUT'
        && new URL(item.url()).pathname.endsWith(`/coding/dimensions/${dimensionId}`), { timeout: 15000 }),
      confirmButton(renamePage).click(),
    ]);
    assert.equal(response.status(), 200, (await response.text()).slice(0, 300));
    assert.deepEqual(response.request().postDataJSON(), { name: '研究对象' });
    await waitFor(renamePage, () => Array.from(document.querySelectorAll('#dimBody tr td b')).map(node => node.textContent).join(',') === '研究对象,干预',
      'the row shows the new name');
    assert.ok((await renamePage.evaluate(() => window.__toasts)).includes('已将维度「人口」改名为「研究对象」'),
      JSON.stringify(await renamePage.evaluate(() => window.__toasts)));
    await shot(renamePage, 'rename-3-renamed');
    const dimensions = (await must(`/api/tasks/${dimensionTask}/coding/dimensions`, { token: owner.token })).dimensions;
    assert.deepEqual(dimensions.map(item => [item.id, item.name]), [[dimensionId, '研究对象'], [dimensions[1].id, '干预']]);
    assert.deepEqual(dimensions[0].options, ['老年', '青年'], 'the options stay with the renamed dimension');
    if (codedBefore) {
      const after = await http(`/api/tasks/${dimensionTask}/coding/values/${encodeURIComponent(coded)}`, { token: owner.token });
      assert.equal(after.status, 200, after.text.slice(0, 300));
      assert.deepEqual(after.data.values, codedBefore.values);
      assert.ok(Object.keys(after.data.values).length > 0, 'a coding value must have been saved before the rename');
    } else {
      note('no coding value could be saved before the rename, so their survival is not verified here', null);
    }
    await renamePage.reload();
    await renamePage.waitForFunction(() => typeof S !== 'undefined' && S.task, null, { timeout: 25000 });
    await pick(renamePage, dimensionTask);
    await nav(renamePage, 'scheme');
    await waitFor(renamePage, () => Array.from(document.querySelectorAll('#dimBody tr td b')).map(node => node.textContent).join(',') === '研究对象,干预',
      'the new name after a reload');
  });
  await check('rename: the English interface shows the button and the question in English', async () => {
    const english = await open(browser, owner.token, { language: 'en' });
    try {
      await pick(english, dimensionTask);
      await nav(english, 'scheme');
      await waitFor(english, () => document.querySelectorAll('#dimBody tr').length === 2, 'the dimension rows (English)');
      const buttons = await english.locator('#dimBody tr td:last-child button').first().allTextContents();
      assert.deepEqual(buttons, ['Rename']);
      await english.locator('#dimBody tr td:last-child button').first().click();
      await dialog(english).waitFor({ state: 'visible', timeout: 6000 });
      assert.equal((await english.locator('#rf-confirm-message').textContent()).trim(), 'New dimension name:');
      await shot(english, 'rename-4-english');
      await answerDialog(english, 'cancel');
      // A name another dimension already has is refused in English as well.
      await english.evaluate(() => { window.__toasts.length = 0; });
      await english.locator('#dimBody tr td:last-child button').first().click();
      await dialog(english).waitFor({ state: 'visible', timeout: 6000 });
      await dialog(english).locator('input').fill('干预');
      await confirmButton(english).click();
      await waitFor(english, () => window.__toasts.includes('This dimension name is already in use: 干预. Choose another name.'),
        'the refusal is shown in English');
      await shot(english, 'rename-5-english-refused');
      await waitFor(english, () => !document.getElementById('rf-confirm-dialog'), 'the dialog is closed');
    } finally { await english.context().close(); }
  });
  if (renamePage) {
    await check('rename: no uncaught page error', async () => { assert.deepEqual(renamePage.pageErrors, []); });
    await renamePage.context().close();
  }

  /* ================= notice: removed from a task another task is named like ================= */
  let ownerPage = null;
  await check('notice: the removed member is told although a task of the same name stays listed', async () => {
    const member = await register('mem');
    // A server refuses a second task of the same name, so the duplicate is made in
    // the scratch data folder the way old data can look: the personal task is
    // given the team task's name.
    const sharedName = '同名任务' + hex(2);
    const teamTask = await createTask(owner.token, sharedName, { references: false });
    const ownTask = await createTask(member.token, sharedName + '-personal', { references: false });
    const manifest = path.join(DATA, 'tasks', ownTask, 'task.json');
    const record = JSON.parse(fs.readFileSync(manifest, 'utf8'));
    record.display_name = sharedName;
    fs.writeFileSync(manifest, JSON.stringify(record));
    const ownNames = (await must('/api/tasks', { token: member.token })).tasks.map(task => task.name);
    assert.deepEqual(ownNames, [sharedName], 'the personal task now carries the team task name');
    ownerPage = await open(browser, owner.token);
    await pick(ownerPage, teamTask);
    await openTasksTab(ownerPage);
    await waitFor(ownerPage, () => !document.getElementById('teamInvite').hidden, 'the invite row');
    await ownerPage.locator('#teamInviteName').fill(member.username);
    await ownerPage.locator('#teamInviteRole').selectOption('coder');
    const [invitation] = await Promise.all([
      ownerPage.waitForResponse(item => new URL(item.url()).pathname.endsWith('/collaboration/invite')
        && item.request().method() === 'POST', { timeout: 15000 }),
      ownerPage.locator('#teamInviteBtn').click(),
    ]);
    assert.ok([200, 201].includes(invitation.status()), `${invitation.status()} ${(await invitation.text()).slice(0, 200)}`);
    await waitFor(ownerPage, name => Array.from(document.querySelectorAll('#teamList .team-member'))
      .some(row => row.textContent.includes(name)), 'the member is listed', { arg: member.username });

    const memberPage = await open(browser, member.token);
    try {
      await pick(memberPage, ownTask);
      await openTasksTab(memberPage);
      const listedNames = await must('/api/tasks', { token: member.token });
      assert.equal(listedNames.tasks.filter(task => task.name === sharedName).length, 2,
        'the member must hold two tasks of exactly the same name');
      await waitFor(memberPage, name => (S.tasks || []).filter(task => task.name === name).length === 2,
        'the member sees both tasks', { arg: sharedName });
      await memberPage.waitForTimeout(2500);   // let the event stream of the page connect
      await memberPage.evaluate(() => { window.__toasts.length = 0; });

      const row = ownerPage.locator('#teamList .team-member', { hasText: member.username });
      await row.locator('button.team-more').click();
      await row.locator('button.team-remove').click();
      await dialog(ownerPage).waitFor({ state: 'visible', timeout: 6000 });
      const [removal] = await Promise.all([
        ownerPage.waitForResponse(item => new URL(item.url()).pathname.includes('/collaboration/roles/')
          && item.request().method() === 'DELETE', { timeout: 15000 }),
        confirmButton(ownerPage).click(),
      ]);
      assert.equal(removal.status(), 200, (await removal.text()).slice(0, 200));

      // The member's page learns it through its own event stream and refreshed list.
      let shown = false;
      const deadline = Date.now() + 15000;
      while (Date.now() < deadline && !shown) {
        shown = await memberPage.evaluate(name => window.__toasts.includes('你已被移出团队任务“' + name + '”'), sharedName);
        if (!shown) await memberPage.waitForTimeout(250);
      }
      await shot(memberPage, 'notice-1-member-page');
      const listed = await memberPage.evaluate(name => (S.tasks || []).filter(task => task.name === name).map(task => task.task_id), sharedName);
      assert.deepEqual(listed, [ownTask], 'the personal task of the same name stays listed');
      assert.equal(shown, true, `the notice was not shown; toasts seen: ${JSON.stringify(await memberPage.evaluate(() => window.__toasts))}`);
      assert.deepEqual(memberPage.pageErrors, []);
    } finally { await memberPage.context().close(); }
  });
  if (ownerPage) await ownerPage.context().close();

  await browser.close();
  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length,
    passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
