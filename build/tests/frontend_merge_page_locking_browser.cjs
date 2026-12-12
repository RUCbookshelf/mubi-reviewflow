'use strict';
/*
 * Real-browser gate of three things of the merge arbitration page and of the team panel, over real
 * endpoints:
 *  - a reference whose adjudication is in effect is locked in the table: greyed out, with the note,
 *    showing the conclusion in effect; saving the other references is not refused and leaves the
 *    locked one out; when nothing is left to save the save button says so;
 *  - two identical decision packages are refused with the sentence of the interface language, naming
 *    both screeners;
 *  - the team panel tells the owner whether adjudication can start and, if not, what is missing, with
 *    the way to the pause controls;
 *  - the same places on an English, a Russian and an Arabic interface;
 *  - no script error on the way.
 *
 * The accounts, the tasks, the members, the votes, the pauses and the first adjudication in effect
 * are prepared through the API; everything under test goes through the page. What a fresh server
 * never answers on its own is put in front of the page by answering that one request from the
 * browser: a task never registered for the team flow, a team store that cannot be read, and the
 * server's switch being off (no marks on the rows, the check answering 404). Every other answer
 * comes from the server.
 *
 * Run (build/tests/frontend_merge_page_locking_browser.py starts and stops an isolated server-mode
 * instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_MERGE_LOCK_URL=http://127.0.0.1:<port> \
 *   REVIEWFLOW_MERGE_LOCK_DATA=<scratch data folder of that instance> \
 *   REVIEWFLOW_MERGE_LOCK_SHOTS=<folder for the screenshots> \
 *   node build/tests/frontend_merge_page_locking_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_MERGE_LOCK_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_MERGE_LOCK_DATA || '';
const SHOTS = process.env.REVIEWFLOW_MERGE_LOCK_SHOTS || path.join(os.tmpdir(), 'merge-page-locking', 'shots');
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_MERGE_LOCK_URL and REVIEWFLOW_MERGE_LOCK_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(SHOTS, { recursive: true });

const RIS = `TY  - JOUR
TI  - Study One
AU  - Ada
DO  - 10.9999/mergelock.1
PY  - 2020
ER  -

TY  - JOUR
TI  - Study Two
AU  - Bob
DO  - 10.9999/mergelock.2
PY  - 2021
ER  -

TY  - JOUR
TI  - Study Three
AU  - Cal
DO  - 10.9999/mergelock.3
PY  - 2022
ER  -
`;
const ARTICLE_COUNT = 3;
const PAUSED = 'arbitration_screening_not_paused';

/* What the page says, in the four interfaces the gate looks at. */
const WORDS = {
  zh: {
    ready: '现在可以开始裁决。', missing: '现在还不能开始裁决，还差这些：', go: '去暂停筛选',
    why: {
      task_not_registered: '任务还没完成团队设置。',
      team_arbitration_roster_unavailable: '能筛选的成员不到两位。',
      [PAUSED]: '筛选还没全部暂停，要先暂停才能裁决。',
      no_conflicts: '筛选员现在没有意见不一致的文献，不需要裁决。',
      team_arbitration_state_unavailable: '团队的数据现在读不出来，稍后再看。'
    },
    note: '这篇的裁决已生效，改不了；要改请走「更正已生效裁决」。',
    nothing: '没有可保存的行：有冲突的文献都已有生效的裁决。',
    saved: '仲裁记录 #', refused: '不能改判', include: '纳入'
  },
  en: {
    ready: 'Adjudication can start now.', missing: 'Adjudication cannot start yet. What is still missing:',
    go: 'Go to pause screening',
    why: {
      task_not_registered: 'The task has not finished its team setup.',
      team_arbitration_roster_unavailable: 'Fewer than two members can screen.',
      [PAUSED]: 'Screening is not fully paused yet; it has to be paused before adjudication.',
      no_conflicts: 'The screeners currently disagree on no reference, so there is nothing to adjudicate.',
      team_arbitration_state_unavailable: 'The team data cannot be read right now; look again later.'
    },
    note: 'The adjudication of this reference has taken effect and cannot be changed here; to change it, use “Correct a settled adjudication”.',
    nothing: 'There is nothing to save: every reference with a conflict already has an adjudication in effect.',
    loaded: 'Loaded decisions from 2 screeners on the server.',
    identical: 'bob and alice submitted identical decision packages; check whether the same file was imported twice'
  },
  ru: {
    ready: 'Теперь можно начинать арбитраж.', missing: 'Арбитраж пока нельзя начать. Чего ещё не хватает:',
    go: 'Перейти к приостановке скрининга',
    why: {
      task_not_registered: 'Задача ещё не завершила настройку команды.',
      team_arbitration_roster_unavailable: 'Просматривать могут меньше двух участников.',
      [PAUSED]: 'Скрининг ещё не полностью приостановлен; его нужно приостановить перед арбитражем.',
      no_conflicts: 'Участники скрининга сейчас не расходятся ни по одной работе — арбитраж не нужен.',
      team_arbitration_state_unavailable: 'Данные команды сейчас не удаётся прочитать; посмотрите позже.'
    },
    note: 'Решение по этой работе вступило в силу и не может быть изменено здесь; чтобы изменить его, используйте «Исправить вступившее в силу решение».',
    nothing: 'Сохранять нечего: по каждой работе с разногласием уже есть вступившее в силу решение.',
    identicalPart: 'полностью совпадают',
    identical: 'Пакеты решений bob и alice полностью совпадают; проверьте, не импортирован ли один и тот же файл дважды'
  },
  ar: {
    ready: 'يمكن بدء التحكيم الآن.', missing: 'لا يمكن بدء التحكيم بعد. ما زال ينقص:',
    go: 'الانتقال إلى إيقاف الفرز مؤقتًا',
    why: {
      task_not_registered: 'لم تكتمل بعد إعدادات فريق المهمة.',
      team_arbitration_roster_unavailable: 'أقل من عضوين يستطيعون الفرز.',
      [PAUSED]: 'الفرز لم يتوقف مؤقتًا بالكامل بعد؛ يجب إيقافه مؤقتًا قبل التحكيم.',
      no_conflicts: 'لا يوجد حاليًا خلاف بين المفرزين على أي مرجع، فلا حاجة للتحكيم.',
      team_arbitration_state_unavailable: 'يتعذَّر الآن قراءة بيانات الفريق؛ تحقق مرة أخرى لاحقًا.'
    },
    note: 'أصبح التحكيم على هذه المرجع نافذًا ولا يمكن تغييره هنا؛ لتغييره استخدم «تصحيح تحكيم نافذ».',
    nothing: 'لا يوجد ما يُحفظ: كل مرجع مختلف عليه لديه بالفعل تحكيم نافذ.',
    identicalPart: 'متطابقتان',
    identical: 'حزمتا قرارات bob وalice متطابقتان؛ تحقق مما إذا كان الملف نفسه قد استُورد مرتين'
  }
};
const CODES = Object.keys(WORDS.zh.why);
const LINE = '#teamArbitrationReadiness';
const LOCKED_ROW = '#confBody tr[data-finalized="true"]';

