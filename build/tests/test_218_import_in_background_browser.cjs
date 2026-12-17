'use strict';
/*
 * Real-browser gate of "importing runs in the background" (2.1.8):
 *  - on the import page: choose a file, click import, see the progress while the import
 *    runs behind (the page no longer waits for one long request);
 *  - reload the page while it runs: the progress is shown again (found by job number);
 *  - when it has finished the report on the page is the report of the synchronous import
 *    of the same file (same numbers; the result is the same through the API);
 *  - reloading again does not show the result a second time;
 *  - a file that cannot be parsed is announced with the very sentence the synchronous
 *    import answers;
 *  - cancelling only stops watching: the import goes on and is found again after a reload;
 *  - in English the same import speaks English;
 *  - deleting the task while the import runs is announced with one sentence, not as a failure;
 *  - no uncaught page error.
 *
 * Real backend + real Chromium. The account, the tasks and the references are prepared
 * through the API; everything under test goes through the pages. The large file holds
 * 20000 references, so "the import is running" is a state the test can work in.
 *
 * Run (the gate file build/tests/test_218_import_in_background_browser.py starts and stops
 * an isolated server-mode instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_IMPORTBG_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_IMPORTBG_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_import_in_background_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_IMPORTBG_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_IMPORTBG_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_IMPORTBG_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'import-in-background', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_IMPORTBG_URL and REVIEWFLOW_IMPORTBG_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const RECORDS = 20000;      // the large import: "running" lasts long enough to reload in
const MIDDLE = 8000;        // for cancelling and for the English run
/* References with a DOI of their own and unlike titles: no record waits for a review. */
const risOf = (tag, count) => Array.from({ length: count }, (_, index) => [
  'TY  - JOUR',
  `TI  - Background import ${tag} study number ${index} of ${count}`,
  `AU  - Author ${tag}${index % 89}`,
  `DO  - 10.9999/import-bg.${tag}.${index}`,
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
/* The synchronous import (an old page: no field asking for the background way). */
async function importSync(taskId, token, name, content) {
  const form = new FormData();
  form.append('file', new Blob([content], { type: 'text/plain' }), name);
  return http(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
}
async function recentJobs(taskId, token) {
  return (await must(`/api/tasks/${taskId}/import-jobs`, { token })).jobs;
}
async function waitArticles(taskId, token, count, timeout = 60000) {
  const deadline = Date.now() + timeout;
  let total = -1;
  while (Date.now() < deadline) {
    total = (await must(`/api/tasks/${taskId}/articles`, { token })).total;
    if (total >= count) return total;
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  throw new Error(`the task did not reach ${count} articles (last ${total})`);
}
/* What differs from one import to the next of the same file: generated ids and times. */
const RUN_OWN = new Set(['import_id', 'batch_id', 'id', 'owner_id', 'history_id', 'file_id']);
function sameEverywhere(value) {
  if (Array.isArray(value)) return value.map(sameEverywhere);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value)
      .filter(([key]) => !RUN_OWN.has(key) && !key.endsWith('_at'))
      .map(([key, item]) => [key, sameEverywhere(item)]));
  }
  return value;
}
const metricsOf = data => [
  data.input_rows ?? data.total_parsed ?? data.n_parsed,
  data.existing_source_links ?? data.existing ?? data.n_existing,
  data.activated_new_total ?? data.activated_new ?? data.new ?? data.n_new,
];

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
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
/* Ask the server until it answers what is waited for. */
async function until(ask, label, timeout = 30000) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    last = await ask();
    if (last) return last;
    await sleep(150);
  }
  throw new Error(`timed out (${label}): ${JSON.stringify(last)}`);
}
const firstJob = (taskId, token) => until(async () => (await recentJobs(taskId, token))[0], 'the server has taken the files');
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
  await page.goto(SERVER + '/#workspace/import');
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
async function pick(page, taskId) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(800);
  await page.evaluate(() => go('import'));
  await waitFor(page, () => {
    const node = document.querySelector('#appMain section.page[data-p="import"]');
    return !!(node && node.classList.contains('on'));
  }, 'the import page is shown');
  await page.locator('#io-import-tab-report').click();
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
  return { message: document.getElementById('importBusyMessage').textContent,
    percent: Number(document.getElementById('importBusyTrack').getAttribute('aria-valuenow') || 0),
    title: document.getElementById('importBusyTitle').textContent };
});
const waitOverlay = (page, label, timeout = 30000) => waitFor(page, () => {
  const node = document.getElementById('importBusyOverlay');
  return node && !node.hidden;
}, label, { timeout }).then(() => overlay(page));
const waitQuiet = (page, label, timeout = 240000) => waitFor(page, () => {
  const node = document.getElementById('importBusyOverlay');
  return !!node && node.hidden;
}, label, { timeout, interval: 250 });
const toasts = page => page.evaluate(() => window.__toasts);
const shownMetrics = page => page.evaluate(() => Array.from(document.querySelectorAll('[data-io-metric]')).map(node => node.textContent));
/* The sentences the overlay may show while an import runs, in the language of the page. */
const PROGRESS_KEYS = ['文件已收到，排队等待处理…', '正在解析文件并准备去重…', '正在进行精确去重…',
  '精确匹配已完成，正在分段查找标题和作者相似候选…', '匹配已完成，正在保存导入结果…'];
