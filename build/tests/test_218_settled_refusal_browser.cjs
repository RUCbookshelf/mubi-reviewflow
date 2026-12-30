'use strict';
/*
 * Real-browser gate: a decision on a report that was settled meanwhile, over real endpoints.
 *
 * The scene (the one the bug was seen in): a member of a team task may not screen yet (a reconciler whose
 * "take part in screening" is off). They open a report from the list: the page remembers it as "being
 * edited". Two other members agree on that report, so it is settled. Then the owner lets the member screen;
 * the page hears of it and loads the queue again. The member clicks "Include" on a report the page still
 * shows as one that can be decided (the page has not learned that it was settled: for the second and the
 * third scene its events channel is cut, as when the notice comes late): the page changes to the next
 * report at once and saves in the background; the server refuses the save (409, stage_completed_read_only).
 *
 * What the page does then:
 *  - the report is taken as settled and read-only on the page, as the queue brings it; the page does not
 *    remember it as being edited any more and moves on to the next report; no clickable card of it is drawn;
 *  - only the refusal is said: the success toast ("included") is said only once the server has confirmed the
 *    save, so a refusal never says it, not even while the server takes its time (the save is held back for
 *    1.5 seconds before the server's refusal arrives). The sentence about this report while the member still
 *    has reports to settle at this step, the sentence about the step when everything at this step is settled.
 *    On the full-text page the toast "the full-text queue is complete" of the change of page is taken back
 *    with it;
 *  - the same hold before an answer of 200 on a task of one's own: nothing is said while the save is held,
 *    the success is said once after the answer; title/abstract page and full-text page;
 *  - the card of the settled report, opened from the list, is read-only and says the same sentence;
 *  - 1280, 800 and 390 pixels wide; the Arabic interface at 1280.
 * The accounts, the task, the team and the votes are prepared through the API; everything under test goes
 * through the page. Nothing of the refused decisions is on the server.
 *
 * Run (build/tests/test_218_settled_refusal_browser.py starts and stops an isolated server-mode instance
 * and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_REFUSAL_URL=http://127.0.0.1:<port> REVIEWFLOW_REFUSAL_DATA=<scratch data folder> \
 *   node build/tests/test_218_settled_refusal_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_REFUSAL_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_REFUSAL_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_REFUSAL_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'settled-refusal', 'artifacts');
const KEEP = process.env.REVIEWFLOW_REFUSAL_SHOTS || '';
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_REFUSAL_URL and REVIEWFLOW_REFUSAL_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const ABSTRACT = 'Background: short sleeps and changing diets are often discussed together, yet the '
  + 'evidence linking them comes from studies with very different designs. ' + 'Methods: we describe how '
  + 'reports on sleep and diet were collected, how the study designs were told apart and what each kind of '
  + 'report can and cannot say about the link between what people eat and how long they sleep.';
const TITLES = Array.from({ length: 6 }, (_, index) => `Sleep and diet report ${String(index + 1).padStart(2, '0')} for the settled check`);
const RIS = TITLES.map((title, index) => [
  'TY  - JOUR', `ID  - SETTLED${index + 1}`, `TI  - ${title}`, 'AU  - Open, Author',
  `DO  - 10.9999/settled-refusal.${index + 1}`, 'PY  - 2024', `AB  - ${ABSTRACT} ${index + 1}`, 'ER  - ', ''].join('\n')).join('\n');
const REPORTS = 6;
const LIST = '#rf-reading-list-screen';
const FULLTEXT_LIST = '#rf-reading-list-fulltext';
/* The two sentences of a settled report (the words of the Chinese interface). */
const REPORT_SAID = '该文献的筛选结果已确认，无法修改。';
const STAGE_SAID = '该阶段已完成并封存，判定为只读，不能再修改。';
const SETTLED = {completed: true, writable: false, reason: 'stage_completed_read_only'};

const results = [];
let page_ = null;
async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log('PASS', name);
  } catch (error) {
    results.push({ name, ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 14).join('\n'));
    const page = page_;
    if (page && !page.isClosed()) {
      try {
        await shot(page, 'FAIL-' + String(results.length).padStart(2, '0'));
        console.log('DIAG errors', JSON.stringify(page.pageErrors), 'console', JSON.stringify((page.consoleErrors || []).slice(-4)));
      } catch (_) { /* the page went away: nothing to add */ }
    }
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}

