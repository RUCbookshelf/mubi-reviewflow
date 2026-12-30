'use strict';
/*
 * Real-browser gate of the task library tidying on the pages (custom_frontend/library_compaction.js):
 *  - the owner sees the block at the end of the task settings card; a member of a team task does
 *    not get it at all and the page asks nothing of the tidying for them;
 *  - every state, put in the way of the status answer, says its sentence; the progress bar is
 *    there only in the tidying step; the button waits while a pass runs; 1280, 800 and 390 pixels;
 *  - the status answer refused because the tidying is off on the server: the block goes, nothing
 *    more is asked;
 *  - leaving the page (another page, another task, a reload) stops or takes up the reading again;
 *  - an import refused by a running pass, the synchronous answer and the background job alike: the
 *    sentence of the server, under it the progress, the import button waits, the chosen files stay;
 *    when the pass is over the line says so, the sentence of the server goes (it says the tidying is
 *    on its way) and the button is back; nothing is imported again;
 *    when the pass ends another way, failed or interrupted, the line says that instead (only a
 *    pass that got done says the tidying is finished), and the Arabic interface says it in Arabic;
 *  - a server that does not report the switch: nothing of the tidying, not one request, and the
 *    refusal is said as before;
 *  - the Arabic interface shows the block from right to left;
 *  - on a real task with more records than the automatic limit, brought in through the real
 *    import: "tidy now" starts the pass, the progress moves, it ends on the numbers of the API.
 *
 * With REVIEWFLOW_LIBCOMP_OFF=1 in the environment the instance was started with the switch really
 * off (REVIEWFLOW_COMPACT_LIBRARY_ON_OPEN=off): only the two checks of that case run.
 *
 * The instance of the first case runs with REVIEWFLOW_ACTIVATED_COPIES_NOT_STORED=off, so that
 * imported records keep their copies (as in the libraries of older versions): there is something
 * to tidy after the import. The accounts, the tasks and the records are prepared through the API;
 * everything under test goes through the pages.
 *
 * Run (build/tests/test_218_library_compaction_browser.py starts and stops an isolated
 * server-mode instance and skips honestly when Playwright is not configured):
 *   REVIEWFLOW_LIBCOMP_URL=http://127.0.0.1:<port> REVIEWFLOW_LIBCOMP_DATA=<scratch data folder> \
 *   node build/tests/test_218_library_compaction_browser.cjs
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const SERVER = (process.env.REVIEWFLOW_LIBCOMP_URL || '').replace(/\/$/, '');
const DATA = process.env.REVIEWFLOW_LIBCOMP_DATA || '';
const ARTIFACTS = process.env.REVIEWFLOW_LIBCOMP_ARTIFACTS
  || path.join(process.env.RF_R9_TMP_ROOT || os.tmpdir(), 'library-compaction', 'artifacts');
const OFF = process.env.REVIEWFLOW_LIBCOMP_OFF === '1';
/* A fresh random password per run; no usable credential is ever written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_LIBCOMP_URL and REVIEWFLOW_LIBCOMP_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const LIMIT = 50000;              // the automatic pass gives up beyond this many records
const BIG = LIMIT + 100;          // the real import of the big task
const SMALL = 300;
const BLURB = 'Background: short sleeps and changing diets are often discussed together, yet the evidence '
  + 'linking them comes from studies with very different designs. ';
/* References with a DOI of their own and unlike titles: no record waits for a review. */
const risOf = (tag, count, size) => Array.from({ length: count }, (_, index) => [
  'TY  - JOUR',
  `TI  - Library tidying ${tag} study number ${index} of ${count}`,
  'AU  - Author Tidy',
  `DO  - 10.8666/tidying.${tag}.${index}`,
  'PY  - 2022',
  `AB  - ${BLURB.repeat(size)}${index}`,
  'ER  - ',
  '',
].join('\n')).join('\n');
const BLOCK = '#rf-library-compaction';
const LINES = BLOCK + ' .rf-libcomp-status .rf-libcomp-line';
const START = BLOCK + ' .rf-libcomp-start';
const TRACK = BLOCK + ' .rf-libcomp-track';
const NOTICE = '#rf-libcomp-import';
const SAID = '系统正在后台整理任务库，请稍后重试。';
/* What the line under the sentence of the server says once the pass that held the import is over.
   Only a pass that got done says the tidying is finished. */
const ENDED = {
  done: '任务库整理完成，可重新导入文献。',
  failed: '任务库整理已停止，可重新导入文献。',
  interrupted: '任务库整理已中断，现可重新导入文献。下次打开任务时，系统将重新检查任务库。',
};
const REFUSAL = {detail: {error_code: 'library_compaction_in_progress', message_key: 'library_compaction_in_progress', params: {}}};
const DISABLED = {detail: {error_code: 'library_compaction_disabled', message_key: 'library_compaction_disabled', params: {}}};
const minutesAgo = minutes => new Date(Date.now() - minutes * 60000).toISOString();
const job = (state, extra = {}) => ({state, phase: null, trigger: 'auto', records_total: null, records_done: 0,
  cleared_article_json: 0, cleared_original_json: 0, mismatched: 0, unbuildable: 0, backup_kept: false, vacuum: null,
  started_at: minutesAgo(20), finished_at: minutesAgo(19), error: null, ...extra});
