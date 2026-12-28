'use strict';
/*
 * Real-browser acceptance: the article tags on the conflict adjudication page.
 *
 * A real team task built through the product's own interfaces: the owner (from here on the
 * arbitrator) invites two screeners; each screener tags and votes; every stage is paused; the
 * arbitrator tags under the stage of the adjudication page, which the server lets through on the
 * right to adjudicate alone; the arbitrator opens the adjudication page. Everything under test
 * goes through the pages.
 *
 * Run (the gate file build/tests/test_218_article_tags_browser.py starts and stops an isolated
 * server-mode instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_PLAYWRIGHT=<playwright package> PLAYWRIGHT_BROWSERS_PATH=<browser cache>
 *   REVIEWFLOW_TAGS_URL=http://127.0.0.1:<port> REVIEWFLOW_TAGS_DATA=<scratch data folder>
 *   REVIEWFLOW_TAGS_ARTIFACTS=<folder for the screenshots> node build/tests/test_218_article_tags_browser_arbitration.cjs
 * With REVIEWFLOW_TAGS_OFF=1 the instance was started with the switch really off: only the
 * checks of that case run (the page has nothing of the tags, asks nothing, decides as before).
 * With REVIEWFLOW_TAGS_SHOTS=<folder> the screenshots are copied there as well.
 *
 * Covered:
 *  1) before the conclusion: no reveal is asked, no panel, and no tag of either screener is
 *     anywhere on the page (not on a row, not under the title, no box ticked); the name of a tag
 *     that was taken out of use after a screener tagged with it is not in the text of the page;
 *     the rows carry the arbitrator's own tags and no other;
 *  2) 800 and 390 pixels wide: the block is on the card, the list (a panel of its own there) shows
 *     the tags of a row on one line, the search finds the report by that tag, and nothing runs out
 *     of the page sideways;
 *  3) the tag block sits on the arbitration card under the abstract, before the note row;
 *  4) the tag groups of the filter panel count the rows of the list, with "untagged"; picking a
 *     tag narrows the list; the counts are the arbitrator's own;
 *  5) the quick search finds a report by the name of a tag the arbitrator put on it, and never
 *     by a tag only a screener put on it;
 *  6) a tick on the card is saved: the request goes under the stage of the adjudication page, the
 *     server answers 200, the tick stays, the row and the line under the title show the tag at
 *     once, and the tag group of the filter panel counts it;
 *  7) the tag is still there after a reload of the page;
 *  8) the tag group of the filter panel narrows the list to that report;
 *  9) the quick search finds that report by the name of that tag;
 * 10) the tick taken off on the card in a list narrowed by that tag: the row leaves, the card
 *     stays on the report, and the list says so;
 * 11) the condition unticked: the list is whole again and nothing on the page remembers the tag;
 * 12) a refusal of the server, made once by holding back the one save request and answering it
 *     as the server answers a task that is read-only (409): the tick goes back, the block says why,
 *     the row does not learn it, no page error; the hold is taken off at once;
 * 13) 390 pixels wide: after a save the card shows its tick and the row its tag;
 * 14) the conclusion: the panel of the original screening decisions carries each screener's tags
 *     on that screener's line; a tag out of use is grey and says so;
 * 15) the other conflicts stay blind after that conclusion;
 * 16) 800 and 390 pixels wide after the conclusion: the panel of the original decisions carries
 *     the tags of the screeners, and the tag groups of the filter panel count the tags of the
 *     arbitrator only;
 * 17) the Arabic interface: the block from right to left, the panel with the tags, no script error;
 * 18) after the archive: a report in effect has no box on its card, the line under its title
 *     shows the arbitrator's tags; the tags on the page are the arbitrator's own;
 * 19) a server whose /api/runtime does not report the switch: nothing of the tags, nothing asked;
 * 20) no uncaught page error.
 *
 * Playwright 1.64 does not await async predicates in waitForFunction; every wait below polls
 * page.evaluate explicitly. Nothing is clicked while the page is busy with a write.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_TAGS_URL || '').replace(/\/$/, '');
const ARTIFACTS = process.env.REVIEWFLOW_TAGS_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'article-tags-arbitration', 'artifacts');
const KEEP = process.env.REVIEWFLOW_TAGS_SHOTS || '';
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER) {
  console.error('REVIEWFLOW_TAGS_URL (isolated server-mode instance) is missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const TITLES = Array.from({ length: 6 }, (_, index) => `Adjudication tags report ${String(index + 1).padStart(2, '0')} on sleep and diet`);
const RIS = TITLES.map((title, index) => [
  'TY  - JOUR', `TI  - ${title}`, 'AU  - Ada', `DO  - 10.9999/tagsarb.${index + 1}`, `PY  - ${2019 + index}`, 'ER  - ', ''].join('\n')).join('\n');
/* The first three reports are what the two screeners disagree on. */
const CONFLICTS = TITLES.slice(0, 3);
const AGREED = TITLES.slice(3);
/* The groups of the task. HIDDEN is taken out of use after a screener tagged with it, so that
   its name is nowhere on the page before the conclusion. */
const DESIGN = '研究设计', USE = '用途';
const RCT = '随机对照', COHORT = '队列', REVIEW = '综述', KEY = '重点', BACKGROUND = '背景', FULLTEXT = '需全文', HIDDEN = '停用标记';
/* What only the two screeners tagged, per report (by title). */
const TAGS_OF_A = { [CONFLICTS[0]]: [RCT, KEY], [CONFLICTS[1]]: [COHORT], [CONFLICTS[2]]: [RCT] };
const TAGS_OF_B = { [CONFLICTS[0]]: [REVIEW, HIDDEN], [CONFLICTS[2]]: [COHORT] };
/* What the arbitrator tagged while screening was still open. */
const TAGS_OF_MINE = { [CONFLICTS[1]]: [KEY, BACKGROUND] };

