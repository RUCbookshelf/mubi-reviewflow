'use strict';
/*
 * Real-browser gate of the batch decision dialog of the reading workspace over real endpoints:
 *  - three reports ticked in the screening list are previewed and confirmed: exactly one batch
 *    request goes out, nothing is sent one by one, each row says it is saved;
 *  - closing the dialog does not reload the page, and the list, its status counts, the progress
 *    bar and the page's own table of decisions are up to date;
 *  - one of the three is taken back from the screening page and the list follows;
 *  - no script error on the way;
 *  - the same dialog on an English interface (one report, the same one request);
 *  - a decision that is made again with the same decision and the same reason keeps the criterion it
 *    was given (on the page and on the server); a decision that changes loses it.
 *
 * The account and the task are prepared through the API; everything under test goes through
 * the page.
 *
 * Run (build/tests/test_218_decision_batch_browser.py starts and stops an isolated server-mode
 * instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_DECISION_BATCH_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_DECISION_BATCH_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_decision_batch_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_DECISION_BATCH_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_DECISION_BATCH_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_DECISION_BATCH_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'decision-batch', 'artifacts');
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_DECISION_BATCH_URL and REVIEWFLOW_DECISION_BATCH_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const TITLES = ['Batch report one', 'Batch report two', 'Batch report three',
  'Batch report four', 'Batch report five', 'Batch report six'];
const RIS = TITLES.map((title, index) => [
  'TY  - JOUR', `ID  - BATCH${index + 1}`, `TI  - ${title}`, 'AU  - Open, Author',
  `DO  - 10.9999/decision-batch.${index + 1}`, 'PY  - 2024', 'ER  - ', ''].join('\n')).join('\n');
const CJK = /[\u3400-\u9fff]/;
const DIALOG = 'dialog.wf-source-dialog[open]';
const LIST = '#rf-reading-list-screen';
/* The first button of the dialog's own row is "preview", then "confirm" once the preview is ready.
 * The buttons after it are the batch undo button, "preview all matching reports" and "Close". */
const SAVE_BUTTON = 0;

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

/* A screening task with six reports; its source is active, so the reports wait in the queue. */
async function newScreeningTask(token) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'decision-batch-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'batch.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 20000;
  let keys = [];
  while (Date.now() < deadline) {
    const listing = await must(base + '/articles', { token });
    keys = (listing.articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= TITLES.length) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(keys.length, TITLES.length, 'the task must hold the six synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'batch.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  return { taskId: task.task_id, base };
}
async function decidedTitles(token, base) {
  const listing = await must(base + '/decisions', { token });
  return listing.decisions.map(row => row.title).sort();
}
/* Wait until the server holds exactly ``count`` decisions of the task; returns their titles. */
async function untilDecided(token, base, count) {
  const deadline = Date.now() + 20000;
  let titles;
  while (Date.now() < deadline) {
    titles = await decidedTitles(token, base);
    if (titles.length === count) return titles;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  throw new Error(`the server holds ${titles.length} decisions, not ${count}`);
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
/* What the screening page shows about the list and the counts (runs in the page). */
function shownOnPage() {
  const list = document.getElementById('rf-reading-list-screen');
  return {
    rows: [...list.querySelectorAll('.rf-reading-record')].map(node => [
      node.querySelector('.rf-reading-record-title').textContent, node.dataset.status]),
    options: [...list.querySelectorAll('select option')].map(option => option.textContent),
    caption: (document.getElementById('capScreen') || {}).textContent,
    bar: (document.getElementById('barScreen') || { style: {} }).style.width,
    scope: (document.querySelector('#appMain section[data-p="screen"] .wf-scope-progress') || {}).textContent,
    decided: Object.keys(S.decisions).sort(),
    marker: window.__batchMarker,
  };
}
async function open(browser, token, { language = null } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.posts = [];
  page.bodies = [];
  page.on('request', request => {
    if (request.method() !== 'POST') return;
    page.posts.push(new URL(request.url()).pathname);
    page.bodies.push(request.postData());
  });
  page.loads = 0;
  page.on('load', () => { page.loads += 1; });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks) && S.tasks.length > 0,
    'the session and task list are loaded');
  await page.waitForTimeout(800);
  /* A reload would throw this marker away. */
  await page.evaluate(() => { window.__batchMarker = 'kept'; });
  return page;
}
async function openList(page, task) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, task.taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id,
    task.taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
  await page.evaluate(() => go('screen'));
  await waitFor(page, () => {
    const node = document.querySelector('#appMain section.page[data-p="screen"]');
    return !!(node && node.classList.contains('on'));
  }, 'the screening page is shown');
  await waitFor(page, count => document.querySelectorAll('#rf-reading-list-screen .rf-reading-record').length === count,
    'the list shows the six reports', { arg: TITLES.length });
  await page.waitForTimeout(500);
}
async function openDialog(page) {
  await page.locator(LIST + ' .sd-list-toggle').click();
  await page.locator(LIST + ' .sd-list-items button').first().click();
  const dialog = page.locator(DIALOG);
  await dialog.waitFor({ state: 'visible', timeout: 6000 });
  return dialog;
}
/* Tick the reports at ``indexes`` (the first ``count`` when no indexes are given) or the reports whose
 * title is in ``titles``, decide "exclude" with a reason, preview, confirm. Returns what the dialog
 * said and what the page sent after the preview. */
