'use strict';
/*
 * Real-browser gate of one page change of 2.1.8: in a team task a member's library file
 * cannot be read any more (here it is replaced by plain text). Team progress keeps
 * answering: the owner's team panel names the member with the sentence it already has
 * for a library that is missing or unreadable, shows everyone's progress (the member's
 * is zero) and shows no server error. The member's own page gets the new sentence that
 * says the file is damaged and has to be restored, not the one that says to try later.
 *
 * Real backend + real Chromium. Accounts, the task, the team and the votes are prepared
 * through the API; the library file is replaced in the scratch data folder the way a
 * damaged copy is; everything under test goes through the pages.
 *
 * Run (the gate file build/tests/test_218_unreadable_library_browser.py starts and stops
 * an isolated server-mode instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_UNREADABLE_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_UNREADABLE_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_unreadable_library_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_UNREADABLE_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_UNREADABLE_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_UNREADABLE_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'unreadable-library', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');
const PLAIN_TEXT = Buffer.from('this is not a library file\n'.repeat(200));
const DAMAGED_ZH = '筛选库文件读不出来（不是有效的库文件或者已经损坏），请恢复原来的库文件后重试。';
const DAMAGED_EN = 'The screening library file cannot be read (it is not a valid library file or is damaged). Restore the original library file and try again.';
const TRY_LATER_ZH = '筛选员决策库暂时无法读取（可能正被其他操作占用），请稍后重试。';

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_UNREADABLE_URL and REVIEWFLOW_UNREADABLE_DATA (isolated server-mode instance) are missing');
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
  'AU  - Unreadable, Author', `DO  - 10.9999/unreadable-library.${index + 1}`, `PY  - 202${index % 10}`,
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
/* A team of two screeners that both voted on its first three references (so both have
   progress of their own); the member's library file is then replaced by plain text. */
async function damagedTeam(owner, member) {
  const taskId = await teamOfTwo(owner, member, 'unreadable-library-');
  const { items } = await queue(owner.token, taskId);
  const keys = items.map(item => item.key).sort();
  for (const key of keys.slice(0, 3)) {
    for (const who of [member, owner]) {
      const saved = await vote(who.token, taskId, key);
      assert.equal(saved.status, 200, `${who.username} on ${key}: ${saved.text.slice(0, 200)}`);
    }
  }
  // The member votes alone on a fourth one, so the two people's progress differs.
  const alone = await vote(member.token, taskId, keys[3]);
  assert.equal(alone.status, 200, alone.text.slice(0, 200));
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
/* Another content is put in place of this library file; the old file's log goes with it.
   The server may hold a handle on the log for a moment; a short wait is tried first. */
function installLibrary(file, content) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      for (const suffix of ['-wal', '-shm']) if (fs.existsSync(file + suffix)) fs.unlinkSync(file + suffix);
      fs.writeFileSync(file, content);
      return;
    } catch (error) {
      if (attempt >= 30 || (error.code !== 'EBUSY' && error.code !== 'EPERM')) throw error;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 300);
    }
  }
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
    // Signing in makes the page ask for a ticket to listen to server events; that writes nothing.
    const path = new URL(request.url()).pathname;
    if (request.method() !== 'GET' && path !== '/api/events/ticket') page.writes.push([request.method(), path, request.postData()]);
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
const repairState = page => page.evaluate(() => {
  const box = document.getElementById('teamRepair');
  return {
    hidden: box.hidden,
    notices: Array.from(box.querySelectorAll('p')).map(node => node.textContent),
    buttons: Array.from(box.querySelectorAll('button')).map(node => [node.textContent, node.disabled]),
  };
});
/* The panel's member rows as the page shows them: {username: text}. */
const memberRows = page => page.evaluate(() => {
  const rows = {};
  for (const row of document.querySelectorAll('#teamList .team-member')) rows[row.textContent] = row.innerText;
  return rows;
});
function rowOf(rows, username) {
  const found = Object.entries(rows).filter(([key]) => key.includes(username));
  assert.equal(found.length, 1, `one row for ${username}: ${JSON.stringify(Object.keys(rows))}`);
  return found[0][1].replace(/\s+/g, ' ').trim();
}
const teamMessage = page => page.evaluate(() => document.getElementById('teamMessage').textContent);
/* A read sent from inside the page, with the page's own request helper (its translation
   of the server's answer is what the member gets to see). */
