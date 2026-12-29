'use strict';
/*
 * Real-browser gate of "on any task page you can see that another task is importing":
 *  - while no import is going on, nothing is shown;
 *  - task A imports; on task B's screening page the block says so and the percentage moves;
 *  - clicking the line opens task A's import page, and the progress is the same;
 *  - back on task B the block says the import is complete;
 *  - clicking that line shows the import report, and reloading does not show it again;
 *  - in English the lines speak English, and a failed import is announced with its reason;
 *  - no uncaught page error;
 * and of the three small fixes for an import that is going on:
 *  - the progress card of a background import does not keep the person from changing the task
 *    (the task selector in the sidebar, the task list, the back button of the browser);
 *  - the notice that the earlier import is finished comes before the review list was read, and
 *    comes also when the list cannot be read; entering the page asks for the import notices
 *    before the task list;
 *  - after a real restart of the server the import history shows, on the row of the import that
 *    was cut off, the sentence the server wrote there (in Chinese and in English);
 *  - the report of an import that has just finished stays while the import history is read slowly
 *    or cannot be read.
 *
 * Real backend + real Chromium. The account and the tasks are prepared through the API;
 * everything under test goes through the pages. The large file holds 60000 references, so
 * "the import is running" is a state the test can work in.
 *
 * Run (the gate file build/tests/test_218_import_notice_browser.py starts and stops an
 * isolated server-mode instance, restarts it when this script writes the file RESTART_SERVER
 * into its data folder, and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_IMPORTNOTICE_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_IMPORTNOTICE_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_import_notice_browser.cjs
 * By hand REVIEWFLOW_IMPORTNOTICE_CHECKS=11 (a list of numbers) runs only those checks.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_IMPORTNOTICE_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_IMPORTNOTICE_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_IMPORTNOTICE_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'import-notice', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_IMPORTNOTICE_URL and REVIEWFLOW_IMPORTNOTICE_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const RECORDS = 60000;      // the large import: "running" lasts long enough to walk to another task and back
const MIDDLE = 30000;       // for the English run
const TINY = 200;           // for the notice that comes before the review list: the list is held back by the script
/* References with a DOI of their own and unlike titles: no record waits for a review. */
const risOf = (tag, count) => Array.from({ length: count }, (_, index) => [
  'TY  - JOUR',
  `TI  - Import notice ${tag} study number ${index} of ${count}`,
  `AU  - Author ${tag}${index % 89}`,
  `DO  - 10.9999/import-notice.${tag}.${index}`,
  'PY  - 2021',
  'ER  -',
  '',
].join('\n')).join('\n');
const BROKEN = 'this is not a reference manager file\njust some words\n';
/* What the server writes on the row of an import a restart cut off, and how the history shows it. */
const RESTART_NOTE = '服务器重启，这次导入没有做完；请重新导入。';
const RESTART_NOTE_ENGLISH = 'The server was restarted, so this import did not finish. Please import the file again.';

const results = [];
/* By hand, REVIEWFLOW_IMPORTNOTICE_CHECKS=11 runs only the checks named there (to see one check
   fail on an older copy of the page). The gate file never sets it: the gate always runs all. */
const CHOSEN = (process.env.REVIEWFLOW_IMPORTNOTICE_CHECKS || '').split(',').filter(Boolean).map(Number);
let number = 0;