async function tickPreviewConfirm(page, dialog, count, { indexes = null, titles = null } = {}) {
  /* Only the checkboxes of the dialog's rows, and only for reports that can be ticked: the dialog also
   * holds a "show the reports that already have a decision" switch at the top and keeps a disabled,
   * hidden box for each of those reports until the switch is on. */
  const boxes = dialog.locator(':scope > div > label > input[type="checkbox"]:not([disabled])');
  /* Element handles, not locators: every box of the dialog is disabled while the batch is sent,
   * so a locator that asks for boxes that are not disabled finds nothing from then on. */
  const picked = indexes || Array.from({ length: count }, (_, index) => index);
  const ticked = [];
  /* A row is a label that holds the box and the title; the switch at the top is a label of its own. */
  const wanted = titles ? titles.map(title => dialog.locator(':scope > div > label', { hasText: title })
    .locator('input[type="checkbox"]:not([disabled])').first().elementHandle())
    : picked.map(index => boxes.nth(index).elementHandle());
  for (const found of wanted) {
    const box = await found;
    ticked.push(box);
    await box.check();
  }
  await dialog.locator('select').selectOption('exclude');
  await dialog.locator('input.input').fill('Not relevant');
  const previewText = await dialog.locator('button.b-out').nth(SAVE_BUTTON).textContent();
  await dialog.locator('button.b-out').nth(SAVE_BUTTON).click();
  await waitFor(page, ([selector, before, at]) => {
    const button = document.querySelectorAll(selector + ' button.b-out')[at];
    return !!(button && !button.disabled && button.textContent !== before);
  }, 'the preview is ready', { arg: [DIALOG, previewText, SAVE_BUTTON] });
  const sent = page.posts.length;
  await dialog.locator('button.b-out').nth(SAVE_BUTTON).click();
  /* Only the rows ticked here count: the dialog also keeps a receipt for each report that already
   * has a decision, and the status line of the preview already names the number of reports. */
  const receiptsOfTicked = () => Promise.all(ticked.map(box => box.evaluate(
    input => (input.closest('label')?.nextElementSibling || {}).textContent || '')));
  const deadline = Date.now() + 25000;
  let receipts, status;
  while (Date.now() < deadline) {
    receipts = await receiptsOfTicked();
    status = await dialog.locator('p[role="status"]').textContent();
    if (receipts.every(text => text && !text.includes('→')) && /^(已保存|Saved) \d+ \/ \d+/.test(status)) break;
    await page.waitForTimeout(120);
  }
  /* ``keys``: which reports each request sent, read from the request bodies. */
  const keys = page.bodies.slice(sent).map(body => {
    let items = [];
    try { items = (JSON.parse(body || '{}').items || []); } catch (_) { /* not JSON: nothing to read */ }
    return items.map(item => item.body?.zotero_key).filter(Boolean);
  });
  return { receipts, status, posts: page.posts.slice(sent), keys };
}
const batches = (page, task) => page.posts.filter(url => url === `/api/tasks/${task.taskId}/decisions/batch`);
const singles = (page, task) => page.posts.filter(url => url === `/api/tasks/${task.taskId}/decisions`);