const READER = '#rf-arbitration-reader';
const CARD = '#rf-arbitration-card';
const BLOCK = CARD + ' .rf-tags';
const LIST = '#rf-reading-list-arbitration';
const PANEL = '#rf-reading-conditions-arbitration';
const MARKS = '/article-tags/marks/';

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
        console.log('DIAG errors', JSON.stringify(page.pageErrors), 'tag requests', JSON.stringify((page.tagRequests || []).slice(-8)),
          'reveal requests', JSON.stringify((page.revealRequests || []).slice(-4)));
      } catch (_) { /* the page went away: nothing to add */ }
    }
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
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function account(username) {
  const made = await http('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } });
  assert.ok(made.status >= 200 && made.status < 300, `registering ${username}: ${made.status} ${made.text.slice(0, 200)}`);
  const me = await must('/api/auth/me', { token: made.data.token });
  return { username, token: made.data.token, userId: me.user_id };
}

/* ---------- HTTP preparation: the team task, its tag groups, the tags ---------- */

async function newTask(token) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'tags-arbitration-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'tags-arbitration.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 20000;
  let articles = [];
  while (Date.now() < deadline) {
    const listing = await must(base + '/articles', { token });
    articles = listing.articles || [];
    if (articles.length >= TITLES.length) break;
    await sleep(200);
  }
  assert.equal(articles.length, TITLES.length, 'the task must hold the synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'tags-arbitration.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  const byTitle = Object.fromEntries(articles.map(item => [item.title, item.zotero_key]));
  for (const title of TITLES) assert.ok(byTitle[title], 'the report is in the task: ' + title);
  return { taskId: task.task_id, base, byTitle };
}
async function newGroup(token, base, name, tags) {
  return (await must(base + '/article-tags/groups', { method: 'POST', token, body: { name, tags } })).group;
}
/* Tags put on reports through the product's interface before the page is opened: ``stage`` is the
   one the page would report (a screener's marks under "screen", the arbitrator's own under
   "arbitration"). */
async function tag(token, base, key, ids, { stage = 'screen' } = {}) {
  const answer = await http(base + MARKS + encodeURIComponent(key), { method: 'PUT', token, body: { stage, add: ids } });
  assert.equal(answer.status, 200, `tagging ${key}: ${answer.status} ${answer.text.slice(0, 300)}`);
  return answer;
}

async function pauseEveryStage(token, base) {
  const settings = await must(base + '/workflow-settings', { token });
  for (const stage of ['screen', 'fulltext', 'coding']) settings.stages[stage].mode = 'paused';
  await must(base + '/workflow-settings', { method: 'PUT', token,
    body: { expected_version: settings.version, stages: settings.stages, evidence_required_field_ids: [] } });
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
/* Poll the Playwright visibility of a selector until it shows, or time out. */
async function waitVisible(page, selector, label, { timeout = 30000 } = {}) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (await page.locator(selector).isVisible()) return;
    await page.waitForTimeout(120);
  }
  throw new Error(`timed out (${label}: ${selector} is not visible)`);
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
/* The page does nothing while a request that counts as a write is on its way: act in a quiet moment. */
async function quiet(page) {
  await waitFor(page, () => apiPendingWrites === 0 && !screenSaving && !window.WorkflowControls?.refreshing(), 'the page is idle');
}
async function open(browser, token, { language = null, width = 1280, height = 900 } = {}) {
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.tagRequests = [];
  page.revealRequests = [];
  page.on('request', request => {
    const route = new URL(request.url()).pathname;
    if (route.includes('/article-tags/')) page.tagRequests.push(request.method() + ' ' + route.split('/article-tags/')[1]);
    if (route.endsWith('/screening-arbitrations/session/reveal')) page.revealRequests.push(route);
  });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  return page;
}
/* The page is in the app with the task picked. */
async function pickTheTask(page, task) {
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, task.taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, task.taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
}
async function showAdjudication(page) {
  await page.evaluate(() => go('arbitration'));
  if (await page.evaluate(() => window.RFArbitrationHub?.enabled())) {
    const tab = page.locator('[data-hub-tab=reader]:enabled');
    await tab.waitFor();
    if (await tab.getAttribute('aria-current') !== 'page') await tab.click();
    await page.locator('[data-hub-tab=reader][aria-current=page]').waitFor();
  }
  await waitVisible(page, CARD, 'the adjudication page shows its card');
}
/* The adjudication page of the task, with its session in hand. */
async function enterArbitration(browser, token, task, options = {}) {
  const page = await open(browser, token, options);
  await page.goto(SERVER + '/#workspace/home');
  await pickTheTask(page, task);
  await quiet(page);
  await showAdjudication(page);
  await waitVisible(page, '#rf-arbitration-footer', 'the adjudication page shows its footer');
  await page.waitForTimeout(700);
  await listOpenAtRest(page);
  return page;
}
/* The tag block is on show the way Playwright judges visibility: a box on the layout,
   no visibility:hidden, with its boxes and of some height. */
const blockShown = async page => {
  const deadline = Date.now() + 25000;
  while (Date.now() < deadline) {
    const tall = await page.evaluate(selector => {
      const node = document.querySelector(selector);
      return !!node && node.getBoundingClientRect().height > 60;
    }, BLOCK).catch(() => false);
    if (await page.locator(BLOCK).isVisible() && tall) return;
    await page.waitForTimeout(120);
  }
  throw new Error('timed out (the tag block is not shown)');
};
const titleOf = page => page.evaluate(() => (document.querySelector('#rf-arbitration-card .scr-title-text') || {}).textContent || '');
/* What the adjudication page shows (runs in the page). Only of the arbitrator: the card, the list, the panel of the original decisions. */
function state() {
  const text = node => (node ? node.textContent : '');
  /* Playwright's rule of visibility, computed in the page: a box on the layout and
     no visibility:hidden (a hidden attribute alone does not decide it). */
  const onLayout = node => {
    if (!node) return false;
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 && getComputedStyle(node).visibility !== 'hidden';
  };
  const block = document.querySelector('#rf-arbitration-card .rf-tags');
  return {
    title: text(document.querySelector('#rf-arbitration-card .scr-title-text')),
    block: onLayout(block) && block.querySelectorAll('input').length > 0,
    boxes: [...document.querySelectorAll('#rf-arbitration-card .rf-tags input')].map(input => ({
      name: text(input.parentElement.querySelector('span')), on: input.checked, type: input.type, disabled: input.disabled })),
    status: text(document.querySelector('#rf-arbitration-card .rf-tags-status')),
    picked: [...document.querySelectorAll('#rf-arbitration-card .rf-tags-picked .chip')].filter(onLayout).map(text),
    pickedAll: document.querySelectorAll('#rf-arbitration-card .rf-tags-picked .chip').length,
    rows: [...document.querySelectorAll('#rf-reading-list-arbitration .rf-reading-record')].map(row => ({
      title: text(row.querySelector('.rf-reading-record-title')), tags: [...row.querySelectorAll('.rf-tag')].map(text),
      current: row.getAttribute('aria-current') === 'true', tagHeight: Math.round((row.querySelector('.rf-reading-record-tags') || row).getBoundingClientRect().height) })),
    notice: text(document.querySelector('#rf-reading-list-arbitration .rf-reading-feedback')),
    reveal: !!document.querySelector('#rf-arbitration-reveal'),
    lines: [...document.querySelectorAll('#rf-arbitration-reveal li')].map(line => ({
      words: text(line.children[0]), tags: [...line.querySelectorAll('.chip')].map(text),
      off: [...line.querySelectorAll('.chip')].map(node => node.classList.contains('is-off')) })),
    words: document.querySelector('#rf-arbitration-reader').innerText,
    width: innerWidth, page: document.documentElement.scrollWidth,
  };
}
/* The section of the filter panel that counts the tags of one group, lying open. */
async function tagSection(page, name) {
  const panel = page.locator(PANEL);
  if (!(await panel.isVisible())) await page.locator('#arbitrationConditionsToggle').click();
  await panel.waitFor({ state: 'visible', timeout: 8000 });
  const section = panel.locator('details', { has: page.locator('summary', { hasText: '标签 · ' + name }) }).first();
  if (!(await section.evaluate(node => node.open))) await section.locator('summary').click();
  await waitFor(page, name => [...document.querySelectorAll('#rf-reading-conditions-arbitration details')]
    .some(node => node.querySelector('summary').textContent === '标签 · ' + name && node.querySelectorAll('.rf-reading-values label').length > 1),
  'the counts of the group are shown', { arg: name });
  return section;
}
const optionsOf = section => section.locator('.rf-reading-values label').evaluateAll(labels =>
  labels.map(label => [label.querySelector('span').textContent, label.querySelector('small').textContent, label.querySelector('input').checked]));
async function tickOption(page, section, name, on = true) {
  const input = section.locator('.rf-reading-values label').filter({ has: page.locator('span', { hasText: name }) }).locator('input').first();
  if ((await input.isChecked()) !== on) await input.setChecked(on);
  await page.waitForTimeout(600);
}
/* Open the row of a report; wait until its card is on show (with its tag block, unless ``block`` says not to expect one). */
async function openRow(page, title, { block = true } = {}) {
  await quiet(page);
  await filterClosed(page);
  const toggle = page.locator('#arbitrationQueueToggle');
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
  await waitFor(page, () => document.querySelectorAll('#rf-reading-list-arbitration .rf-reading-record').length > 0, 'the list shows reports');
  await page.locator(LIST + ' .rf-reading-record', { hasText: title }).first().click();
  await waitFor(page, text => (document.querySelector('#rf-arbitration-card .scr-title-text') || {}).textContent === text, 'the report is on show', { arg: title });
  if (block) await blockShown(page);
  await page.waitForTimeout(500);
}
const read = page => page.evaluate(state);
const mark = title => String(title).replace(/^.*report /, 'report ');
const rowOf = (seen, title) => seen.rows.find(row => row.title === title) || { tags: ['(no such row)'] };
const ticksOf = seen => seen.boxes.filter(box => box.on).map(box => box.name);
const unticked = seen => ticksOf(seen).length === 0 && seen.picked.length === 0;
/* Of what the page shows, the few fields a failure should print. */
const short = seen => ({ title: mark(seen.title), rows: seen.rows.map(row => [mark(row.title), row.tags]), picked: seen.picked,
  pickedAll: seen.pickedAll, on: ticksOf(seen), status: seen.status, notice: seen.notice, reveal: seen.reveal });
/* The page as it is once ``pick`` holds of what it shows; still not after 15 seconds is a failure. */
async function readWhen(page, pick, label) {
  let seen = await read(page);
  const deadline = Date.now() + 15000;
  while (!pick(seen) && Date.now() < deadline) {
    await page.waitForTimeout(150);
    seen = await read(page);
  }
  assert.ok(pick(seen), `${label}: ${JSON.stringify(short(seen))}`);
  return seen;
}
/* Below 1000 pixels the list is a panel of its own, closed to begin with and opened by its
   button; it opens with a movement. Open, and at rest. */
async function listOpenAtRest(page) {
  const toggle = page.locator('#arbitrationQueueToggle');
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
  await waitFor(page, () => {
    const dock = document.querySelector('#rf-reading-list-arbitration').closest('.rf-reading-dock');
    const rect = dock.getBoundingClientRect();
    const shown = rect.width > 0 && rect.height > 0 && getComputedStyle(dock).visibility !== 'hidden';
    return shown && !dock.classList.contains('is-moving')
      && document.querySelector('#rf-reading-list-arbitration').getBoundingClientRect().height > 150;
  }, 'the list is open and at rest');
  await page.waitForTimeout(400);
}
/* The filter panel occupies the judgment column, or an overlay on small screens. */
async function filterClosed(page) {
  if (await page.locator(PANEL).isVisible()) await page.locator(PANEL + ' .rf-reading-conditions-close').click();
  await page.locator(PANEL).waitFor({ state: 'hidden', timeout: 8000 });
}
/* What the page sent and got when a box was ticked: ``action`` ticks (or unticks) a box. */
async function savedAfter(page, action) {
  const waiting = page.waitForResponse(response => response.request().method() === 'PUT'
    && response.url().includes(MARKS), { timeout: 15000 });
  const [response] = await Promise.all([waiting, Promise.resolve().then(action)]);
  let body = null;
  try { body = await response.json(); } catch (_) { /* not JSON: the status says enough */ }
  return { status: response.status(), body, sent: response.request().postDataJSON() };
}
const boxOf = (page, name) => page.locator(BLOCK + ' .rf-tags-option', { hasText: name }).locator('input').first();
async function search(page, term) {
  const input = page.locator(LIST + ' .rf-reading-filters input[type="search"]');
  await input.fill(term);
  await page.waitForTimeout(700);
  return (await read(page)).rows.map(row => row.title);
}
/* Include the report on show; wait for the server's answer. */
async function includeCurrent(page) {
  await quiet(page);
  await filterClosed(page);
  await page.locator('#rf-arbitration-include').click();
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/screening-arbitrations/session/item')
      && item.request().method() === 'POST', { timeout: 20000 }),
    page.locator('#rf-arbitration-confirm').click(),
  ]);
  assert.equal(response.status(), 200, `deciding an item failed: ${response.status()} ${(await response.text()).slice(0, 300)}`);
  const key = (await response.json()).item.zotero_key;
  await page.waitForTimeout(500);
  return key;
}
async function archive(page) {
  await quiet(page);
  const joined = await page.evaluate(() => window.RFArbitrationHub?.enabled());
  if (joined) {
    await page.locator('[data-hub-tab=overview][aria-current=page]').waitFor();
    await page.locator('#rf-hub-begin:enabled').click();
  }
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/screening-arbitrations/session/finish')
      && item.request().method() === 'POST', { timeout: 30000 }),
    joined ? page.locator('.ah-dialog .ah-primary').click()
      : page.locator('#rf-arbitration-footer button', { hasText: '完成并归档仲裁' }).click(),
  ]);
  assert.equal(response.status(), 200, `finishing the arbitration failed: ${response.status()} ${(await response.text()).slice(0, 300)}`);
  if (joined) {
    await page.locator('.ah-records button.ah-entry').first().waitFor();
    await page.locator('[data-hub-tab=reader]:enabled').click();
  }
  await waitFor(page, () => (document.querySelector('#rf-arbitration-footer')?.textContent || '').includes('仲裁已归档'),
    'the footer reports the archive', { timeout: 15000 });
}