async function check(name, fn) {
  number += 1;
  if (CHOSEN.length && !CHOSEN.includes(number)) return;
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
async function makeTask(token, name) {
  return (await must('/api/tasks', { method: 'POST', token, body: { name: name + '-' + hex(2) } })).task_id;
}
/* An import the page did not start (the page only hears of it through the block). */
async function startImport(token, taskId, name, content) {
  const form = new FormData();
  form.append('file', new Blob([content], { type: 'text/plain' }), name);
  form.append('in_background', 'true');
  form.append('job_id', crypto.randomUUID());
  const answer = await http(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
  assert.equal(answer.status, 202, answer.text.slice(0, 300));
  return answer.data.job_id;
}
const job = (taskId, jobId, token) => must(`/api/tasks/${taskId}/import-jobs/${encodeURIComponent(jobId)}`, { token });
/* The page may change tasks only once the upload itself is over (the server has the job). */
const serverHasTheJob = (taskId, token) => waitForServer(async () => {
  const answer = await http(`/api/tasks/${taskId}/import-jobs`, { token });
  return answer.status === 200 && answer.data.jobs.length > 0;
}, 'the server has taken the files in');
/* Ask the server until it answers what is waited for. */
async function waitForServer(ask, label, timeout = 60000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (await ask()) return true;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  throw new Error(`timed out (${label})`);
}
/* Wait for a file the gate file writes (they talk through the data folder of the instance). */
async function waitForFile(file, timeout = 150000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (fs.existsSync(file)) return true;
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  throw new Error(`timed out (${path.basename(file)} was not written)`);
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
/* The language menu of the page, the way a reader picks it. */
async function chooseLanguage(page, code) {
  await page.locator('#rf-app-language-button').click();
  await page.locator(`#rf-app-language-menu [data-language="${code}"]`).click();
  await page.waitForTimeout(800);
}
async function open(browser, token) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  /* Every toast the page shows is kept, also after it faded. */
  await page.addInitScript(() => {
    window.__toasts = [];
    const seen = new WeakSet();
    const collect = () => {
      const box = document.getElementById('toasts');
      if (!box) return;
      for (const node of box.querySelectorAll('.toast')) {
        if (!seen.has(node)) { seen.add(node); window.__toasts.push(node.textContent); }
      }
    };
    new MutationObserver(collect).observe(document, { childList: true, subtree: true, characterData: true });
    document.addEventListener('DOMContentLoaded', collect);
  });
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  /* The fragment is the one the page knows (it warns about links it does not know). */
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => Array.isArray(S.tasks) && S.tasks.length > 0, 'the task list is loaded');
  await page.waitForTimeout(800);
  return page;
}
/* Loading the page again (what a person does with F5) and waiting until the task is back. */
async function reload(page, taskId) {
  await page.reload();
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 30000 });
  await page.waitForTimeout(800);
}
/* Loading the page again and waiting until it is back in a task (which one does not matter here). */
async function reloadReady(page) {
  await page.reload();
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => Array.isArray(S.tasks) && S.tasks.length > 0 && !!S.task, 'the page is back in a task', { timeout: 30000 });
  await page.waitForTimeout(800);
}
/* Opening a task the way the task selector does, then going to one of its pages. */
async function pick(page, taskId, where) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(800);
  await page.evaluate(place => go(place), where);
  await waitFor(page, place => {
    const node = document.querySelector(`#appMain section.page[data-p="${place}"]`);
    return !!(node && node.classList.contains('on'));
  }, 'the page is shown', { arg: where });
  if (where === 'import') await page.locator('#io-import-tab-report').click();
  await page.waitForTimeout(300);
}
async function chooseFile(page, name, content) {
  await page.setInputFiles('#importFile', { name, mimeType: 'text/plain', buffer: Buffer.from(content, 'utf8') });
  await waitFor(page, () => document.getElementById('ioImportStart') && !document.getElementById('ioImportStart').disabled,
    'the import button is ready');
  await page.locator('#ioImportStart').click();
}
const overlay = page => page.evaluate(() => {
  const node = document.getElementById('importBusyOverlay');
  if (!node || node.hidden) return null;
  return { percent: Number(document.getElementById('importBusyTrack').getAttribute('aria-valuenow') || 0),
    title: document.getElementById('importBusyTitle').textContent };
});
const waitOverlay = (page, label, timeout = 30000) => waitFor(page, () => {
  const node = document.getElementById('importBusyOverlay');
  return node && !node.hidden;
}, label, { timeout }).then(() => overlay(page));
/* While the page follows an import that goes on in the background, the progress is a card in a
   corner that does not cover the page. Read as the page shows it: its kind, whether the main
   part of the page can be used, and where the card sits (left, top, right, bottom, window). */
const card = page => page.evaluate(() => {
  const node = document.getElementById('importBusyOverlay');
  if (!node || node.hidden) return null;
  const rect = node.getBoundingClientRect();
  return { free: node.classList.contains('free'), ariaModal: node.getAttribute('aria-modal'),
    mainInert: document.getElementById('appMain').inert, dialogOpen: !!window.RFModalActive?.(),
    percent: Number(document.getElementById('importBusyTrack').getAttribute('aria-valuenow') || 0),
    sits: [rect.left, rect.top, rect.right, rect.bottom].map(Math.round).concat([innerWidth, innerHeight]) };
});
const waitCard = (page, label) => waitFor(page, () => {
  const node = document.getElementById('importBusyOverlay');
  return node && !node.hidden && node.classList.contains('free') && node.getAttribute('aria-modal') === 'false'
    && !document.getElementById('appMain').inert;
}, label, { timeout: 30000 }).then(() => card(page));
/* Whether the page that is open can be used: nothing covers it, and the page does not take
   anything for an open dialog. (The navigation is a sheet of its own, folded up most of the time.) */
const usable = page => page.evaluate(() => ({
  overlayShown: !document.getElementById('importBusyOverlay').hidden,
  mainInert: document.getElementById('appMain').inert, dialogOpen: !!window.RFModalActive?.() }));
const unfolded = page => waitFor(page, () => !document.getElementById('appShell').inert, 'the navigation is unfolded and can be used');
const toasts = page => page.evaluate(() => window.__toasts);
/* The line of one task in the block at the top of every task page. */
const line = (page, taskId) => page.evaluate(id => {
  const node = document.querySelector(`#importNotices button[data-task="${id}"]`);
  return node ? node.textContent : null;
}, taskId);
async function waitLine(page, taskId, pattern, label, timeout = 30000) {
  const text = await waitFor(page, async ([id, source]) => {
    const node = document.querySelector(`#importNotices button[data-task="${id}"]`);
    return node && new RegExp(source).test(node.textContent) ? node.textContent : null;
  }, label, { timeout, interval: 250, arg: [taskId, pattern.source] });
  return text;
}
const percent = text => Number(/(\d+)\s*%/.exec(text)[1]);
/* Every distinct text the line of a running import shows (so the percentage is seen moving). */
async function watchLineMove(page, taskId, timeout = 90000) {
  const seen = [];
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline && seen.length < 2) {
    const text = await line(page, taskId);
    if (text && /正在导入|is importing/.test(text) && text !== seen[seen.length - 1]) seen.push(text);
    if (text && /导入完成|import complete|导入失败|import failed/.test(text)) break;
    await page.waitForTimeout(300);
  }
  return seen;
}
/* How the review list of a batch says what it is doing: "initial" (the first records are being
   read), "background", "complete", "failed". Null while nothing is shown about it. */