/* ---------- the checks ---------- */
async function main() {
  const browser = await chromium.launch();
  const account = await must('/api/auth/register', { method: 'POST', body: {
    username: 'batch-owner-' + hex(3), password: PASSWORD } });
  const token = account.token;
  const task = await newScreeningTask(token);
  const pages = [];

  try {
    let page;
    await check('three ticked reports go out as one batch request and each row says it is saved', async () => {
      page = await open(browser, token);
      pages.push(page);
      await openList(page, task);
      const before = await page.evaluate(shownOnPage);
      assert.deepEqual(before.rows.map(([title]) => title), TITLES, 'the list shows the reports in the order they were imported');
      assert.ok(before.rows.every(([, status]) => status === 'pending'), JSON.stringify(before.rows));
      const dialog = await openDialog(page);
      assert.equal(await dialog.locator('h3').textContent(), '批量筛选判定');
      const outcome = await tickPreviewConfirm(page, dialog, 3);
      note('after confirming', outcome);
      assert.deepEqual(outcome.receipts, ['已保存', '已保存', '已保存']);
      assert.equal(outcome.status, '已保存 3 / 3 条判定。');
      assert.equal(singles(page, task).length, 0, 'nothing is sent one by one');
      assert.equal(batches(page, task).length, 1, 'exactly one batch request');
      assert.deepEqual(page.pageErrors, []);
      await shot(page, 'decision-batch-1-saved');
    });
    await check('closing the dialog reloads nothing and the list and the counts are up to date', async () => {
      const dialog = page.locator(DIALOG);
      const closeButton = dialog.locator('button.b-out').last();
      await closeButton.click();
      const closedAt = Date.now();
      /* Closing takes the "open" mark off the dialog at once; the page applies what the dialog
       * saved, and fetches the new counts, in the steps after that. Wait for the list to show
       * the saved decisions and keep how long that took. */
      await waitFor(page, ([selector, savedTitles]) => {
        if (document.querySelector(selector)) return false;
        const rows = [...document.querySelectorAll('#rf-reading-list-screen .rf-reading-record')];
        const statuses = rows.map(node => (savedTitles.includes(
          node.querySelector('.rf-reading-record-title').textContent) ? 'exclude' : 'pending'));
        const counted = [...document.querySelectorAll('#rf-reading-list-screen select option')]
          .some(option => /^排除 · 3$/.test(option.textContent));
        return rows.length === 6 && statuses.every((status, at) => rows[at].dataset.status === status) &&
          counted && (document.getElementById('capScreen') || {}).textContent === '初筛进度 3 / 6 · 纳入 0' &&
          Object.keys(S.decisions).length === 3;
      }, 'the list and the counts show the saved decisions once the dialog is closed',
        { arg: [DIALOG, TITLES.slice(0, 3)] });
      const shownAfterMs = Date.now() - closedAt;
      const after = await page.evaluate(shownOnPage);
      note('after closing', { ...after, msUntilTheListShowedTheSavedDecisions: shownAfterMs });
      assert.equal(after.marker, 'kept', 'the page was reloaded');
      assert.equal(page.loads, 1, 'the page was loaded again: ' + page.loads);
      assert.deepEqual(after.rows.map(([title, status]) => status),
        ['exclude', 'exclude', 'exclude', 'pending', 'pending', 'pending'], JSON.stringify(after.rows));
      assert.ok(after.options.some(text => /^排除 · 3$/.test(text)), JSON.stringify(after.options));
      assert.equal(after.caption, '初筛进度 3 / 6 · 纳入 0');
      /* The page writes "50.0%"; the browser hands it back as "50%". */
      assert.equal(parseFloat(after.bar), 50, 'the progress bar shows three of six: ' + after.bar);
      const saved = await decidedTitles(token, task.base);
      assert.deepEqual(saved, TITLES.slice(0, 3).sort(), 'the server holds the three decisions');
      assert.equal(after.decided.length, 3, 'the page holds the three decisions: ' + JSON.stringify(after.decided));
      await shot(page, 'decision-batch-2-closed');
    });
    await check('one of them is taken back from the screening page and the list follows', async () => {
      await waitFor(page, () => !!document.querySelector('button[data-undo-stage="screen"]:not([disabled])'),
        'the undo button of the screening page is ready');
      const sent = page.posts.length;
      await page.locator('button[data-undo-stage="screen"]:not([disabled])').first().click();
      const left = await untilDecided(token, task.base, 2);
      note('after taking one back', { left, posts: page.posts.slice(sent) });
      assert.deepEqual(left, TITLES.slice(0, 2).sort(), 'the last one saved is the one taken back');
      await waitFor(page, titles => {
        const rows = [...document.querySelectorAll('#rf-reading-list-screen .rf-reading-record')]
          .filter(node => node.dataset.status === 'exclude')
          .map(node => node.querySelector('.rf-reading-record-title').textContent).sort();
        const caption = (document.getElementById('capScreen') || {}).textContent;
        return JSON.stringify(rows) === JSON.stringify(titles) && caption === '初筛进度 2 / 6 · 纳入 0' &&
          Object.keys(S.decisions).length === 2;
      }, 'the list and the counts follow', { arg: left });
      const after = await page.evaluate(shownOnPage);
      note('after taking one back, on the page', after);
      assert.equal(after.marker, 'kept', 'the page was reloaded');
      await shot(page, 'decision-batch-3-one-taken-back');
    });
    await check('no script error on the way', async () => {
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });
    let english;
    await check('the same dialog on an English interface sends one batch request for one report', async () => {
      english = await open(browser, token, { language: 'en' });
      pages.push(english);
      await openList(english, task);
      const dialog = await openDialog(english);
      const heading = await dialog.locator('h3').textContent();
      assert.equal(heading, 'Batch screening decisions');
      const text = await dialog.evaluate(node => node.textContent);
      note('English dialog', { heading, buttons: await dialog.locator('button.b-out').allTextContents(),
        chinese: (text.match(new RegExp(CJK.source, 'g')) || []).join('') });
      await shot(english, 'decision-batch-4-english');
      const outcome = await tickPreviewConfirm(english, dialog, 1);
      note('English, after confirming', outcome);
      assert.equal(outcome.status, 'Saved 1 / 1 decisions.');
      assert.equal(outcome.receipts[0], 'Saved');
      assert.equal(singles(english, task).length, 0);
      assert.equal(batches(english, task).length, 1, JSON.stringify(outcome.posts));
      await untilDecided(token, task.base, 3);
      const closeButton = dialog.locator('button.b-out').last();
      await closeButton.click();
      await waitFor(english, selector => !document.querySelector(selector), 'the English dialog is gone', { arg: DIALOG });
      await waitFor(english, () => Object.keys(S.decisions).length === 3, 'the English page holds the three decisions');
      assert.equal(await english.evaluate(() => window.__batchMarker), 'kept', 'the English page was reloaded');
      await shot(english, 'decision-batch-5-english-closed');
    });
    await check('the English page has no script error either', async () => {
      assert.deepEqual(pages[1].pageErrors, [], pages[1].pageErrors.join('\n'));
    });
    await check('a decision made again with the same decision and reason keeps its criterion; another decision loses it', async () => {
      /* Through the API: a protocol with one exclusion criterion; the fourth report is excluded with a
       * reference to it, the fifth is included with a reference to it. */
      const protocol = (await must(task.base + '/protocol', { method: 'POST', token, body: {
        title: 'Protocol of the batch', pico: [{ key: 'population', value: 'adults' }],
        exclusion_criteria: ['Not about adults'] } })).protocol;
      const criterion = { version_id: protocol.version_id,
        clause_id: protocol.criteria_clauses.exclusion[0].id };
      const listing = await must(task.base + '/articles', { token });
      const keyOf = Object.fromEntries((listing.articles || []).map(item => [item.title, item.zotero_key]));
      const same = keyOf[TITLES[3]], changed = keyOf[TITLES[4]];
      await must(task.base + '/decisions', { method: 'POST', token, body: {
        zotero_key: same, decision: 'exclude', reason: 'Not relevant', criterion } });
      await must(task.base + '/decisions', { method: 'POST', token, body: {
        zotero_key: changed, decision: 'include', reason: '', criterion } });
      const again = await open(browser, token);
      pages.push(again);
      await openList(again, task);
      const criterionOnThePage = key => again.evaluate(key => JSON.stringify(S.decisions[key]?.criterion ?? null), key);
      const before = JSON.parse(await criterionOnThePage(same));
      assert.equal(before?.clause_id, criterion.clause_id, 'the page holds the criterion of the fourth report: ' + JSON.stringify(before));
      const dialog = await openDialog(again);
      /* The lines of the reports that already have a decision are shown only after the switch at the top. */
      await dialog.locator(':scope > label > input[type="checkbox"]').check();
      /* Ticked by title: the fourth and the fifth report, whatever place the list gives them. */
      const outcome = await tickPreviewConfirm(again, dialog, 2, { titles: [TITLES[3], TITLES[4]] });
      note('made again, after confirming', outcome);
      assert.deepEqual(outcome.receipts, ['已保存', '已保存']);
      assert.equal(singles(again, task).length, 0, 'nothing is sent one by one');
      assert.equal(batches(again, task).length, 1, 'exactly one batch request');
      await dialog.locator('button.b-out').last().click();
      await waitFor(again, selector => !document.querySelector(selector), 'the dialog is gone', { arg: DIALOG });
      // The open attribute disappears before the close event applies the batch.
      // Wait for the actual change, then independently verify both criteria.
      await waitFor(again, key => S.decisions[key]?.decision === 'exclude',
        'the page applies the changed decision after closing', { arg: changed });
      const onThePage = await again.evaluate(([a, b]) => ({ same: S.decisions[a], changed: S.decisions[b] }),
        [same, changed]);
      note('the two decisions on the page after the dialog was closed', onThePage);
      /* The server first: if it is wrong there, the page can only be wrong too. */
      const rows = await must(task.base + '/decisions', { token });
      const byKey = Object.fromEntries(rows.decisions.map(row => [row.zotero_key, row]));
      note('the two decisions on the server', { same: byKey[same], changed: byKey[changed] });
      assert.equal(byKey[same].criterion?.clause_id, criterion.clause_id, 'the server keeps the criterion');
      assert.equal(byKey[changed].criterion, undefined, 'the server drops the criterion of the decision that changed');
      const kept = JSON.parse(await criterionOnThePage(same));
      assert.equal(kept?.clause_id, criterion.clause_id,
        'the same decision and the same reason: the criterion stays on the page: ' + JSON.stringify(kept));
      assert.equal(await criterionOnThePage(changed), 'null', 'another decision: the criterion is gone from the page');
      /* What the criteria panel picks when this report is decided again from the screening card. */
      const picked = await again.evaluate(key => JSON.stringify(window.RFCriteriaPanel.reference(
        'screen', key, 'exclude', 'Not relevant', S.decisions[key])), same);
      assert.deepEqual(JSON.parse(picked), criterion, 'the panel finds the criterion again without a reload');
      assert.deepEqual(again.pageErrors, [], again.pageErrors.join('\n'));
      await shot(again, 'decision-batch-6-criterion-kept');
    });
  } finally {
    for (const opened of pages) await opened.context().close().catch(() => {});
    await browser.close();
  }
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, results }));
  if (results.some(result => result.ok === false)) process.exit(1);
}

main().catch(error => {
  console.error(String((error && error.stack) || error));
  const failed = results.filter(result => result.ok === false).length;
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, failed,
    results: [...results, { name: 'the run itself', ok: false, message: String(error) }] }));
  process.exit(1);
});
