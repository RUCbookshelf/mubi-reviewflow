'use strict';
/*
 * Real-browser acceptance: the article tags on the conflict adjudication page.
 *
 * A real team task built through the product's own interfaces: the owner (from here on the
 * arbitrator) invites two screeners; each screener tags and votes; the owner tags as well while
 * screening is still open; every stage is paused; the arbitrator opens the adjudication page.
 * Everything under test goes through the pages.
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
 *  2) the tag block sits on the arbitration card under the abstract, before the note row;
 *  3) the rows carry the arbitrator's own tags and no other;
 *  4) the tag groups of the filter panel count the rows of the list, with "untagged"; picking a
 *     tag narrows the list; the counts are the arbitrator's own;
 *  5) the quick search finds a report by the name of a tag the arbitrator put on it, and never
 *     by a tag only a screener put on it;
 *  6) a tick on the card: saved (then the row shows it, it is still there after a reload, the
 *     list narrows by it and the search finds it) — or, while the server refuses the arbitrator's
 *     tick (the stage is paused for the adjudication), the box goes back and the block says why;
 *  7) the conclusion: the panel of the original screening decisions carries each screener's tags
 *     on that screener's line; a tag out of use is grey and says so;
 *  8) the other conflicts stay blind after that conclusion;
 *  9) after the archive: a report in effect has no box on its card, the line under its title
 *     shows the arbitrator's tags; the tags on the page are the arbitrator's own;
 * 10) 800 and 390 pixels wide: the block is on the card, the list (a panel of its own there) shows
 *     the tags of a row on one line, the search finds the report by that tag, and nothing runs out
 *     of the page sideways;
 * 11) the same widths after the conclusion: the panel of the original decisions carries the tags
 *     of the screeners, and the tag groups of the filter panel count the tags of the arbitrator only;
 * 12) the Arabic interface: the block from right to left, the panel with the tags, no script error;
 * 13) a server whose /api/runtime does not report the switch: nothing of the tags, nothing asked;
 * 14) no uncaught page error.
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
async function tag(token, base, key, ids, { mustSave = true } = {}) {
  const answer = await http(base + MARKS + encodeURIComponent(key), { method: 'PUT', token, body: { stage: 'screen', add: ids } });
  if (mustSave) assert.equal(answer.status, 200, `tagging ${key}: ${answer.status} ${answer.text.slice(0, 300)}`);
  return answer;
}

/* The arbitrator may tag while screening is open only with the right to screen: a reconciler has
   it by the switch of screening participation; should the server not know that switch for the
   owner, the owner is a coder for a moment. Answers which way was taken. */
