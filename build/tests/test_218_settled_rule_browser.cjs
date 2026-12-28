'use strict';
/*
 * Real-browser gate of the team setting "when a new member joins, which references
 * count as already settled":
 *  - the team panel shows the setting; the owner changes it after a question that
 *    says what happens next; cancelling sends nothing; the interface is English;
 *  - the screening page of a member that is open meanwhile fetches its queue again
 *    and shows the references to screen (and as settled again) without a reload;
 *  - for a member who is not the owner the row is read-only;
 *  - when the member's page holds an unsaved choice, the queue is left alone and the
 *    person is told that the rule changed;
 *  - no page throws.
 *
 * Real backend + real Chromium. Accounts, the task and the votes are prepared
 * through the API; everything under test goes through the pages.
 *
 * Run (the gate file build/tests/test_218_settled_rule_browser.py starts and stops
 * an isolated server-mode instance and skips honestly when Playwright is not
 * configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_SETTLED_RULE_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_SETTLED_RULE_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_settled_rule_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_SETTLED_RULE_URL || '').replace(/\/$/, '');
const ARTIFACTS = process.env.REVIEWFLOW_SETTLED_RULE_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'settled-rule', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER) {
  console.error('REVIEWFLOW_SETTLED_RULE_URL (isolated server-mode instance) is missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const RIS = `TY  - JOUR
TI  - Study One
AU  - Ada
DO  - 10.9999/settled-rule.1
PY  - 2020
ER  -

TY  - JOUR
TI  - Study Two
AU  - Bob
DO  - 10.9999/settled-rule.2
PY  - 2021
ER  -

TY  - JOUR
TI  - Study Three
AU  - Cal
DO  - 10.9999/settled-rule.3
PY  - 2022
ER  -
`;

/* The sentences of the row, read from the shared dictionary (Chinese source,
   English second), so that the test does not carry a second copy of them. */
const vocabulary = fs.readFileSync(path.join(__dirname, '../../custom_frontend/interface_locale.js'), 'utf8');
const CAPTION = '新成员免筛条件（已裁决文献均免筛）';
const RULE_NAMES = ['认可单人筛选结果', '至少两名筛选员意见一致（默认）', '仅限已裁决的文献'];
const RULE_NOTES = ['仅一人负责筛选时，该成员完成筛选即可。多人负责时，须全员完成且意见一致。', '负责该文献的筛选员须全部完成筛选且意见一致。仅有一名筛选员时，新成员仍需筛选。',
  '未经裁决的文献，即使原筛选员意见一致，新成员仍需筛选。'];
const STRICTER = '是否将新成员免筛条件由「{0}」调整为「{1}」？不再符合条件的文献将重新列入待筛列表，仅限尚未提交筛选结果的成员处理。已提交的结果予以保留，无需重复提交。';
const LOOSER = '是否将新成员免筛条件由「{0}」调整为「{1}」？新条件立即生效，适用于所有历史记录。符合条件的文献无需重复筛选，已提交的结果予以保留。系统将补录缺失的完成记录。若同一文献存在相互矛盾且效力相同的记录，该文献将暂时无法操作，也不计入完成数。';
const CHANGED = '已改为「{0}」';
const VALUES = ['any_screener', 'two_in_agreement', 'adjudicated_only'];

function english(source) {
  const rows = vocabulary.split('\n').filter(line => line.trim().startsWith(`["${source}",`));
  assert.equal(rows.length, 1, `one dictionary row for: ${source}`);
  return vm.runInNewContext(`[${rows[0].trim().replace(/,$/, '')}]`)[0][1];
}
function fill(text, ...args) {
  return text.replace(/\{(\d+)\}/g, (_, index) => args[Number(index)]);
}

