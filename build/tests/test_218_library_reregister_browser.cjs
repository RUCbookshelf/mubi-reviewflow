'use strict';
/*
 * Real-browser gate of one page change of 2.1.8: in a team task a member's (here the
 * owner's) library file was replaced by another library, so the team workflow is
 * paused. The team panel says whose library it is; the owner gets the button to look
 * at the stocktake and to confirm; after the confirmation the file is registered under
 * its real identity and the team workflow resumes.
 *
 * Real backend + real Chromium. Accounts, the task, the team and the votes are prepared
 * through the API; the library file is replaced in the scratch data folder the way a
 * wrong copy does it; everything under test goes through the pages.
 *
 * Run (the gate file build/tests/test_218_library_reregister_browser.py starts and
 * stops an isolated server-mode instance and skips honestly when Playwright is not
 * configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_LIBRARY_REREGISTER_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_LIBRARY_REREGISTER_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_library_reregister_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_LIBRARY_REREGISTER_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_LIBRARY_REREGISTER_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_LIBRARY_REREGISTER_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'library-reregister', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');
const EXIT = '/collaboration/repair/source-reregister';

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_LIBRARY_REREGISTER_URL and REVIEWFLOW_LIBRARY_REREGISTER_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

/* Eight references with clearly different titles (titles that look alike are held
   back as duplicate candidates). */
const TITLES = [
  'Telerehabilitation after knee replacement improves mobility',
  'Does coffee consumption protect against liver fibrosis?',
  'A pragmatic trial of text-message reminders for hypertension',
  'Yoga for chronic low back pain in office workers',
  'Urban green space and childhood asthma exacerbations',
  'Metformin in non-diabetic adults with fatty liver disease',
  'Peer support for first-episode psychosis: a cohort analysis',
  'Surgical versus conservative care for rotator cuff tears'];
const JOURNALS = ['Journal of Rehabilitation', 'Liver International', 'Hypertension Reports',
  'Musculoskeletal Care', 'Paediatric Pulmonology', 'Endocrine Practice',
  'Psychiatric Services', 'Orthopaedic Journal'];