async function screeningRight(on, owner, base, token) {
  const flipped = await http(`${base}/collaboration/members/${owner.userId}/screening`,
    { method: 'PUT', token, body: { screening_enabled: on } });
  if (flipped.status === 200) return 'participation';
  await must(`${base}/collaboration/business-role/${owner.userId}`,
    { method: 'PUT', token, body: { business_role: on ? 'coder' : 'reconciler' } });
  return 'role';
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
/* The adjudication page of the task, with its session in hand. */
async function enterArbitration(browser, token, task, options = {}) {
  const page = await open(browser, token, options);
  await page.goto(SERVER + '/#workspace/home');
  await pickTheTask(page, task);
  await quiet(page);
  await page.evaluate(() => go('arbitration'));
  await waitFor(page, () => {
    const footer = document.querySelector('#rf-arbitration-footer');
    return !!footer && !footer.hidden && !!document.querySelector('#rf-arbitration-card');
  }, 'the adjudication page shows its card', { timeout: 30000 });
  await page.waitForTimeout(700);
  return page;
}
const blockShown = page => waitFor(page, selector => {
  const node = document.querySelector(selector);
  return !!node && !node.hidden && node.querySelectorAll('input').length > 0 && node.getBoundingClientRect().height > 60;
}, 'the tag block is shown', { arg: BLOCK });
const titleOf = page => page.evaluate(() => (document.querySelector('#rf-arbitration-card .scr-title-text') || {}).textContent || '');
/* What the adjudication page shows (runs in the page). Only of the arbitrator: the card, the list, the panel of the original decisions. */
function state() {
  const text = node => (node ? node.textContent : '');
  const block = document.querySelector('#rf-arbitration-card .rf-tags');
  return {
    title: text(document.querySelector('#rf-arbitration-card .scr-title-text')),
    block: !!block && !block.hidden && block.querySelectorAll('input').length > 0,
    boxes: [...document.querySelectorAll('#rf-arbitration-card .rf-tags input')].map(input => ({
      name: text(input.parentElement.querySelector('span')), on: input.checked, type: input.type, disabled: input.disabled })),
    status: text(document.querySelector('#rf-arbitration-card .rf-tags-status')),
    picked: [...document.querySelectorAll('#rf-arbitration-card .rf-tags-picked .chip')].filter(node => !node.closest('[hidden]')).map(text),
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
  const toggle = page.locator('#arbitrationQueueToggle');
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
  await waitFor(page, () => document.querySelectorAll('#rf-reading-list-arbitration .rf-reading-record').length > 0, 'the list shows reports');
  await page.locator(LIST + ' .rf-reading-record', { hasText: title }).first().click();
  await waitFor(page, text => (document.querySelector('#rf-arbitration-card .scr-title-text') || {}).textContent === text, 'the report is on show', { arg: title });
  if (block) await blockShown(page);
  await page.waitForTimeout(500);
}
const read = page => page.evaluate(state);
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
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/screening-arbitrations/session/item')
      && item.request().method() === 'POST', { timeout: 20000 }),
    page.locator('#rf-arbitration-include').click(),
  ]);
  assert.equal(response.status(), 200, `deciding an item failed: ${response.status()} ${(await response.text()).slice(0, 300)}`);
  const key = (await response.json()).item.zotero_key;
  await page.waitForTimeout(500);
  return key;
}
async function archive(page) {
  await quiet(page);
  const [response] = await Promise.all([
    page.waitForResponse(item => new URL(item.url()).pathname.endsWith('/screening-arbitrations/session/finish')
      && item.request().method() === 'POST', { timeout: 30000 }),
    page.locator('#rf-arbitration-footer button', { hasText: '完成并归档仲裁' }).click(),
  ]);
  assert.equal(response.status(), 200, `finishing the arbitration failed: ${response.status()} ${(await response.text()).slice(0, 300)}`);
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
    let ids = {};
    if (!off) {
      const design = await newGroup(owner.token, base, DESIGN, [RCT, COHORT, REVIEW]);
      const use = await newGroup(owner.token, base, USE, [KEY, BACKGROUND, FULLTEXT, HIDDEN]);
      for (const group of [design, use]) for (const tag of group.tags) ids[tag.name] = tag.tag_id;
      /* Tags are applied while screening is still open: each screener their own, the arbitrator their own. */
      const put = (who, table) => Promise.all(Object.entries(table).map(([title, names]) =>
        tag(who.token, base, task.byTitle[title], names.map(name => ids[name]))));
      await put(a, TAGS_OF_A);
      await put(b, TAGS_OF_B);
      const way = await screeningRight(true, owner, base, owner.token);
      await put(owner, TAGS_OF_MINE);
      await screeningRight(false, owner, base, owner.token);
      note('how the arbitrator got to tag', way);
      /* One of the tags a screener used is taken out of use from here on. */
      await must(base + '/article-tags/tags/' + ids[HIDDEN], { method: 'PATCH', token: owner.token, body: { active: false } });
    }
    /* The two screeners vote; they disagree on the first three reports. */
    const planA = Object.fromEntries(TITLES.map(title => [task.byTitle[title], 'include']));
    const planB = Object.fromEntries(TITLES.map((title, index) => [task.byTitle[title], index < CONFLICTS.length ? 'exclude' : 'include']));
    pageErrors.push(...await voteAs(browser, a, planA, task), ...await voteAs(browser, b, planB, task));
    await pauseEveryStage(owner.token, base);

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
        /* Below 1000 pixels the list is a panel of its own, closed to begin with and opened by its
           button; it opens with a movement, so it is measured and taken once it has come to rest. */
        const toggle = page.locator('#arbitrationQueueToggle');
        if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
        await waitFor(page, () => {
          const dock = document.querySelector('#rf-reading-list-arbitration').closest('.rf-reading-dock');
          return !dock.hidden && !dock.classList.contains('is-moving')
            && document.querySelector('#rf-reading-list-arbitration').getBoundingClientRect().height > 150;
        }, 'the list is open and at rest');
        await page.waitForTimeout(400);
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

    await check('the tag block sits on the arbitration card under the abstract, before the note row', async () => {
      await blockShown(page);
      const place = await page.evaluate(() => {
        const box = selector => {
          const node = document.querySelector(selector);
          if (!node) return null;
          const rect = node.getBoundingClientRect();
          return { top: Math.round(rect.top), bottom: Math.round(rect.bottom) };
        };
        const block = document.querySelector('#rf-arbitration-card .rf-tags');
        return { abstract: box('#rf-arbitration-card .absbox'), noAbstract: box('#rf-arbitration-card > p.hint'),
          toggle: box('#rf-arbitration-abstract-toggle'),
          above: block.previousElementSibling ? Math.round(block.previousElementSibling.getBoundingClientRect().bottom) : null,
          tags: box('#rf-arbitration-card .rf-tags'), note: box('#rf-arbitration-card .rf-arbitration-card-actions'),
          groups: [...document.querySelectorAll('#rf-arbitration-card .rf-tags-group-name')].map(node => node.textContent),
          boxes: [...document.querySelectorAll('#rf-arbitration-card .rf-tags input')].map(input => input.parentElement.querySelector('span').textContent) };
      });
      note('where the block sits at 1280', place);
      assert.deepEqual(place.groups, [DESIGN, USE], 'the block is the one of the screening pages: every group in use');
      assert.ok(place.abstract || place.noAbstract, 'the synthetic reports have an abstract or the note that they have none');
      /* The abstract is expanded to the card on this page (the toggle sits under it when there is an abstract). */
      const last = place.toggle || place.abstract || place.noAbstract;
      assert.equal(place.above, last.bottom, 'right under the abstract (or the note that there is none)');
      assert.ok(place.tags.top >= place.above && place.tags.bottom <= place.note.top, 'before the row of the note button');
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
      assert.equal(count('未打标签'), String(CONFLICTS.length - 1));
      assert.ok(!options.some(([text]) => text === HIDDEN), 'a tag out of use is not a column');
      const design = await optionsOf(await tagSection(page, DESIGN));
      assert.ok(design.filter(([text]) => text !== '未打标签').every(([, number]) => number === '0'),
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

    /* ---- a tick on the card: saved, or refused because the stage is paused ---- */
    let savedTick = false, tickedName = '';
    await check('a tick on the card is saved, or goes back with the words of the server while it refuses the arbitrator tick', async () => {
      await openRow(page, CONFLICTS[2]);
      const answer = await savedAfter(page, () => boxOf(page, REVIEW).click());
      note('what the server said of a tick on the adjudication page', { status: answer.status,
        code: answer.body?.detail?.code || answer.body?.detail?.error_code || null });
      if (answer.status === 200) {
        savedTick = true;
        tickedName = REVIEW;
        assert.deepEqual(answer.sent, { stage: 'screen', add: [ids[REVIEW]], remove: []}, 'one change, sent under the stage the server knows for marks');
        assert.equal(await boxOf(page, REVIEW).isChecked(), true, 'the box shows the tick');
        const row = (await read(page)).rows.find(item => item.title === CONFLICTS[2]);
        assert.deepEqual(row.tags, [REVIEW], 'the row of the report shows the tag at once');
        assert.deepEqual((await read(page)).picked, [REVIEW], 'and the line under the title');
      } else {
        assert.ok([403, 409].includes(answer.status), 'a refusal of the server, not an accident: ' + answer.status);
        await waitFor(page, name => {
          const input = [...document.querySelectorAll('#rf-arbitration-card .rf-tags input')]
            .find(one => one.parentElement.querySelector('span').textContent === name);
          return input && !input.checked && document.querySelector('#rf-arbitration-card .rf-tags-status').textContent.length > 0;
        }, 'the tick went back and the block says why', { arg: REVIEW });
        const seen = await read(page);
        assert.match(seen.status, /标签没有保存，已改回原来的样子。/, seen.status);
        assert.deepEqual(seen.rows.find(item => item.title === CONFLICTS[2]).tags, [], 'the row did not learn the refused tick');
      }
      assert.deepEqual(page.pageErrors, []);
    });
    if (savedTick) {
      await check('a tag ticked on the adjudication page is still there after a reload, and the list narrows by it', async () => {
        await page.reload();
        await pickTheTask(page, task);
        await quiet(page);
        await page.evaluate(() => go('arbitration'));
        await waitFor(page, () => !!document.querySelector('#rf-arbitration-card'), 'the page is back', { timeout: 30000 });
        const rows = (await read(page)).rows;
        assert.deepEqual(rows.find(row => row.title === CONFLICTS[2]).tags, [tickedName], 'still on its row');
        const design = await tagSection(page, DESIGN);
        await tickOption(page, design, tickedName);
        assert.deepEqual((await read(page)).rows.map(row => row.title), [CONFLICTS[2]], 'the list narrows by it');
        await tickOption(page, design, tickedName, false);
      });
    } else {
      await check('while the server refuses the tick, the filter group and the search go on counting the tags of the arbitrator only', async () => {
        const design = await optionsOf(await tagSection(page, DESIGN));
        assert.equal((design.find(([text]) => text === REVIEW) || [])[1], '0', 'the refused tick is not counted');
        assert.deepEqual(await search(page, REVIEW), []);
        await search(page, '');
      });
    }

    await check('the conclusion: each screener line of the panel carries that screener own tags; a tag out of use is grey', async () => {
      assert.equal(page.revealRequests.length, 0, 'nothing was asked of the reveal before the conclusion');
      await openRow(page, CONFLICTS[0]);
      await includeCurrent(page);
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
        if (await page.locator(PANEL).isVisible()) await page.locator('#arbitrationConditionsToggle').click();
        await page.locator(PANEL).waitFor({ state: 'hidden', timeout: 8000 });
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
        assert.deepEqual(use.map(([text]) => text), [KEY, BACKGROUND, FULLTEXT, '未打标签'], 'the group names the tags in use and the reports without one');
        assert.deepEqual(use.map(([, number]) => number), ['1', '1', '0', String(CONFLICTS.length - 1)], 'the counts are the arbitrator own');
        const design = await optionsOf(await tagSection(page, DESIGN));
        note('the counts of the group ' + DESIGN + ' at ' + width, design);
        assert.deepEqual(design.map(([text]) => text), [RCT, COHORT, REVIEW, '未打标签'], 'no tag out of use, nothing else');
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
        if (await page.locator(PANEL).isVisible()) await page.locator('#arbitrationConditionsToggle').click();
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
      await page.evaluate(() => go('arbitration'));
      await waitFor(page, () => (document.querySelector('#rf-arbitration-footer')?.textContent || '').includes('仲裁已归档'), 'the archived session is back', { timeout: 30000 });
      await openRow(page, CONFLICTS[1], { block: false });
      const seen = await read(page);
      assert.equal(seen.block, false, 'no block with boxes on a report in effect');
      assert.deepEqual(seen.picked, TAGS_OF_MINE[CONFLICTS[1]], 'the line under the title names the tags of the arbitrator');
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
      await bare.evaluate(() => go('arbitration'));
      await waitFor(bare, () => !!document.querySelector('#rf-arbitration-card'), 'the card is shown', { timeout: 30000 });
      await bare.waitForTimeout(1200);
      assert.equal(await bare.locator('#rf-arbitration-reader .rf-tags, #rf-arbitration-reader .rf-tags-picked:not([hidden]), #rf-arbitration-reader .rf-tag, #rf-arbitration-reader .rf-reading-tag-manage:not([hidden])').count(), 0,
        'no block, no line under the title, no tag on a row, no way to the page that manages the groups');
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
