'use strict';
/*
 * Real-browser gate of the ranking-wait changes of 2.1.8:
 *  - in machine-learning order the first card is shown while the new order is
 *    still being counted (the page no longer waits for the ranking);
 *  - when the new order arrives, the card being read stays on the screen and is
 *    not drawn again (the exclusion reason just picked is still there);
 *  - while the page keeps waiting, the "updating the ranking" line above the
 *    card stays up (it is not taken down and put up again at every answer),
 *    and while only the front of the cluster order is in, the sentence about
 *    the rest is really on the screen (Playwright visibility, not only the
 *    hidden flag);
 *  - after a save the next item is requested before the queue is refreshed
 *    (screening page and full-text page);
 *  - an order that arrives during the "saved" animation does not disturb the flow;
 *  - switching back to import order stops waiting and removes the indicator;
 *  - over the API the cluster order is pending first and whole afterwards.
 *
 * Real backend + real Chromium. The account, the task, the references and the
 * labels are prepared through the API; everything under test goes through the
 * pages. The long-poll of the page (/al/rank?wait=1) is held back by the test
 * where the "still counting" state is needed, and let through afterwards.
 *
 * Run (the gate file build/tests/test_218_ranking_wait_browser.py starts and
 * stops an isolated server-mode instance and skips honestly when Playwright is
 * not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> \
 *   PLAYWRIGHT_BROWSERS_PATH=<browser cache> \
 *   REVIEWFLOW_RANKING_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_RANKING_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_ranking_wait_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_RANKING_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_RANKING_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_RANKING_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'ranking-wait', 'artifacts');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_RANKING_URL and REVIEWFLOW_RANKING_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

/* Synthetic references of two clearly different topics. Records with an odd number
   are about a prediction model, records with an even number about a qualitative
   study. The first 16 are labelled through the API (odd ones included, even ones
   excluded), so the model puts the odd records first.
   The large task holds 20000 records: the first order takes the backend a few
   seconds in the background, so "the order is still being counted" is a state the
   test can work in. The small task holds 300: its cluster order is whole after one
   waiting request, which is not so for a large library (the front comes first). */