const results = [];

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
  return { username, ...(await must('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } }))};
}
async function createTask(token) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'settled-rule-' + hex(2) } });
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'references.ris');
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
/* Opening a task: the task list first, then the team panel data. */
async function openTask(token, taskId) {
  await must('/api/tasks?include_archived=true', { token });
  const progress = await must(`/api/tasks/${taskId}/team-progress`, { token });
  assert.ok(progress && typeof progress === 'object', 'the team data of the task can be read');
}
/* The rule as the pages read it: it travels with the team panel data. */
async function settledRule(token, taskId) {
  const progress = await must(`/api/tasks/${taskId}/team-progress`, { token });
  return progress.settled_rule.settled_rule;
}
async function setBusinessRole(token, taskId, userId, role) {
  await must(`/api/tasks/${taskId}/collaboration/business-role/${userId}`,
    { method: 'PUT', token, body: { business_role: role } });
}
async function invite(token, taskId, member) {
  await must(`/api/tasks/${taskId}/collaboration/invite`,
    { method: 'POST', token, body: { username: member.username, role: 'coder' } });
  await setBusinessRole(token, taskId, member.user.id, 'coder');
}
/* The screening queue the way the screening page reads it. */
async function queue(token, taskId) {
  await must(`/api/tasks/${taskId}/workflow-settings`, { token });
  return must(`/api/tasks/${taskId}/work-queue/screen?order=import`, { token });
}
async function vote(token, taskId, key) {
  const settings = await must(`/api/tasks/${taskId}/workflow-settings`, { token });
  await must(`/api/tasks/${taskId}/decisions`, { method: 'POST', token,
    body: { zotero_key: key, decision: 'include', reason: '', expected_policy_version: settings.version } });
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
/* Waits for something that only the test side can see (requests, counters). */
async function waitUntil(predicate, label, { timeout = 12000, interval = 200 } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    try {
      last = await predicate();
      if (last) return last;
    } catch (error) { last = 'error: ' + error.message; }
    await new Promise(resolve => setTimeout(resolve, interval));
  }
  throw new Error(`timed out (${label}): ${JSON.stringify(last)}`);
}
async function shot(page, name) {
  await page.screenshot({ path: path.join(ARTIFACTS, name + '.png') });
  console.log('shot', name);
}
async function open(browser, token, { language = null } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  page.writes = [];
  page.pageErrors = [];
  page.queueReads = [];
  page.navigations = 0;
  page.ownRead = false;
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.on('framenavigated', frame => { if (frame === page.mainFrame()) page.navigations += 1; });
  page.on('request', request => {
    const url = new URL(request.url());
    if (request.method() !== 'GET') page.writes.push([request.method(), url.pathname, request.postData()]);
    else if (!page.ownRead && url.pathname.includes('/work-queue/')) page.queueReads.push(url.pathname + url.search);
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
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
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
/* The confirm button is always the last one. */
async function answerDialog(page, which) {
  await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
  await (which === 'confirm' ? confirmButton(page) : cancelButton(page)).click();
  await waitFor(page, () => !document.getElementById('rf-confirm-dialog'), 'the dialog is closed');
}
async function noDialogLeft(page) {
  if (await page.locator('#rf-confirm-dialog').count()) await page.keyboard.press('Escape');
  await waitFor(page, () => !document.getElementById('rf-confirm-dialog'), 'no dialog is left open');
}
async function waitRow(page) {
  await waitFor(page, () => {
    const panel = document.getElementById('teamPanel');
    const box = document.getElementById('teamSettledRule');
    return !!(panel && !panel.hidden && box && !box.hidden
      && box.querySelectorAll('input[type=radio]').length === 3);
  }, 'the row of the setting is shown');
}
async function rowState(page) {
  return page.evaluate(() => {
    const box = document.getElementById('teamSettledRule');
    const inputs = Array.from(box.querySelectorAll('input[type=radio]'));
    return {
      caption: (box.querySelector('p') || {}).textContent || '',
      names: Array.from(box.querySelectorAll('label > span')).map(node => node.textContent),
      notes: Array.from(box.querySelectorAll('label > small')).map(node => node.textContent),
      values: inputs.map(input => input.value),
      checked: inputs.map(input => input.checked),
      disabled: inputs.map(input => input.disabled),
    };
  });
}
/* The screening queue, asked for inside the member's own page session. */
async function queueState(page, taskId) {
  page.ownRead = true;
  try {
    return await page.evaluate(async id => {
      const body = await api('/api/tasks/' + encodeURIComponent(id) + '/work-queue/screen?order=import');
      const chip = document.getElementById('scrPos');
      return {
        pos: chip ? chip.textContent : null,
        items: body.queue.map(item => ({
          key: item.key, completed: !!item.completed, writable: !!item.writable, reason: item.reason || ''}))};
    }, taskId);
  } finally { page.ownRead = false; }
}
async function choose(page, value) {
  await page.locator(`#teamSettledRule input[value="${value}"]`).check();
  await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
  return page.locator('#rf-confirm-message').textContent();
}
async function confirmChange(page) {
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/collaboration/settled-rule')
      && item.request().method() === 'PUT', { timeout: 15000 }),
    confirmButton(page).click(),
  ]);
  assert.equal(response.status(), 200, (await response.text()).slice(0, 300));
  return response.request().postDataJSON();
}