/* The one line the page shows for an answer of the check. */
function lineFor(words, real) {
  if (real.ready) return words.ready;
  const parts = [words.missing];
  for (const code of real.missing) {
    parts.push(words.why[code]);
    if (code === PAUSED && real.screening?.can_pause) parts.push(words.go);
  }
  return parts.join(' ');
}
/* An answer of the check with these ways of missing something. */
const answerWith = (missing, canPause = true) => ({
  stage: 'stage1', ready: missing.length === 0,
  registered: !missing.includes('task_not_registered'),
  required_screeners: { ok: !missing.includes('team_arbitration_roster_unavailable'), count: 2 },
  screening: { paused: !missing.includes(PAUSED), not_paused_stages: missing.includes(PAUSED) ? ['fulltext', 'coding'] : [],
    who_can_pause: 'owner', can_pause: canPause },
  conflicts: { count: 2 }, missing });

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

function cjk(text) {
  return /[\u3400-\u9fff\uf900-\ufaff]/.test(String(text || ''));
}

/* ---------- HTTP preparation (accounts, tasks, members, votes, pauses) ---------- */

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

async function requireOk(route, options) {
  const result = await http(route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 400)}`);
  }
  return result.data;
}

async function register(username) {
  return requireOk('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } });
}

async function createTask(token, taskName) {
  const task = await requireOk('/api/tasks', { method: 'POST', token, body: { name: taskName } });
  const taskId = task.task_id;
  const form = new FormData();
  form.append('file', new Blob([RIS], { type: 'text/plain' }), 'merge-locking.ris');
  await requireOk(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
  const deadline = Date.now() + 20000;
  let keys = [];
  while (Date.now() < deadline) {
    keys = await keysOf(token, taskId);
    if (keys.length >= ARTICLE_COUNT) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(keys.length, ARTICLE_COUNT, 'the isolated task must hold exactly three synthetic references');
  return taskId;
}

async function keysOf(token, taskId) {
  const articles = await requireOk(`/api/tasks/${taskId}/articles`, { token });
  return (articles.articles || []).map(item => item.zotero_key).sort();
}

/* A task whose owner can arbitrate. */
async function prepareOwner(username) {
  const account = await register(username);
  const token = account.token;
  const userId = account.user && account.user.id;
  const taskId = await createTask(token, 'merge-page-locking-' + crypto.randomBytes(3).toString('hex'));
  await requireOk(`/api/tasks/${taskId}/collaboration/business-role/${userId}`, {
    method: 'PUT', token, body: { business_role: 'reconciler' } });
  return { token, userId, taskId };
}

/* Every stage of the task set to one mode, the way the owner saves the workflow settings. */
async function stagesOf(token, taskId, mode) {
  const base = `/api/tasks/${taskId}`;
  const settings = await requireOk(base + '/workflow-settings', { token });
  for (const stage of ['screen', 'fulltext', 'coding']) settings.stages[stage].mode = mode;
  await requireOk(base + '/workflow-settings', { method: 'PUT', token, body: {
    expected_version: settings.version, stages: settings.stages, evidence_required_field_ids: [] } });
}

/* A member who screens: invited the way the team panel does it, then given the role. */
async function inviteScreener(token, taskId, account) {
  const base = `/api/tasks/${taskId}`;
  await requireOk(base + '/collaboration/invite', { method: 'POST', token, body: { username: account.user.username, role: 'coder' } });
  await requireOk(base + '/collaboration/business-role/' + account.user.id, { method: 'PUT', token, body: { business_role: 'coder' } });
}

async function vote(token, taskId, key, decision, reason = '') {
  await requireOk(`/api/tasks/${taskId}/decisions`, { method: 'POST', token,
    body: { zotero_key: key, decision, reason, notes: '', tags: '' } });
}

const readiness = (token, taskId) => requireOk(
  `/api/tasks/${taskId}/screening-arbitrations/readiness?stage=stage1`, { token });

/* ---------- browser helpers ---------- */

async function waitFor(page, predicate, label, { timeout = 20000, interval = 150, arg } = {}) {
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

async function openAs(browser, token, hash, { language = null, taskId = null } = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  const pageErrors = [];
  page.pageErrors = pageErrors;
  page.on('pageerror', error => pageErrors.push(error.message));
  if (language) await page.addInitScript(code => localStorage.setItem('rf_lang', code), language);
  await page.addInitScript(value => sessionStorage.setItem('rf_token', value), token);
  await page.goto(SERVER + '/#' + hash);
  await page.waitForFunction(() => typeof S !== 'undefined' && S.task, null, { timeout: 25000 });
  await page.waitForTimeout(1200);
  if (taskId && (await page.evaluate(() => S.task.task_id)) !== taskId) await pickTaskIn(page, taskId);
  return page;
}

/* The page refreshes its task list every 30 s, so a task made through the API is unknown to it
 * until the list is read again. */
async function pickTaskIn(page, taskId) {
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(task => task.task_id === id); attempt += 1) {
      await loadTasks();
    }
    await pickTask(id, { silent: true });
  }, taskId);
  await page.waitForFunction(id => typeof S !== 'undefined' && S.task && S.task.task_id === id, taskId, { timeout: 25000 });
  await page.waitForTimeout(800);
}

async function nav(page, destination, { timeout = 20000 } = {}) {
  /* go() returns false without navigating while the refresh guard defers it; retry until shown. */
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(target => go(target), destination);
    if (last === true) {
      const visible = await waitFor(page, section => {
        const node = document.querySelector(`section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `target page visible (${destination})`, { timeout: 5000, arg: destination }).catch(() => false);
      if (visible) return true;
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`navigation failed (go()=${JSON.stringify(last)}): ${destination}`);
}

