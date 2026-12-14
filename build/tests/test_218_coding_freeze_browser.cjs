'use strict';
/*
 * Real-browser gate of the coding review desk over real endpoints. This first part covers the
 * entry button, the shell of the desk and what it says while there is nothing to review in it:
 *  - the adjudicator of a team task sees the entry button on the coding page, right after the
 *    personal worklist button; the desk opens on it, shows the title and the empty state, and
 *    closes by its button; leaving the page afterwards raises no error;
 *  - on a window 390 pixels wide the desk fills the window;
 *  - the same on an English interface;
 *  - a coder of the team does not see the entry button;
 *  - the owner of the task who is not an adjudicator sees the button marked read-only and the
 *    sentence for the owner at the top of the desk;
 *  - a task that is not a team task has no entry button;
 *  - a coder whose account cannot be found any more is named as a member who left (the server's
 *    answer for a missing account, the account number in place of the name, is put in the answer
 *    of the cells on the way: a real mismatch needs a task package imported on another server);
 *  - an older server whose /api/runtime has no item for the switch shows the entry button;
 *  - no script error on the way.
 * With REVIEWFLOW_CODING_REVIEW_OFF=1 against an instance started with the switch off: no entry
 * button, the desk does not open, and not one request of the review routes.
 *
 * The accounts and the tasks are prepared through the API; everything under test goes through the
 * page.
 *
 * Run (build/tests/test_218_coding_freeze_browser.py starts and stops isolated server-mode
 * instances and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_CODING_REVIEW_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_CODING_REVIEW_DATA=<scratch data folder of that instance> \
 *   node build/tests/test_218_coding_freeze_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_CODING_REVIEW_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_CODING_REVIEW_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_CODING_REVIEW_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'coding-review', 'artifacts');
/* A folder to copy the screenshots to, so that they outlive the run. */
const KEEP = process.env.REVIEWFLOW_CODING_REVIEW_KEEP || '';
/* The instance was started with the switch off. */
const OFF = process.env.REVIEWFLOW_CODING_REVIEW_OFF === '1';
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_CODING_REVIEW_URL and REVIEWFLOW_CODING_REVIEW_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const TITLES = ['Review desk report on ants', 'Review desk report on birches', 'Review desk report on clouds'];
const RIS = TITLES.map((title, index) => [
  'TY  - JOUR', `ID  - DESK${index + 1}`, `TI  - ${title}`, 'AU  - Open, Author',
  `DO  - 10.9999/coding-review.${index + 1}`, 'PY  - 2024', 'ER  - ', ''].join('\n')).join('\n');
const CJK = /[\u3400-\u9fff]/;
const DESK = 'dialog.rf-coding-review';
const ACCESS = '/coding/review/access';
/* What the desk says while nothing is in it, in Chinese and in English, for what the server
 * answered to the first page of the desk. */
const EMPTY = {
  zh: { records: total => total > 0 ? `共 ${total} 篇文献。` : '还没有进入编码阶段的文献。',
    noCoders: '还没有可核对的编码值：团队里要有角色为“编码员”的成员，并且他们已经在编码页保存过。' },
  en: { records: total => total > 0 ? `${total} reports in all.` : 'No reports have reached the coding stage yet.',
    noCoders: 'Nothing to review yet. The team needs a member with the coder role who has saved coding on the coding page.' },
};
const emptySentence = (cells, language) => [EMPTY[language].records(cells.total),
  ...(cells.coders.length === 0 ? [EMPTY[language].noCoders] : [])].join(' ');
/* Which stylesheet rules reach the desk: the computed style and every rule of the page whose
 * selector names a dialog and takes the desk, with the condition it is under. */