const TOPIC = {
  model: 'gradient boosting model predicted hospital readmission from electronic health records '
    + 'with cross validation; the prediction model was trained on learning data and evaluated on effect',
  interview: 'semi structured interviews with nurses about handover communication in hospital wards '
    + 'were analysed thematically; the qualitative interview study reports communication themes',
};
const risOf = count => Array.from({ length: count }, (_, index) => [
  'TY  - JOUR',
  `TI  - Study ${index}`,
  `AB  - ${TOPIC[index % 2 ? 'model' : 'interview']} record ${index}.`,
  `AU  - Author ${index}`,
  `DO  - 10.9999/ranking-wait.${index}`,
  'PY  - 2021',
  'ER  -',
  '',
].join('\n')).join('\n');
const RECORDS = 20000;
const LABELLED = 16;
const SMALL_RECORDS = 300;
const RIS = risOf(RECORDS);
async function importRis(taskId, token, content) {
  const form = new FormData();
  form.append('file', new Blob([content], { type: 'text/plain' }), 'ranking-wait.ris');
  await must(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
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
    console.log(String((error && error.stack) || error).split('\n').slice(0, 10).join('\n'));
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}

/* ---------- HTTP preparation ---------- */
async function http(route, { method = 'GET', token, body } = {}) {
  // Fixture requests are separated by long CPU/browser steps. Do not
  // reuse an idle connection that the test server may have just closed.
  const headers = { Connection: 'close' };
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
async function open(browser, token) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  page.pageErrors = [];
  page.requests = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.on('request', request => {
    const url = new URL(request.url());
    page.requests.push([Date.now(), request.method(), url.pathname + url.search]);
  });
  /* Long-polls of the page that ended before an answer came (cancelled by the page). */
  page.cancelledWaits = [];
  page.on('requestfailed', request => {
    const url = new URL(request.url());
    if (url.pathname.endsWith('/al/rank') && url.searchParams.get('wait') === '1') {
      page.cancelledWaits.push(request.failure()?.errorText || 'failed');
    }
  });
  /* Every toast the page shows is kept, also after it faded, with the time it appeared. */
  await page.addInitScript(() => {
    window.__toasts = [];
    window.__toastLog = [];
    const seen = new WeakSet();
    const collect = () => {
      const box = document.getElementById('toasts');
      if (!box) return;
      for (const node of box.querySelectorAll('.toast, .wf-decision-receipt')) {
        if (!seen.has(node)) { seen.add(node); window.__toastLog.push([Date.now(), node.textContent]); }
        if (!window.__toasts.includes(node.textContent)) window.__toasts.push(node.textContent);
      }
    };
    new MutationObserver(collect).observe(document, { childList: true, subtree: true, characterData: true });
    document.addEventListener('DOMContentLoaded', collect);
    /* How often the "updating the ranking" line was taken off the page. While the page keeps
       waiting for the newest order it must stay: it is not taken down and put up again. */
    window.__rankingRemoved = 0;
    new MutationObserver(records => {
      for (const record of records) {
        for (const node of record.removedNodes) {
          if (node.nodeType !== 1) continue;
          if (node.matches('.rf-screen-ranking') || node.querySelector('.rf-screen-ranking')) window.__rankingRemoved += 1;
        }
      }
    }).observe(document, { childList: true, subtree: true });
  });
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
/* The order buttons ("import order", "machine-learning order") sit in the "screening
   order" menu of the screening toolbar: open the menu, pick, close it again — the way a
   reader does it. */
async function chooseOrder(page, selector) {
  const menu = page.locator('details.rfl-order');
  if (!(await menu.evaluate(node => node.open))) await menu.locator(':scope > summary').click();
  await page.locator(selector).click();
  await page.keyboard.press('Escape');
  await waitFor(page, () => !document.querySelector('details.rfl-order')?.open, 'the order menu is closed');
}
/* The state of the card that is on the screen. */
const cardState = page => page.evaluate(() => ({
  key: S.articles[S.scrIdx]?.zotero_key,
  title: document.querySelector('.scr-title-text')?.textContent || '',
  position: document.getElementById('scrPos').textContent,
  reason: document.getElementById('excReason')?.value ?? null,
  marked: document.querySelector('.scr-title-text')?.dataset.kept || '',
  busy: document.getElementById('scrBody').getAttribute('aria-busy') === 'true',
  pending: S.al.pending,
  available: S.al.available,
  mode: S.al.mode,
  strategy: S.al.strategy,
  labelled: S.al.nLabeled,
  indicators: Array.from(document.querySelectorAll('.rf-screen-ranking')).map(node => node.textContent),
  badge: document.getElementById('alBadge').style.display === 'none' ? '' : document.getElementById('alBadge').textContent,
  order: S.al.orderKeys.slice(),
  index: S.scrIdx,
  total: S.articles.length,
  next: S.articles.slice(S.scrIdx + 1).find(article => !S.decisions[article.zotero_key])?.zotero_key || null,
}));

(async () => {
  const browser = await chromium.launch();
  const user = await register('rank');
  const taskId = (await must('/api/tasks', { method: 'POST', token: user.token, body: { name: 'ranking-wait-' + hex(2) } })).task_id;

  /* ---------- references and labels ---------- */
  let keyOf = [];
  await check(`preparation: the task holds ${RECORDS} references and ${LABELLED} labels`, async () => {
    await importRis(taskId, user.token, RIS);
    const deadline = Date.now() + 20000;
    let listing = null;
    while (Date.now() < deadline) {
      listing = await must(`/api/tasks/${taskId}/articles`, { token: user.token });
      if ((listing.articles || []).length >= RECORDS) break;
      await new Promise(resolve => setTimeout(resolve, 200));
    }
    const articles = listing.articles || [];
    assert.equal(articles.length, RECORDS, `the task must hold the ${RECORDS} synthetic references`);
    const byTitle = new Map(articles.map(item => [item.title, item]));
    keyOf = Array.from({ length: RECORDS }, (_, index) => {
      const found = byTitle.get(`Study ${index}`);
      assert.ok(found, `record ${index} is missing`);
      return found.zotero_key;
    });
    for (let index = 0; index < LABELLED; index += 1) {
      const saved = await http(`/api/tasks/${taskId}/decisions`, {
        method: 'POST', token: user.token,
        body: index % 2 ? { zotero_key: keyOf[index], decision: 'include', reason: '' }
          : { zotero_key: keyOf[index], decision: 'exclude', reason: '主题不符合' },
      });
      assert.ok(saved.status === 200, `label ${index} -> ${saved.status}: ${saved.text.slice(0, 200)}`);
    }
    await must(`/api/tasks/${taskId}/al/settings`, { method: 'PUT', token: user.token, body: { strategy: 'max', seed: 42 } });
  });

  const page = await open(browser, user.token);
  await pick(page, taskId);

  /* The long-poll of the page is held back from here on; the test lets it through. */
  const held = [];
  await page.route(url => url.pathname.endsWith('/al/rank') && url.searchParams.get('wait') === '1', async route => {
    held.push(route);
  });
  const releaseHeld = async () => {
    const waiting = held.splice(0);
    await Promise.all(waiting.map(route => route.continue().catch(() => {})));
  };
  let first = null;
  await check('the first card is shown while the new order is still being counted', async () => {
    await nav(page, 'screen');
    await waitFor(page, () => Array.isArray(S.articles) && S.articles.length > 0 && document.querySelector('#btnInc')
      && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true', 'the screening queue in import order');
    await page.evaluate(() => { window.__toasts.length = 0; });
    await chooseOrder(page, '#alModeAI');
    await waitFor(page, () => S.al.mode === 'ai' && S.al.pending === true && document.querySelector('#btnInc')
      && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true', 'a card while the order is being counted');
    const deadline = Date.now() + 5000;
    while (held.length === 0 && Date.now() < deadline) await page.waitForTimeout(50);
    first = await cardState(page);
    assert.equal(first.key, keyOf[LABELLED], 'the first undecided record in import order is shown');
    assert.equal(first.available, false);
    assert.deepEqual(first.indicators, ['排序更新中…']);
    assert.ok(held.length >= 1, 'the page must be waiting for the new order');
    assert.ok((await page.evaluate(() => window.__toasts)).includes('排序更新中…'),
      JSON.stringify(await page.evaluate(() => window.__toasts)));
    await shot(page, 'ranking-1-first-card-while-counting');
    // The order is asked for twice more while the first wait is still out: the waits
    // that were superseded are cancelled, so one waiting request is out at a time.
    await page.evaluate(() => refreshALRank());
    await page.evaluate(() => refreshALRank());
    const settledBy = Date.now() + 5000;
    while ((page.cancelledWaits.length < 2 || held.length < 3) && Date.now() < settledBy) await page.waitForTimeout(50);
    assert.ok(page.cancelledWaits.length >= 2,
      `the superseded waits must be cancelled: ${JSON.stringify(page.cancelledWaits)}`);
    assert.ok(held.length >= 3, `three waits reached the test: ${held.length}`);
    assert.equal((await cardState(page)).key, first.key);
  });

  await check('while the newest order is still being counted the "updating the ranking" line stays up between two waits', async () => {
    // The waiting request is answered with "still counting" once more, as the server does when
    // its waiting time runs out before the whole order is there: the page asks again, and the
    // line above the card is not taken down and put up again in between.
    const stillCounting = await page.evaluate(() => ({
      available: false, reason: 'pending', pending: true, sequence: S.al.sequence, n_labeled: S.al.nLabeled,
      min_labeled: S.al.minLabeled, reorder_interval: S.al.reorderInterval, strategy: S.al.strategy, seed: S.al.seed, order: [],
    }));
    const waiting = held.splice(0);
    await page.evaluate(() => { window.__rankingRemoved = 0; });
    await Promise.all(waiting.map(route => route.fulfill({
      status: 200, contentType: 'application/json', body: JSON.stringify(stillCounting),
    }).catch(() => {})));
    const askedAgain = Date.now() + 5000;
    while (held.length < 1 && Date.now() < askedAgain) await page.waitForTimeout(50);
    assert.ok(held.length >= 1, 'the page must ask again for the newest order');
    assert.equal(Number(new URL(held[0].request().url()).searchParams.get('seen')), stillCounting.sequence,
      'asking again, the page tells the server which answer it has');
    await page.waitForTimeout(700);
    const state = await cardState(page);
    assert.equal(state.key, first.key, 'the card being read stays on the screen');
    assert.equal(state.pending, true);
    assert.deepEqual(state.indicators, ['排序更新中…']);
    assert.equal(await page.evaluate(() => window.__rankingRemoved), 0,
      'the "updating the ranking" line was taken down and put up again');
    assert.equal(held.length, 1, 'one waiting request is out at a time');
  });

  let ranked = null;
  await check('the new order arrives: the card being read stays and is not drawn again', async () => {
    // The reader has picked an exclusion reason for this record but not saved yet.
    await page.selectOption('#excReason', '主题不符合');
    await page.evaluate(() => { document.querySelector('.scr-title-text').dataset.kept = 'yes'; });
    await releaseHeld();
    await waitFor(page, () => S.al.pending === false && S.al.available === true, 'the new order has arrived');
    await page.waitForTimeout(600);
    ranked = await cardState(page);
    assert.equal(ranked.key, first.key, 'the card being read must stay on the screen');
    assert.equal(ranked.marked, 'yes', 'the card must not be drawn again');
    assert.equal(ranked.reason, '主题不符合', 'the exclusion reason just picked must still be selected');
    assert.equal(ranked.indicators.length, 0);
    assert.equal(ranked.labelled, LABELLED);
    assert.match(ranked.badge, /16/);
    assert.equal(ranked.order.length, RECORDS - LABELLED);
    assert.notEqual(ranked.order[0], first.key, 'the first record of the new order is not the first in import order');
    // The records about the prediction model were all labelled "include": they come first.
    const topRecord = keyOf.indexOf(ranked.order[0]);
    assert.ok(topRecord % 2 === 1, `the best-ranked record is record ${topRecord}`);
    assert.equal(ranked.position, `#${ranked.index + 1} / ${ranked.total}`);
    const around = await page.evaluate(() => ({
      queue: S.articles.slice(S.scrIdx, S.scrIdx + 4).map(article => article.zotero_key),
      order: S.al.orderKeys.slice(0, 4),
    }));
    const numbers = keys => keys.map(key => keyOf.indexOf(key));
    assert.equal(ranked.next, ranked.order.find(key => key !== ranked.key),
      `after this record comes the best of the new order: queue from the current record ${numbers(around.queue)}, `
      + `new order ${numbers(around.order)}`);
    await shot(page, 'ranking-2-new-order-arrived');
  });

  await check('after a save the next item is requested before the queue is refreshed', async () => {
    const expectedNext = ranked.next;
    const before = page.requests.length;
    await page.locator('#btnInc').click();
    await waitFor(page, key => S.articles[S.scrIdx]?.zotero_key === key
      && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true'
      && WorkflowControls.activeItem('screen')?.key === key, 'the next card is on the screen', { arg: expectedNext });
    const onScreenAt = Date.now();
    let queueAt = 0, itemAt = 0;
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline && !queueAt) {
      const sent = page.requests.slice(before);
      const item = sent.find(request => request[1] === 'GET' && request[2].includes('/work-items/screen/'));
      const queue = sent.find(request => request[1] === 'GET' && request[2].includes('/work-queue/screen?'));
      itemAt = item ? item[0] : 0;
      queueAt = queue ? queue[0] : 0;
      if (!queueAt) await page.waitForTimeout(50);
    }
    assert.ok(itemAt, 'the next item must be requested');
    assert.ok(queueAt, 'the queue must be refreshed afterwards');
    assert.ok(itemAt < queueAt, `next item at ${itemAt}, queue refresh at ${queueAt}`);
    assert.ok(onScreenAt - itemAt < 10000);
    note('after the save: next item requested, then queue refresh (ms after the request)',
      { itemToQueue: queueAt - itemAt, itemToOnScreen: onScreenAt - itemAt });
    const after = await cardState(page);
    assert.equal(after.key, expectedNext);
    assert.ok((await page.evaluate(() => window.__toasts)).some(text => text.includes('已纳入《Study 16')),
      JSON.stringify(await page.evaluate(() => window.__toasts)));
    const listing = await must(`/api/tasks/${taskId}/decisions`, { token: user.token });
    assert.ok(JSON.stringify(listing).includes(first.key), 'the decision was saved');
  });

  await check('an order that arrives during the save animation does not disturb the flow', async () => {
    // A decision saved through the API makes the order on the page one version old;
    // the page asks for the new one and gets it while the card is animating out.
    const saved = await http(`/api/tasks/${taskId}/decisions`, {
      method: 'POST', token: user.token, body: { zotero_key: keyOf[LABELLED + 2], decision: 'exclude', reason: '主题不符合' },
    });
    assert.equal(saved.status, 200, saved.text.slice(0, 200));
    await page.evaluate(() => refreshALRank());
    await waitFor(page, () => S.al.pending === true, 'the page knows a newer order is being counted');
    const current = await cardState(page);
    assert.notEqual(current.key, keyOf[LABELLED + 2], 'the record just decided elsewhere is not the one being read');
    // Let the long-poll through exactly when the card starts its "saved" animation.
    const animating = page.waitForFunction(() => document.getElementById('scrCard').classList.contains('out'),
      null, { timeout: 15000 });
    await page.locator('#btnInc').click();
    await animating;
    await releaseHeld();
    await waitFor(page, key => S.articles[S.scrIdx]?.zotero_key !== key
      && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true', 'the next card after the save', { arg: current.key });
    // Two orders are counted on the way (the one after the record saved through the API, then
    // the one after the click). Each is brought to the page as soon as it is there and the
    // page asks again: let every further wait through until the newest order has arrived.
    const newest = Date.now() + 15000;
    while (Date.now() < newest && await page.evaluate(() => S.al.pending)) {
      await releaseHeld();
      await page.waitForTimeout(150);
    }
    await releaseHeld();
    await waitFor(page, () => S.al.pending === false, 'the newer order has arrived');
    await page.waitForTimeout(800);
    const after = await cardState(page);
    assert.equal(after.mode, 'ai');
    assert.equal(after.available, true);
    assert.equal(after.indicators.length, 0);
    assert.notEqual(after.key, current.key);
    // After the card on the screen the rest follows the order the page holds.
    const following = await page.evaluate(() => {
      const current = S.articles[S.scrIdx].zotero_key;
      return S.al.orderKeys.find(key => key !== current && !S.decisions[key]) || null;
    });
    assert.equal(after.next, following);
    assert.equal(after.position, `#${after.index + 1} / ${after.total}`);
    await shot(page, 'ranking-3-after-save-animation');
  });

  await check('switching back to import order stops waiting and removes the indicator', async () => {
    const saved = await http(`/api/tasks/${taskId}/decisions`, {
      method: 'POST', token: user.token, body: { zotero_key: keyOf[LABELLED + 4], decision: 'exclude', reason: '主题不符合' },
    });
    assert.equal(saved.status, 200, saved.text.slice(0, 200));
    await page.evaluate(() => refreshALRank());
    await waitFor(page, () => S.al.pending === true && document.querySelector('.rf-screen-ranking'), 'the page is waiting again');
    await releaseHeld();
    await page.waitForTimeout(100);        // the answer may be on its way; the switch must not depend on it
    await chooseOrder(page, '#alModeImport');
    await waitFor(page, () => S.al.mode === 'import' && document.querySelector('#btnInc')
      && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true', 'the queue in import order');
    const rightAfter = await cardState(page);
    assert.equal(rightAfter.pending, false);
    assert.equal(rightAfter.indicators.length, 0, 'no "updating the ranking" line may be left');
    await page.waitForTimeout(1500);       // anything still in flight has landed by now
    const later = await cardState(page);
    assert.equal(later.mode, 'import');
    assert.equal(later.pending, false);
    assert.equal(later.indicators.length, 0);
    const order = await page.evaluate(() => ({
      shown: S.articles.filter(article => !S.decisions[article.zotero_key]).map(article => article.zotero_key),
      base: S.articlesBase.filter(article => !S.decisions[article.zotero_key]).map(article => article.zotero_key),
    }));
    assert.deepEqual(order.shown, order.base, 'import order is back');
    assert.equal(later.available, false);
    await shot(page, 'ranking-4-back-to-import-order');
  });

  await check('after a full-text save the next document is requested before the queue is refreshed', async () => {
    await nav(page, 'fulltext');
    await waitFor(page, () => S.fulltextLoadedTask === S.task?.task_id && S.ftQueue.length > 1
      && document.getElementById('ftInc') && !document.getElementById('ftInc').disabled,
      'the first full-text report');
    await page.waitForTimeout(1200);       // let the PDF request of the first report finish (there is no PDF)
    const current = await page.evaluate(() => S.ftQueue[S.ftIdx].zotero_key);
    const before = page.requests.length;
    await page.locator('#ftInc').click();
    await waitFor(page, key => S.ftQueue[S.ftIdx]?.zotero_key !== key
      && !document.getElementById('ftInc').disabled
      && WorkflowControls.activeItem('fulltext')?.key === S.ftQueue[S.ftIdx].zotero_key,
      'the next full-text report is on the screen', { arg: current });
    const onScreenAt = Date.now();
    const sentAt = () => page.requests.slice(before).map(request => [request[0], request[2]]);
    const isItem = url => url.includes('/work-items/fulltext/');
    const isReport = url => url.includes('/fulltext/') && !url.includes('work-items');
    const isQueue = url => url.includes('/work-queue/fulltext?');
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline && !sentAt().some(request => isQueue(request[1]))) await page.waitForTimeout(50);
    // The order in which the browser sent the requests (they can share a millisecond).
    const sent = sentAt();
    const place = test => sent.findIndex(request => test(request[1]));
    const itemAt = place(isItem), reportAt = place(isReport), queueAt = place(isQueue);
    assert.ok(itemAt >= 0, 'the next document must be requested');
    assert.ok(queueAt >= 0, 'the queue must be refreshed afterwards');
    assert.ok(itemAt < queueAt, `the queue refresh was sent before the next document was asked for: ${
      JSON.stringify(sent.map(request => request[1]))}`);
    assert.ok(reportAt < 0 || reportAt < queueAt, `the queue refresh was sent before the report: ${
      JSON.stringify(sent.map(request => request[1]))}`);
    note('after the full-text save: next document requested, then queue refresh (ms after the request)',
      { documentToQueue: sent[queueAt][0] - sent[itemAt][0], documentToOnScreen: onScreenAt - sent[itemAt][0] });
    assert.ok((await page.evaluate(() => window.__toasts)).some(text => text.includes('复筛纳入《Study ')),
      JSON.stringify(await page.evaluate(() => window.__toasts)));
    const listing = await must(`/api/tasks/${taskId}/stage2/decisions`, { token: user.token });
    assert.ok(JSON.stringify(listing).includes(current), 'the full-text decision was saved');
    await shot(page, 'ranking-5-full-text-next-document');
  });

  /* The keys of the records without a decision, and whether an order is a permutation of them. */
  async function undecidedKeys(id, token) {
    const decided = new Set((await must(`/api/tasks/${id}/decisions`, { token })).decisions.map(item => item.zotero_key));
    const listing = await must(`/api/tasks/${id}/articles`, { token });
    return listing.articles.map(item => item.zotero_key).filter(key => !decided.has(key));
  }

  await check('over the API the cluster order is pending first and whole afterwards', async () => {
    // The large task: with more records than are walked in one go only the front of the
    // order is ready after one waiting request; what is given is already an order of all
    // the undecided records (the front in cluster order, the rest behind in import order).
    await must(`/api/tasks/${taskId}/al/settings`, { method: 'PUT', token: user.token, body: { strategy: 'cluster' } });
    const first = await http(`/api/tasks/${taskId}/al/rank?wait=0`, { token: user.token });
    assert.equal(first.status, 200, first.text.slice(0, 200));
    assert.equal(first.data.pending, true);
    const waited = await http(`/api/tasks/${taskId}/al/rank`, { token: user.token });
    assert.equal(waited.status, 200, waited.text.slice(0, 200));
    assert.equal(waited.data.available, true);
    const large = await undecidedKeys(taskId, user.token);
    assert.deepEqual([...waited.data.order.map(item => item.zotero_key)].sort(), [...large].sort());
    note('cluster order of the large task after one waiting request',
      { complete: waited.data.complete === true, pending: waited.data.pending === true, records: large.length });
    if (waited.data.complete !== true) assert.equal(waited.data.pending, true);

    // A small task: the whole cluster order is ready within one waiting request.
    const smallId = (await must('/api/tasks', { method: 'POST', token: user.token,
      body: { name: 'ranking-wait-small-' + hex(2) } })).task_id;
    await importRis(smallId, user.token, risOf(SMALL_RECORDS));
    await must(`/api/tasks/${smallId}/al/settings`, { method: 'PUT', token: user.token, body: { strategy: 'cluster' } });
    const smallFirst = await http(`/api/tasks/${smallId}/al/rank?wait=0`, { token: user.token });
    assert.equal(smallFirst.status, 200, smallFirst.text.slice(0, 200));
    assert.equal(smallFirst.data.pending, true);
    assert.equal(smallFirst.data.available, false, 'nothing has been counted for this task yet');
    const whole = await http(`/api/tasks/${smallId}/al/rank`, { token: user.token });
    assert.equal(whole.status, 200, whole.text.slice(0, 200));
    assert.equal(whole.data.available, true);
    assert.equal(whole.data.complete, true);
    assert.equal(whole.data.pending, undefined);
    const keys = whole.data.order.map(item => item.zotero_key);
    assert.deepEqual([...keys].sort(), (await undecidedKeys(smallId, user.token)).sort());
    assert.equal(keys.length, SMALL_RECORDS);
    assert.ok(keys.every(key => whole.data.order.find(item => item.zotero_key === key).score === null));
  });

  await check('while only the front of a cluster order is ready the line above the card says so', async () => {
    // One more decision makes a new version of the order, so the background walks the
    // cluster order again and the front of it is ready long before the whole of it.
    const openKeys = await undecidedKeys(taskId, user.token);
    const saved = await http(`/api/tasks/${taskId}/decisions`, {
      method: 'POST', token: user.token, body: { zotero_key: openKeys[0], decision: 'include', reason: '' } });
    assert.equal(saved.status, 200, saved.text.slice(0, 200));
    const clusterPage = await open(browser, user.token);
    try {
      await pick(clusterPage, taskId);
      await nav(clusterPage, 'screen');
      await waitFor(clusterPage, () => Array.isArray(S.articles) && S.articles.length > 0 && document.querySelector('#btnInc')
        && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true', 'the screening queue in import order');
      await chooseOrder(clusterPage, '#alModeAI');
      /* What the line above the card said from now on, in order (a change is kept once): its
         sentences that are on show, one after another. */
      await clusterPage.evaluate(() => {
        window.__rankingSaid = [];
        let last = null;
        new MutationObserver(() => {
          const node = document.querySelector('.rf-screen-ranking');
          const text = node ? Array.from(node.children)
            .filter(child => !child.hidden && child.textContent.trim()).map(child => child.textContent.trim()).join(' | ') : null;
          if (text === null || text === last) return;
          last = text;
          window.__rankingSaid.push(text);
        }).observe(document, { childList: true, subtree: true, characterData: true });
      });
      await waitFor(clusterPage, () => S.al.mode === 'ai' && S.al.pending === true
        && !!document.querySelector('.rf-screen-ranking'), 'the line above the card while the order is counted');
      assert.equal((await cardState(clusterPage)).indicators.length, 1, 'one line above the card');
      await clusterPage.evaluate(() => { window.__rankingRemoved = 0; });
      /* The states of the order the page went through, kept once each: [waiting, only the front is in]. */
      await clusterPage.evaluate(() => {
        window.__rankingStates = [];
        let last = null;
        setInterval(() => {
          const state = [S.al.pending, S.al.orderComplete];
          if (String(state) !== last) { last = String(state); window.__rankingStates.push(state); }
        }, 40);
      });
      const clusterLine = '列表前部的文献已按主题排序，其余文献暂按导入顺序排列。';
      /* The front of the order and the rest of it can come within a moment of each other, so what counts
         is that the line said the sentence next to the updating words (kept above, once per change), not
         that the page was looked at during that moment. The moment itself is looked at when it is still there. */
      let frontStillThere = true;
      try {
        /* The sentence goes in as an argument: a name of this file is not known inside the page, and a
           condition that uses one fails on every look, so the wait would end with its timeout only. */
        await waitFor(clusterPage, line => S.al.orderComplete === false
          && document.querySelector('.rf-screen-ranking')?.textContent.includes(line),
        'the line says that only the front is ordered by topic', { timeout: 60000, arg: clusterLine });
      } catch (error) {
        const saidSoFar = await clusterPage.evaluate(() => window.__rankingSaid);
        if (!saidSoFar.some(text => text.includes(clusterLine))) {
          note('what the line above the card said before the wait ran out', saidSoFar);
          note('states of the order the page went through [waiting, only the front is in]',
            await clusterPage.evaluate(() => window.__rankingStates));
          throw error;
        }
        frontStillThere = false;
      }
      const said = await clusterPage.evaluate(() => window.__rankingSaid);
      note('what the line above the card said, in order', said);
      note('states of the order the page went through [waiting, only the front is in]',
        await clusterPage.evaluate(() => window.__rankingStates));
      note('was the moment with only the front of the order still there when the page was looked at', frontStillThere);
      // It starts as "updating". Once only the front is there the sentence about the rest comes up
      // next to those words, which stay; it does not go back to "updating" alone while the rest
      // still follows the import order.
      assert.equal(said[0], '排序更新中…', JSON.stringify(said));
      assert.ok(said.slice(1).every(text => text === '排序更新中… | ' + clusterLine), JSON.stringify(said));
      if (frontStillThere) {
        const state = await cardState(clusterPage);
        /* The sentence is really on the screen, judged by the layout engine
           (Playwright visibility), not only by the hidden flag the observer
           above filtered on: a child that hides with CSS or with zero size
           would pass that filter and fail here. */
        const sentenceLine = clusterPage.locator('.rf-screen-ranking *').filter({hasText: clusterLine}).last();
        assert.equal(await sentenceLine.count() > 0 && await sentenceLine.isVisible(), true,
          'the sentence about the rest of the order is on the screen');
        assert.equal(said[said.length - 1], '排序更新中… | ' + clusterLine, JSON.stringify(said));
        assert.equal(state.strategy, 'cluster');
        assert.equal(state.indicators.length, 1, 'the line stays where it is; a sentence is added to it');
        assert.equal(await clusterPage.evaluate(() => window.__rankingRemoved), 0,
          'the line was not taken down and put up again when its words changed');
        assert.ok(state.order.length > 0, 'the front of the order is on the page already');
        await shot(clusterPage, 'ranking-9-cluster-front');
      }
      // Once the whole order has been counted in the background both sentences are gone.
      await waitFor(clusterPage, () => S.al.pending === false && !document.querySelector('.rf-screen-ranking'),
        'the line is gone once the whole order is in', { timeout: 420000 });
      note('the line above the card after the whole order is in', await clusterPage.evaluate(() => ({
        pending: S.al.pending, complete: S.al.orderComplete, line: document.querySelector('.rf-screen-ranking')?.textContent || null })));
      await shot(clusterPage, 'ranking-10-cluster-whole');
    } finally { await clusterPage.context().close(); }
  });

  await check('no uncaught page error', async () => {
    assert.deepEqual(page.pageErrors, []);
    const log = await page.evaluate(() => window.__toastLog);
    const first = log.length ? log[0][0] : 0;
    note('toasts the page showed (ms after the first one)', log.map(([at, text]) => [at - first, text]));
  });
  await page.context().close();
  await browser.close();

  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length,
    passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
