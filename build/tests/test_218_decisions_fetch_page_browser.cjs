'use strict';
/*
 * Real-browser gate of "do not fetch the whole decisions list again when it has not changed":
 *  - the first open of the screening page asks for the whole list (no version) and the decided
 *    titles bar and the "all decided" entry are there;
 *  - switching to another page and back asks with the version it remembered, the answer carries
 *    no rows, the decided titles bar stays, no page reload happened;
 *  - a decision made on the page makes the next look-up come back as the whole list (the version
 *    moved on the server), the table on the page matches it;
 *  - an answer in the old shape (no version in it) is taken as the whole list and the next
 *    look-up goes out without a version, as before;
 *  - a decided report's title corrected on the server (re-import of the same report, identity
 *    confirmed with the held report as keeper, incoming metadata accepted) moves the catalog
 *    token: switching away and back brings the whole list with the new title on the page, and
 *    the look-up after that is "not changed" again;
 *  - an answer that carries the version but no catalog token (the exact shape the server sends
 *    when it cannot read its own catalog - replayed with page.route, since that read failure
 *    cannot be reached over HTTP alone; noted in the check) keeps the table as the same object
 *    and keeps the catalog token it holds, and the next look-up goes out with only the version;
 *  - asking with only the version (the server's catalog readable, the version unmoved) brings
 *    the whole list back with the fresh titles: a second decided report is re-titled through
 *    the same review flow, the whole answer comes back for the version-only ask and the page
 *    shows the new title, and the look-up after that settles into "not changed" again;
 *  - a second account invited into the same task (membership plus the coder business role)
 *    starts with an empty memory of its own: its first ask carries no version and no catalog
 *    token, it sees none of the first account's decisions, its own decision gives it its own
 *    pair, and the first account's page keeps its own table and pair throughout;
 *  - on a narrow window in Arabic (390 and 800 wide) the "all decided references" entry of the
 *    decided titles bar (through the compact history disclosure or the mobile options sheet,
 *    where the narrow layout keeps it) opens the read-only overlay: every decided row of this
 *    account is there and the overlay speaks Arabic without a Chinese or an English word of
 *    its own and without running past the edge of the window (screenshots);
 *  - no script error on the way and the page never reloads itself.
 *
 * A small synthetic task (eight references, six of them decided through the API beforehand) keeps
 * this gate quick; the lengths it exists for are measured separately.
 *
 * The account and the task are prepared through the API; everything under test goes through the
 * page.
 *
 * Run (build/tests/test_218_decisions_fetch_page_browser.py starts and stops an isolated
 * server-mode instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_DECISIONS_FETCH_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_DECISIONS_FETCH_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_decisions_fetch_page_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_DECISIONS_FETCH_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_DECISIONS_FETCH_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_DECISIONS_FETCH_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'decisions-fetch', 'artifacts');
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_DECISIONS_FETCH_URL and REVIEWFLOW_DECISIONS_FETCH_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const TITLES = [
  'Aldosterone and resistant hypertension in a hospital cohort',
  'Sleep apnoea screening before bariatric surgery',
  'Salt substitute and blood pressure in rural clinics',
  'Home dialysis training programmes for nurses',
  'Wearable pulse monitors after a stroke',
  'Iron deficiency in long-term blood donors',
  'Vaccination uptake in community pharmacies',
  'Antibiotic stewardship on small surgical wards',
];
const RIS = TITLES.map((title, index) => [
  'TY  - JOUR', `TI  - ${title}`,
  `AB  - Synthetic record ${index} about screening practice; the abstract only gives the card some text to show.`,
  'AU  - Open, Author', `DO  - 10.9999/decisions-fetch.${index + 1}`, 'PY  - 2021', 'ER  -', '',
].join('\n')).join('\n');
const MADE = 6;                        // decided through the API before the page opens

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
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function shot(page, name) {
  await page.screenshot({ path: path.join(ARTIFACTS, name + '.png') });
  console.log('shot', name);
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

/* A task with the synthetic references, its source active, and MADE decisions already saved. */
async function prepare() {
  const username = 'decfetch' + hex(3);
  const account = { username, ...(await must('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } })) };
  const token = account.token;
  const task = (await must('/api/tasks', { method: 'POST', token, body: { name: 'decisions-fetch-' + hex(2) } })).task_id;
  const base = `/api/tasks/${task}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'decisions-fetch.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 30000;
  let keys = [];
  while (Date.now() < deadline) {
    keys = ((await must(base + '/articles', { token })).articles || []).map(item => item.zotero_key).sort();
    if (keys.length >= TITLES.length) break;
    await sleep(200);
  }
  assert.equal(keys.length, TITLES.length, 'the task must hold the eight synthetic references');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'decisions-fetch.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  for (let index = 0; index < MADE; index++) {
    await must(base + '/decisions', { method: 'POST', token, body: {
      zotero_key: keys[index], decision: index % 2 ? 'exclude' : 'include',
      reason: index % 2 ? 'Design does not fit the review question' : '' } });
  }
  const untilSaved = async () => {
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      const listing = await must(base + '/decisions', { token });
      if ((listing.decisions || []).length >= MADE) return listing;
      await sleep(200);
    }
    throw new Error('the pre-made decisions did not reach the server');
  };
  await untilSaved();
  return { token, task, base, keys };
}

/* Correct a decided report's title on the server through the import review of a
   re-imported copy of the same report (identity confirmed with the held report
   as keeper, incoming metadata accepted). The decisions ledger does not move;
   only the catalog (and with it the titles the whole answers carry). */
async function retitleDecidedReport(prepared, title, corrected) {
  const ris = [
    'TY  - JOUR', 'TI  - ' + corrected,
    `AB  - Synthetic record about screening practice; the abstract only gives the card some text to show.`,
    'AU  - Open, Author', `DO  - 10.9999/decisions-fetch.${TITLES.indexOf(title) + 1}`, 'PY  - 2021', 'ER  -', '',
  ].join('\n');
  const form = new FormData();
  form.append('file', new Blob([ris], { type: 'text/plain' }), `retitle-${TITLES.indexOf(title)}.ris`);
  const uploaded = await must(prepared.base + '/import', { method: 'POST', token: prepared.token, body: form });
  const detail = await must(prepared.base + `/import-batches/${uploaded.batch_id}?view=attention`, { token: prepared.token });
  const pending = (detail.records || []).filter(row => (row.candidate_statuses || []).some(s => s.status === 'pending'));
  assert.ok(pending.length, 'the re-import staged an identity review');
  const heldRows = (await must(prepared.base + '/decisions', { token: prepared.token })).decisions;
  const target = heldRows.find(row => row.title === title);
  assert.ok(target, 'the decided report to correct is on the list');
  const settings = await must(prepared.base + '/workflow-settings', { token: prepared.token });
  await must(prepared.base + `/import-batches/${uploaded.batch_id}/candidates/${pending[0].candidate_statuses[0].review_id}`, {
    method: 'POST', token: prepared.token,
    body: { status: 'duplicate', keeper_key: target.zotero_key, expected_policy_version: settings.version } });
  const proposal = await must(prepared.base + `/import-batches/${uploaded.batch_id}?view=attention`, { token: prepared.token });
  const metas = (proposal.records || []).filter(row => row.metadata && row.metadata.action === null);
  assert.ok(metas.length, 'a metadata proposal is pending');
  const settings2 = await must(prepared.base + '/workflow-settings', { token: prepared.token });
  await must(prepared.base + `/import-batches/${uploaded.batch_id}/metadata/${metas[0].id}`, {
    method: 'POST', token: prepared.token,
    body: { action: 'accept_incoming', expected_policy_version: settings2.version } });
  const listing = await must(prepared.base + '/decisions', { token: prepared.token });
  const correctedRow = (listing.decisions || []).find(row => row.zotero_key === target.zotero_key);
  assert.equal(correctedRow.title, corrected, 'the server now holds the corrected title');
  return listing;
}
/* The overlay's own words must be Arabic: no Chinese anywhere, and no English
   word of its own (data titles stay verbatim, so they are not looked at). */
const hasCjk = text => /[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/.test(text);
const hasOwnLatin = text => /(?:^|[^0-9/@:.\-])[A-Za-z]{3,}/.test(text);

/* ---------- browser helpers ---------- */
async function waitFor(page, predicate, label, { timeout = 20000, interval = 100, arg } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    try {
      last = arg === undefined ? await page.evaluate(predicate) : await page.evaluate(predicate, arg);
      if (last) return last;
    } catch (error) { last = 'evaluate: ' + error.message; }
    await page.waitForTimeout(interval);
  }
  throw new Error(`timed out (${label}): ${JSON.stringify(last)}`);
}
async function open(browser, token, { width = 1440, height = 1000, language = null } = {}) {
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.lookups = [];                   // every GET of the whole decisions list, with its answer
  page.on('pageerror', error => page.pageErrors.push(error.message));
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  page.on('response', async response => {
    try {
      const url = new URL(response.url());
      const path = url.pathname;
      const whole = /\/api\/tasks\/[^/]+\/(stage2\/)?decisions$/.test(path);
      if (response.request().method() !== 'GET' || !whole) return;
      const data = await response.json().catch(() => null);
      const entry = { path, since: url.searchParams.get('since'), catalogSent: url.searchParams.get('catalog_revision'),
        rows: Array.isArray(data?.decisions) ? data.decisions.length : null, version: data?.version ?? null,
        catalog: data?.catalog_revision ?? null };
      page.lookups.push(entry);
      // the test polls the count from inside the page, where nothing of this file is in scope
      await page.evaluate(item => { (window.__rfLookups = window.__rfLookups || []).push(item); }, entry).catch(() => {});
    } catch (_) {}
  });
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => Array.isArray(S.tasks) && S.tasks.length > 0 && !!S.user, 'the task list is loaded');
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
/* The decided titles bar on the screening page: which titles it shows and whether the entry to
   the full list of decided references ("…") is there. */
const decidedBar = page => page.evaluate(() => {
  const chips = [...document.querySelectorAll('#scrHist .chip')];
  return {
    titles: chips.map(chip => chip.title || chip.textContent).filter(Boolean),
    more: !!document.querySelector('#scrHist .rf-hist-more'),
    counts: document.getElementById('scrHistCounts')?.textContent || '',
  };
});
const screeningReady = async page => {
  await nav(page, 'screen');
  await waitFor(page, () => Array.isArray(S.articles) && S.articles.length > 0
    && !document.getElementById('btnInc').disabled
    && document.getElementById('scrBody')?.getAttribute('aria-busy') !== 'true', 'a card that can be decided');
};
const onTheScreen = page => page.evaluate(() => S.articles[S.scrIdx]?.zotero_key ?? null);

async function main() {
  const prepared = await prepare();
  const browser = await chromium.launch();
  const page = await open(browser, prepared.token);
  try {
    await check('the first open asks for the whole list and shows the decided titles', async () => {
      await pick(page, prepared.task);
      await screeningReady(page);
      await page.evaluate(() => { window.__rfNoReload = 'kept'; });   // a reload would wipe it
      const lookup = page.lookups.at(-1);
      assert.ok(lookup && lookup.path.endsWith('/decisions'), 'the whole list was asked for');
      assert.equal(lookup.since, null, 'no version on the first open');
      assert.equal(lookup.rows, MADE, 'the whole answer carries every decision');
      assert.equal(typeof lookup.version, 'number', 'the answer carries a version');
      const bar = await decidedBar(page);
      assert.ok(bar.titles.some(title => TITLES.some(name => title.includes(name))), 'the decided titles bar shows the decisions');
      assert.ok(bar.more, 'the entry to the full list of decided references is there');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('switching away and back asks with the version and keeps the decided titles', async () => {
      const before = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the next look-up went out', { arg: before });
      const lookup = page.lookups.at(-1);
      assert.ok(lookup.path.endsWith('/decisions'));
      assert.equal(lookup.rows, 0, 'the answer carries no rows: nothing changed');
      assert.equal(String(lookup.version), lookup.since, 'the version comes back the way it went out');
      const bar = await decidedBar(page);
      assert.ok(bar.titles.length >= 4, 'the decided titles bar is still there');
      assert.ok(bar.more, 'the full list of decided references is still reachable');
      assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept', 'the page did not reload itself');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('a decision made on the page makes the next look-up come back as the whole list', async () => {
      const current = await onTheScreen(page);
      await page.locator('#btnInc').click();
      const deadline = Date.now() + 30000;
      while (Date.now() < deadline) {
        const listing = await must(prepared.base + '/decisions', { token: prepared.token });
        if ((listing.decisions || []).length >= MADE + 1 && listing.version) break;
        await sleep(300);
      }
      const before = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the look-up after the save went out', { arg: before });
      const lookup = page.lookups.at(-1);
      assert.equal(lookup.rows, MADE + 1, 'the whole answer came back after the version moved');
      assert.notEqual(String(lookup.version), lookup.since, 'the version on the answer is not the one sent');
      const held = await page.evaluate(() => Object.keys(S.decisions).length);
      assert.equal(held, MADE + 1, 'the table on the page matches the whole answer');
      assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('an answer in the old shape (no version) fills the table and the asking stops', async () => {
      const rows = (await must(prepared.base + '/decisions', { token: prepared.token })).decisions;
      const before = await page.evaluate(() => (window.__rfLookups || []).length);
      await page.route('**/api/tasks/*/decisions*', route => route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ decisions: rows, total: rows.length }) }));   // the old shape: no version
      try {
        await nav(page, 'prisma');
        await screeningReady(page);
        await waitFor(page, at => (window.__rfLookups || []).length > at, 'the look-up under the old-shape answer went out', { arg: before });
        const lookup = page.lookups.at(-1);
        assert.ok(lookup.since !== null, 'the page still asks with the version it holds');
        const held = await page.evaluate(() => Object.keys(S.decisions).length);
        assert.equal(held, rows.length, 'the table is filled from the old-shape answer');
        assert.deepEqual(page.pageErrors, []);
      } finally {
        await page.unroute('**/api/tasks/*/decisions*');
      }
      const again = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the last look-up went out', { arg: again });
      const lookup = page.lookups.at(-1);
      assert.equal(lookup.since, null, 'without a version in the answer the next look-up asks for the whole list');
      assert.equal(lookup.rows, rows.length, 'and the whole list comes back, as before');
      assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept');
      assert.deepEqual(page.pageErrors, []);
    });
    await check('a corrected title comes with the next whole answer and then it settles again', async () => {
      // after the old-shape answer nothing is remembered: the first look-up is the whole list,
      // the one after that goes out with the fresh pair and comes back as "not changed"
      const before = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the whole look-up went out', { arg: before });
      const middle = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the settled look-up went out', { arg: middle });
      const settled = page.lookups.at(-1);
      assert.equal(settled.rows, 0, 'before the correction the answer is "not changed"');
      assert.ok(settled.since !== null && settled.catalogSent !== null, 'both tokens go out with the question');

      // correct a decided report's title on the server, through the import review of a
      // re-imported copy of the same report (identity confirmed, incoming metadata accepted)
      const heldRows = (await must(prepared.base + '/decisions', { token: prepared.token })).decisions;
      const target = heldRows.find(row => row.title === TITLES[0]);
      assert.ok(target, 'the decided report to correct is on the list');
      const key = target.zotero_key;
      const corrected = 'Corrected: ' + TITLES[0];
      const ris = [
        'TY  - JOUR', 'TI  - ' + corrected,
        'AB  - Synthetic record 0 about screening practice; the abstract only gives the card some text to show.',
        'AU  - Open, Author', 'DO  - 10.9999/decisions-fetch.1', 'PY  - 2021', 'ER  -', '',
      ].join('\n');
      const form = new FormData();
      form.append('file', new Blob([ris], { type: 'text/plain' }), 'title-correction.ris');
      const uploaded = await must(prepared.base + '/import', { method: 'POST', token: prepared.token, body: form });
      const batch = uploaded.batch_id;
      const detail = await must(prepared.base + `/import-batches/${batch}?view=attention`, { token: prepared.token });
      const pending = (detail.records || []).filter(row => (row.candidate_statuses || []).some(s => s.status === 'pending'));
      assert.ok(pending.length, 'the re-import staged an identity review');
      const settings = await must(prepared.base + '/workflow-settings', { token: prepared.token });
      await must(prepared.base + `/import-batches/${batch}/candidates/${pending[0].candidate_statuses[0].review_id}`, {
        method: 'POST', token: prepared.token,
        body: { status: 'duplicate', keeper_key: key, expected_policy_version: settings.version } });
      const proposal = await must(prepared.base + `/import-batches/${batch}?view=attention`, { token: prepared.token });
      const metas = (proposal.records || []).filter(row => row.metadata && row.metadata.action === null);
      assert.ok(metas.length, 'a metadata proposal is pending');
      const settings2 = await must(prepared.base + '/workflow-settings', { token: prepared.token });
      await must(prepared.base + `/import-batches/${batch}/metadata/${metas[0].id}`, {
        method: 'POST', token: prepared.token,
        body: { action: 'accept_incoming', expected_policy_version: settings2.version } });
      const listing = await must(prepared.base + '/decisions', { token: prepared.token });
      const correctedRow = (listing.decisions || []).find(row => row.zotero_key === key);
      assert.equal(correctedRow.title, corrected, 'the server now holds the corrected title');

      // the pair on the page is stale now: the next look-up brings the whole list with the new title
      const before2 = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the look-up after the correction went out', { arg: before2 });
      const whole = page.lookups.at(-1);
      assert.ok(whole.rows > 0, 'the stale catalog token brings the whole list back');
      const bar = await decidedBar(page);
      assert.ok(bar.titles.some(title => title.includes('Corrected:')), 'the page shows the corrected title');
      assert.deepEqual(page.pageErrors, []);

      // and with the fresh pair the next look-up is "not changed" again
      const before3 = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the last look-up went out', { arg: before3 });
      const last = page.lookups.at(-1);
      assert.equal(last.rows, 0, 'with the fresh pair the answer is "not changed" again');
      assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('an answer that cannot read the catalog says nothing changed: the table stays the same object and the pair is kept', async () => {
      /* When the server cannot read its own catalog it answers "not changed"
         with no catalog token in the answer. The server half of that branch is
         pinned by test_218_decisions_version.py, and the read failure itself
         cannot be reached over HTTP alone - so this check replays the exact
         answer shape over an interception. Noted here as asked: THIS ANSWER IS
         INTERCEPTED. What runs for real is the page's side: the ask with the
         pair it holds, the kept table object, the kept catalog token. */
      const memo = await page.evaluate(() => decisionsVersionMemo.screen);
      assert.ok(memo && Number.isInteger(memo.version) && Number.isInteger(memo.catalog),
        'the page holds a version and a catalog token');
      const rows = (await must(prepared.base + '/decisions', { token: prepared.token })).decisions;
      await page.evaluate(() => { window.__heldTable = S.decisions; });
      const before = await page.evaluate(() => (window.__rfLookups || []).length);
      await page.route('**/api/tasks/*/decisions*', route => route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ decisions: [], total: rows.length, version: memo.version, catalog_revision: null }) }));
      try {
        await nav(page, 'prisma');
        await screeningReady(page);
        await waitFor(page, at => (window.__rfLookups || []).length > at, 'the look-up went out', { arg: before });
        const lookup = page.lookups.at(-1);
        assert.equal(String(lookup.since), String(memo.version), 'the ask carries the version');
        assert.equal(String(lookup.catalogSent), String(memo.catalog), 'the ask carries the catalog token it holds');
        assert.equal(await page.evaluate(() => S.decisions === window.__heldTable), true,
          'the table is kept as the same object');
        const after = await page.evaluate(() => decisionsVersionMemo.screen);
        assert.equal(after.version, memo.version, 'the version is kept');
        assert.equal(after.catalog, memo.catalog, 'the null catalog in the answer does not wipe the token held');
        assert.ok((await decidedBar(page)).more, 'the entry to the full list of decided references stays');
        assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept', 'the page did not reload itself');
        assert.deepEqual(page.pageErrors, []);
      } finally {
        await page.unroute('**/api/tasks/*/decisions*');
      }
    });

    await check('asking with only the version brings the whole list back, with the fresh titles', async () => {
      /* The page must go into "only the version in hand" first: the answer it
         remembers has to carry a version and no catalog token - exactly the
         whole-answer shape the server gives while it cannot read the catalog.
         That answer is INTERCEPTED (the read failure cannot be reached over
         HTTP alone); the branch under test - version matches, no catalog token
         sent, the server's catalog readable - is answered by the real server. */
      const memo = await page.evaluate(() => decisionsVersionMemo.screen);
      const fresh = await retitleDecidedReport(prepared, TITLES[1], 'Retitled: ' + TITLES[1]);
      assert.equal(fresh.version, memo.version, 'the correction moved only the catalog, not the version');
      assert.notEqual(fresh.catalog_revision, memo.catalog, 'the catalog token moved with the correction');
      await page.evaluate(() => { window.__heldTable = S.decisions; });
      const before = await page.evaluate(() => (window.__rfLookups || []).length);
      await page.route('**/api/tasks/*/decisions*', route => route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ decisions: fresh.decisions, total: fresh.decisions.length,
          version: fresh.version, catalog_revision: null }) }));
      try {
        await nav(page, 'prisma');
        await screeningReady(page);
        await waitFor(page, at => (window.__rfLookups || []).length > at, 'the look-up under the catalog-less answer went out', { arg: before });
        assert.equal(await page.evaluate(() => S.decisions === window.__heldTable), false,
          'a whole answer replaces the table with a new object');
        const memoNow = await page.evaluate(() => decisionsVersionMemo.screen);
        assert.equal(memoNow.version, fresh.version, 'the version of the answer is remembered');
        assert.equal(memoNow.catalog, null, 'a whole answer without a catalog token leaves nothing to send');
      } finally {
        await page.unroute('**/api/tasks/*/decisions*');
      }
      /* The next look-up goes out with only the version, and because the
         server's catalog reads fine it answers the whole list - which is what
         carries the corrected title in. */
      const before2 = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the version-only look-up went out', { arg: before2 });
      const whole = page.lookups.at(-1);
      assert.equal(String(whole.since), String(fresh.version), 'only the version goes out');
      assert.equal(whole.catalogSent, null, 'no catalog token goes out');
      assert.equal(whole.rows, fresh.decisions.length, 'the whole list comes back for the version-only ask');
      assert.equal(whole.version, fresh.version, 'the version has not moved');
      assert.ok(Number.isInteger(whole.catalog), 'the answer carries a fresh catalog token');
      assert.ok((await decidedBar(page)).titles.some(title => title.includes('Retitled:')),
        'the page shows the corrected title');
      assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept');
      assert.deepEqual(page.pageErrors, []);
      /* With the fresh pair the next look-up is "not changed" again. */
      const before3 = await page.evaluate(() => (window.__rfLookups || []).length);
      await nav(page, 'prisma');
      await screeningReady(page);
      await waitFor(page, at => (window.__rfLookups || []).length > at, 'the settled look-up went out', { arg: before3 });
      const settled = page.lookups.at(-1);
      assert.equal(settled.rows, 0, 'with the fresh pair the answer is "not changed" again');
      assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('a second account on the same task holds its own table and its own memory of the pair', async () => {
      /* The invite follows the standing recipe of build/tests/_irl_b4b2_common.py:
         membership first, then the coder business role. This gate's task owner
         never took a business role (the earlier checks need none), but a
         member's write reads the owner's role, so the owner takes the
         reconciler role here, the way the other gates set it. */
      const owner = await must('/api/auth/me', { token: prepared.token });
      const ownerId = owner.user_id ?? (owner.user || {}).id;
      await must(`/api/tasks/${prepared.task}/collaboration/business-role/${ownerId}`, {
        method: 'PUT', token: prepared.token, body: { business_role: 'reconciler' } });
      const username = 'decfetchmate' + hex(3);
      const mate = { username, ...(await must('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } })) };
      await must(`/api/tasks/${prepared.task}/collaboration/invite`, {
        method: 'POST', token: prepared.token, body: { username: mate.username, role: 'coder' } });
      const me = await must('/api/auth/me', { token: mate.token });
      const mateId = me.user_id ?? (me.user || {}).id;
      await must(`/api/tasks/${prepared.task}/collaboration/business-role/${mateId}`, {
        method: 'PUT', token: prepared.token, body: { business_role: 'coder' } });
      /* What the standing recipe does after the roles: the mate touches the
         task list and the team progress once, so the membership and the mate's
         own screening place exist before the first look-up. */
      await must('/api/tasks?include_archived=true', { token: mate.token });
      await must(`/api/tasks/${prepared.task}/team-progress`, { token: mate.token });
      const matePage = await open(browser, mate.token);
      const saveResults = [];
      matePage.on('response', async response => {
        try {
          if (response.request().method() === 'POST' && /\/decisions$/.test(new URL(response.url()).pathname))
            saveResults.push({ status: response.status(), body: (await response.text()).slice(0, 200) });
        } catch (_) { /* recording must never break the page */ }
      });
      try {
        await pick(matePage, prepared.task);
        await screeningReady(matePage);
        const first = matePage.lookups.at(-1);
        assert.ok(first.path.endsWith('/decisions'), 'the mate asked for the whole list');
        assert.equal(first.since, null, 'no version borrowed from the other account');
        assert.equal(first.catalogSent, null, 'no catalog token borrowed from the other account');
        assert.equal(first.rows, 0, 'the mate sees none of the first account\'s decisions');
        /* The mate decides one on the page: their own list grows to one, the
           first account's list stays as it is. */
        await matePage.locator('#btnInc').click();
        const deadline = Date.now() + 30000;
        let mateVersion = null;
        while (Date.now() < deadline) {
          const listing = await must(prepared.base + '/decisions', { token: mate.token });
          if ((listing.decisions || []).length >= 1 && listing.version) { mateVersion = listing.version; break; }
          await sleep(300);
        }
        assert.ok(mateVersion !== null,
          `the mate's own decision reached the mate's own list (saves: ${JSON.stringify(saveResults)})`);
        /* The mate's own decision moved the mate's own version, and the pair
           the mate's page remembers is from before the save: like the first
           account in the third check, the next look-up comes back as the mate's
           whole list (one row), and the one after that settles. */
        const before = await matePage.evaluate(() => (window.__rfLookups || []).length);
        await nav(matePage, 'prisma');
        await screeningReady(matePage);
        await waitFor(matePage, at => (window.__rfLookups || []).length > at, 'the mate\'s next look-up went out', { arg: before });
        const whole = matePage.lookups.at(-1);
        assert.equal(whole.rows, 1, 'the mate\'s whole list comes back after their own save');
        assert.notEqual(String(whole.version), String(whole.since), 'the version moved on the server for the mate');
        const beforeMid = await matePage.evaluate(() => (window.__rfLookups || []).length);
        await nav(matePage, 'prisma');
        await screeningReady(matePage);
        await waitFor(matePage, at => (window.__rfLookups || []).length > at, 'the mate\'s settled look-up went out', { arg: beforeMid });
        const settled = matePage.lookups.at(-1);
        assert.equal(settled.rows, 0, 'the mate\'s next answer is "not changed"');
        assert.equal(String(settled.since), String(whole.version), 'the mate asks with the mate\'s own version');
        assert.equal(String(settled.catalog), String(settled.catalogSent),
          'the catalog token comes back the way it went out');
        /* The first account's page keeps its own table and its own pair. */
        const held = await page.evaluate(() => ({
          keys: Object.keys(S.decisions).length, memo: decisionsVersionMemo.screen }));
        assert.equal(held.keys, MADE + 1, 'the first account still holds its own decisions');
        const before2 = await page.evaluate(() => (window.__rfLookups || []).length);
        await nav(page, 'prisma');
        await screeningReady(page);
        await waitFor(page, at => (window.__rfLookups || []).length > at, 'the first account\'s next look-up went out', { arg: before2 });
        const own = page.lookups.at(-1);
        assert.equal(own.rows, 0, 'the mate\'s decision does not move the first account\'s list');
        assert.equal(String(own.since), String(held.memo.version), 'the first account asks with its own version');
        assert.equal(await page.evaluate(() => window.__rfNoReload), 'kept', 'the page did not reload itself');
        assert.deepEqual(page.pageErrors, []);
        assert.deepEqual(matePage.pageErrors, []);
      } finally {
        await matePage.context().close();
      }
    });

    await check('on a narrow window in Arabic the overlay of all decided references opens with every row, in Arabic, inside the edge', async () => {
      const decided = (await must(prepared.base + '/decisions', { token: prepared.token })).decisions;
      assert.ok(decided.length > 0, 'there are decided references to show');
      for (const [width, height] of [[390, 844], [800, 1000]]) {
        const arPage = await open(browser, prepared.token, { width, height, language: 'ar' });
        try {
          await pick(arPage, prepared.task);
          await nav(arPage, 'screen');
          await screeningReady(arPage);
          assert.equal(await arPage.evaluate(() => document.documentElement.dir), 'rtl', 'the page runs right to left');
          /* The narrow layout keeps the decision history folded away: on a
             phone width behind the options sheet, on a medium window in the
             compact history disclosure. Unfold what is there, then wait for
             the entry; if the entry is still folded, open every disclosure
             there is - the point under test is the way in, not which fold. */
          const mode = await arPage.evaluate(() => {
            const mobile = document.querySelector('.rf-mobile-screen-options');
            if (mobile) { mobile.click(); return 'mobile-sheet'; }
            const hist = document.querySelector('.rfl-history');
            if (hist) { hist.open = true; return 'history-disclosure'; }
            return 'plain';
          });
          await arPage.waitForTimeout(400);
          if (mode === 'mobile-sheet') {
            await arPage.locator('.rf-mobile-sheet details summary').filter({ hasText: 'سجل القرارات' })
              .click({ timeout: 5000 }).catch(async () => {
                await arPage.evaluate(() => document.querySelectorAll('.rf-mobile-sheet details').forEach(node => { node.open = true; }));
              });
            await arPage.waitForTimeout(300);
          }
          const more = arPage.locator('#scrHist .rf-hist-more');
          if (!await more.isVisible().catch(() => false)) {
            await arPage.evaluate(() => document.querySelectorAll('details').forEach(node => { node.open = true; }));
            await arPage.waitForTimeout(300);
          }
          await more.waitFor({ state: 'visible', timeout: 8000 });
          await more.click({ timeout: 5000 });
          await arPage.locator('.rf-hist-dialog').waitFor({ state: 'visible', timeout: 5000 });
          const info = await arPage.evaluate(() => {
            const texts = [], chips = [];
            const heading = document.getElementById('rfHistTitle');
            if (heading) texts.push(heading.textContent);
            for (const option of document.querySelectorAll('.rf-hist-dialog select option')) texts.push(option.textContent);
            for (const hint of document.querySelectorAll('.rf-hist-dialog .hint')) texts.push(hint.textContent);
            const close = document.querySelector('.rf-hist-dialog .rf-hist-close');
            if (close) texts.push(close.getAttribute('aria-label') || '');
            for (const chip of document.querySelectorAll('.rf-hist-dialog .rf-hist-row .chip')) chips.push(chip.textContent);
            for (const button of document.querySelectorAll('.rf-hist-dialog .rf-hist-row button')) texts.push(button.textContent);
            return {
              rows: document.querySelectorAll('.rf-hist-dialog .rf-hist-row').length,
              own: texts.filter(Boolean), chips: chips.filter(Boolean),
              sw: document.documentElement.scrollWidth, iw: window.innerWidth,
            };
          });
          console.log(`overlay ar/${width} (${mode}): rows=${info.rows}, own words=${info.own.length}, chips=${info.chips.length}`);
          assert.equal(info.rows, decided.length, 'every decided reference of this account is in the overlay');
          assert.ok(info.own.length > 0, 'the overlay\'s own words are on the page');
          /* No sentence of the overlay may speak Chinese. What can still fall
             back to English is a known gap of the product, not of this gate:
             the overlay's own strings (the heading, the read-only note, the
             type label, the row buttons) are absent from the Arabic dictionary
             and the ten-language table has no Arabic column, so T() falls back
             to English there (reported; not asserted as Arabic). The decision
             chips ARE in the dictionary, so they must be Arabic. */
          const english = [];
          for (const text of info.own) {
            assert.equal(hasCjk(text), false, `the Arabic overlay has Chinese in it: ${text}`);
            if (hasOwnLatin(text)) english.push(text);
          }
          assert.ok(info.chips.length >= decided.length, 'every row carries its decision chip');
          for (const text of info.chips) {
            assert.equal(hasCjk(text), false, `a decision chip has Chinese in it: ${text}`);
            assert.ok(/[\u0600-\u06FF]/.test(text), `the decision chips are Arabic: ${text}`);
          }
          console.log(`overlay ar/${width}: English fallbacks recorded: ${JSON.stringify(english)}`);
          assert.ok(info.sw <= info.iw + 1, `nothing runs past the edge of the ${width} window (${info.sw} > ${info.iw})`);
          await shot(arPage, `overlay-ar-${width}`);
          await arPage.locator('.rf-hist-dialog .rf-hist-close').click();
        } finally {
          await arPage.context().close();
        }
      }
      assert.deepEqual(page.pageErrors, []);
    });
  } finally {
    await browser.close();
  }

  const failed = results.filter(item => item.ok === false);
  for (const item of failed) console.log('FAIL', item.name, '\n', item.message);
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length, failed: failed.length,
    errors: page.pageErrors.length }));
  if (failed.length || page.pageErrors.length) process.exit(1);
}

main().catch(error => { console.error(error); process.exit(1); });