function deskRules() {
  const desk = document.querySelector('dialog.rf-coding-review');
  const style = getComputedStyle(desk);
  const picked = {};
  for (const name of ['position', 'inset', 'margin', 'width', 'height', 'max-width', 'max-height', 'padding',
    'box-sizing', 'border-width', 'zoom', 'transform']) picked[name] = style.getPropertyValue(name);
  const rules = [];
  const visit = (list, condition) => {
    for (const rule of list) {
      if (rule instanceof CSSMediaRule) visit(rule.cssRules, rule.conditionText);
      else if (rule instanceof CSSStyleRule && /dialog/i.test(rule.selectorText)
        && rule.selectorText.split(',').some(part => { try { return desk.matches(part.trim()); } catch { return false; } })) {
        rules.push({ condition, selector: rule.selectorText.slice(0, 160), css: rule.style.cssText.slice(0, 300) });
      } else if (rule.cssRules && !(rule instanceof CSSStyleRule)) visit(rule.cssRules, condition);
    }
  };
  for (const sheet of document.styleSheets) { try { visit(sheet.cssRules, ''); } catch { /* not readable: another origin */ } }
  return { picked, rules };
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
    console.log(String((error && error.stack) || error).split('\n').slice(0, 14).join('\n'));
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
}

/* ---------- HTTP ---------- */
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

