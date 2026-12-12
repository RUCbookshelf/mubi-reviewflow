'use strict';
/*
 * Real-browser gate: a page cursor the server no longer accepts makes the list ask again from the
 * first page and say that the results were updated, instead of showing a failed query.
 * The request layer of the page names the server's code ``errorCode``; both handlers used to look at
 * ``code`` only, so the fallback never ran (real browser, 2026-12-12) and the list went blank with
 * "the results could not be loaded".
 *  - the screening list of the reading workspace, on its third page: the next page is refused with
 *    409 ``screening.cursor_expired``; the list must ask once more without a cursor, show the first
 *    page again and say the results were updated;
 *  - the full-text worklist of the home page (another handler, the same line): the same;
 *  - no script error on the way.
 *
 * The account, the task and the decisions are prepared through the API; the refusal of the cursor is
 * injected into the page's traffic with the body the server sends; everything under test goes
 * through the page.
 *
 * Run (build/tests/test_218_cursor_expired_browser.py starts and stops an isolated server-mode
 * instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_CURSOR_REFETCH_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_CURSOR_REFETCH_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_cursor_expired_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_CURSOR_REFETCH_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_CURSOR_REFETCH_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_CURSOR_REFETCH_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'cursor-refetch', 'artifacts');
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_CURSOR_REFETCH_URL and REVIEWFLOW_CURSOR_REFETCH_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

/* Reports of the task (sixty to a page) and how many of them are included at screening, so that the
 * full-text worklist has more than one page. */
const COUNT = 200;
const INCLUDED = 150;
const KEYS = Array.from({ length: COUNT }, (_, index) => `CURSOR${index + 1}`);
const RIS = KEYS.map((key, index) => [
  'TY  - JOUR', `ID  - ${key}`, `TI  - Study number ${index + 1} about aspirin and knee replacement`,
  'AU  - Open, Author', `DO  - 10.9999/cursor.${index + 1}`, 'PY  - 2022', 'ER  - ', ''].join('\n')).join('\n');
/* What the server answers to a cursor it no longer accepts. */
const EXPIRED = { status: 409, contentType: 'application/json',
  body: JSON.stringify({ detail: { error_code: 'screening.cursor_expired',
    message: 'Cursor expired or invalid; restart the query.' } }) };
const SCREENING_LIST = '#rf-reading-list-screen';
const WORKLIST = '#rf-fulltext-worklist';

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

/* A personal task with the reports, its source active; the first ``INCLUDED`` reports are included
 * at screening. */