const RIS = TITLES.map((title, index) => [
  'TY  - JOUR', `ID  - SR${String(index + 1).padStart(2, '0')}`, `TI  - ${title}`,
  'AU  - Reregister, Author', `DO  - 10.9999/library-reregister.${index + 1}`, `PY  - 202${index % 10}`,
  `JO  - ${JOURNALS[index]}`, 'ER  - ', ''].join('\n')).join('\n');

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
async function createTask(token, name) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name } });
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'references.ris');
  await must(`/api/tasks/${task.task_id}/import`, { method: 'POST', token, body: form });
  const deadline = Date.now() + 20000;
  let keys = [];
  while (Date.now() < deadline) {
    const listing = await must(`/api/tasks/${task.task_id}/articles`, { token });
    keys = (listing.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= 8) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(keys.length, 8, 'the task must hold the eight synthetic references');
  return task.task_id;
}
async function queue(token, taskId) {
  const body = await must(`/api/tasks/${taskId}/work-queue/screen?order=import`, { token });
  return { policy: body.policy_version, items: body.queue };
}
async function vote(token, taskId, key) {
  const { policy } = await queue(token, taskId);
  return http(`/api/tasks/${taskId}/decisions`, { method: 'POST', token,
    body: { zotero_key: key, decision: 'include', reason: '', expected_policy_version: policy } });
}
/* A task with two screeners that both screen: the owner and one invited member. */
async function teamOfTwo(owner, member, label) {
  const taskId = await createTask(owner.token, label + hex(2));
  await must(`/api/tasks/${taskId}/collaboration/invite`, { method: 'POST', token: owner.token,
    body: { username: member.username, role: 'coder' } });
  await must(`/api/tasks/${taskId}/collaboration/business-role/${owner.user.id}`, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
  await must(`/api/tasks/${taskId}/collaboration/business-role/${member.user.id}`, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
  await must('/api/tasks', { token: member.token });
  const seen = await http(`/api/tasks/${taskId}/team-progress`, { token: member.token });
  assert.equal(seen.status, 200, seen.text.slice(0, 200));
  return taskId;
}
/* A team of two screeners that settled its first three references, the owner casting
   the last vote each time (the completion records land in the owner's library); then the
   owner's library file is replaced by another valid library. */
async function blockedTeam(owner, member) {
  const taskId = await teamOfTwo(owner, member, 'replaced-library-');
  const { items } = await queue(owner.token, taskId);
  const keys = items.map(item => item.key).sort();
  for (const key of keys.slice(0, 3)) {
    for (const who of [member, owner]) {
      const saved = await vote(who.token, taskId, key);
      assert.equal(saved.status, 200, `${who.username} on ${key}: ${saved.text.slice(0, 200)}`);
    }
  }
  // The owner's library file is replaced by the member's library: another valid library.
  const folder = path.join(DATA, 'tasks', taskId);
  installLibrary(libraryFile(folder, owner.username), snapshotLibrary(libraryFile(folder, member.username)));
  const panel = await must(`/api/tasks/${taskId}/team-progress`, { token: owner.token });
  assert.deepEqual(panel.source_mismatches.map(entry => [entry.user_id, entry.issue]),
    [[owner.user.id, 'library_mismatch']]);
  return taskId;
}
function libraryFile(folder, username) {
  const wanted = username.toLowerCase() + '.db';
  const found = fs.readdirSync(folder).filter(name => name.toLowerCase() === wanted);
  assert.equal(found.length, 1, `the library file of ${username} in ${folder}`);
  return path.join(folder, found[0]);
}
/* The whole content of a library file (its write-ahead log is merged in first; when the
   server still holds the log open the main file is taken as it is). */
function snapshotLibrary(file) {
  if (fs.existsSync(file + '-wal')) {
    try {
      const { DatabaseSync } = require('node:sqlite');
      const database = new DatabaseSync(file);
      try { database.exec('PRAGMA wal_checkpoint(TRUNCATE)'); } finally { database.close(); }
    } catch (error) { console.log('NOTE checkpoint skipped', String(error).slice(0, 120)); }
  }
  return fs.readFileSync(file);
}
/* Another library is put in place of this one; the old file's log goes with it. */
function installLibrary(file, content) {
  for (const suffix of ['-wal', '-shm']) if (fs.existsSync(file + suffix)) fs.unlinkSync(file + suffix);
  fs.writeFileSync(file, content);
}
/* A team of two screeners whose member's library file has gone missing: the team is
   paused just the same, and this exit does not handle that. */
async function missingLibraryTeam(owner, member) {
  const taskId = await teamOfTwo(owner, member, 'missing-library-');
  // One vote from the member opens the member's library file.
  const { items } = await queue(member.token, taskId);
  const saved = await vote(member.token, taskId, items[0].key);
  assert.equal(saved.status, 200, `the member's first vote: ${saved.text.slice(0, 200)}`);
  const file = libraryFile(path.join(DATA, 'tasks', taskId), member.username);
  snapshotLibrary(file);
  for (const suffix of ['-wal', '-shm']) if (fs.existsSync(file + suffix)) fs.unlinkSync(file + suffix);
  // The server may still hold the file for a moment after the request that opened it.
  for (let attempt = 1; ; attempt += 1) {
    try { fs.unlinkSync(file); break; } catch (error) {
      if (attempt >= 10) throw error;
      await new Promise(resolve => setTimeout(resolve, 300));
    }
  }
  const panel = await must(`/api/tasks/${taskId}/team-progress`, { token: owner.token });
  assert.deepEqual(panel.source_mismatches.map(entry => [entry.user_id, entry.issue]),
    [[member.user.id, 'not_regular_file']]);
  return taskId;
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
async function answerDialog(page, which) {
  await dialog(page).waitFor({ state: 'visible', timeout: 6000 });
  await (which === 'confirm' ? confirmButton(page) : cancelButton(page)).click();
  await waitFor(page, () => !document.getElementById('rf-confirm-dialog'), 'the dialog is closed');
}
const repairState = page => page.evaluate(() => {
  const box = document.getElementById('teamRepair');
  return {
    hidden: box.hidden,
    notices: Array.from(box.querySelectorAll('p')).map(node => node.textContent),
    buttons: Array.from(box.querySelectorAll('button')).map(node => [node.textContent, node.disabled]),
  };
});
const confirmations = page => page.writes.filter(([method, pathname]) => method === 'POST' && pathname.endsWith(EXIT));
/* A vote sent from inside the page, with the page's own request helper and session. */
const voteFromPage = (page, taskId) => page.evaluate(async id => {
  const base = '/api/tasks/' + encodeURIComponent(id);
  const body = await api(base + '/work-queue/screen?order=import');
  const open = body.queue.find(item => !item.completed);
  try {
    await api(base + '/decisions', { method: 'POST', body: {
      zotero_key: open.key, decision: 'include', reason: '', expected_policy_version: body.policy_version } });
    return { key: open.key, saved: true };
  } catch (failure) { return { key: open.key, saved: false, status: failure.status, message: failure.message }; }
}, taskId);

(async () => {
  const browser = await chromium.launch();
  const owner = await register('own');
  const member = await register('mem');
  let taskId = null, ownerPage = null, memberPage = null;

  taskId = await blockedTeam(owner, member);
  await check('member: the panel names the replaced library and offers nothing to click', async () => {
    memberPage = await open(browser, member.token);
    await pick(memberPage, taskId);
    await openTasksTab(memberPage);
    await waitFor(memberPage, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('p');
    }, 'the notice is shown to the member');
    const state = await repairState(memberPage);
    assert.deepEqual(state.notices, [`${owner.username} 的库文件已更换，与登记信息不符。团队流程已暂停，需由任务负责人处理。`]);
    assert.deepEqual(state.buttons, []);
    await shot(memberPage, 'member-1-notice-without-button');
  });
  await check('member: while the team is paused a vote sent from that page is refused', async () => {
    const outcome = await voteFromPage(memberPage, taskId);
    assert.equal(outcome.saved, false, JSON.stringify(outcome));
    assert.equal(outcome.status, 409, JSON.stringify(outcome));
    note('member: refusal', outcome.message);
  });
  await check('owner: the panel names the replaced library and offers the button', async () => {
    ownerPage = await open(browser, owner.token);
    await pick(ownerPage, taskId);
    await openTasksTab(ownerPage);
    await waitFor(ownerPage, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('button');
    }, 'the button is shown to the owner');
    const state = await repairState(ownerPage);
    assert.deepEqual(state.notices, [`${owner.username} 的库文件已更换，与登记信息不符。团队流程已暂停，需由任务负责人处理。`]);
    assert.deepEqual(state.buttons, [['确认并重新登记', false]]);
    await shot(ownerPage, 'owner-1-notice-and-button');
  });
  await check('owner: cancelling the question sends nothing to confirm', async () => {
    const before = confirmations(ownerPage).length;
    await ownerPage.locator('#teamRepair button').click();
    await dialog(ownerPage).waitFor({ state: 'visible', timeout: 6000 });
    const asked = await ownerPage.locator('#rf-confirm-message').textContent();
    assert.equal(asked, `是否将当前文件登记为 ${owner.username} 在此任务中的个人库？原登记将失效，系统会保留历史记录。`);
    await shot(ownerPage, 'owner-2-question');
    await answerDialog(ownerPage, 'cancel');
    assert.equal(confirmations(ownerPage).length, before, 'nothing must be sent to confirm');
    const state = await repairState(ownerPage);
    assert.deepEqual(state.buttons, [['确认并重新登记', false]]);
    assert.equal(state.hidden, false);
  });
  await check('owner: confirming re-registers the library, the toast says so and the notice goes away', async () => {
    await ownerPage.evaluate(() => { window.__toasts.length = 0; });
    await ownerPage.locator('#teamRepair button').click();
    await dialog(ownerPage).waitFor({ state: 'visible', timeout: 6000 });
    const [response] = await Promise.all([
      ownerPage.waitForResponse(item => new URL(item.url()).pathname.endsWith(EXIT)
        && item.request().method() === 'POST', { timeout: 15000 }),
      confirmButton(ownerPage).click(),
    ]);
    assert.equal(response.status(), 200, (await response.text()).slice(0, 300));
    assert.equal((await response.json()).changed, true);
    await waitFor(ownerPage, () => window.__toasts.includes('已重新登记成员库，团队流程已恢复。'), 'the confirmation toast');
    await waitFor(ownerPage, () => document.getElementById('teamRepair').hidden, 'the notice is gone');
    await ownerPage.waitForTimeout(700);
    await shot(ownerPage, 'owner-3-re-registered');
    const panel = await must(`/api/tasks/${taskId}/team-progress`, { token: owner.token });
    assert.deepEqual(panel.source_mismatches, []);
  });
  await check('member: after the re-registration the notice is gone and a vote from that page goes through', async () => {
    await memberPage.evaluate(() => refreshTeam());
    await waitFor(memberPage, () => document.getElementById('teamRepair').hidden, 'the notice is gone on the member page');
    const outcome = await voteFromPage(memberPage, taskId);
    assert.equal(outcome.saved, true, JSON.stringify(outcome));
    assert.deepEqual(memberPage.pageErrors, []);
  });
  let englishTask = null, englishPage = null;
  await check('owner: the English interface shows the notice, the button and the question in English', async () => {
    englishTask = await blockedTeam(owner, member);
    englishPage = await open(browser, owner.token, { language: 'en' });
    await pick(englishPage, englishTask);
    await openTasksTab(englishPage);
    await waitFor(englishPage, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('button');
    }, 'the button is shown to the owner (English)');
    const state = await repairState(englishPage);
    assert.deepEqual(state.notices, [`Team workflow paused: the library file of ${owner.username} does not match the one on record (the file was replaced). Waiting for the task owner.`]);
    assert.deepEqual(state.buttons, [['Confirm and re-register', false]]);
    await englishPage.locator('#teamRepair button').click();
    await dialog(englishPage).waitFor({ state: 'visible', timeout: 6000 });
    const asked = await englishPage.locator('#rf-confirm-message').textContent();
    assert.equal(asked, `This file will be used from now on as the library of ${owner.username} in this task. The registration made before is retired and kept as a record. Continue?`);
    await shot(englishPage, 'owner-4-english');
    await answerDialog(englishPage, 'cancel');
    assert.equal(confirmations(englishPage).length, 0);
  });
  let missingPage = null;
  await check('owner: when a library file is missing the panel names it and offers nothing to confirm', async () => {
    const missingTask = await missingLibraryTeam(owner, member);
    missingPage = await open(browser, owner.token);
    await pick(missingPage, missingTask);
    await openTasksTab(missingPage);
    await waitFor(missingPage, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('p[data-library-unavailable]');
    }, 'the missing file is named on the owner page');
    const state = await repairState(missingPage);
    assert.deepEqual(state.notices, [`${member.username} 的库文件缺失或无法读取。团队流程已暂停，请先恢复该文件。`]);
    assert.deepEqual(state.buttons, []);
    await shot(missingPage, 'owner-5-missing-file-without-button');
  });
  await check('owner: no uncaught page error', async () => {
    assert.deepEqual(ownerPage.pageErrors, []);
    assert.deepEqual(englishPage.pageErrors, []);
    if (missingPage) assert.deepEqual(missingPage.pageErrors, []);
  });
  for (const page of [ownerPage, memberPage, englishPage, missingPage]) if (page) await page.context().close();

  await browser.close();
  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length,
    passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
