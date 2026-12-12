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
async function open(browser, token) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.lookups = [];                   // every GET of the whole decisions list, with its answer
  page.on('pageerror', error => page.pageErrors.push(error.message));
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