async function newTask(token) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'cursor-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'cursor.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 30000;
  let keys = [];
  while (Date.now() < deadline) {
    const listing = await must(base + '/articles', { token });
    keys = (listing.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= COUNT) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(keys.length, COUNT, 'the task must hold the synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'cursor.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  for (const key of keys.slice(0, INCLUDED)) {
    await must(base + '/decisions', { method: 'POST', token, body: { zotero_key: key, decision: 'include' } });
  }
  return { taskId: task.task_id, base, keys };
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
  await page.screenshot({ path: path.join(ARTIFACTS, name + '.png') });
  console.log('shot', name);
}
/* Watch one paged endpoint of the page: every call is recorded (with or without a cursor); the call
 * marked beforehand that carries a cursor gets the server's "cursor expired" answer instead. */
function watch(page, pattern) {
  const log = { calls: [], expireNext: false };
  page.route(pattern, async route => {
    const body = route.request().postDataJSON() || {};
    if (log.expireNext && body.cursor) {
      log.expireNext = false;
      log.calls.push({ expired: true, cursor: true });
      await route.fulfill(EXPIRED);
      return;
    }
    log.calls.push({ expired: false, cursor: !!body.cursor });
    await route.continue();
  });
  return log;
}
async function open(browser, token) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.loads = 0;
  page.on('load', () => { page.loads += 1; });
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks) && S.tasks.length > 0,
    'the session and task list are loaded');
  await page.waitForTimeout(800);
  return page;
}
async function pick(page, task) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, task.taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id,
    task.taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
}
/* What the screening list shows (runs in the page). */
function listState() {
  const dock = document.getElementById('rf-reading-list-screen');
  return {
    page: dock.querySelector('.rf-reading-pager span')?.textContent || '',
    notice: dock.querySelector('.rf-reading-feedback')?.textContent || '',
    rows: dock.querySelectorAll('.rf-reading-record').length,
    pagerShown: !dock.querySelector('.rf-reading-pager')?.hidden,
  };
}
async function openScreeningList(page) {
  await page.evaluate(() => go('screen'));
  await waitFor(page, () => {
    const node = document.querySelector('#appMain section.page[data-p="screen"]');
    return !!(node && node.classList.contains('on'));
  }, 'the screening page is shown');
  const shown = await page.evaluate(() => {
    const dock = document.getElementById('rf-reading-list-screen');
    return !!dock && dock.getClientRects().length > 0;
  });
  if (!shown) {
    await page.evaluate(() => (document.getElementById('screenQueueToggle')
      || document.querySelector('[aria-controls="rf-reading-list-screen"]')).click());
  }
  await page.evaluate(() => {
    const input = document.querySelector('#rf-reading-list-screen input[type="search"]');
    input.value = 'study';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await waitFor(page, () => {
    const dock = document.getElementById('rf-reading-list-screen');
    return dock.querySelectorAll('.rf-reading-record').length > 0 && !dock.querySelector('.rf-reading-pager')?.hidden;
  }, 'the screening list shows pages of reports');
  await page.waitForTimeout(600);
}
const clickListNext = async page => {
  await page.evaluate(() => document.getElementById('rf-reading-list-screen')
    .querySelector('.rf-reading-pager').lastElementChild.click());
  await page.waitForTimeout(1200);
};
/* What the full-text worklist shows (runs in the page). */
function worklistState() {
  const dialog = document.getElementById('rf-fulltext-worklist');
  return {
    open: !!dialog && dialog.open,
    status: dialog.querySelector('p[role="status"]')?.textContent || '',
    rows: dialog.querySelectorAll('.rf-fulltext-worklist-results > li').length,
    pagerShown: !dialog.querySelector('.rf-worklist-pager')?.hidden,
  };
}
const clickWorklistNext = async page => {
  await page.evaluate(() => document.getElementById('rf-fulltext-worklist')
    .querySelector('.rf-worklist-pager').lastElementChild.click());
  await page.waitForTimeout(1200);
};

/* ---------- the checks ---------- */
async function main() {
  const browser = await chromium.launch();
  const account = await must('/api/auth/register', { method: 'POST', body: {
    username: 'cursor-owner-' + hex(3), password: PASSWORD } });
  const token = account.token;
  const task = await newTask(token);
  const pages = [];

  try {
    let page;
    let screening;
    await check('an expired page cursor makes the screening list ask again from the first page and say so', async () => {
      page = await open(browser, token);
      pages.push(page);
      screening = watch(page, '**/work-queue/screen/filter');
      await pick(page, task);
      await openScreeningList(page);
      await clickListNext(page);
      await clickListNext(page);
      let state = await page.evaluate(listState);
      note('screening list, third page', state);
      assert.equal(state.page, '3 / 4', JSON.stringify(state));
      assert.equal(state.rows, 60, JSON.stringify(state));
      const before = screening.calls.length;
      screening.expireNext = true;
      await clickListNext(page);
      const updated = await page.evaluate(() => T('workspace.results_updated'));
      await waitFor(page, text => document.querySelector('#rf-reading-list-screen .rf-reading-feedback')?.textContent === text,
        'the list says the results were updated', { arg: updated });
      state = await page.evaluate(listState);
      const calls = screening.calls.slice(before);
      note('screening list, after the refusal', { state, calls });
      assert.deepEqual(calls, [{ expired: true, cursor: true }, { expired: false, cursor: false }],
        'the list must ask once more, without the cursor');
      assert.equal(state.rows, 60, 'the first page is shown again: ' + JSON.stringify(state));
      assert.equal(state.page, '1 / 4', JSON.stringify(state));
      assert.equal(state.notice, updated, JSON.stringify(state));
      assert.equal(state.pagerShown, true, JSON.stringify(state));
      await shot(page, 'cursor-refetch-1-screening-list');
    });
    await check('the same for the full-text worklist of the home page', async () => {
      const worklist = watch(page, '**/fulltext-worklist/query');
      await page.evaluate(() => go('home'));
      await waitFor(page, () => {
        const label = T('workspace.open_worklist') + ' · ' + T('workspace.fulltext_retrieval');
        return !!document.querySelector(`#rf-workspace-progress button[aria-label="${label}"]`);
      }, 'the home page offers to open the full-text worklist');
      const before = worklist.calls.length;
      await page.evaluate(() => {
        const label = T('workspace.open_worklist') + ' · ' + T('workspace.fulltext_retrieval');
        document.querySelector(`#rf-workspace-progress button[aria-label="${label}"]`).click();
      });
      await waitFor(page, () => {
        const dialog = document.getElementById('rf-fulltext-worklist');
        return !!dialog && dialog.open && dialog.querySelectorAll('.rf-fulltext-worklist-results > li').length > 0
          && !dialog.querySelector('.rf-worklist-pager')?.hidden;
      }, 'the worklist shows pages of reports');
      await page.waitForTimeout(600);
      let state = await page.evaluate(worklistState);
      note('worklist, first page', { state, calls: worklist.calls.slice(before) });
      assert.equal(state.rows, 60, JSON.stringify(state));
      const from = worklist.calls.length;
      worklist.expireNext = true;
      await clickWorklistNext(page);
      const updated = await page.evaluate(() => T('workspace.results_updated'));
      await waitFor(page, text => (document.querySelector('#rf-fulltext-worklist p[role="status"]')?.textContent || '')
        .endsWith(text), 'the worklist says the results were updated', { arg: updated });
      state = await page.evaluate(worklistState);
      const calls = worklist.calls.slice(from);
      note('worklist, after the refusal', { state, calls });
      assert.deepEqual(calls, [{ expired: true, cursor: true }, { expired: false, cursor: false }],
        'the worklist must ask once more, without the cursor');
      assert.equal(state.rows, 60, 'the first page is shown again: ' + JSON.stringify(state));
      assert.equal(state.pagerShown, true, JSON.stringify(state));
      assert.equal(await page.evaluate(() => document.getElementById('rf-fulltext-worklist').open), true);
      await shot(page, 'cursor-refetch-2-fulltext-worklist');
    });
    await check('no script error on the way', async () => {
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
      assert.equal(page.loads, 1, 'the page was loaded again: ' + page.loads);
    });
  } finally {
    console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length, results }));
    for (const opened of pages) await opened.context().close();
    await browser.close();
  }
}

main().then(() => {
  if (results.some(item => item.ok === false)) process.exit(1);
}).catch(error => {
  console.error(error);
  process.exit(1);
});