/* ---------- the two screeners vote through the screening page ---------- */

async function voteAs(browser, who, plan, task) {
  const page = await open(browser, who.token);
  const errors = page.pageErrors;
  try {
    await page.goto(SERVER + '/#workspace/screen');
    await pickTheTask(page, task);
    await waitFor(page, count => typeof S !== 'undefined' && Array.isArray(S.articles) && S.articles.length >= count,
      'screening queue loaded', { arg: Object.keys(plan).length });
    const remaining = new Map(Object.entries(plan));
    for (let guard = 0; guard < 20 && remaining.size; guard += 1) {
      const [key, kind] = [...remaining][0];
      const shown = await page.evaluate(() => ({
        key: ((S.articles || [])[S.scrIdx] || {}).zotero_key || '', buttons: !!document.querySelector('#btnInc') }));
      if (shown.key !== key || !shown.buttons) {
        await quiet(page);
        await waitFor(page, wanted => openReadingArticle('screen', wanted), `the report must open for a decision: ${key}`,
          { timeout: 20000, arg: key });
        await page.waitForTimeout(300);
      }
      if (kind === 'exclude') await page.locator('#excReason').selectOption('人群不符');
      await quiet(page);
      const [response] = await Promise.all([
        page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/decisions') && item.request().method() === 'POST', { timeout: 15000 }),
        page.locator(kind === 'include' ? '#btnInc' : '#btnExc').click(),
      ]);
      assert.equal(response.status(), 200, `saving the decision (${kind}) failed: ${response.status()} ${(await response.text()).slice(0, 200)}`);
      await waitFor(page, target => !!(S.decisions || {})[target] && !screenSaving, `the decision is recorded (${key})`, { arg: key });
      remaining.delete(key);
    }
  } finally {
    await page.context().close();
  }
  return errors;
}