(async () => {
  const browser = await chromium.launch();

  /* ---------- preparation: two members agreed, a third member has nothing to screen ---------- */
  const owner = await register('own');
  const screener = await register('scr');
  const member = await register('new');
  let taskId = null, keys = null;
  let ownerPage = null, memberPage = null;

  await check('member: after two members agreed, the third member has nothing left to screen', async () => {
    taskId = await createTask(owner.token);
    await openTask(owner.token, taskId);
    await setBusinessRole(owner.token, taskId, owner.user.id, 'coder');
    await invite(owner.token, taskId, screener);
    await openTask(screener.token, taskId);
    keys = (await queue(owner.token, taskId)).queue.map(item => item.key);
    assert.equal(keys.length, 3, 'three references to screen');
    for (const key of keys) {
      await vote(owner.token, taskId, key);
      await vote(screener.token, taskId, key);
    }
    await invite(owner.token, taskId, member);
    await openTask(member.token, taskId);
    const items = (await queue(member.token, taskId)).queue
      .map(item => ({ key: item.key, completed: !!item.completed, reason: item.reason || '' }));
    note('member queue before the change', items);
    assert.deepEqual(items.map(item => item.key), keys);
    assert.ok(items.every(item => item.completed && item.reason === 'stage_completed_read_only'),
      JSON.stringify(items));
    assert.equal(await settledRule(member.token, taskId), VALUES[1]);
  });

  /* ---------- owner: the row, the question, cancelling ---------- */
  await check('owner: the team panel shows the setting in English with the current rule chosen', async () => {
    ownerPage = await open(browser, owner.token, { language: 'en' });
    await pick(ownerPage, taskId);
    await openTasksTab(ownerPage);
    await waitRow(ownerPage);
    const state = await rowState(ownerPage);
    assert.equal(state.caption, english(CAPTION));
    assert.deepEqual(state.names, RULE_NAMES.map(english));
    assert.deepEqual(state.notes, RULE_NOTES.map(english));
    assert.deepEqual(state.values, VALUES);
    assert.deepEqual(state.checked, [false, true, false]);
    assert.ok(state.disabled.every(disabled => disabled === false));
    await shot(ownerPage, 'owner-1-row');
  });

  await check('owner: cancelling the question sends nothing and keeps the rule', async () => {
    await noDialogLeft(ownerPage);
    const before = ownerPage.writes.length;
    const asked = await choose(ownerPage, VALUES[2]);
    assert.equal(asked, fill(english(STRICTER), english(RULE_NAMES[1]), english(RULE_NAMES[2])));
    await shot(ownerPage, 'owner-2-question');
    await answerDialog(ownerPage, 'cancel');
    assert.equal(ownerPage.writes.length, before, 'nothing must be sent');
    assert.deepEqual((await rowState(ownerPage)).checked, [false, true, false]);
  });

  /* ---------- owner: confirm; the member's open screening page follows ---------- */
  await check('owner: confirming switches to adjudicated-only, and the member\'s open screening page fetches its queue again and gets the references to screen', async () => {
    memberPage = await open(browser, member.token, { language: 'en' });
    await pick(memberPage, taskId);
    await nav(memberPage, 'screen');
    const before = await queueState(memberPage, taskId);
    note('member screening page before', { pos: before.pos, items: before.items });
    assert.ok(before.items.length === 3 && before.items.every(item => item.completed), JSON.stringify(before.items));
    const reads = memberPage.queueReads.length;
    const navigations = memberPage.navigations;
    await noDialogLeft(ownerPage);
    await ownerPage.evaluate(() => { window.__toasts.length = 0; });
    await choose(ownerPage, VALUES[2]);
    assert.deepEqual(await confirmChange(ownerPage), { settled_rule: VALUES[2] });
    // Not reloaded: the open page fetched its queue again by itself.
    await waitUntil(() => memberPage.queueReads.length > reads, 'the member\'s page fetches its queue again');
    await waitUntil(async () => (await queueState(memberPage, taskId)).items.every(item => !item.completed),
      'the references are to screen again on the member\'s page');
    const after = await queueState(memberPage, taskId);
    note('member screening page under adjudicated-only', { pos: after.pos, items: after.items });
    assert.ok(after.items.every(item => !item.completed && item.writable), JSON.stringify(after.items));
    assert.equal(memberPage.navigations, navigations, 'the member\'s page was not reloaded');
    await shot(memberPage, 'member-3-to-screen');
    await waitFor(ownerPage, value => {
      const input = document.querySelector(`#teamSettledRule input[value="${value}"]`);
      return !!input && input.checked;
    }, 'the row shows the new rule', { arg: VALUES[2] });
    await waitFor(ownerPage, () => window.__toasts.length > 0, 'the confirmation toast');
    const toasts = await ownerPage.evaluate(() => window.__toasts);
    assert.ok(toasts.includes(fill(english(CHANGED), english(RULE_NAMES[2]))), JSON.stringify(toasts));
    await shot(ownerPage, 'owner-3-changed');
  });

  await check('owner: switching back makes the references settled again on the member\'s open page', async () => {
    const reads = memberPage.queueReads.length;
    const navigations = memberPage.navigations;
    await noDialogLeft(ownerPage);
    await ownerPage.evaluate(() => { window.__toasts.length = 0; });
    const asked = await choose(ownerPage, VALUES[1]);
    assert.equal(asked, fill(english(LOOSER), english(RULE_NAMES[2]), english(RULE_NAMES[1])));
    await shot(ownerPage, 'owner-4-question-back');
    assert.deepEqual(await confirmChange(ownerPage), { settled_rule: VALUES[1] });
    await waitUntil(() => memberPage.queueReads.length > reads, 'the member\'s page fetches its queue again');
    await waitUntil(async () => {
      const items = (await queueState(memberPage, taskId)).items;
      return items.length === 3 && items.every(item => item.completed);
    }, 'the references are settled again on the member\'s page');
    const back = await queueState(memberPage, taskId);
    note('member screening page after switching back', { pos: back.pos, items: back.items });
    assert.equal(memberPage.navigations, navigations, 'the member\'s page was not reloaded');
    await shot(memberPage, 'member-4-settled-again');
  });

  await check('member: the row is there for a member too, but read-only', async () => {
    await openTasksTab(memberPage);
    await waitRow(memberPage);
    const state = await rowState(memberPage);
    assert.deepEqual(state.names, RULE_NAMES.map(english));
    assert.deepEqual(state.checked, [false, true, false]);
    assert.ok(state.disabled.every(Boolean), JSON.stringify(state.disabled));
    const before = memberPage.writes.length;
    await memberPage.locator(`#teamSettledRule input[value="${VALUES[0]}"]`).click({ force: true });
    await memberPage.waitForTimeout(700);
    assert.equal(memberPage.writes.length, before, 'a member cannot send a change');
    assert.equal(await memberPage.locator('#rf-confirm-dialog').count(), 0, 'no question is asked');
    assert.deepEqual((await rowState(memberPage)).checked, [false, true, false]);
    await shot(memberPage, 'member-5-read-only');
  });

  await check('member: with an unsaved choice on the page, the person is told that the rule changed and the queue is left alone', async () => {
    // Only adjudicated references count now: the member has a reference to screen again.
    await must(`/api/tasks/${taskId}/collaboration/settled-rule`,
      { method: 'PUT', token: owner.token, body: { settled_rule: VALUES[2] } });
    await nav(memberPage, 'screen');
    await waitFor(memberPage, () => !!document.querySelector('#excReason'), 'the screening page shows a reference');
    const draft = await memberPage.evaluate(() => {
      const select = document.querySelector('#excReason');
      const option = Array.from(select.options).find(node => node.value && !node.value.startsWith('__'));
      select.value = option.value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
      return { option: option.value, dirty: WorkflowControls.anyDirty() };
    });
    assert.equal(draft.dirty, true, JSON.stringify(draft));
    const reads = memberPage.queueReads.length;
    await memberPage.evaluate(() => { window.__toasts.length = 0; });
    await must(`/api/tasks/${taskId}/collaboration/settled-rule`,
      { method: 'PUT', token: owner.token, body: { settled_rule: VALUES[1] } });
    // The toast says what happened on this page: the team changed the rule, the unsaved choice is
    // kept, and references that are already settled can no longer be voted on. The screening page
    // has no entry called "refresh the policy", so the toast does not send the member there.
    const told = 'The team changed the rule on which references count as already settled. '
      + 'Your draft is kept; references that are already settled can no longer be voted on.';
    await waitUntil(async () => (await memberPage.evaluate(() => window.__toasts)).includes(told),
      'the member is told that the rule changed');
    const shown = await memberPage.evaluate(() => window.__toasts);
    assert.ok(!shown.some(text => text.includes('Refresh the policy')), JSON.stringify(shown));
    await memberPage.waitForTimeout(1500);
    assert.equal(memberPage.queueReads.length, reads, 'the queue is not fetched again while the choice is unsaved');
    const kept = await memberPage.evaluate(() => document.querySelector('#excReason').value);
    assert.equal(kept, draft.option, 'the unsaved choice is kept');
    await shot(memberPage, 'member-6-unsaved-choice');
  });

  await check('no page throws, and the server has the rule the pages show', async () => {
    assert.deepEqual(ownerPage.pageErrors, []);
    assert.deepEqual(memberPage.pageErrors, []);
    assert.equal(await settledRule(owner.token, taskId), VALUES[1]);
    assert.equal(await settledRule(member.token, taskId), VALUES[1]);
  });

  if (memberPage) await memberPage.context().close();
  if (ownerPage) await ownerPage.context().close();
  await browser.close();
  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length,
    passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
