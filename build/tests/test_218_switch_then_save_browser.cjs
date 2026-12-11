'use strict';
/*
 * Real-browser gate of "switch to the next record first, save in the background" and of
 * "Skip for now" without reloading the queue:
 *  - 30 decisions in a row (Include and Exclude, Exclude with a reason) on a task of
 *    20000 references while every save is held back most of a second: all 30 are saved, in
 *    the order of the clicks, none is lost on the page, none is decided twice;
 *  - how long "click -> the next record can be decided" takes (median) for a decision and
 *    for Skip for now, against the code before the change when REVIEWFLOW_SWITCH_BASE_URL
 *    points at an instance of it;
 *  - a save that the server refuses with an error: the page goes back to that record, the
 *    error is shown, the record has no decision on the server, it is decided again and
 *    screening goes on;
 *  - the same while the reader is writing a note on another record: no jump, a lasting
 *    notice, the note is not lost, the notice brings the reader back;
 *  - a save refused with 409 workflow_version_conflict: back on the record with the
 *    reason, the error is shown, the box to review the current policy appears as
 *    before and its steps are walked; the record is undecided and can be decided
 *    again;
 *  - a reload right after a click: the browser asks whether to leave; staying, the save
 *    still goes through;
 *  - right after a click: Skip for now, a jump from the list on the left, the switch to
 *    the full-text page: nothing is lost, no page error;
 *  - Skip for now: no request for the whole queue, the next record at once, the count is
 *    right, and after a reload the server agrees;
 *  - the English interface through the 30 decisions and the failed save.
 *
 * Real backend + real Chromium. Run through build/tests/test_218_switch_then_save_browser.py
 * (it starts and stops an isolated server-mode instance), or by hand:
 *   REVIEWFLOW_SWITCH_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_SWITCH_DATA=<scratch data folder of that instance> \
 *   [REVIEWFLOW_SWITCH_BASE_URL=http://127.0.0.1:<port of the code before the change>] \
 *   node build/tests/test_218_switch_then_save_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_SWITCH_URL || '').replace(/\/$/, '');
const BASE_SERVER = (process.env.REVIEWFLOW_SWITCH_BASE_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_SWITCH_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_SWITCH_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'switch-then-save', 'artifacts');
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_SWITCH_URL and REVIEWFLOW_SWITCH_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const RECORDS = 20000;
const RUN = 30;
const TIMED = 20;
const HOLD = 800;                     // how long the test holds every save back while decisions are made in a row
const RIS = Array.from({ length: RECORDS }, (_, index) => [
  'TY  - JOUR',
  `TI  - Study ${index}`,
  `AB  - Synthetic record ${index} about screening in a hospital ward; the abstract is there to give the card some text to show.`,
  `AU  - Author ${index}`,
  `DO  - 10.9999/switch-then-save.${index}`,
  'PY  - 2021',
  'ER  -',
  '',
].join('\n')).join('\n');

const results = [];
/* The page of the instance under test: when a check fails, what it shows is printed. */
let currentPage = null;
async function stateOf(page) {
  return page.evaluate(() => ({
    page: S.page, key: S.articles?.[S.scrIdx]?.zotero_key, lang: window.RFLang?.get?.(),
    include: !!document.getElementById('btnInc'), disabled: document.getElementById('btnInc')?.disabled,
    busy: document.getElementById('scrBody')?.getAttribute('aria-busy'), active: window.WorkflowControls?.activeItem('screen')?.key,
    queue: window.RFSaveQueue ? { pending: RFSaveQueue.pending(), failed: RFSaveQueue.failed() } : null,
    dialog: !!document.querySelector('dialog[open]'), gate: !!(document.getElementById('rfPilotGate') && !document.getElementById('rfPilotGate').hidden),
    toasts: (window.__toasts || []).slice(-4).map(([, text]) => text),
  })).catch(() => null);
}
/* What a check changed about the answers the test gives to saves is put back when the check is over, passed or not. */
const resets = [];
async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 12).join('\n'));
    if (currentPage) console.log('     page:', JSON.stringify(await stateOf(currentPage)));
  } finally {
    for (const reset of resets.splice(0)) await reset().catch(() => {});
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const median = values => {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
};

/* ---------- HTTP preparation ---------- */
async function http(base, route, { method = 'GET', token, body } = {}) {
  const headers = {};
  if (token) headers.Authorization = 'Bearer ' + token;
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  const response = await fetch(base + route, { method, headers, body: payload });
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data, text };
}
async function must(base, route, options) {
  const result = await http(base, route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 400)}`);
  }
  return result.data;
}
const hex = size => crypto.randomBytes(size).toString('hex');
async function register(base, prefix) {
  const username = prefix + hex(3);
  return { username, ...(await must(base, '/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } })) };
}
/* An account, a task and the synthetic references on one instance; gives the token and the task. */
async function prepare(base, prefix) {
  const account = await register(base, prefix);
  const task = (await must(base, '/api/tasks', { method: 'POST', token: account.token, body: { name: prefix + '-' + hex(2) } })).task_id;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'switch-then-save.ris');
  const started = Date.now();
  await must(base, `/api/tasks/${task}/import`, { method: 'POST', token: account.token, body: form });
  const seconds = Math.round((Date.now() - started) / 100) / 10;
  const deadline = Date.now() + 30000;
  let articles = [];
  while (Date.now() < deadline) {
    articles = (await must(base, `/api/tasks/${task}/articles`, { token: account.token })).articles || [];
    if (articles.length >= RECORDS) break;
    await sleep(250);
  }
  return { token: account.token, task, articles, seconds };
}

/* ---------- browser helpers ---------- */
async function waitFor(page, predicate, label, { timeout = 20000, interval = 100, arg } = {}) {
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
async function open(browser, base, token) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  page.pageErrors = [];
  page.dialogs = [];
  page.requests = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.on('dialog', async dialog => {
    page.dialogs.push(dialog.type());
    // "Stay" on a "leave this page?" question; any other dialog is simply accepted.
    if (dialog.type() === 'beforeunload') await dialog.dismiss().catch(() => {});
    else await dialog.accept().catch(() => {});
  });
  page.on('request', request => {
    const url = new URL(request.url());
    let key = null;
    if (request.method() === 'POST') {
      try { key = request.postDataJSON()?.zotero_key || null; } catch { key = null; }
    }
    page.requests.push({ at: Date.now(), method: request.method(), path: url.pathname + url.search, key });
  });
  await page.addInitScript(() => {
    window.__toasts = [];
    const seen = new WeakSet();
    const collect = () => {
      const box = document.getElementById('toasts');
      if (!box) return;
      for (const node of box.querySelectorAll('.toast')) {
        if (!seen.has(node)) { seen.add(node); window.__toasts.push([Date.now(), node.textContent]); }
      }
    };
    new MutationObserver(collect).observe(document, { childList: true, subtree: true, characterData: true });
    document.addEventListener('DOMContentLoaded', collect);
  });
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.addInitScript(installCardReady);
  await page.goto(base + '/#workspace/home');
  await settled(page);
  return page;
}
/* After a start or a reload: the account is known to the page and its task list is there. */
async function settled(page) {
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => Array.isArray(S.tasks) && S.tasks.length > 0 && !!S.user, 'the task list is loaded');
  await page.waitForTimeout(800);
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
/* The card on the screen can be decided: its details are drawn and its buttons work.
   It is installed in the page by open() as window.__cardReady, because a function handed to the page cannot use anything from here. */
/* The card on the screen can be decided: its details are drawn and its buttons work.
   It is installed in every page as window.__cardReady: a function handed to a page cannot use anything from here. */
function installCardReady() {
  window.__cardReady = () => {
    const include = document.getElementById('btnInc');
    return !!include && !include.disabled && document.getElementById('scrBody')?.getAttribute('aria-busy') !== 'true'
      && !!window.WorkflowControls && WorkflowControls.activeItem('screen')?.key === S.articles[S.scrIdx]?.zotero_key;
  };
}
const currentKey = page => page.evaluate(() => S.articles[S.scrIdx]?.zotero_key ?? null);
async function screeningReady(page) {
  await nav(page, 'screen');
  await waitFor(page, () => Array.isArray(S.articles) && S.articles.length > 0 && window.__cardReady(), 'a card that can be decided');
}
/* Click Include or Exclude (with a reason) on the record on the screen; give its key. */
async function decide(page, kind, reason) {
  const key = await currentKey(page);
  if (kind === 'exclude') await page.locator('#excReason').selectOption(reason || '人群不符');
  await page.locator(kind === 'include' ? '#btnInc' : '#btnExc').click();
  return key;
}
/* Wait until the card on the screen is another record and can be decided; give its key. */
async function movedOn(page, from) {
  await waitFor(page, previous => window.__cardReady() && S.articles[S.scrIdx]?.zotero_key !== previous, 'the next record can be decided', { arg: from });
  return currentKey(page);
}
/* Wait until the card on the screen is a given record and can be decided. */
async function backOn(page, key) {
  await waitFor(page, target => window.__cardReady() && S.articles[S.scrIdx]?.zotero_key === target, 'the page is back on the record', { arg: key });
}
const queueIdle = page => waitFor(page, () => window.RFSaveQueue && !RFSaveQueue.pending(), 'every save has been answered', { timeout: 30000 });
const noticeText = page => page.evaluate(() => document.getElementById('rfSaveQueueNotice')?.textContent || '');
let currentTask = null;
const decisionKeys = async token => (await must(SERVER, `/api/tasks/${currentTask}/decisions`, { token })).decisions;
const savedDecision = async (token, key) => (await decisionKeys(token)).find(row => row.zotero_key === key) || null;

(async () => {
  const browser = await chromium.launch();
  let token = null;

  /* ---------- references ---------- */
  let keyOf = [];
  let taskId = null;
  await check(`preparation: the task holds ${RECORDS} references`, async () => {
    const prepared = await prepare(SERVER, 'switch-then-save');
    taskId = prepared.task;
    currentTask = prepared.task;
    token = prepared.token;
    note('import of the synthetic file (s)', prepared.seconds);
    assert.equal(prepared.articles.length, RECORDS, `the task must hold the ${RECORDS} synthetic references`);
    keyOf = Array.from({ length: RECORDS }, (_, index) => {
      const found = prepared.articles.find(item => item.title === `Study ${index}`);
      assert.ok(found, `record ${index} is missing`);
      return found.zotero_key;
    });
  });

  const page = await open(browser, SERVER, token);
  currentPage = page;
  await pick(page, taskId);
  await screeningReady(page);
  /* Every save is let through to the server; the test can hold answers back or answer with an error. */
  const saves = { hold: 0, fail: new Set() };
  const saveAnswers = [];
  resets.push(async () => {
    saves.hold = 0;
    saves.fail.clear();
    // A save that was still on its way is let through now, so that the next check starts with nothing outstanding.
    await waitFor(page, () => !window.RFSaveQueue || !RFSaveQueue.busy(), 'the outstanding saves answered', { timeout: 12000 }).catch(() => {});
  });
  await page.route(url => url.pathname.endsWith('/decisions') && !url.pathname.endsWith('/stage2/decisions'), async route => {
    if (route.request().method() !== 'POST') return route.continue();
    const key = route.request().postDataJSON().zotero_key;
    if (saves.fail.has(key)) {
      saveAnswers.push([Date.now(), key, saves.status || 500]);
      return route.fulfill({ status: saves.status || 500, contentType: 'application/json', body: '{"detail":"synthetic failure"}' });
    }
    if (saves.hold) await sleep(saves.hold);
    return route.continue();
  });
  const postsFor = key => page.requests.filter(item => item.method === 'POST' && item.path.includes('/decisions') && item.key === key);

  /* ---------- 1. thirty decisions in a row ---------- */
  let afterRun = null;
  const plan = Array.from({ length: RUN }, (_, index) => (index % 3 === 1 ? 'exclude' : 'include'));
  await check(`1. ${RUN} decisions in a row (every save held back ${HOLD} ms): all saved, in the order of the clicks, none lost, none decided twice`, async () => {
    saves.hold = HOLD;
    const clicked = [];
    const startedAt = Date.now();
    const perClick = [];
    let lastClick = Date.now();
    for (const kind of plan) {
      const key = await decide(page, kind);
      clicked.push([key, kind]);
      const clickedAt = Date.now();
      await movedOn(page, key);
      perClick.push(Date.now() - clickedAt);
      lastClick = Date.now();
    }
    const clicking = lastClick - startedAt;
    note(`1. ${RUN} clicks until the next record can be decided each time (ms)`, { wholeRun: clicking, medianPerClick: Math.round(median(perClick)), maxPerClick: Math.max(...perClick) });
    assert.ok(median(perClick) < HOLD * 0.75, `the next record does not wait for the saves: median ${Math.round(median(perClick))} ms against saves of ${HOLD} ms each`);
    const queueReads = page.requests.filter(item => item.at >= startedAt && item.at <= lastClick && item.path.includes('/work-queue/screen?')).length;
    note(`1. reads of the whole queue while the ${RUN} decisions were made`, queueReads);
    assert.ok(queueReads <= 1, `the queue is not read behind every save of the run (the next record would wait behind it): ${queueReads}`);
    const backlog = await page.evaluate(() => RFSaveQueue.pending());
    assert.equal(backlog, true, 'right after the last click some saves are still on their way: the clicks did not wait for them');
    await queueIdle(page);
    saves.hold = 0;
    await page.waitForTimeout(400);                     // the last refresh of the queue lands before the timing below
    afterRun = await currentKey(page);
    const posts = page.requests.filter(item => item.method === 'POST' && item.path.includes('/decisions') && clicked.some(([key]) => key === item.key));
    assert.equal(posts.length, RUN, `one request per click: ${posts.length}`);
    assert.deepEqual(posts.map(item => item.key), clicked.map(([key]) => key), 'the requests went out in the order of the clicks');
    for (let index = 1; index < posts.length; index += 1) assert.ok(posts[index].at >= posts[index - 1].at, 'in order');
    const rows = await decisionKeys(token);
    const saved = new Map(rows.map(row => [row.zotero_key, row]));
    for (const [key, kind] of clicked) {
      assert.ok(saved.has(key), `${key} is saved on the server`);
      assert.equal(saved.get(key).decision, kind);
      if (kind === 'exclude') assert.equal(saved.get(key).exclusion_reason, '人群不符');
    }
    const onPage = await page.evaluate(keys => keys.every(key => !!S.decisions[key]), clicked.map(([key]) => key));
    assert.equal(onPage, true, 'no record is lost on the page');
    assert.equal(await page.evaluate(() => RFSaveQueue.pending()), false, 'nothing is left to save');
    assert.equal(await noticeText(page), '', 'no notice: nothing failed');
    await shot(page, 'switch-1-thirty-decisions');
  });

  /* ---------- 2. click -> the next record can be decided ---------- */
  const SKIPS_TIMED = 8;
  const measure = async (target, button = 'btnInc', count = TIMED) => {
    const samples = [];
    for (let index = 0; index < count; index += 1) {
      const measuring = target.evaluate(async id => {
        const start = S.articles[S.scrIdx].zotero_key;
        const clock = { from: 0, to: 0 };
        await new Promise(resolve => {
          const onClick = () => {
            document.getElementById(id).removeEventListener('click', onClick);
            clock.from = performance.now();
            const tick = () => {
              const include = document.getElementById('btnInc');
              const ready = !!include && !include.disabled && !!S.articles[S.scrIdx]
                && S.articles[S.scrIdx].zotero_key !== start
                && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true'
                && WorkflowControls.activeItem('screen')?.key === S.articles[S.scrIdx].zotero_key;
              if (ready) { clock.to = performance.now(); resolve(); return; }
              requestAnimationFrame(tick);
            };
            requestAnimationFrame(tick);
          };
          document.getElementById(id).addEventListener('click', onClick);
        });
        return clock.to - clock.from;
      }, button);
      await target.locator('#' + button).click();
      samples.push(await measuring);
    }
    return samples;
  };
  const spread = samples => ({ median: Math.round(median(samples)), min: Math.round(Math.min(...samples)), max: Math.round(Math.max(...samples)) });
  let newSamples = [], newSkips = [];
  await check(`2. click -> the next record can be decided (median of ${TIMED} clicks)`, async () => {
    await queueIdle(page);
    newSamples = await measure(page);
    note('click -> the next record can be decided, after the change (ms)', spread(newSamples));
    assert.ok(newSamples.every(ms => ms > 150), 'the card still flies out (its 220 ms are not skipped)');
    newSkips = await measure(page, 'btnSkip', SKIPS_TIMED);
    note(`Skip for now -> the next record can be decided, after the change (ms, ${SKIPS_TIMED} skips)`, spread(newSkips));
  });
  if (BASE_SERVER) {
    await check('2b. the same measurement on the code before the change (its own instance, task of the same size)', async () => {
      // The instance of the earlier code has its own data: the same references are prepared there.
      const before = await prepare(BASE_SERVER, 'switch-before');
      note('import of the synthetic file on the instance of the earlier code (s)', before.seconds);
      const earlier = await open(browser, BASE_SERVER, before.token);
      try {
        await pick(earlier, before.task);
        await screeningReady(earlier);
        const oldSamples = await measure(earlier);
        note('click -> the next record can be decided, before the change (ms)', spread(oldSamples));
        note('click -> the next record can be decided, medians in one run (ms)', { before: Math.round(median(oldSamples)), after: Math.round(median(newSamples)) });
        // "Skip for now" on the earlier code loads the whole queue again; on the new code the page is changed in place.
        const oldSkips = await measure(earlier, 'btnSkip', SKIPS_TIMED);
        note(`Skip for now -> the next record can be decided, before the change (ms, ${SKIPS_TIMED} skips)`, spread(oldSkips));
        note('Skip for now -> the next record can be decided, medians in one run (ms)', { before: Math.round(median(oldSkips)), after: Math.round(median(newSkips)) });
      } finally { await earlier.context().close(); }
    });
  }

  /* ---------- 3. a save the server refuses with an error: back to that record ---------- */
  await check('3. a save that keeps failing (500): the page goes back to that record, the error is shown, nothing is saved, it is decided again and screening goes on', async () => {
    await queueIdle(page);
    const failed = await currentKey(page);
    saves.fail.add(failed);
    const clicked = await decide(page, 'include');
    assert.equal(clicked, failed);
    const next = await movedOn(page, failed);
    assert.notEqual(next, failed, 'the reader moves on first: retries take up to seven seconds');
    await waitFor(page, () => document.getElementById('rfSaveQueueNotice')?.textContent.includes('正在重试'), 'the line that says the save is being retried');
    assert.equal((await savedDecision(token, failed)), null, 'nothing is saved while the save is being retried');
    await backOn(page, failed);
    saves.fail.delete(failed);
    assert.equal(postsFor(failed).length, 4, 'one attempt and three retries');
    assert.equal(await savedDecision(token, failed), null, 'the record has no decision on the server');
    assert.equal(await page.evaluate(key => S.decisions[key], failed), undefined, 'and none on the page');
    assert.equal(await page.evaluate(() => RFSaveQueue.pending()), false, 'nothing is left to save');
    assert.equal(await noticeText(page), '', 'no lasting notice: the reader is on the record');
    const shown = await page.evaluate(() => window.__toasts.map(([, text]) => text));
    assert.ok(shown.some(text => text.includes('请求未完成') || text.includes('could not be completed')), `the error is shown: ${JSON.stringify(shown.slice(-4))}`);
    await shot(page, 'switch-3-back-on-the-record');
    // Deciding it again goes through, and the page goes on to the next undecided record.
    const again = await decide(page, 'include');
    assert.equal(again, failed);
    await movedOn(page, failed);
    await queueIdle(page);
    assert.equal((await savedDecision(token, failed)).decision, 'include');
    assert.equal(postsFor(failed).length, 5);
  });

  await check('3b. the same while the reader is writing a note on another record: no jump, a lasting notice, the note is not lost, the notice brings the reader back', async () => {
    await queueIdle(page);
    const failed = await currentKey(page);
    saves.fail.add(failed);
    await decide(page, 'include');
    const other = await movedOn(page, failed);
    /* Opened the way the "personal note" button of the card opens it. (That button is grey from the second card on,
       on the code before this change as well; it is not touched here.) */
    await page.evaluate(() => window.RFReadingWorkspace.openNote('screen'));
    const dialog = page.locator('dialog.rf-personal-note-dialog');
    await waitFor(page, () => document.querySelector('dialog.rf-personal-note-dialog')?.open, 'the note dialog is open');
    const field = dialog.locator('textarea, input[type="text"]').first();
    await field.fill('A note being written while another save is on its way.');
    await waitFor(page, () => (document.getElementById('rfSaveQueueNotice')?.textContent || '').includes('去处理'), 'the lasting notice', { timeout: 20000 });
    saves.fail.delete(failed);
    assert.equal(await currentKey(page), other, 'the page did not jump: the reader stays on the record with the note');
    assert.equal(await dialog.evaluate(node => node.open), true, 'the note dialog is still open');
    assert.equal(await field.inputValue(), 'A note being written while another save is on its way.', 'the note is not lost');
    assert.equal(await savedDecision(token, failed), null, 'the record has no decision on the server');
    assert.ok((await noticeText(page)).includes('有 1 条决定没有存上'), `the notice says what was not saved: ${await noticeText(page)}`);
    await shot(page, 'switch-3b-note-kept-and-notice');
    await dialog.locator('button:not([type="submit"])').first().click();     // close the note without saving it
    await waitFor(page, () => !document.querySelector('dialog.rf-personal-note-dialog')?.open, 'the note dialog is closed');
    await page.locator('#rfSaveQueueNotice button').click();
    await backOn(page, failed);
    assert.ok((await noticeText(page)).includes('有 1 条决定没有存上'), 'the decision counts as not saved until it is decided again');
    await decide(page, 'include');
    await movedOn(page, failed);
    await queueIdle(page);
    assert.equal((await savedDecision(token, failed)).decision, 'include');
    assert.equal(await noticeText(page), '', 'the notice is gone');
  });

  /* ---------- 4. 409 workflow_version_conflict: the recovery box ---------- */
  await check('4. a save refused with 409 workflow_version_conflict: back on the record with the reason, the error, the box to review the policy and its steps, undecided, decided again', async () => {
    await queueIdle(page);
    const record = await currentKey(page);
    // The workflow changes elsewhere. The page is kept from learning it before the click.
    await page.evaluate(() => closeEvents());
    const settings = await must(SERVER, `/api/tasks/${taskId}/workflow-settings`, { token: token });
    const allowed = (await must(SERVER, `/api/tasks/${taskId}/work-queue/screen`, { token: token })).allowed_sources || [];
    assert.ok(allowed.length >= 1, 'the task has at least one permitted source');
    const changed = { expected_version: settings.version, evidence_required_field_ids: settings.evidence_required_field_ids || [],
      stages: { ...settings.stages, screen: { ...settings.stages.screen, mode: 'selected', source_ids: allowed } } };
    const heldSettings = [];
    let holdSettings = true;
    const holdRoute = async route => { if (holdSettings) heldSettings.push(route); else route.continue(); };
    await page.route(url => url.pathname.endsWith('/workflow-settings') && url.search === '', async route => {
      if (route.request().method() === 'GET') return holdRoute(route);
      return route.continue();
    });
    try {
      const saved = await must(SERVER, `/api/tasks/${taskId}/workflow-settings`, { method: 'PUT', token: token, body: changed });
      assert.ok(saved.version > settings.version, 'the policy version moved on');
      const refused = page.waitForResponse(response => response.request().method() === 'POST'
        && new URL(response.url()).pathname.endsWith('/decisions'), { timeout: 15000 });
      // The existing handling of such a refusal: the error is shown and the current policy is read again.
      const policyRead = page.waitForResponse(response => response.request().method() === 'GET'
        && new URL(response.url()).pathname.endsWith('/workflow-settings'), { timeout: 15000 });
      await page.locator('#excReason').selectOption('人群不符');
      await page.locator('#btnExc').click();
      const response = await refused;
      holdSettings = false;
      for (const route of heldSettings.splice(0)) await route.continue().catch(() => {});
      await page.unroute(url => url.pathname.endsWith('/workflow-settings') && url.search === '');
      assert.equal(response.status(), 409, `the server refuses the stale policy version: ${response.status()} ${await response.text()}`);
      const body = await response.json();
      assert.equal(body.code ?? body.detail?.code, 'workflow_version_conflict', `the server says why: ${JSON.stringify(body)}`);
      // The page is back on the record. Once the page has learnt that the policy changed, its decision buttons stay
      // disabled until the box below has been walked: the policy on the page is newer than the record (as after a
      // refused save before this change).
      await waitFor(page, target => S.articles[S.scrIdx]?.zotero_key === target
        && document.getElementById('scrBody').getAttribute('aria-busy') !== 'true', 'the page is back on the record', { arg: record });
      assert.equal(await page.locator('#excReason').inputValue(), '人群不符', 'the reason chosen at the click is back in the form');
      assert.equal(await savedDecision(token, record), null, 'the record has no decision on the server');
      assert.equal(await page.evaluate(key => S.decisions[key], record), undefined, 'and none on the page');
      assert.equal(await page.evaluate(key => S.articles.some(article => article.zotero_key === key), record), true, 'the record is still in the queue');
      assert.ok((await page.evaluate(() => window.__toasts.map(([, text]) => text))).some(text => text.includes('工作流程已更改') || text.includes('Workflow changed')),
        'the error is shown');
      await policyRead;
      // The reason on the form is an unsaved draft, so the page does not draw the record again when it learns the
      // current policy (that would wipe the reason): the record stays as it is and the box to review the policy appears,
      // as it did before this change after a save was refused.
      await waitFor(page, () => !document.getElementById('wf-policy-recovery')?.hidden, 'the box to review the current policy', { timeout: 15000 });
      assert.equal(await page.locator('#btnExc').isDisabled(), true, 'the record cannot be decided before the policy was reviewed');
      assert.equal(await page.locator('#excReason').inputValue(), '人群不符', 'the reason chosen at the click is back in the form and stays');
      assert.equal(await page.evaluate(() => WorkflowControls.decisionDirty()), true, 'the reason counts as an unsaved draft');
      await shot(page, 'switch-4-back-on-the-record');
      // The steps of the box: review the current policy, apply its version to the retained draft.
      await page.locator('#wf-policy-recovery button').first().click();
      const policy = page.locator('dialog[open]');
      await policy.waitFor({ state: 'visible', timeout: 10000 });
      await policy.locator('button').filter({ hasText: /策略版本|Apply current policy version/ }).first().click();
      await waitFor(page, () => document.getElementById('wf-policy-recovery')?.hidden === true, 'the box is gone');
      assert.equal(await page.locator('#excReason').inputValue(), '人群不符', 'the reason is still selected');
      assert.equal(await savedDecision(token, record), null, 'after the steps the record is still undecided');
      await waitFor(page, () => window.__cardReady(), 'the record can be decided again once the policy was reviewed');
      // The reader decides it again with the reason that is still selected.
      const again = page.waitForResponse(item => item.request().method() === 'POST' && new URL(item.url()).pathname.endsWith('/decisions'), { timeout: 15000 });
      await page.locator('#btnExc').click();
      assert.equal((await again).status(), 200, 'the decision can be saved now');
      await movedOn(page, record);
      await queueIdle(page);
      assert.equal((await savedDecision(token, record)).decision, 'exclude');
    } finally {
      holdSettings = false;
      for (const route of heldSettings.splice(0)) await route.continue().catch(() => {});
      await page.unroute(url => url.pathname.endsWith('/workflow-settings') && url.search === '').catch(() => {});
      await page.evaluate(() => document.querySelectorAll('dialog[open]').forEach(dialog => { dialog.close(); dialog.remove(); })).catch(() => {});
      // The policy goes back to all sources; the page is told.
      const now = await must(SERVER, `/api/tasks/${taskId}/workflow-settings`, { token: token });
      await must(SERVER, `/api/tasks/${taskId}/workflow-settings`, { method: 'PUT', token: token,
        body: { expected_version: now.version, evidence_required_field_ids: now.evidence_required_field_ids || [],
          stages: { ...now.stages, screen: { ...now.stages.screen, mode: 'all', source_ids: [] } } } });
      await page.evaluate(() => WorkflowControls.refresh('reload').catch(() => {}));
      await page.waitForTimeout(800);
    }
  });

  /* ---------- 5. a reload right after the click ---------- */
  await check('5. a reload right after a click: the browser asks whether to leave; staying, the save still goes through', async () => {
    await queueIdle(page);
    const record = await currentKey(page);
    saves.hold = 1500;
    await page.locator('#btnInc').click();
    await page.evaluate(() => { window.__stayed = true; setTimeout(() => location.reload(), 0); });
    await page.waitForTimeout(700);                      // the question has come and been answered with "stay" by open()
    assert.ok(page.dialogs.includes('beforeunload'), `the browser asked whether to leave: ${JSON.stringify(page.dialogs)}`);
    assert.equal(await page.evaluate(() => window.__stayed), true, 'the reader stayed: the page was not reloaded');
    assert.equal(await page.evaluate(() => RFSaveQueue.pending()), true, 'the save is still on its way');
    saves.hold = 0;
    await queueIdle(page);
    assert.equal((await savedDecision(token, record)).decision, 'include', 'the save went through although the reader tried to reload');
    await movedOn(page, record);
  });

  /* ---------- 6. right after a click ---------- */
  const WAIT_TEXT = /请等待当前保存或上传完成|Wait for the current save or upload to finish/;
  await check('6a. right after a click, Skip for now does not count until the save has answered; then it goes through', async () => {
    await queueIdle(page);
    const record = await currentKey(page);
    saves.hold = 1500;
    await page.locator('#btnInc').click();
    const next = await movedOn(page, record);
    const before = page.requests.length;
    await page.locator('#btnSkip').click();
    await page.waitForTimeout(400);
    assert.equal(page.requests.slice(before).filter(item => item.path.includes('/skip')).length, 0, 'no skip request goes out while the save is unanswered');
    assert.ok((await page.evaluate(() => window.__toasts.map(([, text]) => text))).some(text => WAIT_TEXT.test(text)), 'the reader is told why');
    assert.equal(await currentKey(page), next, 'the reader stays on the record');
    saves.hold = 0;
    await queueIdle(page);
    assert.equal((await savedDecision(token, record)).decision, 'include', 'the decision is not lost');
    await page.locator('#btnSkip').click();
    await waitFor(page, key => window.__cardReady() && S.articles[S.scrIdx]?.zotero_key !== key, 'the next record after the skip', { arg: next });
    assert.equal(await page.evaluate(key => S.articles.at(-1).zotero_key === key, next), true, 'the record is now behind the other undecided ones');
  });

  await check('6b. right after a click, a jump from the list on the left waits for the save; then it goes through', async () => {
    await queueIdle(page);
    const record = await currentKey(page);
    saves.hold = 1500;
    await page.locator('#btnInc').click();
    await movedOn(page, record);
    const target = await page.evaluate(() => S.articles.slice(S.scrIdx + 5, S.scrIdx + 6).map(article => article.zotero_key)[0]);
    const jump = async () => {
      const list = page.locator('#rf-reading-list-screen');
      if (!(await list.isVisible())) await page.locator('#screenQueueToggle').click().catch(() => {});
      const row = page.locator('#rf-reading-list-screen button.rf-reading-record')
        .filter({ has: page.getByText(`Study ${keyOf.indexOf(target)}`, { exact: true }) }).first();
      if (await row.count()) { await row.click({ timeout: 5000 }); return 'click on the list'; }
      // The list shows one page of the 20000 records; when the record is not on it, the same request is made the way the list makes it.
      await page.evaluate(key => openReadingArticle('screen', key), target);
      return 'the same request the list makes';
    };
    const how = await jump();
    await page.waitForTimeout(400);
    assert.notEqual(await currentKey(page), target, 'the jump waits: the save is unanswered');
    assert.ok((await page.evaluate(() => window.__toasts.map(([, text]) => text))).some(text => WAIT_TEXT.test(text)), 'the reader is told why');
    saves.hold = 0;
    await queueIdle(page);
    assert.equal((await savedDecision(token, record)).decision, 'include', 'the decision is not lost');
    await jump();
    await waitFor(page, key => window.__cardReady() && S.articles[S.scrIdx]?.zotero_key === key, 'the record from the list is open', { arg: target });
    note('6b. how the jump was made', how);
  });

  await check('6c. right after a click, switching to the full-text page waits for the save; then it goes through', async () => {
    await queueIdle(page);
    const record = await currentKey(page);
    saves.hold = 1500;
    await page.locator('#btnInc').click();
    await movedOn(page, record);
    // The request the button of the full-text page in the navigation makes.
    assert.equal(await page.evaluate(() => go('fulltext')), false, 'the switch waits: the save is unanswered');
    await page.waitForTimeout(400);
    assert.equal(await page.evaluate(() => S.page), 'screen', 'still on the screening page');
    assert.ok((await page.evaluate(() => window.__toasts.map(([, text]) => text))).some(text => WAIT_TEXT.test(text)), 'the reader is told why');
    saves.hold = 0;
    await queueIdle(page);
    assert.equal((await savedDecision(token, record)).decision, 'include', 'the decision is not lost');
    await nav(page, 'fulltext');
    await screeningReady(page);
    assert.equal(await page.evaluate(() => RFSaveQueue.pending()), false);
  });

  /* ---------- 7. Skip for now ---------- */
  const SKIP_COUNT = /还有 (\d+) 篇未筛选（其中 (\d+) 篇为跳过）/;
  await check('7. Skip for now: no request for the whole queue, the next record at once, the count is right, and after a reload the server agrees', async () => {
    await queueIdle(page);
    const skippedSoFar = SKIP_COUNT.exec(await page.evaluate(() => document.querySelector('[data-p="screen"] .wf-skip-pending')?.textContent || ''));
    const already = Number(skippedSoFar ? skippedSoFar[2] : 0);          // the checks before may have skipped a record
    const shown = [];
    for (let index = 0; index < 3; index += 1) {
      const record = await currentKey(page);
      const before = page.requests.length;
      const started = Date.now();
      await page.locator('#btnSkip').click();
      const next = await movedOn(page, record);
      shown.push([record, next, Date.now() - started]);
      const sent = page.requests.slice(before).map(item => item.path);
      assert.equal(sent.filter(url => url.includes('/work-queue/screen?')).length, 0, `no request for the whole queue: ${JSON.stringify(sent)}`);
      assert.equal(sent.filter(url => url.includes('/skip')).length, 1, 'one skip request');
      const line = await page.evaluate(() => document.querySelector('[data-p="screen"] .wf-skip-pending')?.textContent || '');
      const counts = SKIP_COUNT.exec(line);
      assert.ok(counts, `the line with the skip count is shown: ${line}`);
      assert.equal(Number(counts[2]), already + index + 1, `the count of skipped records: ${line}`);
    }
    note('7. skip -> the next record can be decided (ms)', shown.map(([, , ms]) => ms));
    const beforeReload = await page.evaluate(() => ({
      line: document.querySelector('[data-p="screen"] .wf-skip-pending')?.textContent || '',
      skipped: [...S.screenSkippedKeys], last: S.articles.slice(-3).map(article => article.zotero_key),
    }));
    await page.reload();
    await settled(page);
    await pick(page, taskId);
    await screeningReady(page);
    const server = await must(SERVER, `/api/tasks/${taskId}/work-queue/screen`, { token: token });
    assert.equal(server.skipped_pending, already + 3, 'the server counts the skipped records');
    const afterReload = await page.evaluate(() => ({
      line: document.querySelector('[data-p="screen"] .wf-skip-pending')?.textContent || '', skipped: [...S.screenSkippedKeys],
    }));
    assert.equal(afterReload.line, beforeReload.line, 'the line says what it said before the reload');
    assert.deepEqual([...afterReload.skipped].sort(), [...beforeReload.skipped].sort(), 'the page finds the same skipped records');
    assert.ok(shown.every(([record]) => beforeReload.skipped.includes(record)), 'the three skipped in this check are among them');
    note('7. skipped records after the reload', { server: server.skipped_pending, page: afterReload.skipped.length });
    await shot(page, 'switch-7-after-reload');
  });

  /* ---------- 8. the English interface ---------- */
  await check(`8. the English interface: ${RUN} decisions in a row and a failed save, no page error`, async () => {
    await page.evaluate(() => RFLang.set('en'));
    await page.waitForTimeout(600);
    await queueIdle(page);
    saves.hold = HOLD;
    const clicked = [];
    for (let index = 0; index < RUN; index += 1) {
      const kind = index % 2 ? 'exclude' : 'include';
      const key = await decide(page, kind);
      clicked.push([key, kind]);
      await movedOn(page, key);
    }
    await queueIdle(page);
    saves.hold = 0;
    const rows = await decisionKeys(token);
    const saved = new Map(rows.map(row => [row.zotero_key, row]));
    for (const [key, kind] of clicked) {
      assert.equal(saved.get(key)?.decision, kind, `${key} is saved`);
    }
    const posts = page.requests.filter(item => item.method === 'POST' && item.path.includes('/decisions') && clicked.some(([key]) => key === item.key));
    assert.equal(posts.length, RUN, 'none was decided twice');
    assert.deepEqual(posts.map(item => item.key), clicked.map(([key]) => key), 'in the order of the clicks');
    // A save that fails: back on the record, the error in English.
    const failed = await currentKey(page);
    saves.fail.add(failed);
    await decide(page, 'include');
    await movedOn(page, failed);
    await waitFor(page, () => (document.getElementById('rfSaveQueueNotice')?.textContent || '').includes('retrying'), 'the retry line in English');
    assert.equal(await savedDecision(token, failed), null, 'nothing is saved while the save is retried');
    await backOn(page, failed);                       // once the three retries have failed
    saves.fail.delete(failed);
    assert.equal(await savedDecision(token, failed), null);
    assert.ok((await page.evaluate(() => window.__toasts.map(([, text]) => text))).some(text => /could not be completed|request failed|failed/i.test(text)),
      `the error is shown in English: ${JSON.stringify((await page.evaluate(() => window.__toasts)).slice(-3))}`);
    // The lasting notice in English, while a reason is picked on the next record (so the page does not jump).
    // The next record starts with the reason of the record before carried over; another one is picked, so that it is a draft.
    const second = await currentKey(page);
    saves.fail.add(second);
    await decide(page, 'include');
    await movedOn(page, second);
    const another = await page.evaluate(() => {
      const select = document.getElementById('excReason');
      const option = [...select.options].find(item => item.value && !['__custom__', '__save_reason__', '__wf_save_reason__'].includes(item.value) && item.value !== select.value);
      return option ? option.value : null;
    });
    assert.ok(another, 'another reason can be picked');
    await page.locator('#excReason').selectOption(another);
    assert.equal(await page.evaluate(() => WorkflowControls.decisionDirty()), true, 'the reason picked on this record is an unsaved draft');
    await waitFor(page, () => (document.getElementById('rfSaveQueueNotice')?.textContent || '').includes('Go to it'), 'the lasting notice in English', { timeout: 20000 });
    saves.fail.delete(second);
    const line = await noticeText(page);
    assert.match(line, /Decisions not saved \(\d+\): .*Go to it$/, `the notice in English: ${line}`);
    await shot(page, 'switch-8-english-notice');
    await page.locator('#rfSaveQueueNotice button').click();
    await page.waitForTimeout(600);
    // The reason picked on the record on the screen is an unsaved draft: before the record changes, the page asks
    // what to do with it, as it did before this change. It is cleared, the way the question offers.
    const leaveDialog = page.locator('dialog[open]');
    if (await leaveDialog.count()) await leaveDialog.locator('[data-wf-clear-reason-draft]').click();
    await backOn(page, second);
    assert.equal(await page.evaluate(() => window.RFModalActive?.() || document.querySelector('dialog[open]') !== null), false, 'no dialog is left open');
    await page.evaluate(() => RFLang.set('zh-CN'));
  });

  await check('no uncaught page error', async () => {
    assert.deepEqual(page.pageErrors, []);
  });
  await page.context().close();
  await browser.close();

  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, base: BASE_SERVER, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length, passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