const progressSentences = page => page.evaluate(keys => keys.map(key => T(key)), PROGRESS_KEYS);

(async () => {
  const browser = await chromium.launch();
  const user = await register('impbg');
  /* The page opens the task that was used last. The task of the synchronous import therefore
   belongs to another account: reloading the page must land on the task of the page import. */
  const referee = await register('impbgref');
  const live = await makeTask(user.token, 'import-background');
  const twin = await makeTask(referee.token, 'import-synchronous');
  const LARGE = risOf('large', RECORDS);

  let synchronous = null;
  await check(`preparation: a synchronous import of the ${RECORDS} references (the old way, through the API)`, async () => {
    const answer = await importSync(twin, referee.token, 'large.ris', LARGE);
    assert.equal(answer.status, 200, answer.text.slice(0, 300));
    synchronous = answer.data;
    assert.equal(synchronous.n_imported, RECORDS);
    assert.equal(await waitArticles(twin, referee.token, RECORDS), RECORDS);
  });

  const tab = await open(browser, user.token);
  await pick(tab, live);

  let beforeReload = null, jobId = null;

  await check('on the import page: choose the file, click import, see the progress while it runs behind', async () => {
    await chooseFile(tab, 'large.ris', LARGE);
    const seen = await waitOverlay(tab, 'the import overlay');
    const job = await firstJob(live, user.token);
    assert.equal(job.status, 'running');
    jobId = job.job_id;
    assert.equal((await must(`/api/tasks/${live}/articles`, { token: user.token })).total, 0, 'nothing is in the task yet');
    await tab.waitForTimeout(1500);
    const later = await overlay(tab);
    assert.ok(later, 'the overlay stays while the import runs');
    assert.ok((await progressSentences(tab)).includes(later.message), JSON.stringify(later));
    assert.ok(later.percent >= seen.percent && later.percent < 100, JSON.stringify([seen, later]));
    beforeReload = later;
    note('progress seen before reloading', later);
    await shot(tab, 'import-background-1-running');
  });

  await check('reloading the page while it runs shows the progress again, without going back', async () => {
    await reload(tab, live);
    const again = await waitOverlay(tab, 'the overlay after reloading');
    assert.ok((await progressSentences(tab)).includes(again.message), JSON.stringify(again));
    assert.ok(again.percent >= beforeReload.percent, JSON.stringify([beforeReload, again]));
    assert.deepEqual((await recentJobs(live, user.token)).map(job => [job.job_id, job.status]), [[jobId, 'running']]);
    note('progress seen after reloading', again);
    await shot(tab, 'import-background-2-after-reload');
  });

  await check('when it has finished the report on the page is the report of the synchronous import', async () => {
    await waitQuiet(tab, 'the overlay goes away');
    const [job] = await recentJobs(live, user.token);
    assert.equal(job.status, 'done');
    assert.deepEqual(sameEverywhere(job.result), sameEverywhere(synchronous));
    assert.deepEqual(await shownMetrics(tab), metricsOf(synchronous).map(value => String(value)));
    assert.equal(await waitArticles(live, user.token, RECORDS), RECORDS);
    assert.ok((await toasts(tab)).some(text => text.startsWith('导入完成')), JSON.stringify(await toasts(tab)));
    await shot(tab, 'import-background-3-done');
  });

  await check('reloading again does not show the result a second time', async () => {
    await reload(tab, live);
    await tab.waitForTimeout(1500);
    assert.equal(await overlay(tab), null, 'no overlay');
    assert.ok(!(await toasts(tab)).some(text => text.includes('上次导入已完成') || text.includes('导入完成')),
      JSON.stringify(await toasts(tab)));
  });

  await check('a file that cannot be parsed is announced with the sentence of the synchronous import', async () => {
    const badTwin = await makeTask(referee.token, 'import-broken-twin');
    const refused = await importSync(badTwin, referee.token, 'broken.ris', BROKEN);
    assert.equal(refused.status, 400, refused.text.slice(0, 200));
    const bad = await makeTask(user.token, 'import-broken');
    await pick(tab, bad);
    await tab.evaluate(() => { window.__toasts.length = 0; });
    await chooseFile(tab, 'broken.ris', BROKEN);
    await waitFor(tab, () => window.__toasts.some(text => text.includes('导入失败')), 'the failure notice', { timeout: 30000 });
    await waitFor(tab, () => document.getElementById('importBusyOverlay').hidden, 'the overlay goes away', { timeout: 15000 });
    const shown = (await toasts(tab)).find(text => text.includes('导入失败'));
    assert.equal(shown, '导入失败：' + refused.data.detail);
    assert.equal((await recentJobs(bad, user.token))[0].status, 'failed');
    assert.equal((await must(`/api/tasks/${bad}/articles`, { token: user.token })).total, 0);
  });

  await check('cancelling only stops watching: the import goes on and is found again after a reload', async () => {
    const cancel = await makeTask(user.token, 'import-cancel');
    await pick(tab, cancel);
    await chooseFile(tab, 'middle.ris', risOf('middle', MIDDLE));
    await waitOverlay(tab, 'the import overlay');
    await firstJob(cancel, user.token);          // the server has the files: cancelling only stops watching
    await tab.locator('#importBusyCancel').click();
    await waitQuiet(tab, 'the overlay goes away', 15000);
    const notice = (await toasts(tab)).find(text => text.startsWith('已停止查看进度。导入在服务器上继续进行'));
    assert.ok(notice, JSON.stringify(await toasts(tab)));
    const [job] = await recentJobs(cancel, user.token);
    assert.equal(job.status, 'running', 'the import was not stopped on the server');
    await reload(tab, cancel);
    await waitOverlay(tab, 'the overlay is back after reloading');
    await waitQuiet(tab, 'the import finishes');
    assert.equal((await recentJobs(cancel, user.token))[0].status, 'done');
    assert.equal(await waitArticles(cancel, user.token, MIDDLE), MIDDLE);
  });

  await check('in English the same import speaks English', async () => {
    await chooseLanguage(tab, 'en');
    const english = await makeTask(user.token, 'import-english');
    await pick(tab, english);
    await tab.evaluate(() => { window.__toasts.length = 0; });
    await chooseFile(tab, 'english.ris', risOf('english', MIDDLE));
    const seen = await waitOverlay(tab, 'the import overlay');
    assert.ok((await progressSentences(tab)).includes(seen.message), JSON.stringify(seen));
    assert.equal(seen.title, 'Importing references');
    await waitQuiet(tab, 'the overlay goes away');
    const expected = await tab.evaluate(arg => T('导入完成：{0} 条，精确重复 {1} 条', arg.count, arg.extra),
      { count: MIDDLE, extra: 0 });
    /* As before this change, the notice comes when the progress figures have been read again
       (a moment after the overlay goes away): wait for it instead of reading the toasts at once. */
    await waitFor(tab, () => window.__toasts.length > 0, 'the completion notice', { timeout: 30000 });
    assert.ok((await toasts(tab)).includes(expected), JSON.stringify([expected, await toasts(tab)]));
    await shot(tab, 'import-background-4-english');
    await chooseLanguage(tab, 'zh-CN');
  });

  await check('deleting the task while the import runs is announced with one sentence, not as a failure', async () => {
    const doomed = await makeTask(user.token, 'import-deleted');
    await pick(tab, doomed);
    await tab.evaluate(() => { window.__toasts.length = 0; });
    await chooseFile(tab, 'doomed.ris', risOf('doomed', MIDDLE));
    await waitOverlay(tab, 'the import overlay');
    await firstJob(doomed, user.token);
    const deleted = await http(`/api/tasks/${doomed}`, { method: 'DELETE', token: user.token });
    assert.equal(deleted.status, 200, deleted.text.slice(0, 200));
    await waitQuiet(tab, 'the overlay goes away', 15000);
    await waitFor(tab, () => window.__toasts.includes('任务被删除时这次导入停了，没有导入任何文献。'),
      'the sentence of the deleted task', { timeout: 15000 });
    assert.ok(!(await toasts(tab)).some(text => text.includes('导入失败')), JSON.stringify(await toasts(tab)));
    await shot(tab, 'import-background-5-deleted');
    await pick(tab, live);
  });

  await check('refreshing the task list before the next status response still announces deletion once', async () => {
    const doomed = await makeTask(user.token, 'import-refresh');
    await pick(tab, doomed);
    await tab.evaluate(() => { window.__toasts.length = 0; });
    const match = url => url.pathname.startsWith('/api/tasks/' + doomed + '/import-jobs/');
    let release, waiting = false;
    const held = new Promise(resolve => { release = resolve; });
    /* Delay only the poll. The server receives the upload, deletion and list requests normally. */
    const delay = async route => {
      waiting = true;
      await held;
      await route.continue().catch(() => {});  // the selection may already have aborted the request
    };
    await tab.route(match, delay);
    try {
      await chooseFile(tab, 'refresh.ris', risOf('refresh', MIDDLE));
      await waitOverlay(tab, 'the import overlay');
      await until(async () => waiting, 'the first status request');
      assert.ok(['queued', 'running'].includes((await firstJob(doomed, user.token)).status));
      const deleted = await http('/api/tasks/' + doomed, { method: 'DELETE', token: user.token });
      assert.equal(deleted.status, 200, deleted.text.slice(0, 200));
      await tab.evaluate(async () => loadTasks());
      assert.notEqual(await tab.evaluate(() => S.task?.task_id), doomed);
    } finally {
      release();
      await tab.unroute(match, delay);
    }
    await waitQuiet(tab, 'the old overlay goes away', 15000);
    await waitFor(tab, () => window.__toasts.includes('任务被删除时这次导入停了，没有导入任何文献。'),
      'the interruption notice after the list refresh', { timeout: 15000 });
    await tab.evaluate(async () => loadTasks());
    const shown = await toasts(tab);
    assert.equal(shown.filter(text => text === '任务被删除时这次导入停了，没有导入任何文献。').length, 1);
    assert.ok(!shown.some(text => text.includes('导入失败') || text.includes('已停止查看进度')));
    await shot(tab, 'import-background-6-refreshed');
    await pick(tab, live);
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
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