/* Every state the page may be told about. */
const VIEWS = () => ({
  idle: {state: 'idle'},
  queued: job('queued'),
  checking: job('running', {phase: 'check'}),
  sizing: job('running', {phase: 'size'}),
  'keeping-the-original': job('running', {phase: 'backup', records_total: 50100}),
  tidying: job('running', {phase: 'compact', records_total: 50100, records_done: 22100, backup_kept: true}),
  verifying: job('running', {phase: 'verify', records_total: 50100, records_done: 50100, backup_kept: true}),
  done: job('done', {records_total: 1200, records_done: 1200, cleared_article_json: 1200, cleared_original_json: 1180,
    backup_kept: true, vacuum: {done: false, note: 'skipped_by_caller'}}),
  'nothing-to-do': job('nothing_to_do', {records_total: 0}),
  'too-many': job('needs_manual', {records_total: 80214}),
  failed: job('failed', {trigger: 'manual', records_total: 900, error: {code: 'insufficient_disk_space', detail: 'x'}}),
  interrupted: job('interrupted', {records_total: 900, records_done: 400, error: {code: 'task_deleted', detail: null}}),
});
/* What each state says. __TIME__ is the time of the answer in the words of the page. */
const SAYS = {
  idle: ['尚未整理任务库。'],
  queued: ['已加入队列，等待整理。'],
  checking: ['正在整理：检查记录…'],
  sizing: ['正在检查待处理记录数…'],
  'keeping-the-original': ['正在备份任务库…'],
  tidying: ['正在整理，已处理 22100 条记录，共 50100 条'],
  verifying: ['正在检查任务库完整性…'],
  done: ['上次整理时间为 __TIME__，共处理 1200 条记录，清除 2380 处冗余内容。', '本次未整理数据库碎片。可手动整理任务库以释放磁盘空间。',
    '已保留整理前的备份。后续打开任务时，系统会在任务库通过检查后自动删除备份。'],
  'nothing-to-do': ['没有需要整理的记录。'],
  'too-many': ['待处理记录共 80214 条，超过自动整理上限（5 万条）。请手动整理任务库。'],
  failed: ['上次任务库整理未完成。', '磁盘空间不足，本次未执行整理。'],
  interrupted: ['上次整理已中断。下次打开任务时，系统将重新检查任务库。'],
};
const RUNNING = new Set(['queued', 'checking', 'sizing', 'keeping-the-original', 'tidying', 'verifying']);
const WITH_BAR = new Set(['tidying']);

const results = [];