/* The team panel sits in the "Tasks & team" tab of the home page. */
async function openTeamPanel(page) {
  await nav(page, 'home');
  await page.locator('#wf-tab-tasks').click();
  await page.waitForTimeout(300);
  await waitFor(page, () => {
    const panel = document.getElementById('teamPanel');
    return !!(panel && !panel.hidden);
  }, 'team panel visible');
}

/* Wait until the line of the team panel says exactly ``text``; returns what it says. An older line
 * may still be standing while a new answer is on its way, so "contains" is not enough. */
const waitLine = (page, text) => waitFor(page, wanted => {
  const node = document.getElementById('teamArbitrationReadiness');
  return !!node && !node.hidden && node.textContent === wanted ? node.textContent : false;
}, `the line of the team panel says ${JSON.stringify(text)}`, { arg: text });

/* The panel asks for the line again, then wait for what it must say (or for it to be gone). */
async function refreshLineTo(page, text, { gone = false } = {}) {
  await page.evaluate(() => { refreshTeam(); });
  return waitFor(page, ([wanted, absent]) => {
    const node = document.getElementById('teamArbitrationReadiness');
    if (!node) return 'no line in the page';
    if (absent) return node.hidden ? 'gone' : false;
    return !node.hidden && node.textContent === wanted ? node.textContent : false;
  }, `the line of the team panel says ${JSON.stringify(text)}`, { arg: [text, gone] });
}

