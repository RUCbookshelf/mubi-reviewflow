'use strict';
/*
 * Real-browser gate of "on any task page you can see that another task is importing":
 *  - while no import is going on, nothing is shown;
 *  - task A imports; on task B's screening page the block says so and the percentage moves;
 *  - clicking the line opens task A's import page, and the progress is the same;
 *  - back on task B the block says the import is complete;
 *  - clicking that line shows the import report, and reloading does not show it again;
 *  - in English the lines speak English, and a failed import is announced with its reason;
 *  - no uncaught page error.
 *
 * Real backend + real Chromium. The account and the tasks are prepared through the API;
 * everything under test goes through the pages. The large file holds 60000 references, so
 * "the import is running" is a state the test can work in.
 *
 * Run (the gate file build/tests/test_218_import_notice_browser.py starts and stops an
 * isolated server-mode instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_IMPORTNOTICE_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_IMPORTNOTICE_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_import_notice_browser.cjs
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
  await page.goto(SERVER + '/#/workspace/home');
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
/* The overlay is a dialog that blocks the task selector: to change tasks a person first
   clicks its "cancel", which only stops watching (the import goes on). */
async function stopWatching(page) {
  await page.locator('#importBusyCancel').click();
  await waitFor(page, () => document.getElementById('importBusyOverlay').hidden,
    'the overlay goes away after cancelling', { timeout: 15000 });
  await waitFor(page, () => window.__toasts.some(text =>
    text.startsWith('已停止查看进度。导入在服务器上继续进行') || text.startsWith('Stopped watching the progress.')),
  'the notice that the import goes on', { timeout: 15000 });
}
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

(async () => {
  const browser = await chromium.launch();
  const user = await register('impnotice');
  const live = await makeTask(user.token, 'import-live');          // the task that imports
  const elsewhere = await makeTask(user.token, 'elsewhere');       // the task the person works in
  const small = await makeTask(user.token, 'import-small');        // for the English run and a failure
  const LARGE = risOf('large', RECORDS), MIDDLE_FILE = risOf('middle', MIDDLE);

  const tab = await open(browser, user.token);

  await check('while no import is going on nothing is shown', async () => {
    await pick(tab, elsewhere, 'screen');
    assert.equal(await tab.locator('#importNotices').isHidden(), true, 'the block stays away');
    assert.equal((await must(`/api/tasks/${elsewhere}/import-jobs`, { token: user.token })).jobs.length, 0);
  });

  await check('on another task the block says the task is importing, and the percentage moves', async () => {
    await pick(tab, live, 'import');
    await chooseFile(tab, 'large.ris', LARGE);
    await waitOverlay(tab, 'the import overlay');
    await serverHasTheJob(live, user.token);
    await stopWatching(tab);                                       // what a person does before changing tasks
    await pick(tab, elsewhere, 'screen');                          // the person goes working in another task
    const seen = await watchLineMove(tab, live);
    assert.ok(seen.length >= 2, `the line must be seen moving: ${JSON.stringify(seen)}`);
    assert.equal(await overlay(tab), null, 'no overlay on the other task');
    note('lines on the other task', seen);
    await shot(tab, 'import-notice-1-running');
  });

  await check('clicking the line opens that task\'s import page with the same progress', async () => {
    const before = await waitLine(tab, live, /正在导入/, 'the line of the running import');
    await tab.locator(`#importNotices button[data-task="${live}"]`).click();
    await waitOverlay(tab, 'the overlay on the importing task');
    assert.deepEqual(await tab.evaluate(() => [S.task?.task_id, S.page]), [live, 'import']);
    /* The import goes on while the page changes and its percentage moves in jumps, so it may
       well be further along than the line was when it was read (it never goes back). What must
       agree is the line and the overlay read at the same moment. */
    const shown = await overlay(tab);
    assert.ok(shown.percent >= percent(before), JSON.stringify([before, shown]));
    let together = null;
    for (let attempt = 0; attempt < 14 && !together; attempt += 1) {
      const now = await overlay(tab), text = await line(tab, live);
      if (now && text && /正在导入/.test(text) && percent(text) === now.percent) together = [text, now];
      else await tab.waitForTimeout(500);
    }
    assert.ok(together, JSON.stringify({ before, shown, line: await line(tab, live), overlay: await overlay(tab) }));
    note('line before clicking, then the overlay; line and overlay read together', [before, shown, together]);
  });

  await check('back on the other task the block says the import is complete', async () => {
    await stopWatching(tab);                                       // back to the other task the same way
    await pick(tab, elsewhere, 'screen');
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
    /* The report is drawn at once. The sentence that the earlier import finished comes only
       after the whole review list of the batch was read again, which for so many references
       takes longer than a minute on a busy machine: it is not waited for here. */
    await waitFor(tab, id => !document.querySelector(`#importNotices button[data-task="${id}"]`),
      'the line is gone once the result was seen', { timeout: 15000, arg: live });
    await shot(tab, 'import-notice-3-report');
    await reload(tab, live);
    await tab.waitForTimeout(3000);
    assert.equal(await line(tab, live), null, 'it is not shown again after reloading');
    assert.ok(!(await toasts(tab)).some(text => text.includes('上次导入已完成') || text.includes('导入完成')),
      JSON.stringify(await toasts(tab)));
  });

  await check('in English the lines speak English, and a failed import says why', async () => {
    await chooseLanguage(tab, 'en');                                 // the language first, then the task
    await pick(tab, small, 'import');
    await chooseFile(tab, 'middle.ris', MIDDLE_FILE);
    await waitOverlay(tab, 'the overlay of the small import');
    await serverHasTheJob(small, user.token);
    await stopWatching(tab);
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

  await check('no uncaught page error', async () => {
    assert.deepEqual(tab.pageErrors, []);
    note('toasts the page showed', await toasts(tab));
  });
  await tab.context().close();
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