let page_ = null;
async function check(name, fn) {
  /* Whatever the check before put in the way of the answers is taken out, also when that check
     failed halfway: no later check may be answered by what was left over. */
  if (page_ && !page_.isClosed()) await page_.unrouteAll({ behavior: 'ignoreErrors' }).catch(() => {});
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
        console.log('DIAG errors', JSON.stringify(page.pageErrors), 'tidying requests', JSON.stringify((page.libcomp || []).slice(-8)),
          'toasts', JSON.stringify((await toasts(page)).slice(-4)),
          'block', JSON.stringify(await page.evaluate(() => {
            const node = document.querySelector('#rf-library-compaction');
            return node ? { hidden: node.hidden, text: node.querySelector('.rf-libcomp-status')?.textContent } : null;
          })));
      } catch (_) { /* the page went away: nothing to add */ }
    }
  }
}
function note(name, value) {
  results.push({ name, ok: null, value });
  console.log('NOTE', name, JSON.stringify(value));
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
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function register(prefix) {
  const username = prefix + hex(3);
  return { username, ...(await must('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } })) };
}
async function makeTask(token, name) {
  return (await must('/api/tasks', { method: 'POST', token, body: { name: name + '-' + hex(2) } })).task_id;
}
/* The synchronous import (an old page: no field asking for the background way). */
async function importSync(taskId, token, name, content) {
  const form = new FormData();
  form.append('file', new Blob([content], { type: 'text/plain' }), name);
  return http(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
}
const statusOf = (taskId, token) => must(`/api/tasks/${taskId}/library-compaction`, { token });
async function waitSettled(taskId, token, timeout = 60000) {
  const deadline = Date.now() + timeout;
  let state;
  while (Date.now() < deadline) {
    state = await statusOf(taskId, token);
    if (!['queued', 'running'].includes(state.state)) return state;
    await sleep(200);
  }
  throw new Error(`the pass of ${taskId} did not settle: ${JSON.stringify(state)}`);
}

/* ---------- browser helpers ---------- */
/* Waits for what the page shows. The instance does a big import behind the other checks, so
   answers of the server can take a while: the default wait is generous. */
async function waitFor(page, predicate, label, { timeout = 45000, interval = 120, arg } = {}) {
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
async function open(browser, token, { language = null } = {}) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
  const page = await context.newPage();
  page.pageErrors = [];
  page.on('pageerror', error => page.pageErrors.push(error.message));
  page.libcomp = [];
  page.on('request', request => {
    if (request.url().includes('/library-compaction')) page.libcomp.push(request.method() + ' ' + new URL(request.url()).pathname);
  });
  /* Every toast the page shows is kept, also after it faded. */
  await page.addInitScript(() => {
    window.__toasts = [];
    const seen = new WeakSet();
    const collect = () => {
      const box = document.getElementById('toasts');
      if (!box) return;
      for (const node of box.querySelectorAll('.toast')) {
        if (!seen.has(node)) { seen.add(node); window.__toasts.push(node.textContent); }
      }
    };
    new MutationObserver(collect).observe(document, { childList: true, subtree: true, characterData: true });
    document.addEventListener('DOMContentLoaded', collect);
  });
  if (language) await page.addInitScript(code => { try { localStorage.setItem('rf_lang', code); } catch (_) { /* not this kind of document */ } }, language);
  /* (The empty page the gate goes through before a fresh load has no storage to write to.) */
  await page.addInitScript(value => { try { sessionStorage.setItem('rf_token', value); } catch (_) { /* not this kind of document */ } }, token);
  return page;
}
/* The page is (back) in the app with the task picked. */
async function pick(page, taskId) {
  await page.waitForFunction(() => typeof S !== 'undefined' && typeof loadTasks === 'function', null, { timeout: 30000 });
  // loadTasks also selects a task. Let the initial load finish before changing it.
  await waitFor(page, () => !!S.user && !!S.task && !document.getElementById('taskSel').disabled,
    'the session and initial task are loaded');
  await page.evaluate(async id => {
    for (let attempt = 0; attempt < 3 && !(S.tasks || []).some(item => item.task_id === id); attempt += 1) await loadTasks();
    if (!S.tasks.some(task => task.task_id === id)) throw new Error('Target not in the loaded task list');
    if (await pickTask(id, { silent: true }) === false) throw new Error('Task switch was declined');
    // Join the policy read for this task. A reload can select the same task
    // before its workflow settings are available, especially after compaction.
    if (!window.WorkflowControls.settings()) await window.WorkflowControls.refresh('context', false);
  }, taskId);
  await waitFor(page, id => S.task?.task_id === id &&
    typeof window.WorkflowControls?.settings()?.can_manage === 'boolean',
    'the selected task and its management permission are ready', { arg: taskId });
}
const shownPage = page => waitFor(page, () => {
  const node = document.querySelector('#appMain section.page.on');
  return node ? node.dataset.p : null;
}, 'a page is on show');
const tasksTab = async page => {
  await page.locator('#wf-tab-tasks').click();
  await waitFor(page, () => !document.hidden && S.page === 'home' &&
    !document.getElementById('wf-panel-tasks').hidden, 'the tasks tab is on show');
};
/* The home page, tab "tasks and team", where the block is; the requests noted start afresh.
   The page is loaded anew (the same address with its fragment would not load it again), so the
   switch is read from the server again as on entering the app. */
async function enter(page, task) {
  page.libcomp.length = 0;
  if (page.url().startsWith(SERVER)) await page.goto('about:blank');
  await page.goto(SERVER + '/#workspace/home');
  await page.bringToFront();
  await pick(page, task.taskId);
  await page.evaluate(() => go('home'));
  assert.equal(await shownPage(page), 'home');
  await tasksTab(page);
}
const blockShown = page => waitFor(page, () => {
  const node = document.querySelector('#rf-library-compaction');
  return !!node && !node.hidden && node.getBoundingClientRect().height > 40;
}, 'the block is on show');
const lines = page => page.evaluate(selector => [...document.querySelectorAll(selector)].map(node => node.textContent), LINES);
const button = page => page.evaluate(selector => {
  const node = document.querySelector(selector);
  return node ? { text: node.textContent, disabled: node.disabled } : null;
}, START);
const bar = page => page.evaluate(selector => {
  const node = document.querySelector(selector);
  return node ? { shown: !node.hidden, now: node.getAttribute('aria-valuenow'), max: node.getAttribute('aria-valuemax'),
    width: node.firstElementChild.style.width } : null;
}, TRACK);
const toasts = page => page.evaluate(() => window.__toasts || []);
const tidying = page => page.libcomp;
/* Resolves when at least ``count`` tidying requests were noted since the page was last entered. */
async function requestsAtLeast(page, count, timeout = 20000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (page.libcomp.length >= count) return page.libcomp.length;
    await page.waitForTimeout(100);
  }
  throw new Error(`timed out: ${count} tidying requests (noted ${page.libcomp.length})`);
}
/* Resolves when a tidying request of the given task was noted since the page was last entered. */
async function requestsFor(page, taskId, timeout = 20000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const found = page.libcomp.filter(item => item.includes(taskId));
    if (found.length) return found.length;
    await page.waitForTimeout(100);
  }
  throw new Error(`timed out: a tidying request of ${taskId} (noted ${JSON.stringify(page.libcomp)})`);
}
const statusText = page => page.evaluate(selector => document.querySelector(selector)?.textContent || '', BLOCK + ' .rf-libcomp-status');
async function scrollTo(page, selector) {
  await page.evaluate(where => document.querySelector(where).scrollIntoView({ block: 'center' }), selector);
  await page.waitForTimeout(250);
}
/* Three widths of what is on show: the part itself fits (and, unless said otherwise, the page
   does not scroll sideways). */
async function widths(page, name, selector = BLOCK, { wholePage = true } = {}) {
  for (const [width, height] of [[1280, 900], [800, 900], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await scrollTo(page, selector);
    const found = await page.evaluate(where => {
      const rect = document.querySelector(where).getBoundingClientRect();
      return { page: document.documentElement.scrollWidth - innerWidth, left: Math.round(rect.left), right: Math.round(rect.right), width: innerWidth };
    }, selector);
    assert.ok(found.left >= -1 && found.right <= found.width + 1,
      `${width} pixels: the part is wider than the page (${found.left} to ${found.right} of ${found.width})`);
    if (wholePage) assert.ok(found.page <= 0, `${width} pixels: the page scrolls sideways by ${found.page}`);
    await shot(page, `${name}-${width}`);
  }
  await page.setViewportSize({ width: 1280, height: 900 });
}
/* The page reads the status again at once (the switch handed over anew makes the block ask). */
const readAgain = page => page.evaluate(() => {
  window.RFLibraryCompaction.setSwitch(false);
  window.RFLibraryCompaction.setSwitch(true);
  window.RFLibraryCompaction.policy();
});
/* The sentences of a state as the page says them: the time of the answer in the words of the page. */
const words = (page, templates, view) => page.evaluate(([templates_, view_]) => {
  const time = view_ && view_.finished_at
    ? new Date(view_.finished_at).toLocaleString(RFLang.get(), { dateStyle: 'medium', timeStyle: 'short' }) : '';
  return templates_.map(text => text.replace('__TIME__', time));
}, [templates, view]);
/* Resolves when the lines of the block are exactly the expected sentences. */
const sentenceIs = (page, expected, timeout = 15000) => waitFor(page, ([selector, expected_]) => {
  const got = [...document.querySelectorAll(selector)].map(node => node.textContent);
  return JSON.stringify(got) === JSON.stringify(expected_) ? got : null;
}, 'the sentences of the block', { arg: [LINES, expected], timeout });
const justDone = (page, status) => page.evaluate(arg => T('整理完成。已处理 {0} 条记录，清除 {1} 处冗余内容。', arg.done, arg.cleared),
  { done: status.records_done, cleared: status.cleared_article_json + status.cleared_original_json });

(async () => {
  const browser = await chromium.launch();
  const user = await register(OFF ? 'liboff' : 'libown');
  const token = user.token;
  const small = { taskId: await makeTask(token, 'tidying-small') };

  if (!OFF) {
    /* The big import takes a while: it runs behind while the other checks are made. The task
       "fresh" gets no records: its import page shows the upload box at once. */
    const fresh = { taskId: await makeTask(token, 'tidying-import') };
    const plainTask = { taskId: await makeTask(token, 'tidying-plain') };
    const big = { taskId: await makeTask(token, 'tidying-big') };
    const bigImport = importSync(big.taskId, token, 'big.ris', risOf('big', BIG, 1));

    await check('preparation: the small task holds its records, brought in through the real import, and its automatic pass is over',
      async () => {
        const answer = await importSync(small.taskId, token, 'small.ris', risOf('small', SMALL, 3));
        assert.equal(answer.status, 200, answer.text.slice(0, 300));
        const settled = await waitSettled(small.taskId, token);
        note('the small task after its import', { state: settled.state, trigger: settled.trigger, records_done: settled.records_done });
        assert.ok(['done', 'nothing_to_do'].includes(settled.state), JSON.stringify(settled));
      });

    const page = await open(browser, token);

    await check('the owner sees the block at the end of the task settings card, saying what the server answered',
      async () => {
        page_ = page;
        await enter(page, small);
        await blockShown(page);
        const found = await page.evaluate(() => {
          const node = document.querySelector('#rf-library-compaction');
          const card = document.getElementById('wf-team-management');
          const start = node.querySelector('.rf-libcomp-start');
          const title = node.querySelector('h4');
          const otherTitle = [...card.querySelectorAll('h4')].find(heading => heading !== title);
          const rect = start.getBoundingClientRect(), own = node.getBoundingClientRect();
          return { parent: node.parentElement.id, last: card.lastElementChild === node,
            title: title.textContent,
            about: node.querySelector('.rf-libcomp-about').textContent.slice(0, 30),
            statusRole: node.querySelector('.rf-libcomp-status').getAttribute('role'),
            font: getComputedStyle(title).fontSize, fontOther: otherTitle ? getComputedStyle(otherTitle).fontSize : null,
            color: getComputedStyle(title).color, colorOther: otherTitle ? getComputedStyle(otherTitle).color : null,
            button: { text: start.textContent, disabled: start.disabled },
            gap: Math.round(own.right - rect.right), padding: parseFloat(getComputedStyle(node).paddingRight),
            parts: [...card.children].map(child => child.id || child.className.split(' ')[0]) };
        });
        note('the block', found);
        assert.equal(found.parent, 'wf-team-management');
        assert.equal(found.last, true, 'the last part of the card');
        assert.equal(found.title, '任务库整理');
        assert.ok(found.about.startsWith('系统在打开任务时和文献导入完成后自动整理任务库'));
        assert.equal(found.statusRole, 'status');
        assert.deepEqual(found.button, { text: '现在整理', disabled: false });
        assert.ok(found.fontOther, 'another heading of the card to compare with');
        assert.equal(found.font, found.fontOther, 'the size of the other headings of the card');
        assert.equal(found.color, found.colorOther, 'the colour of the other headings of the card');
        assert.ok(Math.abs(found.gap - found.padding) <= 1, `the button sits at the right edge of the block (gap ${found.gap}, padding ${found.padding})`);
        note('the parts of the settings card', found.parts);
        assert.equal(await page.evaluate(() => RFLibraryCompaction.isOn()), true);
        await scrollTo(page, BLOCK);
        await shot(page, 'libcomp-owner-1280');
      });

    await check('a team task: the member does not get the block at all and the page asks nothing of the tidying for them; the owner does',
      async () => {
        const member = await register('libmember');
        const memberName = member.username;
        const team = { taskId: await makeTask(token, 'tidying-team') };
        const base = `/api/tasks/${team.taskId}`;
        await importSync(team.taskId, token, 'team.ris', risOf('team', 5, 1));
        const me = await must('/api/auth/me', { token });
        const them = await must('/api/auth/me', { token: member.token });
        const role = (who, business) => must(`${base}/collaboration/business-role/${who}`, { method: 'PUT', token, body: { business_role: business } });
        await must(base + '/team-progress', { token });
        await must(`${base}/collaboration/invite`, { method: 'POST', token, body: { username: memberName, role: 'coder' } });
        await role(me.user_id, 'coder');
        await role(them.user_id, 'coder');
        await must('/api/tasks?include_archived=true', { token: member.token });
        await must(base + '/team-progress', { token: member.token });
        const guest = await open(browser, member.token);
        page_ = guest;
        await enter(guest, team);
        await guest.waitForTimeout(2500);
        const found = await guest.evaluate(() => ({
          block: !!document.querySelector('#rf-library-compaction, .rf-libcomp'),
          may: WorkflowControls.settings()?.can_manage,
          card: !!document.getElementById('wf-team-management') }));
        note('the member of the team task', found);
        assert.equal(found.card, true, 'the member has the settings card');
        assert.equal(found.may, false, 'but may not change the settings');
        assert.equal(found.block, false, 'and does not get the block, not even an empty one');
        assert.deepEqual(tidying(guest), [], 'not one request of the tidying');
        await scrollTo(guest, '#wf-team-management');
        await shot(guest, 'libcomp-member-1280');
        await guest.context().close();
        await enter(page, team);
        await blockShown(page);
        await enter(page, small);
        await blockShown(page);
      });

    await check('every state, put in the way of the status answer, says its sentence; the bar only in the tidying step; the button waits while a pass runs; 1280, 800 and 390 pixels',
      async () => {
        page_ = page;
        let current = VIEWS().idle;
        await page.route('**/library-compaction', route => route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(current) }));
        for (const [name, view] of Object.entries(VIEWS())) {
          current = view;
          await readAgain(page);
          const expected = await words(page, SAYS[name], view);
          assert.deepEqual(await sentenceIs(page, expected), expected, name);
          const state = await page.evaluate(selector => {
            const node = document.querySelector(selector);
            return [node.disabled, node.textContent, node.getAttribute('aria-busy')];
          }, START);
          assert.deepEqual(state, [RUNNING.has(name), RUNNING.has(name) ? '正在整理…' : '现在整理', String(RUNNING.has(name))],
            `${name}: the button`);
          const track = await bar(page);
          assert.equal(track.shown, WITH_BAR.has(name), `${name}: the progress bar`);
          if (WITH_BAR.has(name)) assert.deepEqual([track.now, track.max, track.width], ['22100', '50100', '44%'], `${name}: how far`);
          const spinner = await page.evaluate(selector => !!document.querySelector(selector), BLOCK + ' .rf-libcomp-spinner');
          assert.equal(spinner, RUNNING.has(name) && !WITH_BAR.has(name), `${name}: the turning circle`);
          await widths(page, 'libcomp-' + name);
        }
        await page.unroute('**/library-compaction');
      });

    await check('the status answer refused because the tidying is off on the server (409): the block goes and nothing more is asked',
      async () => {
        page_ = page;
        let answers = 0;
        await page.route('**/library-compaction', route => {
          answers += 1;
          return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify(DISABLED) });
        });
        await enter(page, small);
        await waitFor(page, () => !window.RFLibraryCompaction.isOn(), 'the status refusal turns tidying off');
        await page.waitForTimeout(2500);
        const found = await page.evaluate(() => ({ on: window.RFLibraryCompaction.isOn(),
          shown: [...document.querySelectorAll('.rf-libcomp')].some(node => node.getClientRects().length) }));
        note('after the refusal of the status', { ...found, answers });
        assert.deepEqual(found, { on: false, shown: false });
        assert.equal(answers, 1, 'asked once, then never again');
        await page.unroute('**/library-compaction');
      });

    /* A pass that never gets done: every read answers with a little more progress. */
    const runningAnswer = total => {
      let done = 0;
      return route => {
        done = Math.min(done + 100, total);
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(job('running', { phase: 'compact', records_total: total, records_done: done })) });
      };
    };

    await check('leaving the page stops reading the progress; coming back reads again', async () => {
      page_ = page;
      await page.route('**/library-compaction', runningAnswer(5000));
      await enter(page, small);
      await waitFor(page, selector => (document.querySelector(selector)?.textContent || '').includes('已处理'), 'the progress is on show', { arg: BLOCK + ' .rf-libcomp-status' });
      const first = tidying(page).length;
      await sleep(3600);
      const followed = tidying(page).length - first;
      note('reads in 3.6 seconds while the page is on show', followed);
      assert.ok(followed >= 2, `the pass is followed (${followed} reads)`);
      await page.evaluate(() => go('screen'));
      assert.equal(await shownPage(page), 'screen');
      await sleep(700);
      const left = tidying(page).length;
      await sleep(3600);
      assert.equal(tidying(page).length, left, 'nothing is read after leaving the page');
      const stopped = await statusText(page);
      await page.evaluate(() => go('home'));
      assert.equal(await shownPage(page), 'home');
      await tasksTab(page);
      const back = await requestsAtLeast(page, left + 1);
      note('reads after coming back', back - left);
      assert.equal(await page.evaluate(selector => document.querySelector(selector).hidden, TRACK), false, 'the bar is back');
      await waitFor(page, ([selector, before]) => {
        const text = document.querySelector(selector)?.textContent || '';
        return text.includes('已处理') && text !== before ? text : null;
      }, 'the progress goes on from where the server is', { arg: [BLOCK + ' .rf-libcomp-status', stopped] });
      /* A read that is on its way when the page is left: its answer arriving after that plans no
         next read (leaving the page stopped the planned one before the answer came). */
      await page.unroute('**/library-compaction');
      let held = null, answered = false;
      await page.route('**/library-compaction', route => {
        if (!held) { held = route; return; }
        answered = true;
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job('running', { phase: 'compact', records_total: 5000, records_done: 4900 })) });
      });
      const holding = Date.now();
      while (!held && Date.now() - holding < 15000) await page.waitForTimeout(100);
      assert.ok(held, 'a read was made and is kept waiting');
      await page.evaluate(() => go('screen'));
      assert.equal(await shownPage(page), 'screen');
      await sleep(300);
      const before = tidying(page).length;
      await held.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(job('running', { phase: 'compact', records_total: 5000, records_done: 4900 })) });
      await sleep(4000);
      assert.equal(answered, false, 'the answer that arrived after the page was left planned no next read');
      assert.equal(tidying(page).length, before, 'not one request more');
      await page.unroute('**/library-compaction');
    });

    await check('switching to another task stops reading the first one; a reload brings the block back', async () => {
      page_ = page;
      await page.route('**/library-compaction', runningAnswer(9000));
      await enter(page, small);
      await waitFor(page, selector => (document.querySelector(selector)?.textContent || '').includes('已处理'), 'the progress is on show', { arg: BLOCK + ' .rf-libcomp-status' });
      const other = await makeTask(token, 'tidying-other');
      await pick(page, other);
      await page.evaluate(() => go('home'));
      await tasksTab(page);
      await blockShown(page);
      await requestsFor(page, other);
      await sleep(300);
      const boundary = tidying(page).length;
      await sleep(4000);
      const since = tidying(page).slice(boundary);
      const late = since.filter(item => item.includes(small.taskId)).length;
      const now = since.filter(item => item.includes(other)).length;
      note('reads in 4 seconds for the first task after leaving it / for the other task', [late, now]);
      assert.equal(late, 0, 'the first task is not read any more');
      assert.ok(now >= 2, `the other task is followed (${now})`);
      await page.reload();
      await pick(page, other);
      await page.evaluate(() => go('home'));
      await tasksTab(page);
      await blockShown(page);
      // The panel becomes visible before the first status request has returned.
      await page.locator(LINES).first().waitFor({ state: 'visible', timeout: 30000 });
      assert.ok((await statusText(page)).includes('已处理'), 'after the reload the block follows the pass again');
      await page.unroute('**/library-compaction');
      await enter(page, small);
      await blockShown(page);
    });

    /* An import refused by a running pass, in a task without sources (its import page shows the
       upload box at once). ``way`` is 'sync' (the import request itself answers 409) or
       'background' (the request is taken as a job, the job fails with that answer). ``chosen``:
       the files chosen in this task so far; they all have to stay in the list. ``ending`` is how
       the pass ends ('done', 'failed' or 'interrupted'); ``tab`` is the page (the Arabic one too). */
    async function refusedImport(way, fileName, chosen, ending = 'done', tab = page) {
      const base = `/api/tasks/${fresh.taskId}`;
      const progress = [job('running', { phase: 'compact', trigger: 'manual', records_total: 300, records_done: 60 }),
        job('running', { phase: 'verify', trigger: 'manual', records_total: 300, records_done: 300 }),
        job(ending, { trigger: 'manual', records_total: 300, records_done: 300,
          error: ending === 'failed' ? { code: 'insufficient_disk_space', detail: 'x' }
            : ending === 'interrupted' ? { code: 'task_deleted', detail: null } : null })];
      let reads = 0, posts = 0, release = false, afterRelease = 0;
      /* The pass stays on its first step until the gate lets it go on (the pictures are taken
         meanwhile), then goes on to the end. */
      const answer = route => {
        reads += 1;
        const view = !release ? progress[0] : progress[Math.min(1 + afterRelease++, progress.length - 1)];
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(view) });
      };
      /* One file is asked for by /import; should the list hold more, the page asks for a batch
         (/import-batch): both are answered here, nothing reaches the server. */
      const isImport = url => url.pathname === base + '/import' || url.pathname === base + '/import-batch';
      const takeImport = route => { posts += 1; return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify(REFUSAL) }); };
      const jobId = 'refused-' + way;
      const isJob = url => url.pathname === `${base}/import-jobs/${jobId}`;
      let polls = 0;
      const answerJob = route => {
        polls += 1;
        const common = { job_id: jobId, task_id: fresh.taskId, files: [{ name: fileName }], batch: false };
        const view = polls === 1 ? { ...common, status: 'running', phase: 'parse', percent: 4, error: null }
          : { ...common, status: 'failed', phase: 'error', percent: 100, error: { status: 409, body: REFUSAL } };
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(view) });
      };
      if (!tab.url().startsWith(SERVER)) await tab.goto(SERVER + '/#workspace/home');   // a page opened afresh
      await pick(tab, fresh.taskId);
      await tab.evaluate(() => { window.__toasts.length = 0; });
      await tab.evaluate(() => go('import'));
      assert.equal(await shownPage(tab), 'import');
      await tab.waitForTimeout(500);
      await tab.setInputFiles('#importFile', { name: fileName, mimeType: 'text/plain', buffer: Buffer.from(risOf(way, 5, 1), 'utf8') });
      await waitFor(tab, () => { const node = document.getElementById('ioImportStart'); return !!node && !node.disabled; }, 'the import button is ready');
      /* The answers are put in the way only now: the task settings of the same task, left a moment
         ago, must not use them up. */
      await tab.route('**/library-compaction', answer);
      await tab.route(isImport, way === 'sync' ? takeImport : route => {
        posts += 1;
        return route.fulfill({ status: 202, contentType: 'application/json',
          body: JSON.stringify({ job_id: jobId, status: 'queued', status_url: `${base}/import-jobs/${jobId}` }) });
      });
      if (way === 'background') await tab.route(isJob, answerJob);
      /* The Arabic page is not compared word by word: the lines are said, in Arabic. */
      const arabic = tab !== page;
      const noChinese = (state, label) => {
        assert.equal(/[\u4e00-\u9fff]/.test(state.said + state.progress), false, `${label}: no Chinese is left on the Arabic interface`);
      };
      const bothLinesInArabic = (state, label) => {
        noChinese(state, label);
        assert.ok(state.said.length > 10 && state.progress.length > 10, `${label}: both lines are said (${JSON.stringify(state)})`);
      };
      const endLineInArabic = (state, label) => {
        noChinese(state, label);
        assert.ok(state.progress.length > 10, `${label}: the line of the end is said (${JSON.stringify(state)})`);
      };
      const look = () => tab.evaluate(selector => {
        const notice = document.querySelector(selector);
        const said = notice?.querySelector('.rf-libcomp-import-said');
        const start = document.getElementById('ioImportStart');
        return { shown: !!notice && !notice.hidden,
          said: said?.textContent || '',
          /* On show means seen: not hidden, and with a place on the page. */
          saidShown: !!said && !said.hidden && said.getClientRects().length > 0,
          progress: notice?.querySelector('.rf-libcomp-import-progress')?.textContent || '',
          bar: !!notice?.querySelector('.rf-libcomp-track:not([hidden])'),
          disabled: start.disabled,
          files: [...document.querySelectorAll('#fileList .selected-file .name')].map(node => node.textContent),
          where: notice && notice.nextElementSibling ? notice.nextElementSibling.className : null };
      }, NOTICE);
      const filesStay = (state, label) => {
        assert.ok(state.files.includes(fileName), `${label}: the file just chosen is still listed (${JSON.stringify(state.files)})`);
        assert.deepEqual([...state.files].sort(), [...new Set(chosen)].sort(), `${label}: the files chosen so far, and nothing else`);
      };
      await tab.locator('#ioImportStart').click();
      await waitFor(tab, selector => { const node = document.querySelector(selector); return !!node && !node.hidden; }, 'the notice of the refusal', { arg: NOTICE });
      if (arabic) {
        await waitFor(tab, selector => (document.querySelector(selector + ' .rf-libcomp-import-progress')?.textContent || '').length > 5,
          'the progress under the sentence', { arg: NOTICE });
      } else {
        await waitFor(tab, selector => (document.querySelector(selector)?.textContent || '').includes('已处理'), 'the progress under the sentence', { arg: NOTICE });
      }
      await tab.waitForTimeout(400);
      const waiting = await look();
      note(`the refused import (${way}, ${ending}), waiting`, waiting);
      assert.equal(waiting.shown, true);
      assert.equal(waiting.saidShown, true, 'while the pass runs the sentence of the server is on show');
      if (arabic) bothLinesInArabic(waiting, 'while waiting');
      else {
        assert.equal(waiting.said, SAID, 'the sentence of the server');
        assert.equal(waiting.progress, '正在整理，已处理 60 条记录，共 300 条', 'under it the progress');
      }
      assert.equal(waiting.bar, true, 'with its bar');
      assert.equal(waiting.disabled, true, 'the import button waits');
      filesStay(waiting, 'while waiting');
      assert.equal(waiting.where, 'upload-submit', 'the notice sits right above the import button');
      assert.equal(await tab.evaluate(() => window.RFLibraryCompaction.importHeld()), true);
      assert.ok(!(await toasts(tab)).some(text => text.includes('导入失败')), JSON.stringify(await toasts(tab)));
      assert.ok(reads >= 1, 'the page read the status of the pass');
      if (way === 'sync' && !arabic) await widths(page, 'libcomp-import-waiting', '#io-upload', { wholePage: false });
      release = true;
      if (arabic) {
        /* The Arabic line is not looked for word by word from here: the button coming back says
           the pass is over in the page. */
        await waitFor(tab, () => { const node = document.getElementById('ioImportStart'); return !!node && !node.disabled; }, 'the end of the pass', { timeout: 20000 });
      } else {
        await waitFor(tab, ([selector, ended]) => (document.querySelector(selector)?.textContent || '').includes(ended),
          'the end of the pass', { arg: [NOTICE, ENDED[ending]], timeout: 20000 });
      }
      await tab.waitForTimeout(300);
      const over = await look();
      note(`the refused import (${way}, ${ending}), over`, over);
      assert.equal(over.shown, true);
      /* The sentence of the server says the tidying is on its way: once the pass is over it would
         contradict the line under it, so it is not on show any more (looked at, not only read). */
      assert.equal(over.saidShown, false, `${way}, ${ending}: the sentence of the server is taken off show when the pass is over`);
      if (arabic) endLineInArabic(over, 'at the end');
      else {
        /* Of the three lines only the one of how the pass ended is said. */
        for (const [kind, line] of Object.entries(ENDED)) {
          assert.equal(over.progress.includes(line), kind === ending, `${ending}: the line of "${kind}" is ${kind === ending ? '' : 'not '}said`);
        }
      }
      assert.equal(over.bar, false, 'the bar is gone');
      assert.equal(over.disabled, false, 'the import button is back');
      filesStay(over, 'at the end');
      assert.equal(await tab.evaluate(() => window.RFLibraryCompaction.importHeld()), false);
      assert.equal(posts, 1, 'nothing was imported again by itself');
      if (way === 'sync') {
        await scrollTo(tab, '#io-upload');
        await shot(tab, ending === 'done' ? 'libcomp-import-over-1280'
          : 'libcomp-import-' + ending + (tab === page ? '' : '-ar') + '-1280');
      }
      await tab.unroute('**/library-compaction');
      await tab.unroute(isImport);
      if (way === 'background') await tab.unroute(isJob);
    }

    await check('an import refused by a running pass (the synchronous answer): the sentence, the progress under it, the button waits, the files stay, then the button is back',
      async () => {
        page_ = page;
        await refusedImport('sync', 'refused.ris', ['refused.ris']);
        await enter(page, small);
      });

    await check('the same refusal from a background import job: the same two lines, the button waits, the files stay, nothing is imported again',
      async () => {
        page_ = page;
        await refusedImport('background', 'refused-bg.ris', ['refused-bg.ris']);
        await enter(page, small);
      });

    await check('the pass that held the import fails in the end: the line says the tidying stopped and the library is as it was, not that the tidying is finished; the button is back, the files stay, nothing is imported again',
      async () => {
        page_ = page;
        await refusedImport('sync', 'stopped.ris', ['stopped.ris'], 'failed');
        await enter(page, small);
      });

    await check('the pass that held the import was interrupted in the end: the line says so and that the next open checks again; the button is back, the files stay, nothing is imported again',
      async () => {
        page_ = page;
        await refusedImport('background', 'halted.ris', ['halted.ris'], 'interrupted');
        await enter(page, small);
      });

    await check('the Arabic interface says the stopped tidying in Arabic, and the import button is back',
      async () => {
        const arabic = await open(browser, token, { language: 'ar' });
        page_ = arabic;
        await refusedImport('sync', 'stopped-ar.ris', ['stopped-ar.ris'], 'failed', arabic);
        assert.deepEqual(arabic.pageErrors, [], 'no script error on the Arabic interface');
        await arabic.context().close();
        await enter(page, small);
      });

    await check('a server that does not report the switch: nothing of the tidying, not one request, and the refusal is said as before',
      async () => {
        const plain = await open(browser, token);
        page_ = plain;
        await plain.route('**/api/runtime', async route => {
          const response = await route.fetch();
          const body = await response.json();
          delete body.library_compaction;
          await route.fulfill({ response, json: body });
        });
        await enter(plain, plainTask);
        await plain.waitForTimeout(2500);
        assert.equal(await plain.evaluate(() => !!document.querySelector('#rf-library-compaction, #rf-libcomp-import')), false, 'no block, no notice');
        assert.deepEqual(tidying(plain), [], 'not one request of the tidying');
        /* The import refused: the page says it as it did before. */
        const base = `/api/tasks/${plainTask.taskId}`;
        await plain.route(url => url.pathname === base + '/import', route => route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify(REFUSAL) }));
        await plain.evaluate(() => { window.__toasts.length = 0; });
        await plain.evaluate(() => go('import'));
        await plain.waitForTimeout(600);
        await plain.setInputFiles('#importFile', { name: 'plain.ris', mimeType: 'text/plain', buffer: Buffer.from(risOf('plain', 3, 1), 'utf8') });
        await waitFor(plain, () => { const node = document.getElementById('ioImportStart'); return !!node && !node.disabled; }, 'the import button is ready');
        await plain.locator('#ioImportStart').click();
        await waitFor(plain, () => window.__toasts.some(text => text.startsWith('导入失败：')), 'the old toast', { timeout: 90000 });
        assert.ok((await toasts(plain)).includes('导入失败：' + SAID), JSON.stringify(await toasts(plain)));
        assert.equal(await plain.evaluate(() => !!document.querySelector('#rf-libcomp-import')), false, 'no notice was put in the page');
        assert.deepEqual(tidying(plain), [], 'still not one request of the tidying');
        await plain.context().close();
      });

    await check('the Arabic interface shows the block from right to left without overflowing', async () => {
      const arabic = await open(browser, token, { language: 'ar' });
      page_ = arabic;
      await arabic.route('**/library-compaction', route => route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify(VIEWS().tidying) }));
      await enter(arabic, small);
      await blockShown(arabic);
      await arabic.waitForTimeout(900);
      await scrollTo(arabic, BLOCK);
      const found = await arabic.evaluate(selector => {
        const node = document.querySelector(selector);
        return { direction: getComputedStyle(node).direction, title: node.querySelector('h4').textContent,
          status: node.querySelector('.rf-libcomp-status').textContent, button: node.querySelector('.rf-libcomp-start').textContent,
          overflow: document.documentElement.scrollWidth - innerWidth };
      }, BLOCK);
      note('the Arabic block', found);
      assert.equal(found.direction, 'rtl');
      assert.equal(/[\u4e00-\u9fff]/.test(found.title + found.status + found.button), false, 'no Chinese is left');
      assert.ok(found.overflow <= 0, `the page scrolls sideways by ${found.overflow}`);
      await shot(arabic, 'libcomp-ar-1280');
      assert.deepEqual(arabic.pageErrors, [], 'no script error on the Arabic interface');
      await arabic.context().close();
    });

    await check('preparation: the big task got more records than the automatic limit through the real import, and the automatic pass stopped at the limit',
      async () => {
        const answer = await bigImport;
        assert.equal(answer.status, 200, answer.text.slice(0, 300));
        assert.equal(answer.data.n_imported, BIG, JSON.stringify(Object.keys(answer.data)));
        const settled = await waitSettled(big.taskId, token, 120000);
        note('the big task after its import', { state: settled.state, records_total: settled.records_total, trigger: settled.trigger });
        assert.equal(settled.state, 'needs_manual');
        assert.equal(settled.records_total, BIG);
      });

    /* The lines the page itself makes of a status answer (its own words for the server's view). */
    const saysOf = (page, view) => page.evaluate(view_ => RFLibraryCompaction.describe(view_).lines, view);

    await check('on the real task: "tidy now" starts the pass, the progress moves, it ends on the numbers of the API',
      async () => {
        page_ = page;
        await enter(page, big);
        await blockShown(page);
        /* Opening the task makes the server look at the library by itself (a pass that ends at
           the limit for so many records); let it be over before the button is pressed. */
        const opened = await waitSettled(big.taskId, token, 180000);
        note('the big task after it was opened in the page', { state: opened.state, trigger: opened.trigger, records_total: opened.records_total });
        const expected = await saysOf(page, opened);
        await readAgain(page);
        await waitFor(page, ([selector, expected_]) => {
          const got = [...document.querySelectorAll(selector)].map(node => node.textContent);
          const start = document.querySelector('#rf-library-compaction .rf-libcomp-start');
          return start && !start.disabled && JSON.stringify(got) === JSON.stringify(expected_) ? got : null;
        }, 'the block says the state of the server and the button is ready', { arg: [LINES, expected], timeout: 30000 });
        const before = await lines(page);
        note('the block before the manual pass', before);
        assert.deepEqual(before, expected, 'the block says what the server answered');
        await scrollTo(page, BLOCK);
        await shot(page, 'libcomp-real-before-1280');
        assert.deepEqual(await button(page), { text: '现在整理', disabled: false });
        await page.locator(START).click();
        const seen = [];
        const deadline = Date.now() + 240000;
        let text = '';
        while (Date.now() < deadline) {
          text = await statusText(page);
          if (text.includes('整理完')) break;
          if (text.includes('已处理') && seen[seen.length - 1] !== text) seen.push(text);
          await page.waitForTimeout(150);
        }
        note('the progress the page showed', seen);
        assert.ok(seen.length >= 2, `the progress moved on the page (${seen.length} different positions)`);
        assert.ok(text.includes('整理完'), `the pass ended on the page: ${text}`);
        const after = await statusOf(big.taskId, token);
        note('the pass on the server', { state: after.state, trigger: after.trigger, records_done: after.records_done,
          cleared: after.cleared_article_json + after.cleared_original_json, backup_kept: after.backup_kept, vacuum: after.vacuum?.done });
        assert.equal(after.state, 'done');
        assert.equal(after.trigger, 'manual');
        const shown = await lines(page);
        assert.equal(shown[0], await justDone(page, after), 'the line says what the server counted');
        assert.deepEqual(shown, await saysOf(page, after));
        assert.equal(await page.evaluate(() => document.querySelector('#rf-library-compaction').classList.contains('is-fresh')), true,
          'seen finishing on this page: the line is marked as just done');
        assert.deepEqual(await button(page), { text: '现在整理', disabled: false });
        await scrollTo(page, BLOCK);
        await shot(page, 'libcomp-real-done-1280');
        await widths(page, 'libcomp-real-done');
      });

    await check('after a reload the block is back and says the pass that just ended, with the numbers of the API', async () => {
      page_ = page;
      const status = await statusOf(big.taskId, token);
      assert.equal(status.state, 'done');
      await enter(page, big);
      await blockShown(page);
      /* The status of a library of fifty thousand records is not read in an instant. */
      const expected = await justDone(page, status);
      const waiting = Date.now();
      const got = await waitFor(page, selector => {
        const shown = [...document.querySelectorAll(selector)].map(node => node.textContent);
        return shown.length ? shown : null;
      }, 'the block says something after the reload', { arg: LINES });
      note('milliseconds until the block said something after the reload', Date.now() - waiting);
      assert.equal(got[0], expected, 'after the reload the block says the pass that just ended, with the numbers of the API');
      assert.deepEqual(got, await saysOf(page, status), 'and the other lines the answer carries (the original kept)');
      assert.deepEqual(await button(page), { text: '现在整理', disabled: false });
      await page.waitForTimeout(2000);
      const reads = tidying(page).filter(item => item.startsWith('GET')).length;
      note('reads after the reload', reads);
      assert.equal(reads, 1, 'one read after the reload, then nothing more');
    });

    await check('no uncaught page error', async () => {
      assert.deepEqual(page.pageErrors, []);
      await page.context().close();
    });
  } else {
    const page = await open(browser, token);

    await check('the switch really off on the server: the page has nothing of the tidying and asks nothing of it', async () => {
      page_ = page;
      const runtime = await must('/api/runtime', {});
      assert.equal(runtime.library_compaction, false);
      const refused = await http(`/api/tasks/${small.taskId}/library-compaction`, { token });
      assert.equal(refused.status, 409, 'the server refuses the status route');
      await importSync(small.taskId, token, 'off.ris', risOf('off', 5, 1));
      await enter(page, small);
      await page.waitForTimeout(2500);
      const found = await page.evaluate(() => ({ on: window.RFLibraryCompaction?.isOn(),
        block: !!document.querySelector('#rf-library-compaction, .rf-libcomp'),
        card: !!document.getElementById('wf-team-management') }));
      note('with the switch off', found);
      assert.deepEqual(found, { on: false, block: false, card: true });
      assert.deepEqual(tidying(page), [], 'not one request of the tidying');
      await page.evaluate(() => go('import'));
      await page.waitForTimeout(800);
      assert.equal(await page.evaluate(() => !!document.querySelector('#rf-libcomp-import')), false);
    });

    await check('no uncaught page error (switch off)', async () => {
      assert.deepEqual(page.pageErrors, []);
      await page.context().close();
    });
  }
  await browser.close();

  const passed = results.filter(item => item.ok === true).length;
  const failed = results.filter(item => item.ok === false).length;
  fs.writeFileSync(path.join(ARTIFACTS, 'result.json'), JSON.stringify({ server: SERVER, switchOff: OFF, results }, null, 2));
  console.log(JSON.stringify({ checks: results.filter(item => item.ok !== null).length,
    passed, failed, notes: results.filter(item => item.ok === null).length }));
  process.exit(failed ? 1 : 0);
})().catch(error => { console.error('CHECKS CRASHED', error); process.exit(2); });