async function serverLoad(page) {
  const [response] = await Promise.all([
    page.waitForResponse(item => item.url().includes('/screening-arbitrations/server-merge')
      && item.request().method() === 'GET', { timeout: 20000 }),
    page.locator('#mergeServerLoad').click(),
  ]);
  await waitFor(page, () => typeof mergeBusy !== 'undefined' && mergeBusy === false
    && !!document.querySelector('#confBody tr'), 'the merge table is drawn');
  return { status: response.status(), body: await response.json() };
}

function conflictRow(page, key) {
  return page.locator('#confBody tr', { hasText: key });
}

/* Two copies of one decision file go through the upload of the merge page; wait for what the page
 * says about them (``part`` is a piece of the sentence in the language of the page) and take the
 * screen once the toast that carries the sentence has finished appearing. The waiting for the
 * toast is for the picture only: the checks go by the text of the page. */
async function uploadIdentical(page, keys, part, name) {
  const csv = 'zotero_key,decision,exclusion_reason,notes,tags,screened_at\n'
    + keys.map(key => `${key},include,,note ${key},tag-a,${key}`).join('\n') + '\n';
  const [request, response] = await Promise.all([
    page.waitForRequest(item => new URL(item.url()).pathname === '/api/merge/decisions', { timeout: 20000 }),
    page.waitForResponse(item => new URL(item.url()).pathname === '/api/merge/decisions', { timeout: 20000 }),
    page.locator('#mergeFiles').setInputFiles([
      { name: 'alice.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) },
      { name: 'bob.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) }]),
  ]);
  const status = await waitFor(page, wanted => {
    const text = document.getElementById('mergeSaveStatus').textContent;
    return text.includes(wanted) ? text : false;
  }, 'the page reports the identical packages', { arg: part });
  await waitFor(page, wanted => [...document.querySelectorAll('#toasts > *')]
    .some(node => node.textContent.includes(wanted) && Number(getComputedStyle(node).opacity) > 0.9),
  'the toast of the identical packages', { timeout: 5000, arg: part }).catch(() => {});
  await page.waitForTimeout(800);
  await page.screenshot({ path: path.join(SHOTS, name + '.png') });
  console.log('shot', name);
  return { request, response, status };
}

/* What the table says about its rows: which are locked and how the controls are. */
function tableState() {
  const rows = [...document.querySelectorAll('#confBody tr')].filter(row => row.querySelector('td'));
  return {
    locked: rows.filter(row => row.dataset.finalized === 'true').map(row => row.querySelector('td').textContent),
    notes: [...document.querySelectorAll('#confBody [data-finalized-note]')].map(node => node.textContent),
    controls: rows.map(row => ({
      key: row.querySelector('td').textContent,
      select: row.querySelector('select') ? { disabled: row.querySelector('select').disabled, value: row.querySelector('select').value } : null,
      reasonDisabled: row.querySelector('input') ? row.querySelector('input').disabled : null,
    })),
    saveDisabled: document.getElementById('mergeSave').disabled,
    status: document.getElementById('mergeSaveStatus').textContent,
  };
}

async function shot(page, name) {
  await page.screenshot({ path: path.join(SHOTS, name + '.png'), fullPage: true });
  console.log('shot', name);
}

/* The team panel sits below the fold of the home page, which scrolls inside its own container:
 * bring the line into view and take what is on screen around it. */
async function shotLine(page, name) {
  await page.locator(LINE).scrollIntoViewIfNeeded();
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(SHOTS, name + '.png') });
  console.log('shot', name);
}

const CHECK = '**/screening-arbitrations/readiness*';
const MERGE = '**/screening-arbitrations/server-merge*';
const fulfillJson = body => route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });

/* ---------- main flow ---------- */