async function http(route, { method = 'GET', token, body, headers = {} } = {}) {
  const allHeaders = { ...headers };
  if (token) allHeaders.Authorization = 'Bearer ' + token;
  if (method !== 'GET') allHeaders['X-Request-ID'] = crypto.randomUUID();
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) { allHeaders['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  const response = await fetch(SERVER + route, { method, headers: allHeaders, body: payload });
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
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

const register = async name => {
  const account = await must('/api/auth/register', { method: 'POST', body: { username: name + '-' + hex(3), password: PASSWORD } });
  return { token: account.token, id: account.user.id, username: account.user.username };
};

/* A team task of six reports. The owner and a second member screen; the member under test is a reconciler
   who may not screen until the owner lets them (two agree: the report is settled). */
async function newTeamTask(owner, member, other) {
  const task = await must('/api/tasks', { method: 'POST', token: owner.token, body: { name: 'settled-refusal-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'settled.ris');
  await must(base + '/import', { method: 'POST', token: owner.token, body: form });
  const deadline = Date.now() + 20000;
  let articles = [];
  while (Date.now() < deadline) {
    articles = (await must(base + '/articles', { token: owner.token })).articles || [];
    if (articles.length >= REPORTS) break;
    await sleep(200);
  }
  assert.equal(articles.length, REPORTS, 'the task must hold the synthetic reports');
  const titles = Object.fromEntries(articles.map(item => [item.zotero_key, item.title]));
  const keys = TITLES.map(title => articles.find(item => item.title === title)?.zotero_key);
  assert.ok(keys.every(Boolean), 'every report is found by its title, in the order of the file');
  await must(base + '/team-progress', { token: owner.token });
  await must(base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: member.username, role: 'reconciler' } });
  await must(base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: other.username, role: 'coder' } });
  for (const [who, role] of [[owner, 'coder'], [member, 'reconciler'], [other, 'coder']]) {
    await must(`${base}/collaboration/business-role/${who.id}`, { method: 'PUT', token: owner.token, body: { business_role: role } });
  }
  for (const who of [member, other]) await must(base + '/team-progress', { token: who.token });
  return { taskId: task.task_id, base, keys, titles };
}
/* A task of one's own with the same six reports: nothing refuses a decision there. */
async function newOwnTask(owner) {
  const task = await must('/api/tasks', { method: 'POST', token: owner.token, body: { name: 'held-save-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'held.ris');
  await must(base + '/import', { method: 'POST', token: owner.token, body: form });
  const deadline = Date.now() + 20000;
  let articles = [];
  while (Date.now() < deadline) {
    articles = (await must(base + '/articles', { token: owner.token })).articles || [];
    if (articles.length >= REPORTS) break;
    await sleep(200);
  }
  assert.equal(articles.length, REPORTS, 'the task must hold the synthetic reports');
  const titles = Object.fromEntries(articles.map(item => [item.zotero_key, item.title]));
  return { taskId: task.task_id, base, keys: TITLES.map(title => articles.find(item => item.title === title)?.zotero_key), titles };
}
/* One vote of one member on one report, the way the page sends it. */
async function vote(who, base, key, decision = 'include') {
  const queue = await must(base + '/work-queue/screen?order=import', { token: who.token });
  const answer = await http(base + '/decisions', { method: 'POST', token: who.token, body: {
    zotero_key: key, decision, reason: decision === 'exclude' ? 'Not relevant' : '',
    expected_policy_version: queue.policy_version } });
  assert.equal(answer.status, 200, `${who.username} on ${key}: ${answer.text.slice(0, 300)}`);
}
/* Others agree on the reports: they are settled. */
async function settle(voters, base, keys) {
  for (const key of keys) for (const who of voters) await vote(who, base, key);
}
/* One full-text vote of one member on one report, the way the page sends it
   (the policy version comes from the workflow settings). */
async function voteFt(who, base, key, decision = 'include') {
  const settings = await must(base + '/workflow-settings', { token: who.token });
  const answer = await http(base + '/stage2/decisions', { method: 'POST', token: who.token, body: {
    zotero_key: key, decision, reason: decision === 'exclude' ? 'Not relevant' : '',
    notes: '', tags: null, expected_policy_version: settings.version } });
  assert.equal(answer.status, 200, `${who.username} on ${key} (full text): ${answer.text.slice(0, 300)}`);
}
/* Others agree on the reports at the full-text stage: they are settled. */
async function settleFt(voters, base, keys) {
  for (const key of keys) for (const who of voters) await voteFt(who, base, key);
}
/* The owner marks the full texts as retrieved, so the reports reach the full-text queue. */
async function retrieve(owner, base, keys) {
  for (const key of keys) {
    const preview = await must(base + '/review-corrections/preview', { method: 'POST', token: owner.token,
      body: { kind: 'set_retrieval', scope: { report_id: key },
        options: { status: 'retrieved', attempt_date: null, evidence: 'synthetic' } } });
    if (!preview.can_commit) {
      throw new Error(`the retrieval change of ${key} cannot be committed: ${JSON.stringify(preview).slice(0, 200)}`);
    }
    await must(base + '/review-corrections/commit', { method: 'POST', token: owner.token,
      headers: { 'Idempotency-Key': crypto.randomUUID() },
      body: { preview_id: preview.preview_id, context_version: preview.context_version } });
  }
}
const mayScreen = (owner, task, member, enabled) => must(`${task.base}/collaboration/members/${member.id}/screening`,
  { method: 'PUT', token: owner.token, body: { screening_enabled: enabled } });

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
  const file = path.join(ARTIFACTS, name + '.png');
  await page.screenshot({ path: file });
  if (KEEP) {
    fs.mkdirSync(KEEP, { recursive: true });
    fs.copyFileSync(file, path.join(KEEP, name + '.png'));
  }
  console.log('shot', name);
}
async function open(browser, token, { language = null, width = 1280, height = 900 } = {}) {
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.consoleErrors = [];
  page.on('console', message => { if (message.type() === 'error') page.consoleErrors.push(message.text().slice(0, 300)); });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  /* Every toast the page ever showed is kept with its time, also one that is gone again by the next look. */
  await page.addInitScript(() => {
    window.__saidToasts = [];
    window.__decisionPulses = [];
    new MutationObserver(records => {
      for (const record of records) for (const node of record.addedNodes) {
        if (node.matches?.('.rf-action-pulse')) window.__decisionPulses.push(node.dataset.action);
      }
    }).observe(document, {childList: true, subtree: true});
    const seen = new WeakSet();
    const collect = () => {
      const box = document.getElementById('toasts');
      if (!box) return;
      for (const node of box.querySelectorAll('.toast, .wf-decision-receipt')) {
        if (!seen.has(node)) { seen.add(node); window.__saidToasts.push([Date.now(), node.textContent]); }
      }
    };
    new MutationObserver(collect).observe(document, { childList: true, subtree: true });
    document.addEventListener('DOMContentLoaded', collect);
  });
  return page;
}
/* The success toast of a decision ("included" / "excluded", on either page). */
const SUCCESS_SAID = /已纳入《|已排除《|复筛纳入《|复筛排除《/;
const successes = said => said.filter(([, text]) => SUCCESS_SAID.test(text));
const saidOf = page => page.evaluate(() => window.__saidToasts || []);
/* The page is in the app: pick the task and go to its title/abstract page. */
async function openScreening(page, taskId) {
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
  await page.evaluate(() => go('screen'));
  await waitFor(page, () => {
    const node = document.querySelector('section.page[data-p="screen"]');
    return !!(node && node.classList.contains('on'));
  }, 'the title/abstract page is shown');
  /* The queue of the page is loaded and its first report that is not decided is drawn (or the page says
     that nothing is left). */
  await waitFor(page, id => S.screenLoadedTask === id && Array.isArray(S.articles) && S.articles.length > 0
    && $('#scrBody').getAttribute('aria-busy') !== 'true' && !/载入/.test($('#scrBody').textContent),
  'the queue is loaded', { timeout: 25000, arg: taskId });
  await page.waitForTimeout(600);
}
async function enter(page, taskId) {
  await page.goto(SERVER + '/#workspace/home');
  await openScreening(page, taskId);
}
/* What the page shows and remembers of one report (runs in the page). */
function shownOf(key) {
  const report = S.articles.find(article => article.zotero_key === key);
  return {
    report: report ? {completed: report.completed, writable: report.writable, reason: report.reason} : null,
    editing: S.screenEditingKey, shown: S.articles[S.scrIdx]?.zotero_key || null,
    cardTitle: (document.querySelector('#scrBody .scr-title-text') || {}).textContent || '',
    includeDisabled: document.getElementById('btnInc') ? document.getElementById('btnInc').disabled : null,
    toasts: [...document.querySelectorAll('#toasts .toast')].map(node => node.textContent),
    receipts: [...document.querySelectorAll('#toasts .wf-decision-receipt')].map(node => node.textContent),
    pulses: window.__decisionPulses.slice(),
    notice: (document.querySelector('.wf-readonly') || {}).textContent || '',
    completedRows: document.querySelectorAll('#rf-reading-list-screen .rf-reading-record[data-status="completed"]').length,
    saveNotice: !!document.getElementById('rfSaveQueueNotice'),
    body: (document.querySelector('#scrBody') || {}).innerText?.slice(0, 160) || '',
    scrollWidth: document.documentElement.scrollWidth, width: innerWidth,
  };
}
/* Click "Include" on the report on show and wait for the answer of the server. */
async function includeAndWait(page) {
  const waiting = page.waitForResponse(response => response.request().method() === 'POST'
    && response.url().includes('/decisions') && !response.url().includes('/batch'), { timeout: 20000 });
  await page.locator('#btnInc').click();
  const answer = await waiting;
  let detail = null;
  try { detail = (await answer.json()).detail; } catch (_) { /* not a structured answer */ }
  return { status: answer.status(), detail };
}
/* The page has heard all it will hear: its events channel is closed (the notices of the server do not
   reach it, as when they come late). */
const hearNoMore = page => page.evaluate(() => { closeEvents(); });
/* Every click waits for the page to be idle: nothing pending, nothing saving, no queue refresh. */
const pageIdle = page => waitFor(page, () => {
  const writes = typeof apiPendingWrites === 'undefined' ? 0 : apiPendingWrites;
  const saving = typeof screenSaving === 'undefined' ? false : !!screenSaving;
  const refreshing = !!(window.WorkflowControls && window.WorkflowControls.refreshing
    && window.WorkflowControls.refreshing());
  return writes === 0 && !saving && !refreshing;
}, 'the page is idle', { timeout: 15000 });
/* The page is in the app: pick the task and go to its full-text page. */
async function enterFulltext(page, taskId) {
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
  await page.evaluate(() => go('fulltext'));
  await waitFor(page, () => {
    const node = document.querySelector('section.page[data-p="fulltext"]');
    return !!(node && node.classList.contains('on'));
  }, 'the full-text page is shown');
  await waitFor(page, id => S.page === 'fulltext' && S.fulltextLoadedTask === id && Array.isArray(S.ftQueue)
    && S.ftQueue.length > 0, 'the full-text queue is loaded', { timeout: 25000, arg: taskId });
  await page.waitForTimeout(600);
}
/* What the full-text page shows and remembers of one report (runs in the page). */
function shownFt(key) {
  const report = S.ftQueue.find(article => article.zotero_key === key);
  return {
    report: report ? {completed: report.completed, writable: report.writable, reason: report.reason} : null,
    shown: curFt()?.zotero_key || null,
    docTitle: (document.getElementById('ftDocTitle') || {}).textContent || '',
    includeDisabled: document.getElementById('ftInc') ? document.getElementById('ftInc').disabled : null,
    toasts: [...document.querySelectorAll('#toasts .toast')].map(node => node.textContent),
    receipts: [...document.querySelectorAll('#toasts .wf-decision-receipt')].map(node => node.textContent),
    pulses: window.__decisionPulses.slice(),
    notice: (document.querySelector('section[data-p="fulltext"] .wf-readonly') || {}).textContent || '',
    completedRows: document.querySelectorAll('#rf-reading-list-fulltext .rf-reading-record[data-status="completed"]').length,
    saveNotice: !!document.getElementById('rfSaveQueueNotice'),
    listed: document.querySelectorAll('#rf-reading-list-fulltext .rf-reading-record').length,
    scrollWidth: document.documentElement.scrollWidth, width: innerWidth,
  };
}
/* Click "Include" on the full-text page and wait for the answer of the server. */
async function includeAndWaitFt(page) {
  const waiting = page.waitForResponse(response => response.request().method() === 'POST'
    && response.url().includes('/stage2/decisions') && !response.url().includes('/batch'), { timeout: 20000 });
  await page.locator('#ftInc').click();
  const answer = await waiting;
  let detail = null;
  try { detail = (await answer.json()).detail; } catch (_) { /* not a structured answer */ }
  return { status: answer.status(), detail };
}
/* The rows of the full-text list live in a toggleable panel; open it once. */
const openFtList = async page => {
  const expanded = await page.evaluate(() => document.getElementById('ftQueueToggle')
    ?.getAttribute('aria-expanded') === 'true');
  if (!expanded) await page.locator('#ftQueueToggle').click();
  await waitFor(page, () => document.querySelectorAll('#rf-reading-list-fulltext .rf-reading-record').length > 0,
    'the full-text list shows its rows');
};

/* The server is slow: the save of the click is held back for a while (the request is intercepted and let
   through later), then the server answers as it would. What the page says meanwhile is looked at twice
   (around 0.7 and 1.3 seconds after the click) and kept in a shot; what it said from the click on is in
   window.__saidToasts. kind: 'screen' (title/abstract page) or 'fulltext'. */
async function clickHeld(page, kind, key, { ms = 1500, name = 'held' } = {}) {
  const screen = kind === 'screen';
  const matcher = url => url.pathname.endsWith(screen ? '/decisions' : '/stage2/decisions');
  const hold = async route => { await sleep(ms); await route.continue().catch(() => {}); };
  const look = () => page.evaluate(screen ? shownOf : shownFt, key);
  await page.route(matcher, hold);
  try {
    const clicking = screen ? includeAndWait(page) : includeAndWaitFt(page);
    await page.waitForTimeout(Math.round(ms * 0.45));
    const during = await look();
    await shot(page, 'held-' + name);
    await page.waitForTimeout(Math.round(ms * 0.4));
    const stillHeld = await look();
    const answer = await clicking;
    return { during, stillHeld, answer };
  } finally {
    await page.unroute(matcher, hold).catch(() => {});
  }
}

async function finish(browser) {
  await browser.close();
  const failed = results.filter(result => result.ok === false);
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, failed: failed.length }));
  if (failed.length) process.exit(1);
}