const listState = page => page.evaluate(() =>
  document.querySelector('#wf-import-review .load-state')?.getAttribute('data-phase') || null);
/* The requests by which the records of a batch are read for its review list (they are held back
   or made to fail by the script to stand for a slow list and for a list that cannot be read). */
const reviewList = taskId => url => url.pathname.startsWith('/api/tasks/' + encodeURIComponent(taskId) + '/import-batches/')
  && /\/import-batches\/[^/]+(?:\/|$)/.test(url.pathname);

(async () => {
  const browser = await chromium.launch();
  const user = await register('impnotice');
  const live = await makeTask(user.token, 'import-live');          // the task that imports
  const elsewhere = await makeTask(user.token, 'elsewhere');       // the task the person works in
  const small = await makeTask(user.token, 'import-small');        // for the English run and a failure
  const LARGE = risOf('large', RECORDS), MIDDLE_FILE = risOf('middle', MIDDLE);

  const tab = await open(browser, user.token);
  const pages = [tab];
  const holdImport = path.join(DATA, 'HOLD_NOTICE_IMPORT');
  let firstPageToasts = [];

  await check('while no import is going on nothing is shown', async () => {
    await pick(tab, elsewhere, 'screen');
    assert.equal(await tab.locator('#importNotices').isHidden(), true, 'the block stays away');
    assert.equal((await must(`/api/tasks/${elsewhere}/import-jobs`, { token: user.token })).jobs.length, 0);
  });

  await check('on another task the block says the task is importing, and the percentage moves', async () => {
    await pick(tab, live, 'import');
    fs.writeFileSync(holdImport, '');
    await chooseFile(tab, 'large.ris', LARGE);
    await waitOverlay(tab, 'the import overlay');
    await serverHasTheJob(live, user.token);
    await waitCard(tab, 'the server has the files: the card does not cover the page');
    await pick(tab, elsewhere, 'screen');                          // the person simply changes the task
    const seen = await watchLineMove(tab, live);
    assert.ok(seen.length >= 2, `the line must be seen moving: ${JSON.stringify(seen)}`);
    assert.equal(await overlay(tab), null, 'no overlay on the other task');
    note('lines on the other task', seen);
    await shot(tab, 'import-notice-1-running');
  });

  await check('while an import goes on in the background the progress card does not keep the person from changing the task', async () => {
    /* The line at the top brings the page to the importing task, which then follows the import.
       Everything after that is done with real clicks: something covering the page would keep
       them from arriving. The import may finish while the walk goes on; what must never happen
       is that it is cut off or fails. */
    await tab.locator(`#importNotices button[data-task="${live}"]`).click({ timeout: 8000 });   // to the importing task
    await waitFor(tab, id => S.task?.task_id === id && S.page === 'import', 'the importing task is open', { arg: live });
    const shown = await waitCard(tab, 'the progress card that does not cover the page');
    assert.deepEqual([shown.free, shown.ariaModal, shown.mainInert, shown.dialogOpen], [true, 'false', false, false]);
    note('the progress card while the import goes on', shown);
    await shot(tab, 'import-fixes-1a-the-card-while-importing');
    const jobId = (await must(`/api/tasks/${live}/import-jobs`, { token: user.token })).jobs[0].job_id;
    const statusOfImport = () => job(live, jobId, user.token).then(state => state.status);
    /* 左栏（平时收着的那一条导航）：点顶上的「当前任务」把它展开，在任务选择里选另一个任务 */
    await tab.locator('#rfTaskContext').click({ timeout: 8000 });
    await unfolded(tab);
    await tab.locator('#taskSel').selectOption(elsewhere, { timeout: 8000 });
    await waitFor(tab, id => S.task?.task_id === id, 'the task picked in the navigation', { timeout: 15000, arg: elsewhere });
    assert.equal(await overlay(tab), null, 'the card of the other task\'s import does not come along');
    assert.match(await line(tab, live), /正在导入/, 'the block at the top says the import goes on');
    assert.equal(await statusOfImport(), 'running', 'changing the task did not stop the import');
    /* 任务列表：展开导航点「首页」，打开放着任务列表的那一页，再在另一张任务卡上点「进入」 */
    await tab.locator('#rfSidebarToggle').click({ timeout: 8000 });
    await unfolded(tab);
    await tab.locator('#appShell nav button[data-nav="home"]').first().click({ timeout: 8000 });
    await waitFor(tab, () => S.page === 'home', 'the home page is open');
    const tabOfList = await tab.evaluate(() => {
      const panel = document.getElementById('hubGrid')?.closest('[role="tabpanel"]');
      const id = panel?.getAttribute('aria-labelledby');
      return id ? { id, selected: document.getElementById(id)?.getAttribute('aria-selected') ?? null } : null;
    });
    note('the tab of the home page that holds the task list', tabOfList);
    if (tabOfList && tabOfList.selected !== 'true') await tab.locator('#' + tabOfList.id).click({ timeout: 8000 });
    await waitFor(tab, () => {
      const grid = document.getElementById('hubGrid');
      return !!grid && grid.getClientRects().length > 0;
    }, 'the task list is shown');
    const name = await tab.evaluate(id => S.tasks.find(task => task.task_id === id).name, elsewhere);
    await tab.locator('.hubcard', { has: tab.locator('h3', { hasText: name }) })
      .getByRole('button', { name: '进入', exact: true }).click({ timeout: 8000 });
    await waitFor(tab, id => S.task?.task_id === id && S.page === 'screen', 'the other task is entered from the task list',
      { timeout: 20000, arg: elsewhere });
    const afterList = await usable(tab);
    assert.deepEqual([afterList.overlayShown, afterList.mainInert], [false, false], JSON.stringify(afterList));
    assert.match(await line(tab, live), /正在导入|导入完成/, 'the block at the top still tells of that import');
    await shot(tab, 'import-fixes-1b-from-the-task-list');
    /* 浏览器的后退键：退回首页，再退回上一页（这时在另一个任务里） */
    await tab.goBack();
    await waitFor(tab, () => S.page === 'home', 'back: the home page');
    await tab.goBack();
    await waitFor(tab, () => S.page === 'import', 'back: the import page, in the other task now');
    const afterBack = await usable(tab);
    assert.deepEqual([afterBack.overlayShown, afterBack.mainInert], [false, false], JSON.stringify(afterBack));
    const status = await statusOfImport();
    assert.ok(['running', 'done'].includes(status), 'the import went on all the time: ' + status);
    note('after the back button', { task: await tab.evaluate(() => S.task?.task_id), page: await tab.evaluate(() => S.page),
      line: await line(tab, live), job: status });
    await shot(tab, 'import-fixes-1c-after-the-back-button');
  });

  await check('clicking the line opens that task\'s import page with the same progress', async () => {
    const before = await waitLine(tab, live, /正在导入/, 'the line of the running import');
    await tab.locator(`#importNotices button[data-task="${live}"]`).click();
    await waitOverlay(tab, 'the overlay on the importing task');
    assert.deepEqual(await tab.evaluate(() => [S.task?.task_id, S.page]), [live, 'import']);
    /* The import goes on while the page changes and its percentage moves in jumps, so it may
       well be further along than the line was when it was read (it never goes back). What must
       agree is the line and the overlay read at the same moment. On a busy machine the line at
       the top has been seen many seconds behind the card, so it gets up to a minute to
       catch up; how long it took is written down. */
    const shown = await overlay(tab);
    assert.ok(shown.percent >= percent(before), JSON.stringify([before, shown]));
    let together = null, lag = null;
    for (let attempt = 0; attempt < 100 && !together; attempt += 1) {
      const now = await overlay(tab), text = await line(tab, live);
      if (now && text && /正在导入/.test(text)) {
        if (!lag) lag = { line: text, overlay: now };
        if (percent(text) === now.percent) together = { text, now, caughtUpAfterMs: attempt * 500 };
      }
      if (!together) await tab.waitForTimeout(500);
    }
    assert.ok(together, JSON.stringify({ before, shown, lag, line: await line(tab, live), overlay: await overlay(tab) }));
    note('line before clicking, then the overlay; line and overlay read together', [before, shown, lag, together]);
  });

  await check('back on the other task the block says the import is complete', async () => {
    try {
      await pick(tab, elsewhere, 'screen');
    } finally {
      fs.rmSync(holdImport, { force: true });
    }
    const done = await waitLine(tab, live, /导入完成/, 'the line of the finished import', 240000);
    note('line when finished', done);
    await shot(tab, 'import-notice-2-complete');
  });

  await check('clicking it shows the import report, and reloading does not show the line again', async () => {
    await tab.locator(`#importNotices button[data-task="${live}"]`).click();
    await waitFor(tab, id => S.task?.task_id === id && S.page === 'import', 'the importing task is open', { arg: live });
    await waitFor(tab, () => document.getElementById('reportBody')?.children.length > 0, 'the import report');
    const report = await tab.evaluate(() => document.getElementById('reportBody').textContent);
    assert.ok(report.includes(String(RECORDS)), report.slice(0, 200));
    /* The notice that the earlier import finished comes at once now, long before the review list
       of so many references was read. */
    await waitFor(tab, () => window.__toasts.some(text => text.includes('上次导入已完成')),
      'the notice that the earlier import is finished', { timeout: 15000 });
    note('the notice is there while the review list is still being read', await listState(tab));
    await waitFor(tab, id => !document.querySelector(`#importNotices button[data-task="${id}"]`),
      'the line is gone once the result was seen', { timeout: 15000, arg: live });
    await shot(tab, 'import-notice-3-report');
    await reload(tab, live);
    await tab.waitForTimeout(3000);
    assert.equal(await line(tab, live), null, 'it is not shown again after reloading');
    assert.ok(!(await toasts(tab)).some(text => text.includes('上次导入已完成') || text.includes('导入完成')),
      JSON.stringify(await toasts(tab)));
  });

  await check('the notice that the earlier import is finished comes before the review list was read, also when the list cannot be read', async () => {
    /* Two small imports started outside the page and finished unseen. Opening their tasks makes
       the page show the result; the requests by which the review list is read are held back by
       this script (a slow list), then made to fail. */
    // Close the previous 60k-record report before pausing the small tasks'
    // requests. Its background reads otherwise occupy the browser's connections.
    await pick(tab, elsewhere, 'screen');
    const quick = await makeTask(user.token, 'import-quick'), noList = await makeTask(user.token, 'import-no-list');
    const quickList = reviewList(quick), missingList = reviewList(noList);
    /* 读得慢：请求先被扣住，服务器一个字都还没回 */
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    const held = [];
    const hold = async route => { held.push(route.request().url()); await gate; await route.continue(); };
    await tab.route(quickList, hold);
    /* What the page's own asking did while the line was waited for. When nothing is running the
       page asks about every thirty seconds, so one answer that fails or comes late used to show
       only as a timeout. Every answer is written down with what it carried; the same question is
       asked from outside the browser every two seconds (when the server itself is slow both are
       slow; when only the page's request is slow, the browser kept it waiting); and the page's
       requests that took long are written down too. The line must follow the last answer that
       carries both finished imports (the page drops an answer when a newer question was asked
       before it came). */
    const lineWaitBegan = Date.now();
    const sent = [], polls = [], outside = [], slowPage = [], inflight = new Map();
    let probing = true;
    const probeLoop = (async () => {
      while (probing) {
        const began = Date.now();
        try {
          const response = await fetch(`${SERVER}/api/import-jobs?since=${encodeURIComponent(new Date().toISOString())}`,
            { headers: { Authorization: 'Bearer ' + user.token } });
          await response.text();
          outside.push({ at: began - lineWaitBegan, ms: Date.now() - began, status: response.status });
        } catch (error) { outside.push({ at: began - lineWaitBegan, failed: String(error.message).slice(0, 60) }); }
        await new Promise(resolve => setTimeout(resolve, 2000));
      }
    })();
    const pagePath = url => url.replace(SERVER, '').split('?')[0].slice(0, 90);
    const onPageRequest = request => { inflight.set(request, Date.now()); };
    const onPageDone = request => {
      const beganAt = inflight.get(request);
      if (beganAt === undefined) return;
      inflight.delete(request);
      const tookMs = Date.now() - beganAt;
      if (tookMs >= 3000) slowPage.push({ path: pagePath(request.url()), at: beganAt - lineWaitBegan, tookMs });
    };
    const onNoticeRequest = request => { if (/\/api\/import-jobs\?/.test(request.url())) sent.push(Date.now()); };
    const noticeReads = [];
    const onNoticeResponse = response => {
      if (!/\/api\/import-jobs\?/.test(response.url())) return;
      const now = Date.now(), sentAt = sent.length ? sent.shift() : lineWaitBegan;
      const poll = { sentAfterMs: sentAt - lineWaitBegan, answeredAfterMs: now - lineWaitBegan,
        status: response.status(), unfinished: null, small: null };
      polls.push(poll);
      noticeReads.push(response.json().then(body => {
        const jobs = body?.jobs;
        if (!Array.isArray(jobs)) return;
        poll.unfinished = jobs.filter(job => ['queued', 'running'].includes(job?.status)).length;
        // The page may poll while the POST returning the job ID is still in flight.
        poll.states = new Map(jobs.map(job => [job?.job_id, job?.status]));
      }, () => { /* An unreadable body cannot establish completion. */ }));
    };
    const onNoticeFailed = request => {
      if (!/\/api\/import-jobs\?/.test(request.url())) return;
      const now = Date.now(), sentAt = sent.length ? sent.shift() : lineWaitBegan;
      polls.push({ sentAfterMs: sentAt - lineWaitBegan, failedAfterMs: now - lineWaitBegan, failure: request.failure()?.errorText });
    };
    tab.on('request', onPageRequest); tab.on('requestfinished', onPageDone); tab.on('requestfailed', onPageDone);
    tab.on('request', onNoticeRequest); tab.on('response', onNoticeResponse); tab.on('requestfailed', onNoticeFailed);
    // Subscribe before starting either import. On a fast host both
    // notifications can arrive before the server-side check returns.
    let first, second, smallImportsMs, lineAfterMs = null, late = null;
    try {
      first = await startImport(user.token, quick, 'quick.ris', risOf('quick', TINY));
      second = await startImport(user.token, noList, 'nolist.ris', risOf('nolist', TINY));
      const importsBegan = Date.now();
      await Promise.all([
        Promise.all([[quick, first], [noList, second]].map(([taskId, jobId]) =>
          waitForServer(async () => (await job(taskId, jobId, user.token)).status === 'done',
            'the small import is done', 120000)
        )).then(() => { smallImportsMs = Date.now() - importsBegan; }),
        Promise.all([quick, noList].map(id =>
          waitLine(tab, id, /导入完成/, 'the line of the finished small import', 120000)
        )).then(() => { lineAfterMs = Date.now() - lineWaitBegan; }),
      ]);
    } catch (error) { late = error; }
    probing = false;
    tab.off('request', onPageRequest); tab.off('requestfinished', onPageDone); tab.off('requestfailed', onPageDone);
    tab.off('request', onNoticeRequest); tab.off('response', onNoticeResponse); tab.off('requestfailed', onNoticeFailed);
    // The line can render before Playwright reads its copy. Keep the original response order
    // and the time the line appeared, and wait only for responses already observed.
    await Promise.all(noticeReads);
    for (const poll of polls) {
      if (poll.states) poll.small = [first, second].map(id => poll.states.get(id) || null);
      delete poll.states;
    }
    const answered = outside.filter(probe => typeof probe.ms === 'number');
    note('how the line of the finished small import came', { smallImportsMs, lineAfterMs, polls,
      outside: { asked: outside.length, slowestMs: Math.max(0, ...answered.map(probe => probe.ms)),
        slow: outside.filter(probe => (probe.ms || 0) >= 2000 || probe.failed).slice(0, 12) },
      slowPage, stillOpen: [...inflight.keys()].map(request => pagePath(request.url())) });
    if (late) throw late;
    const carrying = polls.filter(poll => poll.status === 200 && poll.small?.every(status => status === 'done')
      && poll.answeredAfterMs <= lineAfterMs);
    const carried = carrying[carrying.length - 1];
    assert.ok(carried, 'an answer of the page carried both finished imports: ' + JSON.stringify(polls));
    assert.ok(lineAfterMs - carried.answeredAfterMs <= 5000,
      'the line follows the last answer that carries the finished imports: ' + JSON.stringify({ lineAfterMs, carried }));
    await tab.locator(`#importNotices button[data-task="${quick}"]`).click();
    const started = Date.now();
    await waitFor(tab, () => window.__toasts.some(text => text.includes('上次导入已完成')),
      'the notice that the earlier import is finished', { timeout: 15000 });
    const noticeAfterMs = Date.now() - started;
    /* The list was asked for (and is still held back), and the import report is drawn. */
    for (let turn = 0; turn < 100 && held.length === 0; turn += 1) await tab.waitForTimeout(100);
    await waitFor(tab, () => document.getElementById('reportBody').children.length > 0, 'the import report', { timeout: 10000 });
    const whileHeld = await tab.evaluate(() => ({ toasts: window.__toasts.filter(text => text.includes('上次导入已完成')).length,
      list: document.querySelector('#wf-import-review .load-state')?.getAttribute('data-phase') || null }));
    note('while the list is still being read', { heldRequests: held, noticeAfterMs, reportDrawnAfterMs: Date.now() - started, ...whileHeld });
    assert.ok(held.length > 0, 'the list was asked for');
    assert.deepEqual([whileHeld.toasts > 0, ['initial', 'background'].includes(whileHeld.list)], [true, true],
      'the notice and the report are there, the list is still waiting for the server');
    await shot(tab, 'import-fixes-2a-notice-before-the-list');
    release();
    await waitFor(tab, () => document.querySelector('#wf-import-review .load-state')?.getAttribute('data-phase') === 'complete',
      'the review list is drawn once it was read', { timeout: 60000 });
    note('the list after it was read', { drawnAfterMs: Date.now() - started, state: await listState(tab) });
    await tab.unroute(quickList, hold);
    await shot(tab, 'import-fixes-2b-list-after-it-was-read');
    /* 读失败：请求直接失败，提示照样出来 */
    const refused = [];
    const refuse = async route => { refused.push(route.request().url()); await route.abort('failed'); };
    await tab.route(missingList, refuse);
    await waitLine(tab, noList, /导入完成/, 'the line of the second finished small import', 60000);
    await tab.locator(`#importNotices button[data-task="${noList}"]`).click();
    await waitFor(tab, () => window.__toasts.filter(text => text.includes('上次导入已完成')).length >= 2,
      'the notice although the list cannot be read', { timeout: 15000 });
    await waitFor(tab, () => document.querySelector('#wf-import-review .load-state')?.getAttribute('data-phase') === 'failed',
      'the list says that it could not be read', { timeout: 30000 });
    await tab.unroute(missingList, refuse);
    note('when the list cannot be read', { refusedRequests: refused.length, list: await listState(tab),
      toasts: await tab.evaluate(() => window.__toasts.filter(text => text.includes('上次导入已完成'))) });
    await shot(tab, 'import-fixes-2c-list-not-read');
    /* 页面一进来：先问导入提醒，再读任务列表 */
    const asked = [];
    const onRequest = request => asked.push(request.url());
    tab.on('request', onRequest);
    await reloadReady(tab);
    tab.off('request', onRequest);
    const at = pattern => asked.findIndex(url => pattern.test(url));
    const order = { runtime: at(/\/api\/runtime(\?|$)/), notices: at(/\/api\/import-jobs\?/), tasks: at(/\/api\/tasks(\?|$)/) };
    note('what the page asks for first when it is entered', order);
    assert.ok(order.runtime >= 0 && order.notices > order.runtime && (order.tasks < 0 || order.notices < order.tasks),
      'the import notices are asked for right after the runtime, before the task list: ' + JSON.stringify(asked));
  });

  await check('in English the lines speak English, and a failed import says why', async () => {
    await chooseLanguage(tab, 'en');                                 // the language first, then the task
    await pick(tab, small, 'import');
    await chooseFile(tab, 'middle.ris', MIDDLE_FILE);
    await waitOverlay(tab, 'the overlay of the small import');
    await serverHasTheJob(small, user.token);
    await waitCard(tab, 'the server has the files of the small import');
    await pick(tab, elsewhere, 'screen');
    const running = await waitLine(tab, small, /is importing/, 'the English line of the running import', 60000);
    const complete = await waitLine(tab, small, /import complete/, 'the English line of the finished import', 240000);
    note('English lines', [running, complete]);
    await pick(tab, small, 'import');                              // entering the task shows the result: that line is gone
    await waitFor(tab, id => !document.querySelector(`#importNotices button[data-task="${id}"]`),
      'the finished line is gone once the result was seen', { arg: small });
    await pick(tab, elsewhere, 'screen');
    await startImport(user.token, small, 'broken.ris', BROKEN);    // started outside the page: nobody saw it yet
    /* Nothing is running here, so the page hears of it with the next refresh of the task list. */
    const failed = await waitLine(tab, small, /import failed:/, 'the line of the failed import', 50000);
    note('line of the failed import', failed);
    await shot(tab, 'import-notice-4-english');
    await tab.locator(`#importNotices button[data-task="${small}"]`).click();
    await waitFor(tab, id => S.task?.task_id === id && S.page === 'import', 'the failed task is open', { arg: small });
    await waitFor(tab, () => window.__toasts.some(text => text.startsWith('Import failed:')),
      'the failure notice on the import page', { timeout: 30000 });
    assert.equal(await line(tab, small), null, 'the failed line is gone once it was opened');
    /* Already in the task whose import fails (no task change when the line is clicked): the line
       must still bring the sentence of the import page. The page hears of it with the next refresh
       of the task list, because nothing is running. */
    await tab.evaluate(() => go('screen'));
    await startImport(user.token, small, 'broken.ris', BROKEN);
    await waitLine(tab, small, /import failed:/, 'the line of the second failed import', 55000);
    const saidSoFar = await tab.evaluate(() => window.__toasts.filter(text => text.startsWith('Import failed:')).length);
    await tab.locator(`#importNotices button[data-task="${small}"]`).click();
    await waitFor(tab, () => S.page === 'import', 'the import page of the task the person stayed in');
    await waitFor(tab, count => window.__toasts.filter(text => text.startsWith('Import failed:')).length > count,
      'the failure notice although no task changed', { timeout: 30000, arg: saidSoFar });
    assert.equal(await line(tab, small), null, 'the second failed line is gone once it was opened');
    await chooseLanguage(tab, 'zh-CN');
  });

  await check('after a server restart the import history shows, on the row of the import that was cut off, the sentence the server wrote', async () => {
    /* An import is going on when the server is really restarted (the gate file stops the instance
       and starts it again on the same data folder). The first tab has done its work by now and is
       closed, so that only the page opened after the restart is looked at. */
    const cut = await makeTask(user.token, 'import-cut');
    const jobId = await startImport(user.token, cut, 'cut.ris', LARGE);
    /* The row of this import is in the history, and the record of the import knows the row: only
       then does a restart write the sentence onto the row. (The record is a file in the data
       folder of the instance.) */
    const record = path.join(DATA, 'tasks', cut, 'import_jobs', jobId + '.json');
    const history = `/api/tasks/${cut}/import-history?limit=1&offset=0`;
    const began = Date.now();
    await waitForServer(async () => {
      if (fs.existsSync(record)) {
        try { if (JSON.parse(fs.readFileSync(record, 'utf8')).history_id) return true; } catch { /* not written yet */ }
      }
      /* The row is there and ten seconds have passed: the record cannot be far behind. */
      return Date.now() - began > 10000 && (await must(history, { token: user.token })).imports?.length > 0;
    }, 'the record of the import knows its row', 60000);
    firstPageToasts = await toasts(tab);
    await tab.context().close();
    fs.writeFileSync(path.join(DATA, 'RESTART_SERVER'), new Date().toISOString());
    const restarted = path.join(DATA, 'RESTARTED');
    await waitForFile(restarted);
    fs.unlinkSync(restarted);
    const state = await job(cut, jobId, user.token);
    assert.equal(state.status, 'interrupted', JSON.stringify(state));
    const row = (await must(`/api/tasks/${cut}/import-history?limit=5&offset=0`, { token: user.token })).imports[0].result;
    note('the row after the restart, as the server answers it', row);
    assert.equal(row.interrupted, state.reason);
    assert.ok(String(row.error).includes(RESTART_NOTE), JSON.stringify(row));
    const again = await open(browser, user.token);
    pages.push(again);
    await pick(again, cut, 'import');
    const rowOf = (page, expected) => waitFor(page, sentence => {
      const hit = Array.from(document.querySelectorAll('.import-history .import-history-batch'))
        .find(node => node.textContent.includes(sentence));
      return hit ? hit.textContent : null;
    }, 'the sentence of the restart on the row of the import history', { timeout: 30000, arg: expected });
    const chinese = await rowOf(again, '导入失败：' + RESTART_NOTE);
    note('the row on the page, in Chinese', chinese);
    await shot(again, 'import-fixes-3a-restart-row-chinese');
    await chooseLanguage(again, 'en');
    const english = await rowOf(again, 'Import failed: ' + RESTART_NOTE_ENGLISH);
    note('the row on the page, in English', english);
    await shot(again, 'import-fixes-3b-restart-row-english');
    await chooseLanguage(again, 'zh-CN');
  });

  await check('the report of an import that has just finished stays while the import history is read slowly or cannot be read', async () => {
    /* The page itself imports a small file. Its report is drawn from the answer of the import, and
       then the import history is read again (the list of imports sits beside the report). The
       requests by which the history is read are held back by this script (a slow history), then
       made to fail. The report that was just drawn must stay: it is not cleared for a moment, and
       its line does not say that the history is loading or could not be read. */
    const HISTORY_REQUESTS = /\/import-history(\?|$)/;
    const FINISHED = /导入完成|导入已暂存|批量导入完成|导入已完成/;
    const slow = await makeTask(user.token, 'import-slow-history');
    const noHistory = await makeTask(user.token, 'import-no-history');
    const page = await open(browser, user.token);
    pages.push(page);
    const state = () => page.evaluate(() => ({
      rows: document.getElementById('reportBody').children.length,
      hint: document.getElementById('repHint').textContent,
      goScreen: document.getElementById('goScreenBtn').style.display,
      historyFailed: (document.querySelector('.import-history')?.textContent || '').includes('历史加载失败') }));
    for (const [taskId, kind] of [[slow, 'slow'], [noHistory, 'fail']]) {
      let release;
      const gate = new Promise(resolve => { release = resolve; });
      const held = [];
      const hold = async route => {
        held.push(route.request().url());
        if (kind === 'fail') { await route.abort('failed'); return; }
        await gate;
        await route.continue();
      };
      await pick(page, taskId, 'import');
      await page.route(HISTORY_REQUESTS, hold);
      await page.evaluate(() => { window.__toastMark = window.__toasts.length; });
      await chooseFile(page, `${kind}.ris`, risOf(kind, TINY));
      await waitFor(page, source => window.__toasts.slice(window.__toastMark).some(text => new RegExp(source).test(text)),
        'the notice that the import is finished', { timeout: 90000, arg: FINISHED.source });
      /* From the notice on, the report is looked at for about three seconds; with the slow history
         the requests are still held back for half of that time. */
      const samples = [await state()];
      for (let turn = 0; turn < 20; turn += 1) { await page.waitForTimeout(150); samples.push(await state()); }
      if (kind === 'slow') {
        release();
        for (let turn = 0; turn < 20; turn += 1) { await page.waitForTimeout(150); samples.push(await state()); }
      }
      await page.unroute(HISTORY_REQUESTS, hold);
      note(`a ${kind} history`, { heldRequests: held.length, samples: samples.length,
        first: samples[0], last: samples.at(-1),
        cleared: samples.filter(item => !(item.rows > 0)).length,
        loadingOrFailed: samples.filter(item => /正在加载|历史加载失败/.test(item.hint)).length });
      await shot(page, `import-fixes-4-${kind}-history`);
      assert.ok(held.length > 0, 'the history was asked for');
      assert.ok(samples[0].rows > 0, 'the report is drawn when the import is finished: ' + JSON.stringify(samples[0]));
      assert.ok(samples.every(item => item.rows > 0),
        'the report is never cleared: ' + JSON.stringify(samples.find(item => !(item.rows > 0)) || null));
      assert.ok(samples.every(item => !/正在加载|历史加载失败/.test(item.hint)),
        'the line of the report never says that the history is loading or could not be read: '
        + JSON.stringify(samples.find(item => /正在加载|历史加载失败/.test(item.hint)) || null));
      assert.ok(samples.every(item => item.goScreen !== 'none'), 'the way on to the screening page stays open');
      if (kind === 'fail') assert.ok(samples.at(-1).historyFailed, 'the list of imports itself says that it could not be read');
    }
  });

  await check('no uncaught page error', async () => {
    for (const [index, page] of pages.entries()) assert.deepEqual(page.pageErrors, [], `page ${index + 1}`);
    note('toasts the first page showed', firstPageToasts);
  });
  for (const page of pages) await page.context().close().catch(() => {});
  await browser.close();

  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length,
    passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(1);
});