(async () => {
  const suffix = crypto.randomBytes(3).toString('hex');
  const owner = await prepareOwner('mlock-owner-' + suffix);
  const first = await register('mlock-s1-' + suffix);
  const second = await register('mlock-s2-' + suffix);
  const keys = await keysOf(owner.token, owner.taskId);
  const [K0, , K2] = keys;
  const browser = await chromium.launch({ headless: true });
  const opened = [];
  const pageErrors = [];
  try {
    let page;

    /* One screener only, screening paused: the roster is too small and there is nothing to arbitrate. */
    await inviteScreener(owner.token, owner.taskId, first);
    await stagesOf(owner.token, owner.taskId, 'paused');

    await check('with one screener the line of the team panel names what is missing', async () => {
      const real = await readiness(owner.token, owner.taskId);
      note('the check with one screener', real);
      assert.deepEqual(real.missing, ['team_arbitration_roster_unavailable', 'no_conflicts']);
      page = opened[0] = await openAs(browser, owner.token, 'workspace/home', { taskId: owner.taskId });
      await openTeamPanel(page);
      const text = await waitLine(page, lineFor(WORDS.zh, real));
      assert.equal(text, '现在还不能开始裁决，还差这些： 能筛选的成员不到两位。 筛选员现在没有意见不一致的文献，不需要裁决。');
      assert.equal(await page.locator(LINE + ' button').count(), 0, 'nothing to pause for');
      await shotLine(page, 'team-line-one-screener-zh');
    });

    /* Two screeners who disagree, screening still running. */
    await stagesOf(owner.token, owner.taskId, 'all');
    await inviteScreener(owner.token, owner.taskId, second);
    for (const key of keys) await vote(first.token, owner.taskId, key, 'include');
    for (const [key, decision] of [[K0, 'exclude'], [keys[1], 'include'], [K2, 'exclude']]) {
      await vote(second.token, owner.taskId, key, decision, decision === 'exclude' ? 'not relevant' : '');
    }

    await check('with screening still running the line says so, and its way leads to the stage controls', async () => {
      const real = await readiness(owner.token, owner.taskId);
      note('the check with screening running', real);
      assert.deepEqual(real.missing, [PAUSED]);
      assert.equal(real.conflicts.count, 2);
      assert.equal(real.screening.can_pause, true);
      const text = await refreshLineTo(page, lineFor(WORDS.zh, real));
      assert.equal(text, '现在还不能开始裁决，还差这些： 筛选还没全部暂停，要先暂停才能裁决。 去暂停筛选');
      const button = page.locator(LINE + ' button');
      assert.equal(await button.textContent(), WORDS.zh.go);
      await shotLine(page, 'team-line-screening-running-zh');
      await button.click();
      const focused = await page.evaluate(() => {
        const select = document.querySelector('#wf-policy select');
        const box = select.getBoundingClientRect();
        return select === document.activeElement && box.top >= 0 && box.bottom <= window.innerHeight;
      });
      assert.equal(focused, true, 'the first stage control has the focus and is in view');
      await shot(page, 'team-line-pause-entry-focused-zh');
    });

    /* Everything the arbitration needs is there. */
    await stagesOf(owner.token, owner.taskId, 'paused');
    await check('with everything needed the line says adjudication can start', async () => {
      const real = await readiness(owner.token, owner.taskId);
      assert.equal(real.ready, true);
      assert.deepEqual(real.missing, []);
      const text = await refreshLineTo(page, lineFor(WORDS.zh, real));
      assert.equal(text, WORDS.zh.ready);
      assert.equal(await page.locator(LINE + ' button').count(), 0);
      await shotLine(page, 'team-line-ready-zh');
    });

    /* One conflict is settled before the page is opened. */
    const settled = await requireOk(`/api/tasks/${owner.taskId}/screening-arbitrations/server-save`, {
      method: 'POST', token: owner.token,
      body: { stage: 'stage1', resolutions: [{ zotero_key: K0, decision: 'include' }], server_source: true } });
    note('the first adjudication', { sealed: settled.workflow && settled.workflow.sealed });

    await check('the merge table locks the reference in effect with its conclusion and the note; saving the other is not refused', async () => {
      assert.deepEqual((settled.workflow || {}).sealed, [K0], 'the first adjudication is in effect');
      await nav(page, 'merge');
      await page.locator('#mergeStage').selectOption('stage1');
      await page.waitForTimeout(300);
      const loaded = await serverLoad(page);
      assert.equal(loaded.status, 200);
      const marked = Object.fromEntries(loaded.body.merged.map(row => [row.zotero_key, row]));
      assert.equal(marked[K0].finalized, true, 'the server marks the reference in effect');
      assert.equal(marked[K0].finalized_decision, 'include');
      const table = await page.evaluate(tableState);
      note('the table after loading', table);
      assert.deepEqual(table.locked, [K0]);
      assert.deepEqual(table.notes, [WORDS.zh.note]);
      assert.deepEqual(table.controls.find(row => row.key === K0),
        { key: K0, select: { disabled: true, value: 'include' }, reasonDisabled: true });
      assert.equal(await page.locator(LOCKED_ROW + ' select option:checked').textContent(), WORDS.zh.include);
      assert.equal(table.controls.find(row => row.key === K2).select.disabled, false, 'the other conflict can still be decided');
      assert.equal(table.saveDisabled, false);

      /* The other conflict is decided and saved: the locked one is not sent, nothing is refused. */
      await conflictRow(page, K2).locator('select').selectOption('include');
      const saved = page.waitForResponse(item => /\/screening-arbitrations\/server-save$/.test(new URL(item.url()).pathname)
        && item.request().method() === 'POST', { timeout: 20000 });
      const sent = page.waitForRequest(item => /\/screening-arbitrations\/server-save$/.test(new URL(item.url()).pathname)
        && item.method() === 'POST', { timeout: 20000 });
      await page.locator('#mergeSave').click();
      const [answer, request] = await Promise.all([saved, sent]);
      assert.equal(answer.status(), 201, 'the save is not refused: ' + (await answer.text()).slice(0, 300));
      const body = request.postDataJSON();
      note('what the save sent', body);
      assert.deepEqual(body.resolutions, [{ zotero_key: K2, decision: 'include', rationale: '' }], 'the locked reference is left out');
      assert.deepEqual(Object.keys(body.votes_seen || {}), [K2]);
      await waitFor(page, ([savedText, refusedText]) => {
        const status = document.getElementById('mergeSaveStatus').textContent;
        return status.includes(savedText) && !status.includes(refusedText);
      }, 'the save is reported', { arg: [WORDS.zh.saved, WORDS.zh.refused] });
      await shot(page, 'merge-locked-row-and-save-zh');
    });

    await check('with every conflict in effect the save button is disabled and says why', async () => {
      const loaded = await serverLoad(page);
      const marked = Object.fromEntries(loaded.body.merged.map(row => [row.zotero_key, row]));
      assert.equal(marked[K2].finalized, true, 'the second adjudication is in effect too');
      const table = await page.evaluate(tableState);
      note('the table with every conflict in effect', table);
      assert.deepEqual([...table.locked].sort(), [K0, K2].sort());
      assert.equal(table.notes.length, 2);
      assert.equal(table.saveDisabled, true);
      assert.equal(table.status, '已从服务器加载 2 位筛选员的决策。 ' + WORDS.zh.nothing);
      const sent = [];
      page.on('request', request => sent.push(request.url()));
      await page.locator('#mergeSave').click({ force: true });
      await page.waitForTimeout(500);
      assert.equal(sent.some(url => url.endsWith('/screening-arbitrations/server-save')), false, 'nothing is sent');
      await shot(page, 'merge-nothing-to-save-zh');
    });

    await check('after that the line of the team panel says what the check answers', async () => {
      await openTeamPanel(page);
      const real = await readiness(owner.token, owner.taskId);
      /* The check counts the conflicts of the votes; the two settled ones are still counted. */
      note('the check after every conflict is in effect', real);
      const text = await refreshLineTo(page, lineFor(WORDS.zh, real));
      assert.equal(text, lineFor(WORDS.zh, real));
      note('the line after every conflict is in effect', text);
    });

    /* A second task whose screeners agree on every reference and whose screening is paused. */
    const agreeId = await createTask(owner.token, 'merge-page-agree-' + crypto.randomBytes(3).toString('hex'));
    await requireOk(`/api/tasks/${agreeId}/collaboration/business-role/${owner.userId}`, {
      method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
    await inviteScreener(owner.token, agreeId, first);
    await inviteScreener(owner.token, agreeId, second);
    await stagesOf(owner.token, agreeId, 'all');
    const agreeKeys = await keysOf(owner.token, agreeId);
    for (const key of agreeKeys) await vote(first.token, agreeId, key, 'include');
    /* The server stamps a vote with the second only: two members voting alike inside one and the
     * same second would look like one file imported twice, and the server would refuse them. */
    await new Promise(resolve => setTimeout(resolve, 1100));
    for (const key of agreeKeys) await vote(second.token, agreeId, key, 'include');
    await stagesOf(owner.token, agreeId, 'paused');

    await check('where the screeners agree on everything the line says there is nothing to arbitrate', async () => {
      const real = await readiness(owner.token, agreeId);
      note('the check where the screeners agree', real);
      assert.deepEqual(real.missing, ['no_conflicts']);
      await pickTaskIn(page, agreeId);
      await openTeamPanel(page);
      const text = await waitLine(page, lineFor(WORDS.zh, real));
      assert.equal(text, '现在还不能开始裁决，还差这些： 筛选员现在没有意见不一致的文献，不需要裁决。');
      assert.equal(await page.locator(LINE + ' button').count(), 0);
      await shotLine(page, 'team-line-nothing-to-arbitrate-zh');
    });

    let english;
    await check('English interface: two identical decision packages are refused, naming both screeners', async () => {
      english = opened[1] = await openAs(browser, owner.token, 'workspace/home', { language: 'en', taskId: owner.taskId });
      await nav(english, 'merge');
      const { request, response, status } = await uploadIdentical(english, keys,
        'submitted identical decision packages', 'merge-identical-packages-en');
      assert.equal(request.method(), 'POST');
      assert.match(new URL(request.url()).search, /task_id=/, 'the page says which task the files are for');
      assert.match(new URL(request.url()).search, /stage=stage1/);
      assert.equal(response.status(), 400);
      const refusal = await response.json();
      note('the refusal of the identical packages', refusal);
      assert.equal(refusal.detail.message_key, 'team.arbitration_packages_identical');
      assert.deepEqual(refusal.detail.params.labels, ['alice', 'bob']);
      note('English status of the identical packages', status);
      assert.ok(status.endsWith(WORDS.en.identical), status);
      assert.equal(cjk(status), false, 'no Chinese left: ' + status);
    });

    await check('English interface: a task that never finished its team setup and a team store that cannot be read are named', async () => {
      await openTeamPanel(english);
      const unregistered = answerWith(['task_not_registered']);
      await english.route(CHECK, fulfillJson(unregistered));
      assert.equal(await refreshLineTo(english, lineFor(WORDS.en, unregistered)), lineFor(WORDS.en, unregistered));
      assert.equal(await english.locator(LINE + ' button').count(), 0);
      await shotLine(english, 'team-line-team-setup-not-finished-en');
      await english.unroute(CHECK);

      const unreadable = answerWith(['team_arbitration_state_unavailable']);
      await english.route(CHECK, fulfillJson(unreadable));
      assert.equal(await refreshLineTo(english, lineFor(WORDS.en, unreadable)), lineFor(WORDS.en, unreadable));
      await shotLine(english, 'team-line-team-store-unreadable-en');
      await english.unroute(CHECK);
    });

    await check('English interface: when the check is not offered and the rows carry no marks the page has nothing new', async () => {
      await english.route(CHECK, route => route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: {
        error_code: 'arbitration_readiness_off', message_key: 'team.arbitration_readiness_off', message: '裁决前提检查暂未开放。' } }) }));
      await refreshLineTo(english, '', { gone: true });
      assert.equal(await english.locator(LINE).isHidden(), true);
      assert.equal(await english.locator('#teamMessage').textContent(), '', 'nothing is reported as an error');
      await shot(english, 'team-line-check-not-offered-en');
      await english.unroute(CHECK);

      /* The switch is off: the answer without the two marks is what the server sends then. */
      await english.route(MERGE, async route => {
        const response = await route.fetch();
        const body = await response.json();
        for (const row of body.merged) { delete row.finalized; delete row.finalized_decision; }
        await route.fulfill({ response, json: body });
      });
      await nav(english, 'merge');
      await english.locator('#mergeStage').selectOption('stage1');
      await english.waitForTimeout(300);
      const loaded = await serverLoad(english);
      assert.equal(loaded.status, 200);
      assert.equal(loaded.body.merged.some(row => 'finalized' in row || 'finalized_decision' in row), false);
      const table = await english.evaluate(tableState);
      note('the table without the marks', table);
      assert.deepEqual(table.locked, []);
      assert.deepEqual(table.notes, []);
      assert.equal(table.controls.find(row => row.key === K0).select.disabled, false);
      assert.equal(table.controls.find(row => row.key === K2).select.disabled, false);
      assert.equal(table.saveDisabled, false, 'the save is enabled as it was');
      assert.equal(table.status, 'Loaded decisions from 2 screeners on the server.', table.status);
      await shot(english, 'merge-table-without-marks-en');
      await english.unroute(MERGE);
    });

    await check('English interface: the locked rows and the line are in English', async () => {
      const loaded = await serverLoad(english);
      assert.equal(loaded.body.merged.find(row => row.zotero_key === K0).finalized, true, 'the real answer again');
      const table = await english.evaluate(tableState);
      assert.deepEqual(table.notes, [WORDS.en.note, WORDS.en.note]);
      assert.equal(await english.locator(LOCKED_ROW + ' select').first().inputValue(), 'include');
      assert.equal(table.saveDisabled, true);
      assert.equal(table.status, WORDS.en.loaded + ' ' + WORDS.en.nothing);
      await shot(english, 'merge-nothing-to-save-en');
      const real = await readiness(owner.token, agreeId);
      await pickTaskIn(english, agreeId);
      await openTeamPanel(english);
      const text = await waitLine(english, lineFor(WORDS.en, real));
      assert.equal(cjk(text), false, text);
      await shotLine(english, 'team-line-nothing-to-arbitrate-en');
    });

    /* The three other interfaces, each on the same three places. */
    for (const [code, name] of [['ru', 'Russian'], ['ar', 'Arabic']]) {
      const words = WORDS[code];
      let shown;
      await check(`${name} interface: the line, the identical packages and the locked rows are in ${name}`, async () => {
        shown = await openAs(browser, owner.token, 'workspace/home', { language: code, taskId: owner.taskId });
        opened.push(shown);
        assert.equal(await shown.evaluate(() => document.documentElement.dir), code === 'ar' ? 'rtl' : 'ltr');
        await openTeamPanel(shown);
        const real = await readiness(owner.token, owner.taskId);
        assert.equal(await waitLine(shown, lineFor(words, real)), lineFor(words, real), 'the real answer is shown in the language');

        /* Every way of missing something at once: the server never sends this combination itself. */
        const everything = answerWith(CODES);
        await shown.route(CHECK, fulfillJson(everything));
        assert.equal(await refreshLineTo(shown, lineFor(words, everything)), lineFor(words, everything));
        assert.equal(await shown.locator(LINE + ' button').count(), 1);
        assert.equal(cjk(await shown.locator(LINE).textContent()), false);
        await shotLine(shown, `team-line-everything-missing-${code}`);
        await shown.unroute(CHECK);

        const agree = await readiness(owner.token, agreeId);
        await pickTaskIn(shown, agreeId);
        await openTeamPanel(shown);
        assert.equal(await waitLine(shown, lineFor(words, agree)), lineFor(words, agree));
        await shotLine(shown, `team-line-nothing-to-arbitrate-${code}`);

        await pickTaskIn(shown, owner.taskId);
        await nav(shown, 'merge');
        await shown.locator('#mergeStage').selectOption('stage1');
        await shown.waitForTimeout(300);
        const refused = await uploadIdentical(shown, keys, words.identicalPart, `merge-identical-packages-${code}`);
        assert.equal(refused.response.status(), 400);
        assert.ok(refused.status.endsWith(words.identical), refused.status);
        assert.equal(cjk(refused.status), false, 'no Chinese left: ' + refused.status);
        await serverLoad(shown);
        const table = await shown.evaluate(tableState);
        assert.deepEqual(table.notes, [words.note, words.note]);
        assert.equal(table.saveDisabled, true);
        assert.equal(cjk(table.notes.join('') + table.status), false, 'no Chinese left');
        await shot(shown, `merge-nothing-to-save-${code}`);
      });
    }

    await check('no script error on the way', async () => {
      for (const item of opened) pageErrors.push(...(item.pageErrors || []));
      assert.deepEqual(pageErrors, [], 'pages must not throw: ' + pageErrors.join(' | '));
    });
  } finally {
    for (const item of opened) if (item) await item.context().close().catch(() => {});
    await browser.close();
  }

  console.log(`Merge page locking browser acceptance: ${results.some(result => result.ok === false) ? 'FAIL' : 'PASS'} (${results.filter(result => result.ok === true).length} checks)`);
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length, results }));
  if (results.some(result => result.ok === false)) process.exit(1);
})().catch(error => {
  console.error('Merge page locking browser acceptance: CRASH');
  console.error((error && error.stack) || error);
  console.log(JSON.stringify({ checks: results.filter(result => result.ok !== null).length + 1, failed: 1,
    results: [...results, { name: 'the run itself', ok: false, message: String(error) }] }));
  process.exit(1);
});