const readFromPage = (page, route) => page.evaluate(async url => {
  try { await api(url); return { status: 200 }; }
  catch (failure) { return { status: failure.status, message: failure.message, code: failure.errorCode }; }
}, route);
const teamProgressFromPage = (page, taskId) => page.evaluate(async id =>
  api('/api/tasks/' + encodeURIComponent(id) + '/team-progress'), taskId);
const SERVER_ERROR_TEXTS = ['服务暂时无法完成请求', 'Service temporarily', 'Internal Server Error', '服务器错误'];

(async () => {
  const browser = await chromium.launch();
  const owner = await register('own');
  const member = await register('mem');
  const taskId = await damagedTeam(owner, member);
  const memberFile = libraryFile(path.join(DATA, 'tasks', taskId), member.username);
  const ownerFile = libraryFile(path.join(DATA, 'tasks', taskId), owner.username);
  /* The healthy content of both library files, kept so later checks can put it back. */
  const memberHealthy = snapshotLibrary(memberFile);
  const ownerHealthy = snapshotLibrary(ownerFile);
  let healthyRows = null;
  let ownerPage = null, memberPage = null, englishOwnerPage = null, englishMemberPage = null;

  await check('owner: before the damage the panel is quiet and shows both members\' progress', async () => {
    ownerPage = await open(browser, owner.token);
    await pick(ownerPage, taskId);
    await openTasksTab(ownerPage);
    await waitFor(ownerPage, () => document.querySelectorAll('#teamList .team-member').length >= 2, 'both member rows');
    await ownerPage.evaluate(() => refreshTeam());
    await ownerPage.waitForTimeout(600);
    healthyRows = await memberRows(ownerPage);
    const state = await repairState(ownerPage);
    assert.equal(state.hidden, true, JSON.stringify(state));
    assert.equal(await teamMessage(ownerPage), '');
    assert.match(rowOf(healthyRows, owner.username), /[1-9]\d* \/ \d+/);
    assert.match(rowOf(healthyRows, member.username), /[1-9]\d* \/ \d+/);
    note('owner: healthy rows', [rowOf(healthyRows, owner.username), rowOf(healthyRows, member.username)]);
  });

  installLibrary(memberFile, PLAIN_TEXT);

  await check('owner: the panel names the member, offers nothing to confirm and shows no server error', async () => {
    await ownerPage.evaluate(() => refreshTeam());
    await waitFor(ownerPage, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('p[data-library-unavailable]');
    }, 'the notice is shown to the owner');
    const state = await repairState(ownerPage);
    assert.deepEqual(state.notices, [`团队流程暂停：${member.username} 的库文件现在不在了或者读不出来。先把文件恢复好。`]);
    assert.deepEqual(state.buttons, []);
    assert.equal(await teamMessage(ownerPage), '', 'no error text in the team panel');
    const shown = await ownerPage.evaluate(() => document.getElementById('appMain').innerText);
    for (const text of SERVER_ERROR_TEXTS) assert.equal(shown.includes(text), false, `the page must not say: ${text}`);
    await shot(ownerPage, 'owner-1-notice-without-button');
  });

  await check('owner: the other member\'s progress is shown as before and the member\'s is zero', async () => {
    const rows = await memberRows(ownerPage);
    assert.equal(rowOf(rows, owner.username), rowOf(healthyRows, owner.username));
    const zero = rowOf(rows, member.username);
    assert.equal((zero.match(/0 \/ 0/g) || []).length, 3, zero);
    note('owner: damaged rows', [rowOf(rows, owner.username), zero]);
  });

  await check('owner: the team progress answer says which member and which case', async () => {
    const body = await teamProgressFromPage(ownerPage, taskId);
    const row = body.members.find(item => item.username === member.username);
    assert.equal(row.library_state, 'file_unreadable', JSON.stringify(row));
    assert.deepEqual([row.stage1, row.stage2, row.coding].map(stage => [stage.completed, stage.total]),
      [[0, 0], [0, 0], [0, 0]]);
    assert.deepEqual(body.source_mismatches.map(entry => [entry.username, entry.issue]),
      [[member.username, 'library_unverifiable']]);
    const healthy = body.members.filter(item => item.username !== member.username);
    assert.equal(healthy.length, 1);
    assert.equal(Object.hasOwn(healthy[0], 'library_state'), false);
  });

  await check('member: the page gets the new sentence, not the one that says to try later', async () => {
    memberPage = await open(browser, member.token);
    await pick(memberPage, taskId);
    await memberPage.waitForTimeout(1500);
    const base = '/api/tasks/' + encodeURIComponent(taskId);
    for (const route of ['/work-queue/screen', '/workflow-settings', '/articles']) {
      const seen = await readFromPage(memberPage, base + route);
      assert.equal(seen.status, 503, `${route}: ${JSON.stringify(seen)}`);
      assert.equal(seen.code, 'screening_library_unreadable', `${route}: ${JSON.stringify(seen)}`);
      assert.equal(seen.message, DAMAGED_ZH, `${route}: ${JSON.stringify(seen)}`);
    }
    // The team panel of the member's own page still answers and names the member.
    await openTasksTab(memberPage);
    await memberPage.evaluate(() => refreshTeam());
    await waitFor(memberPage, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('p[data-library-unavailable]');
    }, 'the notice is shown on the member page');
    const state = await repairState(memberPage);
    assert.deepEqual(state.notices, [`团队流程暂停：${member.username} 的库文件现在不在了或者读不出来。先把文件恢复好。`]);
  });

  await check('member: the new sentence is on the page', async () => {
    const shown = await memberPage.evaluate(texts => {
      const body = document.body.innerText;
      const toasts = (window.__toasts || []).join('\n');
      return { damaged: body.includes(texts.damaged) || toasts.includes(texts.damaged),
        later: body.includes(texts.later) || toasts.includes(texts.later),
        sample: toasts.slice(0, 400) };
    }, { damaged: DAMAGED_ZH, later: TRY_LATER_ZH });
    note('member: what the page shows', shown.sample);
    assert.equal(shown.damaged, true, 'the sentence must be visible on the member page');
    assert.equal(shown.later, false, 'the sentence that says to try again later must not be shown');
    await shot(memberPage, 'member-2-file-damaged');
  });

  await check('English: both sentences are in English', async () => {
    englishOwnerPage = await open(browser, owner.token, { language: 'en' });
    await pick(englishOwnerPage, taskId);
    await openTasksTab(englishOwnerPage);
    await englishOwnerPage.evaluate(() => refreshTeam());
    await waitFor(englishOwnerPage, () => {
      const box = document.getElementById('teamRepair');
      return !box.hidden && !!box.querySelector('p[data-library-unavailable]');
    }, 'the notice is shown to the owner (English)');
    const state = await repairState(englishOwnerPage);
    assert.deepEqual(state.notices, [`Team workflow paused: the library file of ${member.username} is missing or cannot be read right now. Restore the file first.`]);
    assert.deepEqual(state.buttons, []);
    await shot(englishOwnerPage, 'owner-3-english');
    englishMemberPage = await open(browser, member.token, { language: 'en' });
    await pick(englishMemberPage, taskId);
    await englishMemberPage.waitForTimeout(1500);
    const seen = await readFromPage(englishMemberPage, '/api/tasks/' + encodeURIComponent(taskId) + '/work-queue/screen');
    assert.equal(seen.status, 503, JSON.stringify(seen));
    assert.equal(seen.message, DAMAGED_EN, JSON.stringify(seen));
  });

  /* The member's library is put back and then held by an exclusive lock of another
     connection: the file is fine, it is only busy. The sentence the member gets to
     see must stay exactly the one the page showed before the answers got their
     unified error shape (2026-12-12: screening_library_busy). */
  await check('busy: the page still says to try later, in the same words', async () => {
    installLibrary(memberFile, memberHealthy);
    const { DatabaseSync } = require('node:sqlite');
    const holder = new DatabaseSync(memberFile);
    /* The exclusive lock has to win against connections the server still keeps
       open for this member: take it with a short backoff instead of failing the
       whole gate when a leftover read lets go a moment later. */
    let held = false;
    for (let attempt = 0; attempt < 20 && !held; attempt++) {
      try {
        holder.exec('PRAGMA locking_mode=EXCLUSIVE');
        holder.exec('BEGIN EXCLUSIVE');
        /* The read makes the exclusive lock bite the way the API tests hold it. */
        holder.exec('SELECT COUNT(*) FROM decisions');
        held = true;
      } catch (err) {
        if (!String(err.message).includes('database is locked')) {
          throw err;
        }
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
    }
    assert.ok(held, 'could not take the exclusive lock on the member library');
    try {
      const base = '/api/tasks/' + encodeURIComponent(taskId);
      const seen = await readFromPage(memberPage, base + '/work-queue/screen?view=counts');
      assert.equal(seen.status, 503, JSON.stringify(seen));
      assert.equal(seen.code, 'screening_library_busy', JSON.stringify(seen));
      assert.equal(seen.message, TRY_LATER_ZH, JSON.stringify(seen));
      await shot(memberPage, 'member-4-busy-same-words');
    } finally {
      holder.exec('ROLLBACK');
      holder.close();
    }
    // The lock is released: the member reads as before.
    await memberPage.waitForTimeout(500);
    const base = '/api/tasks/' + encodeURIComponent(taskId);
    const after = await readFromPage(memberPage, base + '/work-queue/screen?view=counts');
    assert.equal(after.status, 200, JSON.stringify(after));
  });

  /* The owner's library file is emptied (0 bytes): a member opening the task gets the
     structured sentence about the damaged library file, not a server error. The owner's
     own pages are closed first so the server holds no handle on the owner's library. */
  await check('member: an empty owner library names the damaged file, not a server error', async () => {
    for (const page of [englishOwnerPage, englishMemberPage, ownerPage]) {
      if (page) await page.context().close();
    }
    ownerPage = null; englishOwnerPage = null; englishMemberPage = null;
    await memberPage.waitForTimeout(800);
    installLibrary(ownerFile, Buffer.alloc(0));
    try {
      await pick(memberPage, taskId);
      await waitFor(memberPage, texts => {
        const shown = (window.__toasts || []).join('\n') + '\n' + document.body.innerText;
        return shown.includes(texts.damaged);
      }, 'the damaged-library sentence is shown to the member', { arg: { damaged: DAMAGED_ZH }, timeout: 45000 });
      const shown = await memberPage.evaluate(() => {
        const joined = (window.__toasts || []).join('\n') + '\n' + document.body.innerText;
        return joined;
      });
      for (const text of SERVER_ERROR_TEXTS) assert.equal(shown.includes(text), false, `the page must not say: ${text}`);
      const base = '/api/tasks/' + encodeURIComponent(taskId);
      const seen = await readFromPage(memberPage, base + '/articles');
      assert.equal(seen.status, 503, JSON.stringify(seen));
      assert.equal(seen.code, 'screening_library_unreadable', JSON.stringify(seen));
      assert.equal(seen.message, DAMAGED_ZH, JSON.stringify(seen));
      await shot(memberPage, 'member-5-owner-empty-library');
    } finally {
      installLibrary(ownerFile, ownerHealthy);
    }
    await memberPage.waitForTimeout(500);
    const seen = await readFromPage(memberPage, '/api/tasks/' + encodeURIComponent(taskId) + '/articles');
    assert.equal(seen.status, 200, JSON.stringify(seen));
  });

  await check('no uncaught page error', async () => {
    for (const page of [ownerPage, memberPage, englishOwnerPage, englishMemberPage]) {
      if (!page) continue;  // pages closed on purpose before the owner-library checks
      assert.deepEqual(page.pageErrors, [], 'uncaught page errors');
      assert.deepEqual(page.writes, [], 'the pages only read');
    }
  });
  for (const page of [ownerPage, memberPage, englishOwnerPage, englishMemberPage]) {
    if (page && !page.isClosed()) await page.context().close();
  }

  await browser.close();
  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length,
    passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