/* A task with three reports whose source is active, so they wait in the queues. */
async function newTask(token, label) {
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'review-desk-' + label + '-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'review-desk.ris');
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 20000;
  let articles = [];
  while (Date.now() < deadline) {
    articles = (await must(base + '/articles', { token })).articles || [];
    if (articles.length >= TITLES.length) break;
    await sleep(200);
  }
  assert.equal(articles.length, TITLES.length, 'the task must hold the three synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === 'review-desk.ris');
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  return { taskId: task.task_id, base };
}

/* A team task through the product's own interfaces: the owner takes the adjudicator role unless
 * ``adjudicator`` says otherwise, and ``member`` is invited as a coder. Returns what the server
 * answers each of them on the entry verdict. */
async function teamTask(owner, member, { label, adjudicator = true } = {}) {
  const task = await newTask(owner.token, label);
  if (adjudicator) {
    await must(task.base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
  }
  await must(task.base + '/team-progress', { token: owner.token });
  await must(task.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: member.username, role: 'coder' } });
  await must(task.base + '/collaboration/business-role/' + member.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
  await must('/api/tasks?include_archived=true', { token: member.token });
  await must(task.base + '/team-progress', { token: member.token });
  const verdict = async who => (await must(task.base + ACCESS, { token: who.token }));
  return {...task, owner: await verdict(owner), member: await verdict(member)};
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
/* ``beforeGoto`` gets the context before the page is opened: the test can change what a route
 * answers on the way. */
async function open(browser, token, { language = null, width = 1440, height = 1000, beforeGoto = null } = {}) {
  const context = await browser.newContext({ viewport: { width, height } });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.reviewRequests = [];
  page.on('request', request => {
    const route = new URL(request.url()).pathname;
    if (route.includes('/coding/review/') || route.includes('/coding/consensus') || route.includes('/coding/freezes')) {
      page.reviewRequests.push(request.method() + ' ' + route);
    }
  });
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  if (beforeGoto) await beforeGoto(context);
  await page.goto(SERVER + '/#workspace/home');
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 25000 });
  await waitFor(page, () => !!S.user && Array.isArray(S.tasks), 'the session is loaded');
  return page;
}
async function pickTheTask(page, task) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    await pickTask(id, { silent: true });
  }, task.taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && !!S.task && S.task.task_id === id, task.taskId, { timeout: 25000 });
  await page.waitForTimeout(600);
}
async function nav(page, destination) {
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const ok = await page.evaluate(target => go(target), destination);
    if (ok === true) {
      const shown = await waitFor(page, section => {
        const node = document.querySelector(`#appMain section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `page shown (${destination})`, { timeout: 5000, arg: destination }).catch(() => false);
      if (shown) { await page.waitForTimeout(500); return; }
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`navigation failed: ${destination}`);
}
/* The coding page of the task. Returns the answer the server gave to the entry verdict. */
async function codingPage(page, task) {
  await pickTheTask(page, task);
  const answered = page.waitForResponse(response => new URL(response.url()).pathname.endsWith(ACCESS), { timeout: 20000 });
  await nav(page, 'bench');
  const response = await answered;
  let verdict = null;
  try { verdict = await response.json(); } catch { /* not JSON: the status says enough */ }
  await quiet(page);
  /* The verdict is put on the button in the steps after the answer. */
  await page.waitForTimeout(400);
  return { status: response.status(), verdict };
}
/* What the page shows of the entry button. */
function entryShown() {
  const button = document.getElementById('rfCodingReviewEntry');
  const worklist = document.getElementById('rfCodingWorklist');
  if (!button) return { exists: false };
  const rect = button.getBoundingClientRect();
  return {
    exists: true, hidden: button.hidden, text: button.textContent,
    visible: !!(button.offsetWidth || button.offsetHeight || button.getClientRects().length),
    afterWorklist: !!worklist && worklist.nextElementSibling === button,
    rect: { left: Math.round(rect.left), top: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) },
    viewport: { width: innerWidth, height: innerHeight },
  };
}
/* What the desk shows. */
function deskShown() {
  const desk = document.querySelector('dialog.rf-coding-review');
  if (!desk) return { exists: false };
  const rect = desk.getBoundingClientRect();
  const notice = desk.querySelector('p[role="note"]');
  return {
    exists: true, open: desk.open,
    rect: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
    viewport: { width: innerWidth, height: innerHeight },
    title: desk.querySelector('h3').textContent,
    notice: notice.textContent, noticeHidden: notice.hidden,
    coders: desk.querySelector('.rf-coding-review-coders').textContent,
    status: desk.querySelector('p[role="status"]').textContent,
    close: desk.querySelector('.rf-coding-review-head button').textContent,
    readOnly: desk.classList.contains('rf-readonly'),
    focusIsTitle: document.activeElement === desk.querySelector('h3'),
    chinese: (desk.textContent.match(new RegExp('[\\u3400-\\u9fff]', 'g')) || []).join(''),
  };
}
/* What the page says in toasts at this moment (they go away by themselves). */
function toastsShown() {
  return [...document.querySelectorAll('#toasts .toast')].map(node => node.textContent);
}
/* Whether a desk is open on the page. */
const deskOpen = page => page.evaluate(selector => !!document.querySelector(selector + '[open]'), DESK);
async function openDesk(page) {
  await quiet(page);
  await page.locator('#rfCodingReviewEntry').click();
  await page.locator(DESK + '[open]').waitFor({ state: 'visible', timeout: 6000 });
  /* The desk says it is loading until the page was read. */
  await waitFor(page, selector => !/载入|Loading/.test(document.querySelector(selector + ' p[role="status"]').textContent),
    'the desk has read its page', { arg: DESK });
  await page.waitForTimeout(200);
  return page.evaluate(deskShown);
}
async function closeDesk(page) {
  await quiet(page);
  await page.locator(DESK + ' .rf-coding-review-head button').click();
  await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the desk is gone', { arg: DESK });
}

/* ---------- the instance with the switch off ---------- */
async function offRun(browser) {
  const owner = await account('review-off-owner');
  const member = await account('review-off-coder');
  const team = await teamTask(owner, member, { label: 'off' });
  note('the server with the switch off: /api/runtime', await must('/api/runtime'));
  note('the verdicts the server gives with the switch off', { owner: team.owner, member: team.member });
  const pages = [];
  try {
    await check('the server with the switch off: no entry button on the coding page, the desk does not open, nothing is asked of the review routes', async () => {
      const page = await open(browser, owner.token);
      pages.push(page);
      await pickTheTask(page, team);
      const sent = page.reviewRequests.length;
      await nav(page, 'bench');
      await quiet(page);
      /* No request is on its way whose answer could still show the button: give it a moment. */
      await page.waitForTimeout(1500);
      const entry = await page.evaluate(entryShown);
      note('the entry button with the switch off', entry);
      note('the toasts on the coding page with the switch off', await page.evaluate(toastsShown));
      assert.equal(entry.exists, true, 'the page script is loaded and puts the button on the page');
      assert.equal(entry.hidden, true, 'the button is hidden');
      assert.equal(entry.visible, false, 'the button takes no room');
      assert.deepEqual(page.reviewRequests.slice(sent), [], 'nothing is asked of the review routes');
      assert.equal(await page.evaluate(() => window.RFCodingReview.open()), false, 'the desk does not open');
      assert.equal(await deskOpen(page), false);
      assert.deepEqual(page.reviewRequests.slice(sent), [], 'still nothing is asked');
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
      await shot(page, 'coding-review-10-switch-off');
    });
  } finally {
    for (const opened of pages) await opened.context().close().catch(() => {});
  }
}

/* ---------- the instance with the switch on ---------- */
async function onRun(browser) {
  const owner = await account('review-owner');
  const member = await account('review-coder');
  const plain = await account('review-plain-owner');
  const team = await teamTask(owner, member, { label: 'team' });
  const owned = await teamTask(plain, member, { label: 'owned', adjudicator: false });
  const personal = await newTask(owner.token, 'personal');
  note('what the server answers to the entry verdict', {
    owner: team.owner, member: team.member, ownerNotAdjudicator: owned.owner, runtime: await must('/api/runtime') });
  const personalVerdict = await http(personal.base + ACCESS, { token: owner.token });
  note('the entry verdict on a task that is not a team task', { status: personalVerdict.status, data: personalVerdict.data });
  /* The first page of the desk as the server answers it to the adjudicator: the task is new, no
   * report has reached the coding stage and nothing was fetched, so the desk is empty. */
  const cells = await must(team.base + '/coding/review/cells?offset=0&limit=50', { token: owner.token });
  note('the first page of the desk as the server answers it', { total: cells.total, coders: cells.coders, items: cells.items.length });
  const pages = [];
  let page;

  try {
    await check('the adjudicator sees the entry button after the personal worklist button; the desk opens, says what is empty and closes', async () => {
      page = await open(browser, owner.token);
      pages.push(page);
      const { status, verdict } = await codingPage(page, team);
      assert.equal(status, 200, 'the entry verdict is answered');
      assert.equal(verdict.can_open, true, JSON.stringify(verdict));
      const entry = await page.evaluate(entryShown);
      note('the entry button for the adjudicator', entry);
      note('the toasts on the coding page before the desk was ever opened', await page.evaluate(toastsShown));
      assert.equal(entry.exists, true, 'the button is on the page');
      assert.equal(entry.hidden, false);
      assert.equal(entry.visible, true, 'the button is visible');
      assert.equal(entry.text, '编码核对台');
      assert.equal(entry.afterWorklist, true, 'it sits right after the personal worklist button');
      assert.ok(entry.rect.left >= 0 && entry.rect.left + entry.rect.width <= entry.viewport.width, 'the button is inside the window: ' + JSON.stringify(entry.rect));
      assert.equal(await deskOpen(page), false, 'the desk is closed before the click');
      await shot(page, 'coding-review-1a-entry-zh');
      const desk = await openDesk(page);
      note('the desk for the adjudicator', desk);
      assert.equal(desk.title, '编码核对台');
      assert.equal(desk.focusIsTitle, true, 'the focus is on the title when the desk opens');
      assert.equal(desk.noticeHidden, true, 'no sentence for the owner: the adjudicator may write');
      assert.equal(desk.readOnly, false);
      /* What the page says is what the server answered to the first page of the desk. */
      assert.equal(desk.coders, cells.coders.length ? '编码员：' + cells.coders.map(item => item.name).join(' · ') : '');
      assert.equal(desk.status, emptySentence(cells, 'zh'));
      assert.equal(desk.close, '关闭');
      await shot(page, 'coding-review-1b-desk-empty-zh');
      await closeDesk(page);
      assert.equal(await deskOpen(page), false, 'the desk is closed');
      /* Opened again by the keyboard: Enter on the focused button. */
      await page.evaluate(() => {
        window.__entryClicks = 0;
        document.getElementById('rfCodingReviewEntry').addEventListener('click', () => { window.__entryClicks += 1; });
        document.getElementById('rfCodingReviewEntry').focus();
      });
      await page.keyboard.press('Enter');
      await page.waitForTimeout(800);
      note('Enter on the focused entry button', await page.evaluate(() => ({
        clicks: window.__entryClicks, focused: document.activeElement?.id,
        open: !!document.querySelector('dialog.rf-coding-review[open]')})));
      await page.locator(DESK + '[open]').waitFor({ state: 'visible', timeout: 6000 });
      await waitFor(page, selector => /文献|reports/.test(document.querySelector(selector + ' p[role="status"]').textContent),
        'the desk opened by the keyboard has read its page', { arg: DESK });
      assert.equal(await page.evaluate(deskShown).then(shown => shown.status), emptySentence(cells, 'zh'));
      await page.keyboard.press('Escape');
      await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the Escape key closes the desk', { arg: DESK });
      /* Leaving the page: to the analysis page, to another task and back. */
      await nav(page, 'analysis');
      await pickTheTask(page, personal);
      await nav(page, 'home');
      await pickTheTask(page, team);
      await nav(page, 'home');
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('on a window 390 pixels wide the desk fills the window', async () => {
      const phone = await open(browser, owner.token, { width: 390, height: 844 });
      pages.push(phone);
      await codingPage(phone, team);
      const entry = await phone.evaluate(entryShown);
      note('the entry button on the phone', entry);
      assert.equal(entry.visible, true, 'the button can be reached on the phone');
      const desk = await openDesk(phone);
      note('the desk on the phone', desk);
      note('the stylesheet rules that reach the desk on the phone', await phone.evaluate(deskRules));
      assert.ok(desk.rect.left <= 0.5 && desk.rect.top <= 0.5, 'the desk starts at the corner of the window: ' + JSON.stringify(desk.rect));
      assert.ok(desk.rect.width >= desk.viewport.width - 0.5, 'the desk is as wide as the window: ' + JSON.stringify(desk.rect));
      assert.ok(desk.rect.height >= desk.viewport.height - 0.5, 'the desk is as tall as the window: ' + JSON.stringify(desk.rect));
      assert.equal(desk.title, '编码核对台');
      await shot(phone, 'coding-review-2-phone-390');
      await closeDesk(phone);
      assert.deepEqual(phone.pageErrors, [], phone.pageErrors.join('\n'));
    });

    await check('the English interface shows the English sentences on the button, in the desk and on its close button', async () => {
      const english = await open(browser, owner.token, { language: 'en' });
      pages.push(english);
      await codingPage(english, team);
      const entry = await english.evaluate(entryShown);
      assert.equal(entry.text, 'Coding review desk', JSON.stringify(entry));
      const desk = await openDesk(english);
      note('the desk on the English interface', desk);
      assert.equal(desk.title, 'Coding review desk');
      assert.equal(desk.status, emptySentence(cells, 'en'));
      assert.equal(desk.close, 'Close');
      assert.equal(desk.chinese, '', 'no Chinese sentence is left in the desk');
      await shot(english, 'coding-review-3-english');
      await closeDesk(english);
      assert.deepEqual(english.pageErrors, [], english.pageErrors.join('\n'));
    });

    await check('a coder of the team does not see the entry button', async () => {
      const coder = await open(browser, member.token);
      pages.push(coder);
      const { status, verdict } = await codingPage(coder, team);
      assert.equal(status, 200, 'the entry verdict is answered');
      assert.equal(verdict.can_open, false, JSON.stringify(verdict));
      const entry = await coder.evaluate(entryShown);
      note('the entry button for the coder', entry);
      assert.equal(entry.exists, true, 'the button is on the page');
      assert.equal(entry.hidden, true, 'the button is hidden');
      assert.equal(entry.visible, false, 'the button takes no room');
      assert.equal(await deskOpen(coder), false, 'no desk is open');
      await shot(coder, 'coding-review-4-coder-no-entry');
      assert.deepEqual(coder.pageErrors, [], coder.pageErrors.join('\n'));
    });

    await check('the owner who is not an adjudicator sees the button marked read-only and the sentence for the owner in the desk', async () => {
      const read = await open(browser, plain.token);
      pages.push(read);
      const { verdict } = await codingPage(read, owned);
      assert.equal(verdict.can_open, true, JSON.stringify(verdict));
      assert.equal(verdict.is_owner, true, JSON.stringify(verdict));
      assert.equal(verdict.can_write === true && verdict.can_freeze === true, false, 'the owner here may not write: ' + JSON.stringify(verdict));
      const entry = await read.evaluate(entryShown);
      assert.equal(entry.visible, true, JSON.stringify(entry));
      assert.equal(entry.text, '编码核对台（只读）');
      await shot(read, 'coding-review-5a-entry-readonly');
      const desk = await openDesk(read);
      note('the desk for the owner who is not an adjudicator', desk);
      assert.equal(desk.noticeHidden, false, 'the sentence for the owner is shown');
      assert.equal(desk.notice, '你是任务负责人，可以查看核对进度和冻结记录；写核对结果、冻结需要“裁决员”角色。');
      assert.equal(desk.readOnly, true);
      assert.equal(desk.title, '编码核对台', 'the title of the desk is not marked');
      await shot(read, 'coding-review-5b-desk-owner-readonly');
      await closeDesk(read);
      assert.deepEqual(read.pageErrors, [], read.pageErrors.join('\n'));
    });

    await check('a task that is not a team task has no entry button', async () => {
      const solo = await open(browser, owner.token);
      pages.push(solo);
      const { status, verdict } = await codingPage(solo, personal);
      note('the entry verdict on the personal task, as the page got it', { status, verdict });
      assert.equal(status, 200, 'the server answers; it does not fail on a task that is not a team task');
      assert.equal(verdict.team, false, JSON.stringify(verdict));
      const entry = await solo.evaluate(entryShown);
      assert.equal(entry.hidden, true, 'the button is hidden');
      assert.equal(entry.visible, false, 'the button takes no room');
      await shot(solo, 'coding-review-6-personal-task');
      assert.deepEqual(solo.pageErrors, [], solo.pageErrors.join('\n'));
    });

    await check('a coder whose account cannot be found is named as a member who left, and the desk is not disturbed', async () => {
      /* The server names a coder with the account number when the account cannot be found. The
       * same answer says of three reports that they are in the queue, so the count is on the desk
       * as well. */
      const olderAnswer = async route => {
        const response = await route.fetch();
        const body = await response.json();
        body.total = 3;
        body.coders = [{ rater_id: '12', name: '12' }, { rater_id: String(member.userId), name: member.username }];
        await route.fulfill({ response, json: body });
      };
      const left = await open(browser, owner.token, { beforeGoto: context => context.route('**/coding/review/cells*', olderAnswer) });
      pages.push(left);
      await codingPage(left, team);
      const desk = await openDesk(left);
      note('the desk with a coder whose account cannot be found', desk);
      assert.equal(desk.coders, '编码员：成员 #12（已不在团队） · ' + member.username);
      assert.equal(desk.status, '共 3 篇文献。', 'the rest of the desk is not disturbed');
      await shot(left, 'coding-review-7-member-left');
      await closeDesk(left);
      assert.deepEqual(left.pageErrors, [], left.pageErrors.join('\n'));
    });

    await check('an older server whose answer has no item for the switch shows the entry button', async () => {
      /* The page reads /api/runtime once when it enters the app: the answer is changed before the
       * page opens. */
      const older = await open(browser, owner.token, { beforeGoto: context => context.route('**/api/runtime', async route => {
        const response = await route.fetch();
        const body = await response.json();
        delete body.coding_review_page;
        await route.fulfill({ response, json: body });
      }) });
      pages.push(older);
      await codingPage(older, team);
      const entry = await older.evaluate(entryShown);
      assert.equal(entry.visible, true, JSON.stringify(entry));
      assert.equal(entry.text, '编码核对台');
      const desk = await openDesk(older);
      assert.equal(desk.title, '编码核对台', 'the desk opens as on a server that has the item');
      await shot(older, 'coding-review-8-older-server');
      await closeDesk(older);
      assert.deepEqual(older.pageErrors, [], older.pageErrors.join('\n'));
    });

    await check('no script error on the way, on every page that was opened', async () => {
      const errors = pages.flatMap((opened, index) => opened.pageErrors.map(message => 'page ' + index + ': ' + message));
      assert.deepEqual(errors, [], errors.join('\n'));
    });
  } finally {
    for (const opened of pages) await opened.context().close().catch(() => {});
  }
}

async function main() {
  const browser = await chromium.launch();
  try {
    if (OFF) await offRun(browser);
    else await onRun(browser);
  } finally {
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