/* ---------- the checks ---------- */
async function main() {
  const browser = await chromium.launch();
  const owner = await register('refusal-owner'), member = await register('refusal-member'), other = await register('refusal-other');
  const task = await newTeamTask(owner, member, other);
  const [first, second, third, ...tail] = task.keys;
  const titleOf = key => task.titles[key];
  const REFUSAL = 'stage_completed_read_only';
  /* The row of a report in the list. Right after the import the queue of a team task comes without the
     summaries of its reports, so a row shows the key of the report until the queue is read again; later it
     shows the title. Either one finds the row. */
  const rowText = key => new RegExp([titleOf(key), key].map(text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'));
  const rowOf = (page, key) => page.locator(LIST + ' .rf-reading-record', { hasText: rowText(key) }).first();
  /* Open a report from the list: its row is clicked (the row of the report that is already on show does
     nothing, and a click while another report is opening is ignored), so another report is opened first. */
  const openFromList = async (page, key, otherKey) => {
    await rowOf(page, otherKey).click();
    await waitFor(page, title => (document.querySelector('#scrBody .scr-title-text')?.textContent || '') === title,
      'the other report is on show', { arg: titleOf(otherKey) });
    await page.waitForTimeout(500);
    await rowOf(page, key).click();
    await waitFor(page, title => (document.querySelector('#scrBody .scr-title-text')?.textContent || '') === title,
      'the report is on show', { arg: titleOf(key) });
    await page.waitForTimeout(500);
  };
  /* Open a settled report from the list and wait until its card is read-only. */
  const openSettled = async (page, key) => {
    await rowOf(page, key).click();
    await waitFor(page, title => (document.querySelector('#scrBody .scr-title-text')?.textContent || '') === title,
      'the report is on show', { arg: titleOf(key) });
    await waitFor(page, () => document.getElementById('btnInc')?.disabled === true, 'the card of the settled report is read-only');
    return page.evaluate(shownOf, key);
  };
  /* The page under test just before the click: the report is on show and the page thinks it can be decided. */
  const readyToClick = async (page, key, label) => {
    const found = await page.evaluate(shownOf, key);
    note(label, found);
    assert.equal(found.shown, key, 'the report is on show');
    assert.equal(found.includeDisabled, false, 'the page shows the report as one that can be decided');
  };

  /* ===== 1. the scene of the bug: the member may not screen yet when they open the report ===== */
  const page = await open(browser, member.token);
  page_ = page;
  await enter(page, task.taskId);
  await waitFor(page, () => S.screeningEnabled === false, 'the member may not screen yet');
  await openFromList(page, first, second);
  let found = await page.evaluate(shownOf, first);
  note('the member who may not screen yet opened a report', found);
  assert.equal(found.editing, first, 'the page remembers the report as being edited');
  /* Two other members agree on it meanwhile: it is settled. Then the owner lets the member screen; the
     page hears of it and loads its queue again. */
  await settle([owner, other], task.base, [first]);
  await mayScreen(owner, task, member, true);
  /* The page gets its time to hear of it. It keeps the report as "being edited" with what it read before:
     the card still looks like one that can be decided. */
  await page.waitForTimeout(4000);
  found = await page.evaluate(shownOf, first);
  note('after the owner let the member screen', { ...found, screening: await page.evaluate(() => S.screeningEnabled) });
  if (found.shown !== first || found.includeDisabled !== false) throw new Error('the page learned that the report was settled; see the notes');
  await hearNoMore(page);

  await check('a decision on a report that was settled meanwhile is refused; only the refusal is said, about this report; the report is read-only on the page and the page moved on',
    async () => {
      page_ = page;
      /* The server takes its time (1.5 seconds) before it refuses. */
      const { during, stillHeld, answer } = await clickHeld(page, 'screen', first, { name: '409-screen-1280' });
      note('while the server takes its time before the refusal (title page)', { during, stillHeld });
      assert.equal(answer.status, 409, 'the server refuses the decision');
      assert.equal(answer.detail?.code, REFUSAL, JSON.stringify(answer.detail));
      assert.equal(answer.detail?.message_key, 'team.reference_settled_read_only', 'the server speaks of the report: others are left at this step');
      assert.deepEqual(answer.detail?.item_keys, [first]);
      await waitFor(page, key => S.articles.find(article => article.zotero_key === key)?.completed === true,
        'the page takes the report as settled', { timeout: 10000, arg: first });
      found = await page.evaluate(shownOf, first);
      note('after the refusal (1280)', found);
      await page.waitForTimeout(450);            // the toast finishes sliding in
      await shot(page, 'refusal-1280');
      assert.deepEqual(found.report, SETTLED, 'the report is as the queue brings a settled one');
      assert.equal(found.editing, null, 'the page does not remember the settled report as being edited');
      assert.notEqual(found.shown, first, 'the page moved on to the next report');
      assert.notEqual(found.cardTitle, titleOf(first), 'no clickable card of the settled report is drawn');
      assert.equal(found.includeDisabled, false, 'the next report can be decided');
      assert.equal(found.saveNotice, false, 'nothing is left as "not saved"');
      assert.deepEqual(found.toasts, [REPORT_SAID], 'one sentence: the refusal, about this report');
      assert.equal(found.completedRows, 1, 'the list shows the report as completed');
      for (const [label, look] of [['0.7 s', during], ['1.3 s', stillHeld]]) {
        assert.deepEqual(look.toasts.filter(text => SUCCESS_SAID.test(text)), [], label + ' after the click, the save still held: no success toast is on show');
        assert.notEqual(look.shown, first, label + ': the page changed to the next report at once, as before');
      }
      assert.deepEqual(successes(await saidOf(page)), [], 'the success was never said, from the click on');
      assert.deepEqual(page.pageErrors, [], 'no script error');
    });

  await check('the card of the settled report, opened from the list, is read-only and says so; 800 and 390 pixels wide', async () => {
    page_ = page;
    const card = await openSettled(page, first);
    assert.equal(card.includeDisabled, true, 'its buttons cannot be clicked');
    assert.ok(card.notice.includes(REPORT_SAID), 'the card says that this report is settled: ' + card.notice);
    assert.ok(!card.notice.includes('stage_completed_read_only'), 'the reason is said in words, not as its code: ' + card.notice);
    await shot(page, 'read-only-1280');
    for (const [width, name] of [[800, 'read-only-800'], [390, 'read-only-390']]) {
      await page.setViewportSize({ width, height: 900 });
      await page.waitForTimeout(500);
      const shape = await page.evaluate(shownOf, first);
      assert.equal(shape.cardTitle, titleOf(first), width + ': the card is still on show');
      assert.equal(shape.includeDisabled, true, width + ': still read-only');
      assert.ok(shape.scrollWidth <= shape.width, width + ': the page does not scroll sideways');
      await shot(page, name);
    }
    await page.context().close();
  });

  /* ===== 2. the Arabic interface: the next report on a page that hears no more =====
     A report counts as settled when the members who screen at that moment agree (two of them); so the
     member under test is taken off screening while the two others vote, and let back before the click. */
  await check('the Arabic interface: the refusal and the read-only card say it in Arabic', async () => {
    const arabic = await open(browser, member.token, { language: 'ar' });
    page_ = arabic;
    await enter(arabic, task.taskId);
    await hearNoMore(arabic);
    await waitFor(arabic, key => S.articles[S.scrIdx]?.zotero_key === key, 'the next report is on show', { arg: second });
    const said = await arabic.evaluate(sentence => window.RFArabic?.get(sentence), REPORT_SAID);
    assert.ok(said && !/[A-Za-z]/.test(said), 'the Arabic words of the sentence: ' + said);
    await mayScreen(owner, task, member, false);
    await settle([owner, other], task.base, [second]);
    await mayScreen(owner, task, member, true);
    await readyToClick(arabic, second, 'before the click (Arabic)');
    const answer = await includeAndWait(arabic);
    assert.equal(answer.status, 409);
    assert.equal(answer.detail?.message_key, 'team.reference_settled_read_only');
    await waitFor(arabic, key => S.articles.find(article => article.zotero_key === key)?.completed === true,
      'the page takes the report as settled', { timeout: 10000, arg: second });
    const after = await arabic.evaluate(shownOf, second);
    note('after the refusal (Arabic, 1280)', after);
    await arabic.waitForTimeout(450);           // the toast finishes sliding in
    await shot(arabic, 'refusal-ar-1280');
    assert.deepEqual(after.report, SETTLED);
    assert.equal(after.toasts.length, 1, 'one sentence only');
    assert.equal(after.toasts[0], said, 'the refusal is said in Arabic');
    const card = await openSettled(arabic, second);
    assert.ok(card.notice.includes(said), 'the card says it in Arabic: ' + card.notice);
    assert.ok(card.scrollWidth <= card.width, 'the page does not scroll sideways');
    await shot(arabic, 'read-only-ar-1280');
    assert.deepEqual(arabic.pageErrors, [], 'no script error on the Arabic interface');
    await arabic.context().close();
  });

  /* ===== 3. everything at this step is settled: the refusal speaks of the step =====
     With the member off screening the two others settle the last three reports; the member's page loads
     then: the third report is the only one left on it. The others settle that one too, the member is let
     back, and clicks. */
  await mayScreen(owner, task, member, false);
  await settle([owner, other], task.base, tail);
  const late = await open(browser, member.token);
  await enter(late, task.taskId);
  await hearNoMore(late);
  await waitFor(late, key => S.articles[S.scrIdx]?.zotero_key === key, 'the third report is on show', { arg: third });
  await settle([owner, other], task.base, [third]);
  await mayScreen(owner, task, member, true);

  await check('when everything at this step is settled the refusal speaks of the step, and the page shows the step as done', async () => {
    page_ = late;
    await readyToClick(late, third, 'before the click, everything else is settled (1280)');
    const answer = await includeAndWait(late);
    assert.equal(answer.status, 409);
    assert.equal(answer.detail?.code, REFUSAL);
    assert.equal(answer.detail?.message_key, 'team.stage_completed_read_only', 'the server speaks of the step: nothing is left');
    await waitFor(late, key => S.articles.find(article => article.zotero_key === key)?.completed === true && S.scrIdx === -1,
      'the page takes the report as settled and has nothing left', { timeout: 10000, arg: third });
    const after = await late.evaluate(shownOf, third);
    note('after the refusal, everything settled (1280)', after);
    await late.waitForTimeout(450);            // the toast finishes sliding in
    await shot(late, 'stage-done-1280');
    assert.deepEqual(after.report, SETTLED);
    assert.equal(after.editing, null);
    assert.equal(after.includeDisabled, null, 'no card: nothing can be clicked');
    assert.ok(after.body.includes('初筛已完成'), 'the page says that the screening is done: ' + after.body);
    assert.deepEqual(after.toasts, [STAGE_SAID], 'one sentence: the refusal, about the step');
    assert.equal(after.saveNotice, false);
    assert.deepEqual(late.pageErrors, [], 'no script error');
    await late.context().close();
  });

  await check('the card of a settled report, opened from the list when the step is done, is read-only and speaks of the step', async () => {
    const fresh = await open(browser, member.token);
    page_ = fresh;
    await enter(fresh, task.taskId);
    await waitFor(fresh, () => S.scrIdx === -1, 'nothing is left to decide on a page that has just loaded');
    const card = await openSettled(fresh, third);
    assert.ok(card.notice.includes(STAGE_SAID), 'the card says that the step is completed: ' + card.notice);
    await shot(fresh, 'read-only-stage-done-1280');
    assert.deepEqual(fresh.pageErrors, [], 'no script error');
    await fresh.context().close();
  });

  await check('nothing of the refused decisions is on the server', async () => {
    for (const [who, count] of [[member, 0], [owner, REPORTS], [other, REPORTS]]) {
      const saved = await must(task.base + '/decisions', { token: who.token });
      assert.equal((saved.decisions || []).length, count, who.username + ': only the votes made through the API');
    }
    const queue = await must(task.base + '/work-queue/screen?order=import', { token: member.token });
    assert.equal(queue.pending, 0, 'nothing is left for the member at this step');
    assert.ok(queue.queue.every(item => item.completed === true && item.writable === false && item.reason === REFUSAL));
  });

  /* ===== 4. the full-text page: the same refusal, one step later =====
     A second task holds the same six reports. They all pass the title stage (two votes each) and their
     full texts are marked as retrieved, so the member's full-text queue holds all six. The scene mirrors
     the title/abstract one: the member may not screen yet, opens a report from the list, the others
     settle it at the full-text stage, the owner lets the member screen, the page still shows the report
     as one that can be decided. The full-text page keeps no "being edited" key of its own: the open
     report is the one the page shows (curFt), and "the page moved on" is the check in its place. */
  const ftTask = await newTeamTask(owner, member, other);
  /* Marking the full texts as retrieved is a reconciler action (the owner takes that role in this task),
     and a team task takes it only while every stage is paused: pause, mark, write the settings back as
     they were. The title stage is then settled with two votes each, and the full-text queue is full. */
  await must(ftTask.base + '/collaboration/business-role/' + owner.id,
    { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
  await mayScreen(owner, ftTask, owner, true);
  const [ftFirst, ftSecond, ftThird, ...ftTail] = ftTask.keys;
  const titleOfFt = key => ftTask.titles[key];
  const ftSettings = await must(ftTask.base + '/workflow-settings', { token: owner.token });
  const ftOriginal = JSON.parse(JSON.stringify(ftSettings.stages));
  const ftPaused = JSON.parse(JSON.stringify(ftOriginal));
  for (const stage of ['screen', 'fulltext', 'coding']) ftPaused[stage].mode = 'paused';
  await must(ftTask.base + '/workflow-settings', { method: 'PUT', token: owner.token,
    body: { expected_version: ftSettings.version, stages: ftPaused } });
  await retrieve(owner, ftTask.base, ftTask.keys);
  const ftFresh = await must(ftTask.base + '/workflow-settings', { token: owner.token });
  await must(ftTask.base + '/workflow-settings', { method: 'PUT', token: owner.token,
    body: { expected_version: ftFresh.version, stages: ftOriginal } });
  await settle([owner, other], ftTask.base, ftTask.keys);
  const ftQueue = await must(ftTask.base + '/work-queue/fulltext?order=import', { token: member.token });
  assert.equal(ftQueue.pending, REPORTS, 'the member has the whole queue for the full-text stage');
  const rowTextFt = key => new RegExp([titleOfFt(key), key].map(text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'));
  const rowFtOf = (page, key) => page.locator(FULLTEXT_LIST + ' .rf-reading-record', { hasText: rowTextFt(key) }).first();
  const openFtFromList = async (page, key) => {
    await pageIdle(page);
    await rowFtOf(page, key).click();
    await waitFor(page, title => (document.getElementById('ftDocTitle')?.textContent || '') === title,
      'the report is on show on the full-text page', { arg: titleOfFt(key) });
    await pageIdle(page);
    await page.waitForTimeout(400);
  };

  const ftPage = await open(browser, member.token);
  page_ = ftPage;
  await enterFulltext(ftPage, ftTask.taskId);
  await waitFor(ftPage, () => S.screeningEnabled === false, 'the member may not screen yet');
  await openFtList(ftPage);
  await openFtFromList(ftPage, ftFirst);
  let ftFound = await ftPage.evaluate(shownFt, ftFirst);
  note('the member who may not screen yet opened a full-text report', ftFound);
  assert.equal(ftFound.shown, ftFirst, 'the page shows the opened report');
  assert.equal(ftFound.includeDisabled, false, 'the page shows the report as one that can be decided');
  /* The two screeners settle it at the full-text stage meanwhile; then the owner lets the member screen.
     The page gets its time to hear of it; its events channel is cut afterwards, as when the notice comes
     late. */
  await settleFt([owner, other], ftTask.base, [ftFirst]);
  await mayScreen(owner, ftTask, member, true);
  await ftPage.waitForTimeout(4000);
  ftFound = await ftPage.evaluate(shownFt, ftFirst);
  note('after the owner let the member screen (full text)',
    { ...ftFound, screening: await ftPage.evaluate(() => S.screeningEnabled) });
  if (ftFound.shown !== ftFirst || ftFound.includeDisabled !== false) {
    throw new Error('the page learned that the report was settled; see the notes');
  }
  await hearNoMore(ftPage);
  await pageIdle(ftPage);

  await check('a full-text decision on a report that was settled meanwhile is refused; only the refusal is said, about this report; the report is read-only and the page moved on; 1280 pixels wide',
    async () => {
      page_ = ftPage;
      /* The server takes its time (1.5 seconds) before it refuses. */
      const { during, stillHeld, answer } = await clickHeld(ftPage, 'fulltext', ftFirst, { name: '409-fulltext-1280' });
      note('while the server takes its time before the refusal (full text)', { during, stillHeld });
      assert.equal(answer.status, 409, 'the server refuses the decision');
      assert.equal(answer.detail?.code, REFUSAL, JSON.stringify(answer.detail));
      assert.equal(answer.detail?.message_key, 'team.reference_settled_read_only',
        'the server speaks of the report: others are left at this step');
      assert.deepEqual(answer.detail?.item_keys, [ftFirst]);
      await waitFor(ftPage, key => S.ftQueue.find(article => article.zotero_key === key)?.completed === true,
        'the page takes the report as settled', { timeout: 10000, arg: ftFirst });
      ftFound = await ftPage.evaluate(shownFt, ftFirst);
      note('after the refusal on the full-text page (1280)', ftFound);
      await ftPage.waitForTimeout(450);            // the toast finishes sliding in
      await shot(ftPage, 'refusal-fulltext-1280');
      assert.deepEqual(ftFound.report, SETTLED, 'the report is as the queue brings a settled one');
      assert.notEqual(ftFound.shown, ftFirst, 'the page moved on to the next report');
      assert.equal(ftFound.docTitle !== titleOfFt(ftFirst), true, 'no card of the settled report is drawn');
      assert.equal(ftFound.includeDisabled, false, 'the next report can be decided');
      assert.equal(ftFound.saveNotice, false, 'nothing is left as "not saved"');
      assert.deepEqual(ftFound.toasts, [REPORT_SAID], 'one sentence: the refusal, about this report');
      assert.equal(ftFound.completedRows, 1, 'the list shows the report as completed');
      for (const [label, look] of [['0.7 s', during], ['1.3 s', stillHeld]]) {
        assert.deepEqual(look.toasts.filter(text => SUCCESS_SAID.test(text)), [], label + ' after the click, the save still held: no success toast is on show');
        assert.notEqual(look.shown, ftFirst, label + ': the page changed to the next report at once, as before');
      }
      assert.deepEqual(successes(await saidOf(ftPage)), [], 'the success was never said, from the click on');
      assert.deepEqual(ftPage.pageErrors, [], 'no script error');
    });

  await check('the card of the settled report on the full-text page, opened from the list, is read-only and says so; 800 and 390 pixels wide', async () => {
    page_ = ftPage;
    await openFtList(ftPage);
    await openFtFromList(ftPage, ftFirst);
    await waitFor(ftPage, () => document.getElementById('ftInc')?.disabled === true,
      'the card of the settled report is read-only');
    const card = await ftPage.evaluate(shownFt, ftFirst);
    note('the settled report opened from the full-text list (1280)', card);
    assert.equal(card.includeDisabled, true, 'its buttons cannot be clicked');
    assert.ok(card.notice.includes(REPORT_SAID), 'the card says that this report is settled: ' + card.notice);
    assert.ok(!card.notice.includes('stage_completed_read_only'), 'the reason is said in words, not as its code: ' + card.notice);
    await shot(ftPage, 'read-only-fulltext-1280');
    for (const [width, name] of [[800, 'read-only-fulltext-800'], [390, 'read-only-fulltext-390']]) {
      await ftPage.setViewportSize({ width, height: 900 });
      await ftPage.waitForTimeout(500);
      const shape = await ftPage.evaluate(shownFt, ftFirst);
      assert.equal(shape.docTitle, titleOfFt(ftFirst), width + ': the card is still on show');
      assert.equal(shape.includeDisabled, true, width + ': still read-only');
      assert.ok(shape.scrollWidth <= shape.width, width + ': the page does not scroll sideways');
      await shot(ftPage, name);
    }
    await ftPage.context().close();
  });

  /* ===== 5. the Arabic interface on the full-text page ===== */
  await check('the Arabic interface on the full-text page: the refusal is said in Arabic', async () => {
    const arabic = await open(browser, member.token, { language: 'ar' });
    page_ = arabic;
    await enterFulltext(arabic, ftTask.taskId);
    await hearNoMore(arabic);
    await waitFor(arabic, key => curFt()?.zotero_key === key, 'the next report is on show',
      { timeout: 10000, arg: ftSecond });
    await pageIdle(arabic);
    const said = await arabic.evaluate(sentence => window.RFArabic?.get(sentence), REPORT_SAID);
    assert.ok(said && !/[A-Za-z]/.test(said), 'the Arabic words of the sentence: ' + said);
    await mayScreen(owner, ftTask, member, false);
    await settleFt([owner, other], ftTask.base, [ftSecond]);
    await mayScreen(owner, ftTask, member, true);
    const before = await arabic.evaluate(shownFt, ftSecond);
    note('before the click (full text, Arabic)', before);
    assert.equal(before.shown, ftSecond, 'the report is on show');
    assert.equal(before.includeDisabled, false, 'the page shows the report as one that can be decided');
    const answer = await includeAndWaitFt(arabic);
    assert.equal(answer.status, 409);
    assert.equal(answer.detail?.message_key, 'team.reference_settled_read_only');
    await waitFor(arabic, key => S.ftQueue.find(article => article.zotero_key === key)?.completed === true,
      'the page takes the report as settled', { timeout: 10000, arg: ftSecond });
    const after = await arabic.evaluate(shownFt, ftSecond);
    note('after the refusal (full text, Arabic, 1280)', after);
    await arabic.waitForTimeout(450);            // the toast finishes sliding in
    await shot(arabic, 'refusal-fulltext-ar-1280');
    assert.deepEqual(after.report, SETTLED);
    assert.equal(after.toasts.length, 1, 'one sentence only');
    assert.equal(after.toasts[0], said, 'the refusal is said in Arabic');
    assert.deepEqual(arabic.pageErrors, [], 'no script error on the Arabic interface');
    await arabic.context().close();
  });

  /* ===== 6. everything at the full-text step is settled: the refusal speaks of the step =====
     With the member off screening the two others settle all the reports but the last one; the member's
     page loads then and shows that one. The others settle it too, the member is let back, and clicks. */
  await mayScreen(owner, ftTask, member, false);
  await settleFt([owner, other], ftTask.base, ftTail);
  const ftLate = await open(browser, member.token);
  await enterFulltext(ftLate, ftTask.taskId);
  await hearNoMore(ftLate);
  await waitFor(ftLate, key => curFt()?.zotero_key === key, 'the last report is on show',
    { timeout: 10000, arg: ftThird });
  await settleFt([owner, other], ftTask.base, [ftThird]);
  await mayScreen(owner, ftTask, member, true);

  await check('when everything at the full-text step is settled the refusal speaks of the step, and the page shows the step as done', async () => {
    page_ = ftLate;
    const found = await ftLate.evaluate(shownFt, ftThird);
    note('before the click, everything else is settled (full text, 1280)', found);
    assert.equal(found.shown, ftThird, 'the report is on show');
    assert.equal(found.includeDisabled, false, 'the page shows the report as one that can be decided');
    const answer = await includeAndWaitFt(ftLate);
    assert.equal(answer.status, 409);
    assert.equal(answer.detail?.code, REFUSAL);
    assert.equal(answer.detail?.message_key, 'team.stage_completed_read_only', 'the server speaks of the step: nothing is left');
    await waitFor(ftLate, () => S.ftQueue.every(article => article.completed === true),
      'the page takes the whole full-text step as settled', { timeout: 10000 });
    const after = await ftLate.evaluate(shownFt, ftThird);
    note('after the refusal, the whole full-text step is settled (1280)', after);
    await ftLate.waitForTimeout(450);            // the toast finishes sliding in
    await shot(ftLate, 'stage-done-fulltext-1280');
    assert.deepEqual(after.report, SETTLED);
    /* The empty full-text card keeps its buttons (disabled) instead of going away. The toast of the change
       of page ("the queue is complete") is taken back when the server refuses the decision, and the success
       toast is never said (it is said only once the server has confirmed a save): the refusal stands alone. */
    assert.equal(after.includeDisabled, true, 'the empty card cannot be clicked');
    assert.deepEqual(after.toasts, [STAGE_SAID],
      'one sentence: the refusal; the completion toast of the change of page is taken back, nothing beside it');
    assert.deepEqual(successes(await saidOf(ftLate)), [], 'the success was never said, from the click on');
    assert.equal(after.saveNotice, false);
    assert.deepEqual(ftLate.pageErrors, [], 'no script error');
    await ftLate.context().close();
  });

  await check('nothing of the refused full-text decisions is on the server', async () => {
    for (const [who, count] of [[member, 0], [owner, REPORTS], [other, REPORTS]]) {
      const saved = await must(ftTask.base + '/stage2/decisions', { token: who.token });
      assert.equal((saved.decisions || []).length, count, who.username + ': only the votes made through the API');
    }
    const queue = await must(ftTask.base + '/work-queue/fulltext?order=import', { token: member.token });
    assert.equal(queue.pending, 0, 'nothing is left for the member at this step');
    assert.ok(queue.queue.every(item => item.completed === true && item.writable === false && item.reason === REFUSAL));
  });

  /* ===== 7. the server is slow and then saves: the success is said once, after the answer =====
     A task of one's own. The save of the click is held back 1.5 seconds and then let through: the server
     answers 200. Nothing is said while the save is held; the success is said once the answer is in. A second
     report is included at the title stage through the API, so that the full-text queue holds two reports and
     the page has a next one to change to. */
  const own = await newOwnTask(owner);
  const [ownFirst] = own.keys;
  await vote(owner, own.base, own.keys[1]);
  const ownPage = await open(browser, owner.token);
  page_ = ownPage;
  await enter(ownPage, own.taskId);
  await pageIdle(ownPage);
  const ownTold = successes(await saidOf(ownPage)).length;

  await check('the server is slow and then saves (title page): nothing is said while the save is held back; the answer 200 says "included" once, after it',
    async () => {
      page_ = ownPage;
      const pulses = await ownPage.evaluate(() => window.__decisionPulses.length);
      const { during, stillHeld, answer } = await clickHeld(ownPage, 'screen', ownFirst, { name: '200-screen-1280' });
      note('while the server is slow before it saves (title page)', { during, stillHeld });
      await pageIdle(ownPage);
      await ownPage.waitForTimeout(450);           // the toast finishes sliding in
      const after = await ownPage.evaluate(shownOf, ownFirst);
      note('after the answer 200 (title page)', after);
      await shot(ownPage, 'released-200-screen-1280');
      const said = '✓ 已纳入《' + own.titles[ownFirst].slice(0, 22) + '…》';
      assert.equal(answer.status, 200, 'the server saves the decision');
      for (const [label, look] of [['0.7 s', during], ['1.3 s', stillHeld]]) {
        assert.deepEqual(look.toasts.filter(text => SUCCESS_SAID.test(text)), [], label + ' after the click, the save still held: no success toast is on show');
        assert.notEqual(look.shown, ownFirst, label + ': the page changed to the next report at once, as before');
      }
      assert.equal(during.pulses.length, pulses);
      assert.equal(stillHeld.pulses.length, pulses);
      assert.deepEqual(after.pulses.slice(pulses), ['include'], 'one inclusion pulse after confirmation');
      assert.deepEqual(after.toasts, [], 'no duplicate visual toast');
      assert.deepEqual(after.receipts, [said], 'one accessible receipt with the saved title');
      assert.deepEqual(successes(await saidOf(ownPage)).slice(-1).map(([, text]) => text), [said], 'said once in all');
      assert.equal(successes(await saidOf(ownPage)).length, ownTold + 1, 'and nothing else of the kind was said');
      assert.deepEqual(ownPage.pageErrors, [], 'no script error');
    });

  await check('the server is slow and then saves (full-text page): nothing is said while the save is held back; the answer 200 says "included" once, after it',
    async () => {
      page_ = ownPage;
      await pageIdle(ownPage);
      await ownPage.evaluate(() => go('fulltext'));
      await waitFor(ownPage, () => document.querySelector('section.page[data-p="fulltext"]')?.classList.contains('on'), 'the full-text page is shown');
      await waitFor(ownPage, id => S.page === 'fulltext' && S.fulltextLoadedTask === id && Array.isArray(S.ftQueue) && S.ftQueue.length > 1
        && document.getElementById('ftInc') && !document.getElementById('ftInc').disabled, 'the full-text queue is loaded', { timeout: 25000, arg: own.taskId });
      await ownPage.waitForTimeout(600);
      await pageIdle(ownPage);
      /* The success of the title page (said after its answer, on show for 4.5 seconds) must have gone before
         this click: what is on show from here on is this page's own. */
      await waitFor(ownPage, () => !document.querySelector('#toasts .toast, #toasts .wf-decision-receipt'), 'the title page receipt has gone', { timeout: 8000 });
      await pageIdle(ownPage);
      const key = await ownPage.evaluate(() => curFt()?.zotero_key);
      assert.ok(key, 'a full-text report is on show');
      const told = successes(await saidOf(ownPage)).length;
      const pulses = await ownPage.evaluate(() => window.__decisionPulses.length);
      const { during, stillHeld, answer } = await clickHeld(ownPage, 'fulltext', key, { name: '200-fulltext-1280' });
      note('while the server is slow before it saves (full text)', { during, stillHeld });
      await pageIdle(ownPage);
      await ownPage.waitForTimeout(450);
      const after = await ownPage.evaluate(shownFt, key);
      note('after the answer 200 (full text)', after);
      await shot(ownPage, 'released-200-fulltext-1280');
      const said = '✓ 复筛纳入《' + own.titles[key].slice(0, 22) + '…》';
      assert.equal(answer.status, 200, 'the server saves the decision');
      for (const [label, look] of [['0.7 s', during], ['1.3 s', stillHeld]]) {
        assert.deepEqual(look.toasts.filter(text => SUCCESS_SAID.test(text)), [], label + ' after the click, the save still held: no success toast is on show');
        assert.notEqual(look.shown, key, label + ': the page changed to the next report at once, as before');
      }
      assert.equal(during.pulses.length, pulses);
      assert.equal(stillHeld.pulses.length, pulses);
      assert.deepEqual(after.pulses.slice(pulses), ['include'], 'one inclusion pulse after confirmation');
      assert.deepEqual(after.toasts, [], 'no duplicate visual toast');
      assert.deepEqual(after.receipts, [said], 'one accessible receipt with the saved title');
      assert.deepEqual(successes(await saidOf(ownPage)).slice(-1).map(([, text]) => text), [said], 'said once in all');
      assert.equal(successes(await saidOf(ownPage)).length, told + 1, 'and nothing else of the kind was said');
      assert.deepEqual(ownPage.pageErrors, [], 'no script error');
      await ownPage.context().close();
    });

  await check('the two slow saves are on the server, each once', async () => {
    const saved = await must(own.base + '/decisions', { token: owner.token });
    assert.ok((saved.decisions || []).some(item => item.zotero_key === ownFirst && item.decision === 'include'), 'the title decision of the page is on the server');
    const savedFt = await must(own.base + '/stage2/decisions', { token: owner.token });
    assert.equal((savedFt.decisions || []).length, 1, 'the full-text decision of the page is on the server');
  });

  await finish(browser);
}

main().catch(error => {
  console.error((error && error.stack) || error);
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length,
    failed: results.filter(result => result.ok === false).length + 1 }));
  process.exit(1);
});