async function finish(browser) {
  await browser.close();
  const failed = results.filter(result => result.ok === false);
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, failed: failed.length }));
  if (failed.length) process.exit(1);
}

/* ---------- main flow ---------- */

(async () => {
  const browser = await chromium.launch({ headless: true });
  const pageErrors = [];
  try {
    /* ---- the team task, through the product's own interfaces ---- */
    const owner = await account('tags-arb-owner');
    const a = await account('tags-arb-a');
    const b = await account('tags-arb-b');
    const task = await newTask(owner.token);
    const base = task.base;
    await must(base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
    await must(base + '/team-progress', { token: owner.token });
    for (const who of [a, b]) {
      await must(base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: who.username, role: 'coder' } });
      await must(base + '/collaboration/business-role/' + who.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
      await must('/api/tasks?include_archived=true', { token: who.token });
      await must(base + '/team-progress', { token: who.token });
    }
    const off = process.env.REVIEWFLOW_TAGS_OFF === '1';
    /* Tags put on reports through the product's interface before the page is opened. */
    const put = (who, table, stage) => Promise.all(Object.entries(table).map(([title, names]) =>
      tag(who.token, base, task.byTitle[title], names.map(name => ids[name]), { stage })));
    let ids = {};
    if (!off) {
      const design = await newGroup(owner.token, base, DESIGN, [RCT, COHORT, REVIEW]);
      const use = await newGroup(owner.token, base, USE, [KEY, BACKGROUND, FULLTEXT, HIDDEN]);
      for (const group of [design, use]) for (const tag of group.tags) ids[tag.name] = tag.tag_id;
      /* The tags of the screeners go on while screening is still open, under the stage of the
         screening page. */
      await put(a, TAGS_OF_A, 'screen');
      await put(b, TAGS_OF_B, 'screen');
      /* One of the tags a screener used is taken out of use from here on. */
      await must(base + '/article-tags/tags/' + ids[HIDDEN], { method: 'PATCH', token: owner.token, body: { active: false } });
    }
    /* The two screeners vote; they disagree on the first three reports. */
    const planA = Object.fromEntries(TITLES.map(title => [task.byTitle[title], 'include']));
    const planB = Object.fromEntries(TITLES.map((title, index) => [task.byTitle[title], index < CONFLICTS.length ? 'exclude' : 'include']));
    pageErrors.push(...await voteAs(browser, a, planA, task), ...await voteAs(browser, b, planB, task));
    await pauseEveryStage(owner.token, base);
    if (!off) {
      /* The tags the arbitrator put on before this session, saved the way the adjudication page
         saves: under its stage, while every stage is paused, with no right to screen. */
      const mine = await put(owner, TAGS_OF_MINE, 'arbitration');
      note('the server answering the marks of the arbitrator under the stage of the adjudication page',
        mine.map(answer => ({ status: answer.status, stage: answer.data.stage, saved: answer.data.saved })));
      for (const answer of mine) assert.equal(answer.data.stage, 'arbitration', 'saved under the stage the page reports');
    }

    /* ---- the adjudication page ---- */
    const page = await enterArbitration(browser, owner.token, task);
    page_ = page;
    if (off) {
      /* The instance was started with the switch really off. */
      await check('the server with the switch off: the adjudication page has nothing of the tags, asks nothing of them, and decides as before', async () => {
        const seen = await read(page);
        assert.equal(seen.block, false, 'no block on the card');
        assert.equal(seen.picked.length, 0, 'no line under the title');
        assert.ok(seen.rows.length === CONFLICTS.length && seen.rows.every(row => row.tags.length === 0), 'rows without tags');
        await page.locator('#arbitrationConditionsToggle').click();
        await page.locator(PANEL).waitFor({ state: 'visible', timeout: 8000 });
        assert.ok(!(await page.locator(PANEL).innerText()).includes('标签'), 'no tag group in the filter panel');
        assert.equal(await page.locator('#rf-reading-conditions-arbitration .rf-reading-tag-manage:visible').count(), 0, 'no way to the page that manages the groups');
        assert.deepEqual(page.tagRequests, [], 'not one request of the tags');
        const before = page.revealRequests.length;
        const key = await includeCurrent(page);
        assert.ok(key, 'a decision is saved as before');
        assert.equal(page.revealRequests.length, before, 'the reveal comes with the answer of the decision');
        assert.deepEqual(page.pageErrors, []);
        await shot(page, 'arb-tags-server-off-1280');
      });
      return await finish(browser);
    }
    await waitFor(page, () => document.querySelectorAll('#rf-reading-list-arbitration .rf-reading-record').length === 3
      && [...document.querySelectorAll('#rf-reading-list-arbitration .rf-tag')].length === 2, 'the rows are drawn with the tags of the arbitrator', { timeout: 30000 });

    await check('before the conclusion nothing of the screeners tags is on the page, and no reveal is asked', async () => {
      const seen = await read(page);
      assert.equal(page.revealRequests.length, 0, 'no reveal was asked');
      assert.equal(seen.reveal, false, 'no panel of the original decisions');
      for (const row of seen.rows) {
        assert.deepEqual(row.tags, TAGS_OF_MINE[row.title] || [], `the tags of a row are the arbitrator own: ${row.title}`);
      }
      assert.deepEqual(seen.boxes.filter(box => box.on).map(box => box.name), TAGS_OF_MINE[seen.title] || [],
        'the boxes ticked on the card are the tags of the arbitrator');
      assert.ok(!seen.words.includes(HIDDEN), 'the name of the tag a screener used (out of use since) is not in the page');
      assert.ok(!seen.words.includes(a.username) && !seen.words.includes(b.username), 'no screener is named on the page');
      note('the requests of the tags before the conclusion', page.tagRequests);
      assert.deepEqual(page.pageErrors, []);
      await shot(page, 'arb-tags-1280');
    });

    await check('800 and 390 pixels wide: the block is on the card, the list shows the tags of a row on one line, the search finds the report by that tag, nothing runs out of the page sideways', async () => {
      for (const [width, height, name] of [[800, 900, '800'], [390, 844, '390']]) {
        await page.setViewportSize({ width, height });
        await page.waitForTimeout(900);
        await blockShown(page);
        const wide = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, width: innerWidth,
          block: Math.round(document.querySelector('#rf-arbitration-card .rf-tags').getBoundingClientRect().height) }));
        note('the page at ' + width, wide);
        assert.ok(wide.page <= wide.width, 'the page does not scroll sideways');
        assert.ok(wide.block > 60, 'the block is on the card');
        await shot(page, 'arb-tags-' + name);
        await listOpenAtRest(page);
        const row = page.locator(LIST + ' .rf-reading-record', { hasText: CONFLICTS[1] }).first();
        await row.scrollIntoViewIfNeeded();
        const line = await row.evaluate(node => {
          const box = one => { const rect = one.getBoundingClientRect(); return { top: Math.round(rect.top), bottom: Math.round(rect.bottom), left: Math.round(rect.left), right: Math.round(rect.right) }; };
          return { tags: box(node.querySelector('.rf-reading-record-tags')), chips: [...node.querySelectorAll('.rf-tag')].map(box),
            width: innerWidth, page: document.documentElement.scrollWidth };
        });
        note('the line of tags on the row of the tagged report at ' + width, line);
        assert.ok(line.page <= line.width, 'the page does not scroll sideways with the list open');
        const heightOf = box => box.bottom - box.top;
        assert.ok(heightOf(line.tags) >= 14 && heightOf(line.tags) <= 26, 'one line of tags, not wrapped');
        assert.ok(line.chips.length === TAGS_OF_MINE[CONFLICTS[1]].length
          && line.chips.every(box => heightOf(box) >= 14 && box.left >= 0 && box.right <= line.width), 'the chips are drawn, each inside the page');
        await shot(page, 'arb-tags-' + name + '-list');
        assert.deepEqual(await search(page, KEY), [CONFLICTS[1]], 'the search by the name of a tag finds its report at ' + width);
        await shot(page, 'arb-tags-' + name + '-search');
        await search(page, '');
      }
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.waitForTimeout(600);
    });

    await check('the tag block sits in the judgment column before the note fields', async () => {
      await blockShown(page);
      const place = await page.evaluate(() => {
        const box = selector => {
          const node = document.querySelector(selector);
          if (!node) return null;
          const rect = node.getBoundingClientRect();
          return { top: Math.round(rect.top), bottom: Math.round(rect.bottom) };
        };
        const block = document.querySelector('#rf-arbitration-card .rf-tags');
        return { side: !!block.closest('.arb-judge'), abstract: box('#rf-arbitration-card .absbox'), noAbstract: box('.arb-paper > p.hint'),
          above: block.previousElementSibling ? Math.round(block.previousElementSibling.getBoundingClientRect().bottom) : null,
          tags: box('#rf-arbitration-card .rf-tags'), note: box('#rf-arbitration-card .rf-arbitration-card-actions'),
          groups: [...document.querySelectorAll('#rf-arbitration-card .rf-tags-group-name')].map(node => node.textContent),
          boxes: [...document.querySelectorAll('#rf-arbitration-card .rf-tags input')].map(input => input.parentElement.querySelector('span').textContent) };
      });
      note('where the block sits at 1280', place);
      assert.deepEqual(place.groups, [DESIGN, USE], 'the block is the one of the screening pages: every group in use');
      assert.ok(place.abstract || place.noAbstract, 'the synthetic reports have an abstract or the note that they have none');
      assert.ok(place.side && place.above != null, 'the tags follow the judgment controls');
      assert.ok(place.tags.top >= place.above && place.tags.bottom <= place.note.top, 'before the note fields');
      assert.ok(!place.boxes.includes(HIDDEN), 'a tag out of use has no box');
    });

    await check('the tag groups of the filter panel count the rows of the list, the arbitrator own; a picked tag narrows the list', async () => {
      const use = await tagSection(page, USE);
      const options = await optionsOf(use);
      note('the counts of the group ' + USE, options);
      const count = name => (options.find(([text]) => text === name) || [null, null])[1];
      assert.equal(count(KEY), '1', 'the report the arbitrator tagged');
      assert.equal(count(BACKGROUND), '1');
      assert.equal(count(FULLTEXT), '0');
      assert.equal(count('未添加标签'), String(CONFLICTS.length - 1));
      assert.ok(!options.some(([text]) => text === HIDDEN), 'a tag out of use is not a column');
      const design = await optionsOf(await tagSection(page, DESIGN));
      assert.ok(design.filter(([text]) => text !== '未添加标签').every(([, number]) => number === '0'),
        'the tags only the screeners used are counted 0: ' + JSON.stringify(design));
      await shot(page, 'arb-tags-filter-1280');
      await tickOption(page, use, KEY);
      assert.deepEqual((await read(page)).rows.map(row => row.title), [CONFLICTS[1]], 'only the report that carries the tag stays');
      await tickOption(page, use, KEY, false);
      assert.equal((await read(page)).rows.length, CONFLICTS.length, 'unticked, the list is whole again');
    });

    await check('the quick search finds a report by a tag of the arbitrator and never by a tag only a screener put on', async () => {
      assert.deepEqual(await search(page, KEY), [CONFLICTS[1]], 'the tag of the arbitrator finds its report');
      await shot(page, 'arb-tags-search-1280');
      for (const name of [RCT, COHORT, REVIEW, HIDDEN]) {
        assert.deepEqual(await search(page, name), [], `a tag only a screener put on finds nothing: ${name}`);
      }
      assert.deepEqual(await search(page, BACKGROUND), [CONFLICTS[1]]);
      await search(page, '');
    });

    /* ---- a tick on the card: saved by the server under the stage of the adjudication page ---- */
    const marksPath = title => `/api/tasks/${task.taskId}/article-tags/marks/${task.byTitle[title]}`;
    const namesOnServer = async title => (await http(marksPath(title), { token: owner.token })).data.tags.map(tag => tag.name);
    const countIn = (options, name) => (options.find(([text]) => text === name) || [null, null])[1];

    await check('a tick on the card is saved under the stage of the adjudication page: the tick stays, the row and the line under the title show the tag at once, the group counts it', async () => {
      await openRow(page, CONFLICTS[2]);
      assert.ok(unticked(await read(page)), 'the arbitrator had no tag on this report');
      const answer = await savedAfter(page, () => boxOf(page, REVIEW).click());
      note('what the server answered to a tick on the card of the adjudication page', { status: answer.status, sent: answer.sent,
        stage: answer.body?.stage, saved: answer.body?.saved, after: answer.body?.after?.tag_ids });
      assert.equal(answer.status, 200, `saving the tick failed: ${answer.status} ${JSON.stringify(answer.body).slice(0, 300)}`);
      assert.deepEqual(answer.sent, { stage: 'arbitration', add: [ids[REVIEW]], remove: [] }, 'one change, sent under the stage of the adjudication page');
      assert.equal(answer.body.stage, 'arbitration', 'the server files it under that stage');
      assert.equal(answer.body.saved, true);
      const seen = await readWhen(page, one => ticksOf(one).join() === REVIEW && one.picked.join() === REVIEW
        && rowOf(one, CONFLICTS[2]).tags.join() === REVIEW, 'the tick stays; the row and the line under the title show the tag');
      note('the card and the rows after the save', short(seen));
      const design = await optionsOf(await tagSection(page, DESIGN));
      note('the counts of the group ' + DESIGN + ' after the save', design);
      assert.equal(countIn(design, REVIEW), '1', 'the group counts the tag just saved');
      assert.equal(countIn(design, '未添加标签'), String(CONFLICTS.length - 1), 'one report fewer without a tag of the group');
      assert.deepEqual(await namesOnServer(CONFLICTS[2]), [REVIEW], 'it is in the store of the arbitrator');
      await shot(page, 'arb-tags-saved-1280');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('the tag is still there after a reload of the page', async () => {
      await page.reload();
      await pickTheTask(page, task);
      await quiet(page);
      await showAdjudication(page);
      await waitFor(page, () => !!document.querySelector('#rf-arbitration-card'), 'the page is back', { timeout: 30000 });
      await listOpenAtRest(page);
      const drawn = await readWhen(page, one => rowOf(one, CONFLICTS[1]).tags.join() === TAGS_OF_MINE[CONFLICTS[1]].join()
        && rowOf(one, CONFLICTS[2]).tags.join() === REVIEW, 'the rows come back with their tags, the saved one among them');
      note('the rows after the reload', short(drawn).rows);
      await openRow(page, CONFLICTS[2]);
      await readWhen(page, one => one.picked.join() === REVIEW && ticksOf(one).join() === REVIEW, 'the card shows the tick and the line under the title');
      await shot(page, 'arb-tags-saved-reload-1280');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('the tag group of the filter panel narrows the list to that report', async () => {
      const design = await tagSection(page, DESIGN);
      await tickOption(page, design, REVIEW);
      assert.deepEqual((await read(page)).rows.map(row => row.title), [CONFLICTS[2]], 'only the report that carries the saved tag stays');
      await shot(page, 'arb-tags-saved-filter-1280');
      await tickOption(page, design, REVIEW, false);
      assert.equal((await read(page)).rows.length, CONFLICTS.length, 'unticked, the list is whole again');
    });

    await check('the quick search finds that report by the name of the saved tag', async () => {
      assert.deepEqual(await search(page, REVIEW), [CONFLICTS[2]], 'the search by the tag saved on the card finds its report');
      await shot(page, 'arb-tags-saved-search-1280');
      await search(page, '');
    });

    await check('the tick taken off on the card in a list narrowed by that tag: the row leaves, the card stays on the report, and the list says so', async () => {
      const design = await tagSection(page, DESIGN);
      await tickOption(page, design, REVIEW);
      assert.deepEqual((await read(page)).rows.map(row => row.title), [CONFLICTS[2]], 'narrowed to the report on show');
      await filterClosed(page);
      const answer = await savedAfter(page, () => boxOf(page, REVIEW).click());
      note('what the server answered to the tick taken off', { status: answer.status, sent: answer.sent, after: answer.body?.after?.tag_ids });
      assert.equal(answer.status, 200, `taking the tick off failed: ${answer.status}`);
      assert.deepEqual(answer.sent, { stage: 'arbitration', add: [], remove: [ids[REVIEW]] }, 'taken off under the stage of the adjudication page too');
      const seen = await readWhen(page, one => one.rows.length === 0 && one.title === CONFLICTS[2] && unticked(one)
        && one.notice.includes('不在筛选结果中'), 'the row left the narrowed list, the card stayed on the report, the list says so');
      note('the list and the card after the tick came off', short(seen));
      await shot(page, 'arb-tags-untick-list-1280');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('the condition unticked: the list is whole again and nothing on the page remembers the tag', async () => {
      const design = await tagSection(page, DESIGN);
      await tickOption(page, design, REVIEW, false);
      await readWhen(page, one => one.rows.length === CONFLICTS.length && unticked(one)
        && rowOf(one, CONFLICTS[2]).tags.length === 0 && !one.notice, 'the list is whole again; the row, the line under the title and the boxes are as before');
      const counted = await optionsOf(design);
      note('the counts of the group ' + DESIGN + ' after the tick came off', counted);
      assert.deepEqual(counted.map(([, number]) => number), ['0', '0', '0', String(CONFLICTS.length)], 'the group counts the tag no more');
      assert.deepEqual(await search(page, REVIEW), [], 'the search does not find it either');
      await search(page, '');
      assert.deepEqual(await namesOnServer(CONFLICTS[2]), [], 'nothing of it is left in the store of the arbitrator');
    });

    await check('a refusal of the server, made once by holding back the save and answering it as the server answers a task that is read-only: the tick goes back, the block says why, the row does not learn it', async () => {
      await openRow(page, CONFLICTS[2]);
      /* One request, and only that one: the hold answers it itself and is taken off at once. */
      const matcher = url => url.pathname.includes('/article-tags/marks/') && !url.pathname.endsWith('/keyed');
      let held = null;
      const handler = async route => {
        held = { method: route.request().method(), body: route.request().postDataJSON() };
        await route.fulfill({ status: 409, contentType: 'application/json',
          body: JSON.stringify({ detail: { code: 'task_read_only', version: 1, workflow_settings: {} } }) });
      };
      await page.route(matcher, handler, { times: 1 });
      try {
        await quiet(page);
        await boxOf(page, REVIEW).click();
        for (const deadline = Date.now() + 15000; !held && Date.now() < deadline;) await page.waitForTimeout(100);
        assert.deepEqual(held, { method: 'PUT', body: { stage: 'arbitration', add: [ids[REVIEW]], remove: [] } }, 'the one save request was held');
        /* The server answers a task that is read-only with its code alone, no sentence: the block
         says what happened in its own words, not the status number. */
        const seen = await readWhen(page, one => unticked(one) && one.status === '标签未保存，已恢复至修改前的状态。 当前任务为只读，无法修改标签。',
          'the tick went back, the block says the task is read-only');
        note('the words of the block after the refusal', seen.status);
        assert.deepEqual(rowOf(seen, CONFLICTS[2]).tags, [], 'the row did not learn the refused tick');
        await shot(page, 'arb-tags-refused-1280');
      } finally {
        await page.unroute(matcher, handler);
      }
      assert.deepEqual(await namesOnServer(CONFLICTS[2]), [], 'the refused tick never reached the store');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('390 pixels wide: after a save the card shows its tick and the row its tag', async () => {
      await page.setViewportSize({ width: 390, height: 1400 });
      await page.waitForTimeout(900);
      await filterClosed(page);
      await blockShown(page);
      const closeList = () => page.locator(LIST + ' header button[aria-label="关闭"]').click();
      if (await page.locator('#arbitrationQueueToggle').getAttribute('aria-expanded') === 'true') {
        await closeList();
      }
      const answer = await savedAfter(page, () => boxOf(page, RCT).click());
      assert.equal(answer.status, 200, `saving the tick at 390 failed: ${answer.status}`);
      assert.deepEqual(answer.sent, { stage: 'arbitration', add: [ids[RCT]], remove: [] });
      await readWhen(page, one => ticksOf(one).join() === RCT, 'the saved tag is selected on the card');
      await shot(page, 'arb-tags-saved-390');
      await listOpenAtRest(page);
      await readWhen(page, one => ticksOf(one).join() === RCT && rowOf(one, CONFLICTS[2]).tags.join() === RCT,
        'at 390 the card shows its tick and the row its tag');
      const seen = await read(page);
      assert.ok(seen.page <= seen.width, 'the page does not scroll sideways');
      await shot(page, 'arb-tags-saved-list-390');
      await closeList();
      const takenOff = await savedAfter(page, () => boxOf(page, RCT).click());
      assert.equal(takenOff.status, 200, `taking the tick off at 390 failed: ${takenOff.status}`);
      await readWhen(page, unticked, 'the tag is cleared on the card');
      await listOpenAtRest(page);
      await readWhen(page, one => unticked(one) && rowOf(one, CONFLICTS[2]).tags.length === 0, 'the tick is off again');
      await closeList();
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.waitForTimeout(600);
    });

    await check('the conclusion: each screener line of the panel carries that screener own tags; a tag out of use is grey', async () => {
      assert.equal(page.revealRequests.length, 0, 'nothing was asked of the reveal before the conclusion');
      await openRow(page, CONFLICTS[0]);
      await includeCurrent(page);
      await openRow(page, CONFLICTS[0]);
      await waitFor(page, () => document.querySelectorAll('#rf-arbitration-reveal li').length === 2
        && document.querySelectorAll('#rf-arbitration-reveal .chip').length === 4, 'the panel carries the tags of the screeners', { timeout: 15000 });
      const seen = await read(page);
      note('the lines of the panel', seen.lines);
      assert.ok(seen.lines.some(line => line.words.includes('纳入') && line.tags.join() === [RCT, KEY].join()), 'the first screener: their tags on their line');
      const second = seen.lines.find(line => line.words.includes('排除'));
      assert.deepEqual(second.tags, [REVIEW, HIDDEN], 'the second screener: their tags, the one out of use included');
      assert.deepEqual(second.off, [false, true], 'the tag out of use is drawn grey');
      assert.ok(seen.words.includes(HIDDEN), 'its name is on the page now, after the conclusion');
      assert.ok(seen.lines[1].tags.length && (await page.locator('#rf-arbitration-reveal .chip.is-off').first().textContent()) === HIDDEN
        && (await page.locator('#rf-arbitration-reveal .chip.is-off').first().getAttribute('title')).includes('已停用'),
        'the grey chip says on hover that the tag is out of use');
      assert.deepEqual((await read(page)).rows.find(row => row.title === CONFLICTS[0]).tags, [], 'the row still carries no tag of a screener');
      await shot(page, 'arb-tags-reveal-1280');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('after that conclusion the other conflicts stay blind', async () => {
      const reveals = page.revealRequests.length;
      await openRow(page, CONFLICTS[2]);
      const seen = await read(page);
      assert.equal(seen.reveal, false, 'no panel on a report not concluded');
      assert.equal(page.revealRequests.length, reveals, 'no reveal was asked for it');
      assert.deepEqual(seen.picked, [], 'no tag under the title');
      assert.deepEqual(seen.boxes.filter(box => box.on), [], 'no box ticked');
      assert.deepEqual(await search(page, COHORT), [], 'the search does not find the tag a screener put on it');
      await search(page, '');
    });

    await check('800 and 390 pixels wide after the conclusion: the panel of the original decisions carries the tags of the screeners, the tag groups of the filter panel count the tags of the arbitrator only, nothing runs out of the page sideways', async () => {
      await openRow(page, CONFLICTS[0]);
      for (const [width, height, name] of [[800, 900, '800'], [390, 844, '390']]) {
        await page.setViewportSize({ width, height });
        await page.waitForTimeout(900);
        /* The filter panel lies over the card at these widths: closed first, so that the panel
           of the original decisions is seen whole. */
        await filterClosed(page);
        const seen = await read(page);
        assert.ok(seen.reveal, 'the panel of the original decisions is on show at ' + width);
        assert.deepEqual(seen.lines.map(line => line.tags), [TAGS_OF_A[CONFLICTS[0]], TAGS_OF_B[CONFLICTS[0]]], 'each screener line carries that screener tags');
        assert.deepEqual(seen.lines[1].off, [false, true], 'the tag out of use is the grey one');
        assert.ok(seen.page <= seen.width, 'the page does not scroll sideways');
        const chips = await page.locator('#rf-arbitration-reveal .chip').evaluateAll(nodes => nodes.map(node => {
          const rect = node.getBoundingClientRect();
          return { height: Math.round(rect.height), left: Math.round(rect.left), right: Math.round(rect.right) };
        }));
        note('the chips of the panel at ' + width, chips);
        assert.ok(chips.length === 4 && chips.every(chip => chip.height >= 14 && chip.left >= 0 && chip.right <= width), 'every chip is drawn inside the page');
        await page.evaluate(() => document.querySelector('#rf-arbitration-reveal').scrollIntoView({ block: 'center' }));
        await page.waitForTimeout(300);
        await shot(page, 'arb-tags-reveal-' + name);
        const use = await optionsOf(await tagSection(page, USE));
        note('the counts of the group ' + USE + ' at ' + width, use);
        assert.deepEqual(use.map(([text]) => text), [KEY, BACKGROUND, FULLTEXT, '未添加标签'], 'the group names the tags in use and the reports without one');
        assert.deepEqual(use.map(([, number]) => number), ['1', '1', '0', String(CONFLICTS.length - 1)], 'the counts are the arbitrator own');
        const design = await optionsOf(await tagSection(page, DESIGN));
        note('the counts of the group ' + DESIGN + ' at ' + width, design);
        assert.deepEqual(design.map(([text]) => text), [RCT, COHORT, REVIEW, '未添加标签'], 'no tag out of use, nothing else');
        assert.deepEqual(design.map(([, number]) => number), ['0', '0', '0', String(CONFLICTS.length)], 'the tags only the screeners used are counted 0');
        const panel = await page.locator(PANEL).evaluate(node => {
          const rect = node.getBoundingClientRect();
          return { left: Math.round(rect.left), right: Math.round(rect.right), page: document.documentElement.scrollWidth, width: innerWidth };
        });
        note('the filter panel at ' + width, panel);
        assert.ok(panel.left >= 0 && panel.right <= width && panel.page <= panel.width, 'the filter panel is inside the page');
        await page.locator(PANEL + ' details', { has: page.locator('summary', { hasText: '标签 · ' + USE }) }).first().scrollIntoViewIfNeeded();
        await page.waitForTimeout(300);
        await shot(page, 'arb-tags-filter-' + name);
        /* The panel lies over the page at these widths: closed again before the next one. */
        await filterClosed(page);
        await page.locator(PANEL).waitFor({ state: 'hidden', timeout: 8000 });
      }
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.waitForTimeout(600);
    });

    await check('the Arabic interface: the block from right to left, the panel with the tags, no script error', async () => {
      /* On the report that was concluded (not in effect yet): its block and the panel of the original decisions. */
      const arabic = await enterArbitration(browser, owner.token, task, { language: 'ar' });
      page_ = arabic;
      await openRow(arabic, CONFLICTS[0]);
      await blockShown(arabic);
      const seen = await read(arabic);
      const head = await arabic.locator(BLOCK + ' .rf-tags-head strong').textContent();
      note('the Arabic page', { head, dir: await arabic.evaluate(() => document.documentElement.dir), page: seen.page, width: seen.width });
      assert.equal(head, 'الوسوم');
      assert.equal(await arabic.evaluate(() => getComputedStyle(document.querySelector('#rf-arbitration-card .rf-tags')).direction), 'rtl');
      assert.ok(seen.page <= seen.width, 'the page does not scroll sideways');
      assert.ok(seen.reveal && seen.lines.every(line => line.tags.length > 0), 'the panel of the concluded report carries the tags of the screeners');
      await shot(arabic, 'arb-tags-1280-ar');
      assert.deepEqual(arabic.pageErrors, []);
      await arabic.context().close();
    });

    await check('after the archive a report in effect is read-only: no box, the line under the title shows the tags of the arbitrator', async () => {
      for (const title of [CONFLICTS[1], CONFLICTS[2]]) {
        await openRow(page, title, { block: false });
        if (await page.locator('#rf-arbitration-include').count()) await includeCurrent(page);
      }
      await archive(page);
      await page.reload();
      await pickTheTask(page, task);
      await quiet(page);
      await showAdjudication(page);
      await waitFor(page, () => (document.querySelector('#rf-arbitration-footer')?.textContent || '').includes('仲裁已归档'), 'the archived session is back', { timeout: 30000 });
      await openRow(page, CONFLICTS[1], { block: false });
      /* The line under the title is drawn after the marks arrive: wait until it shows
         (Playwright visibility), then pin the rest of the read-only state. */
      const seen = await readWhen(page, one => one.picked.join() === TAGS_OF_MINE[CONFLICTS[1]].join()
        && !one.block, 'the line under the title names the tags of the arbitrator; no block');
      assert.equal(seen.block, false, 'no block with boxes on a report in effect');
      assert.equal(await page.locator('#rf-arbitration-include').count(), 0, 'as before: no decision button');
      assert.equal(await page.locator('#rf-arbitration-card .rf-tags').count(), 0, 'the block is not in the card at all');
      assert.ok(seen.rows.every(row => row.tags.join() === (TAGS_OF_MINE[row.title] || []).join()), 'the rows carry the tags of the arbitrator only');
      await shot(page, 'arb-tags-final-1280');
      assert.deepEqual(page.pageErrors, []);
    });

    await check('a server whose runtime answer does not report the switch: nothing of the tags on the adjudication page, nothing asked', async () => {
      const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
      const bare = await context.newPage();
      page_ = bare;
      bare.pageErrors = [];
      bare.on('pageerror', error => bare.pageErrors.push(error.message));
      bare.tagRequests = [];
      bare.on('request', request => { if (new URL(request.url()).pathname.includes('/article-tags/')) bare.tagRequests.push(request.url()); });
      await bare.route('**/api/runtime', async route => {
        const response = await route.fetch();
        const payload = await response.json();
        delete payload.article_tags;
        await route.fulfill({ response, json: payload });
      });
      await bare.addInitScript(value => sessionStorage.setItem('rf_token', value), owner.token);
      await bare.goto(SERVER + '/#workspace/home');
      await pickTheTask(bare, task);
      await quiet(bare);
      await showAdjudication(bare);
      await waitFor(bare, () => !!document.querySelector('#rf-arbitration-card'), 'the card is shown', { timeout: 30000 });
      await bare.waitForTimeout(1200);
      /* Playwright visibility, not the hidden attribute: nothing of the tags shows
         (absent, or present but not on the layout). */
      for (const selector of ['#rf-arbitration-reader .rf-tags', '#rf-arbitration-reader .rf-tags-picked',
        '#rf-arbitration-reader .rf-tag', '#rf-arbitration-reader .rf-reading-tag-manage']) {
        for (const node of await bare.locator(selector).all()) {
          assert.ok(!(await node.isVisible()), 'nothing of the tags shows: ' + selector);
        }
      }
      assert.deepEqual(bare.tagRequests, [], 'not one request of the tags');
      await bare.locator('#arbitrationConditionsToggle').click();
      await bare.locator(PANEL).waitFor({ state: 'visible', timeout: 8000 });
      assert.ok(!(await bare.locator(PANEL).innerText()).includes('标签 · '), 'no tag group in the filter panel');
      await shot(bare, 'arb-tags-runtime-off-1280');
      assert.deepEqual(bare.pageErrors, []);
      await context.close();
    });

    await check('no uncaught page error on any of the pages', async () => {
      assert.deepEqual(page.pageErrors, []);
      assert.deepEqual(pageErrors, []);
    });
  } catch (error) {
    /* The preparation or a step outside the checks went wrong: it is a failure, not a shorter run. */
    results.push({ name: 'the flow itself', ok: false, message: String((error && error.stack) || error) });
    console.log('FAIL the flow itself');
    console.log(String((error && error.stack) || error).split('\n').slice(0, 14).join('\n'));
  }
  await finish(browser);
})().catch(async error => {
  console.error(error && error.stack || error);
  process.exit(2);
});
