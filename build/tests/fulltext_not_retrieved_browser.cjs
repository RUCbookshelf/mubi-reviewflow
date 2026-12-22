'use strict';
/* Full-text reports recorded as not retrieved, in a real browser against a real
   isolated instance (desktop mode, synthetic tasks):
   - the progress caption, the list of all reports, the status filter, the
     search and the batch entry;
   - the existing retrieval-status editor on the row, the way back to retrieved
     and the page after a reload;
   - a decision left on such a report, an empty queue that still has one, and
     switching between tasks;
   - Chinese, English and Arabic, at desk and phone widths.
   build/tests/test_fulltext_not_retrieved_browser.py starts the instance and
   runs this file; on its own:
     REVIEWFLOW_FULLTEXT_URL=http://127.0.0.1:19441 \
     node build/tests/fulltext_not_retrieved_browser.cjs
   Screenshots go to REVIEWFLOW_FULLTEXT_ARTIFACTS when it is set. */
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require(process.env.REVIEWFLOW_PLAYWRIGHT || 'playwright');

const BASE = (process.env.REVIEWFLOW_FULLTEXT_URL || '').replace(/\/$/, '');
const ARTIFACTS = process.env.REVIEWFLOW_FULLTEXT_ARTIFACTS || '';
/* A fresh password for every run; no usable credential is written down. */
const PASSWORD = crypto.randomBytes(18).toString('base64url');
/* Task names must be unique for an account, so each run adds its own mark. */
const RUN = crypto.randomBytes(3).toString('hex');
if (!BASE) {
  console.error('REVIEWFLOW_FULLTEXT_URL is missing (the address of the isolated instance)');
  process.exit(2);
}
if (ARTIFACTS) fs.mkdirSync(ARTIFACTS, { recursive: true });

const MISSING = 'Missing full text report';
const OLD = 'Report decided before it was marked';
const LONE = 'Only report of a small task';
const LIST = '#rf-reading-list-fulltext';
const DESK = { width: 1280, height: 800 };
const PHONE = { width: 390, height: 844 };
const TEXT = {
  'zh-CN': {
    caption: '已评估 12 / 12，未取得全文 1，待筛 0', whole: '复筛进度 12 / 13 · 纳入 6',
    status: '未取得全文', edit: '编辑取得状态', all: '全部文献 · 13', statusOption: '未取得全文 · 1',
    pendingOption: '待筛（含跳过） · 0', noMatch: '无匹配记录', batch: '批量筛选判定',
    retrieval: '全文获取', preview: '预览影响', confirm: '确认更正', close: '关闭', retrieved: '已取得全文',
    oldCaption: '已评估 2 / 2，未取得全文 1，待筛 0', notCounted: '有早先的判定，不计入统计',
    emptyCaption: '已评估 0 / 0，未取得全文 1，待筛 0',
    emptyTitle: '当前范围没有待筛的全文报告；1 篇未取得全文，见“全部文献”。',
  },
  en: {
    caption: 'Assessed 12 / 12, not retrieved 1, pending 0', status: 'Full text not retrieved',
    edit: 'Edit retrieval status', all: 'All articles · 13', statusOption: 'Full text not retrieved · 1',
    emptyCaption: 'Assessed 0 / 0, not retrieved 1, pending 0',
    emptyTitle: 'No full-text report is pending in this scope; 1 not retrieved. See “All articles”.',
  },
  ar: {
    caption: 'تم التقييم 12 / 12 · غير مُحصَّل 1 · بانتظار الفرز 0',
    status: 'لم يتم الحصول على النص الكامل', edit: 'تحرير حالة الاستحصال', all: 'جميع المراجع · 13',
    statusOption: 'لم يتم الحصول على النص الكامل · 1',
    emptyCaption: 'تم التقييم 0 / 0 · غير مُحصَّل 1 · بانتظار الفرز 0',
    emptyTitle: 'لا توجد تقارير نص كامل بانتظار الفرز في هذا النطاق؛ 1 غير مُحصَّل. انظر «جميع المراجع».',
  },
};
let checks = 0;
const failures = [];

async function check(name, run) {
  try {
    await run();
    checks += 1;
    console.log('PASS', name);
  } catch (error) {
    failures.push({ name, message: (error && error.stack) || String(error) });
    console.log('FAIL', name);
    console.log(String((error && error.stack) || error).split('\n').slice(0, 10).join('\n'));
  }
}

/* ---------- preparation through the API ---------- */

async function call(route, { method = 'GET', token, body, headers = {} } = {}) {
  const init = { method, headers: { ...headers } };
  if (token) init.headers.Authorization = 'Bearer ' + token;
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
  const response = await fetch(BASE + route, init);
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  return { status: response.status, data, text };
}

async function ok(route, options) {
  const result = await call(route, options);
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${options?.method || 'GET'} ${route} -> ${result.status}: ${result.text.slice(0, 300)}`);
  }
  return result.data;
}

function ris(titles) {
  return titles.map((title, position) =>
    ['TY  - JOUR', `ID  - ftnr-${position}`, `TI  - ${title}`, 'AU  - Synthetic, Author',
     'PY  - 2024', `DO  - 10.9999/ftnr.${position + 1}`, 'ER  - ', ''].join('\n')).join('\n');
}

async function createTask(token, name, titles) {
  const task = await ok('/api/tasks', { method: 'POST', token, body: { name: name + ' ' + RUN } });
  const taskId = task.task_id;
  const form = new FormData();
  form.append('file', new Blob([ris(titles)], { type: 'text/plain' }), 'not-retrieved.ris');
  await ok(`/api/tasks/${taskId}/import`, { method: 'POST', token, body: form });
  let articles = [];
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    articles = (await ok(`/api/tasks/${taskId}/articles`, { token })).articles || [];
    if (articles.length >= titles.length) break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  const keyOf = new Map(articles.map(article => [article.title, article.zotero_key]));
  for (const title of titles) {
    if (!keyOf.has(title)) throw new Error(`the report "${title}" was not imported`);
  }
  return { taskId, key: title => keyOf.get(title) };
}

async function decide(token, taskId, stage, key, decision, reason = '') {
  const settings = await ok(`/api/tasks/${taskId}/workflow-settings`, { token });
  const route = stage === 'screen' ? 'decisions' : 'stage2/decisions';
  await ok(`/api/tasks/${taskId}/${route}`, { method: 'POST', token, body: {
    zotero_key: key, decision, reason, notes: '', tags: null, expected_policy_version: settings.version } });
}

async function setRetrieval(token, taskId, key, status) {
  const preview = await ok(`/api/tasks/${taskId}/review-corrections/preview`, { method: 'POST', token, body: {
    kind: 'set_retrieval', scope: { report_id: key },
    options: { status, attempt_date: null, evidence: 'synthetic' } } });
  if (!preview.can_commit) {
    throw new Error(`the retrieval change to ${status} cannot be committed: ${JSON.stringify(preview).slice(0, 300)}`);
  }
  await ok(`/api/tasks/${taskId}/review-corrections/commit`, { method: 'POST', token,
    headers: { 'Idempotency-Key': crypto.randomUUID() },
    body: { preview_id: preview.preview_id, context_version: preview.context_version } });
}

/* Thirteen reports pass the title stage: twelve are assessed (six included, six
   excluded) and one is recorded as not retrieved. */
async function seedMain(token) {
  const assessed = Array.from({ length: 12 }, (_, index) => `Assessed report ${String(index + 1).padStart(2, '0')}`);
  const task = await createTask(token, 'Not retrieved: main', [...assessed, MISSING]);
  for (const title of [...assessed, MISSING]) await decide(token, task.taskId, 'screen', task.key(title), 'include');
  for (const title of assessed) await setRetrieval(token, task.taskId, task.key(title), 'retrieved');
  for (const [index, title] of assessed.entries()) {
    await decide(token, task.taskId, 'fulltext', task.key(title),
      index < 6 ? 'include' : 'exclude', index < 6 ? '' : 'wrong population');
  }
  await setRetrieval(token, task.taskId, task.key(MISSING), 'not_retrieved');
  const progress = (await ok(`/api/tasks/${task.taskId}/progress`, { token })).stage2;
  if (progress.screened !== 12 || progress.total !== 12 || progress.not_retrieved !== 1) {
    throw new Error('the main task was not prepared as intended: ' + JSON.stringify(progress));
  }
  return { ...task, assessed, missingKey: task.key(MISSING) };
}

/* Three reports: two are assessed, and one received a full-text decision before
   it was recorded as not retrieved. */
async function seedOldDecision(token) {
  const titles = ['Decided report A', OLD, 'Decided report B'];
  const task = await createTask(token, 'Not retrieved: earlier decision', titles);
  for (const title of titles) await decide(token, task.taskId, 'screen', task.key(title), 'include');
  await decide(token, task.taskId, 'fulltext', task.key(titles[0]), 'include');
  await decide(token, task.taskId, 'fulltext', task.key(OLD), 'exclude', 'not retrievable');
  await decide(token, task.taskId, 'fulltext', task.key(titles[2]), 'exclude', 'wrong population');
  await setRetrieval(token, task.taskId, task.key(OLD), 'not_retrieved');
  return { ...task, oldKey: task.key(OLD) };
}

/* One report, recorded as not retrieved: the queue is empty, the list is not. */
async function seedLone(token) {
  const task = await createTask(token, 'Not retrieved: empty queue', [LONE]);
  await decide(token, task.taskId, 'screen', task.key(LONE), 'include');
  await setRetrieval(token, task.taskId, task.key(LONE), 'not_retrieved');
  return { ...task, loneKey: task.key(LONE) };
}

/* ---------- the browser ---------- */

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
  throw new Error(`waited in vain for ${label}: ${JSON.stringify(last)}`);
}

async function nav(page, destination, { timeout = 20000 } = {}) {
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(target => go(target), destination);
    if (last === true) {
      const visible = await waitFor(page, section => {
        const node = document.querySelector(`section.page[data-p="${section}"]`);
        return !!(node && node.classList.contains('on'));
      }, `the visible page ${destination}`, { timeout: 5000, arg: destination }).catch(() => null);
      if (visible) return;
    }
    await page.waitForTimeout(200);
  }
  throw new Error(`could not open the page ${destination} (go() returned ${JSON.stringify(last)})`);
}

async function openWorkspace(browser, token, language, viewport) {
  const context = await browser.newContext({ viewport, locale: language,
    extraHTTPHeaders: { 'Accept-Language': language } });
  const page = await context.newPage();
  page.scriptErrors = [];
  page.on('pageerror', error => page.scriptErrors.push(error.message));
  await page.addInitScript(([sessionToken, code]) => {
    sessionStorage.setItem('rf_token', sessionToken);
    localStorage.setItem('rf_lang', code);
  }, [token, language]);
  await page.goto(BASE + '/#workspace/home', { waitUntil: 'domcontentloaded' });
  await waitFor(page, () => typeof S !== 'undefined' && S.user && Array.isArray(S.tasks) && S.tasks.length,
    'the list of tasks', { timeout: 60000 });
  return page;
}

async function showTask(page, taskId, route) {
  await waitFor(page, id => document.getElementById('taskSel')?.querySelector(`option[value="${id}"]`) !== null,
    'the task in the selector', { arg: taskId });
  await page.evaluate(id => {
    const select = document.getElementById('taskSel');
    select.value = id;
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }, taskId);
  await waitFor(page, id => typeof S !== 'undefined' && S.task && S.task.task_id === id, 'the selected task', { arg: taskId });
  await nav(page, route);
  await waitFor(page, id => S.page === 'fulltext' && S.fulltextLoadedTask === id && Array.isArray(S.ftQueue),
    'the full-text queue of the task', { arg: taskId, timeout: 30000 });
}

async function openList(page) {
  const expanded = await page.evaluate(() => document.getElementById('ftQueueToggle').getAttribute('aria-expanded') === 'true');
  if (!expanded) await page.click('#ftQueueToggle');
  await waitFor(page, selector => document.querySelector(`${selector} ol.rf-reading-records > li`) !== null ||
    document.querySelector(`${selector} .rf-reading-empty`)?.hidden === false, 'the open article list', { arg: LIST });
}

const readPage = page => page.evaluate(() => ({
  caption: (document.getElementById('capFull') || {}).textContent?.trim(),
  queue: Array.isArray(S.ftQueue) ? S.ftQueue.length : null,
  listed: Array.isArray(S.ftNotRetrieved) ? S.ftNotRetrieved.length : 0,
  keys: Array.isArray(S.ftQueue) ? S.ftQueue.map(article => article.zotero_key) : [],
  docTitle: (document.getElementById('ftDocTitle') || {}).textContent?.trim(),
  docLabel: (document.getElementById('ftDocLabel') || {}).textContent?.trim(),
  direction: document.documentElement.dir,
}));

const readRows = page => page.evaluate(selector => [...document.querySelectorAll(`${selector} ol.rf-reading-records > li`)].map(item => {
  const record = item.firstElementChild;
  return {
    tag: record.tagName, status: record.dataset.status,
    title: record.querySelector('.rf-reading-record-title')?.textContent.trim(),
    meta: record.querySelector('.rf-reading-record-meta')?.textContent.trim(),
    buttons: [...record.querySelectorAll('button')].map(button => button.textContent.trim()),
    width: Math.round(record.getBoundingClientRect().width),
  };
}), LIST);

const readOptions = page => page.evaluate(selector =>
  [...document.querySelectorAll(`${selector} .rf-reading-filters select option`)].map(option => option.textContent.trim()), LIST);

/* Screenshots wait for the transient notices to leave; ``shell`` opens the
   navigation sheet, where the progress caption lives. */
async function shot(page, name, { shell = false, row = false } = {}) {
  if (!ARTIFACTS) return;
  await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 12000 }).catch(() => {});
  // ``row`` brings the not-retrieved row, which closes the list, into the picture
  if (row) await page.evaluate(selector => document.querySelector(`${selector} .rf-reading-record-static`)
    ?.scrollIntoView({ block: 'center' }), LIST);
  if (shell) await page.evaluate(() => window.RFNavigationSheet?.setOpen(true));
  if (shell) await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(ARTIFACTS, name + '.png') });
  if (shell) await page.evaluate(() => window.RFNavigationSheet?.setOpen(false, { immediate: true }));
}

async function chooseStatus(page, value) {
  await page.selectOption(`${LIST} .rf-reading-filters select`, value);
  await page.waitForTimeout(600);
}

async function clickText(page, selector, text) {
  const clicked = await page.evaluate(([target, label]) => {
    const node = [...document.querySelectorAll(target)].find(element => element.textContent.trim() === label);
    if (!node) return false;
    node.click();
    return true;
  }, [selector, text]);
  if (!clicked) throw new Error(`no ${selector} reads "${text}"`);
}

(async () => {
  const account = await ok('/api/auth/register', { method: 'POST', body: { username: 'ftnr' + crypto.randomBytes(4).toString('hex'), password: PASSWORD } });
  const token = account.token;
  const main = await seedMain(token);
  const old = await seedOldDecision(token);
  const lone = await seedLone(token);
  const browser = await chromium.launch();

  /* ---------- Chinese, desk width: the whole round trip ---------- */
  {
    const page = await openWorkspace(browser, token, 'zh-CN', DESK);
    const text = TEXT['zh-CN'];
    await check('zh desk: the progress caption separates assessed, not retrieved and pending', async () => {
      await showTask(page, main.taskId, 'fulltext');
      await waitFor(page, value => document.getElementById('capFull').textContent.trim() === value, 'the split caption', { arg: text.caption });
    });
    await check('zh desk: the decidable queue leaves the report out and the list keeps it', async () => {
      const state = await readPage(page);
      if (state.queue !== 12 || state.listed !== 1 || state.keys.includes(main.missingKey)) throw new Error(JSON.stringify(state));
    });
    await check('zh desk: the list of all reports ends with the report as a row of its own status', async () => {
      await openList(page);
      const rows = await waitForRows(page, 13);
      const last = rows[rows.length - 1];
      if (last.tag !== 'DIV' || last.status !== 'not_retrieved' || last.title !== MISSING) throw new Error(JSON.stringify(last));
      if (last.meta !== '2024 · ' + text.status) throw new Error(JSON.stringify(last.meta));
      if (JSON.stringify(last.buttons) !== JSON.stringify([text.edit])) throw new Error(JSON.stringify(last.buttons));
      if (rows.slice(0, 12).some(row => row.tag !== 'BUTTON')) throw new Error('other rows must stay buttons');
      await shot(page, 'zh-desk-list-all');
      await shot(page, 'zh-desk-caption', { shell: true });
      await shot(page, 'zh-desk-list-not-retrieved', { row: true });
    });
    await check('zh desk: the status filter counts every group', async () => {
      await waitFor(page, label => document.querySelector('#rf-reading-list-fulltext .rf-reading-filters select option')?.textContent.trim() === label,
        'the counted filter options', { arg: text.all });
      const options = await readOptions(page);
      const expected = [text.all, text.pendingOption, '已跳过 · 0', '纳入 · 6', '排除 · 6', text.statusOption];
      if (JSON.stringify(options) !== JSON.stringify(expected)) throw new Error(JSON.stringify(options));
    });
    await check('zh desk: the status filter shows the report alone', async () => {
      await chooseStatus(page, 'not_retrieved');
      const rows = await waitForRows(page, 1);
      if (rows[0].status !== 'not_retrieved' || rows[0].tag !== 'DIV') throw new Error(JSON.stringify(rows[0]));
    });
    await check('zh desk: the pending filter leaves the report out', async () => {
      await chooseStatus(page, 'pending');
      await waitFor(page, selector => document.querySelectorAll(`${selector} ol.rf-reading-records > li`).length === 0 &&
        document.querySelector(`${selector} .rf-reading-empty`)?.textContent.trim() === '无匹配记录', 'the empty pending list', { arg: LIST });
    });
    await check('zh desk: a search finds the report through the server', async () => {
      await chooseStatus(page, 'all');
      await page.fill(`${LIST} .rf-reading-filters input[type="search"]`, 'Missing full text');
      const rows = await waitForRows(page, 1);
      if (rows[0].status !== 'not_retrieved' || rows[0].tag !== 'DIV' || rows[0].title !== MISSING) throw new Error(JSON.stringify(rows[0]));
      if (JSON.stringify(rows[0].buttons) !== JSON.stringify([text.edit])) throw new Error(JSON.stringify(rows[0].buttons));
      await page.fill(`${LIST} .rf-reading-filters input[type="search"]`, '');
      await waitForRows(page, 13);
    });
    await check('zh desk: batch screening does not collect the report', async () => {
      await page.locator(LIST + ' .sd-list-toggle').click();
      await page.locator(LIST + ' .sd-list-items button').filter({hasText:text.batch}).click();
      await page.waitForSelector('dialog.wf-source-dialog[open]', { timeout: 15000 });
      const labels = await page.evaluate(() => [...document.querySelectorAll('dialog.wf-source-dialog[open] label')]
        .map(label => label.textContent.trim()));
      const reports = labels.filter(label => /report/i.test(label));
      if (reports.length !== 12 || reports.some(label => label.includes(MISSING))) throw new Error(JSON.stringify(reports));
      await page.keyboard.press('Escape');
      await waitFor(page, () => !document.querySelector('dialog.wf-source-dialog[open]'), 'the closed batch dialog');
    });
    await check('zh desk: the row opens the existing retrieval editor for that report', async () => {
      await clickText(page, `${LIST} .rf-reading-record-static button`, text.edit);
      await page.waitForSelector('dialog.import-corrections-dialog[open]', { timeout: 15000 });
      const shown = await waitFor(page, () => {
        const dialog = document.querySelector('dialog.import-corrections-dialog[open]');
        const heading = dialog?.querySelector('.correction-content h3')?.textContent.trim();
        return heading ? { heading, text: dialog.textContent.replace(/\s+/g, ' ') } : null;
      }, 'the report in the retrieval editor');
      if (shown.heading !== MISSING || !shown.text.includes(text.retrieval) || !shown.text.includes(text.status)) {
        throw new Error(JSON.stringify(shown).slice(0, 400));
      }
    });
    await check('zh desk: the record changed back to retrieved returns the report to the work', async () => {
      await clickText(page, 'dialog.import-corrections-dialog[open] .correction-content button', text.retrieval);
      await page.waitForSelector('dialog.import-corrections-dialog[open] .correction-editor select', { timeout: 15000 });
      await page.selectOption('dialog.import-corrections-dialog[open] .correction-editor select', 'retrieved');
      await clickText(page, 'dialog.import-corrections-dialog[open] button', text.preview);
      await waitFor(page, label => [...document.querySelectorAll('dialog.import-corrections-dialog[open] button')]
        .some(button => button.textContent.trim() === label), 'the confirmation of the change', { arg: text.confirm });
      const committed = page.waitForResponse(response => response.url().includes('/review-corrections/commit') &&
        response.request().method() === 'POST', { timeout: 20000 });
      await clickText(page, 'dialog.import-corrections-dialog[open] button', text.confirm);
      const response = await committed;
      if (response.status() !== 200) throw new Error('commit -> ' + response.status() + ' ' + (await response.text()).slice(0, 200));
      // the editor returns from the command to the report view, with its close button usable again
      await waitFor(page, name => {
        const dialog = document.querySelector('dialog.import-corrections-dialog[open]');
        const close = dialog?.querySelector('header button');
        return dialog?.querySelector('.correction-content h3')?.textContent.trim() === name && !!close && !close.disabled;
      }, 'the report shown again by the editor', { arg: MISSING });
      await waitFor(page, label => document.querySelector('dialog.import-corrections-dialog[open]')?.textContent.includes(label),
        'the updated status in the editor', { arg: text.retrieved });
      await clickText(page, 'dialog.import-corrections-dialog[open] header button', text.close);
      await waitFor(page, () => !document.querySelector('dialog.import-corrections-dialog[open]'), 'the closed editor');
      await waitFor(page, () => S.ftQueue.length === 13 && S.ftNotRetrieved === null, 'the report back in the queue', { timeout: 30000 });
      await waitFor(page, value => document.getElementById('capFull').textContent.trim() === value, 'the whole progress', { arg: text.whole });
      await openList(page);
      const rows = await waitForRows(page, 13);
      const row = rows.find(item => item.title === MISSING);
      if (!row || row.tag !== 'BUTTON' || row.status !== 'pending') throw new Error(JSON.stringify(row));
      await shot(page, 'zh-desk-after-change');
    });
    await check('zh desk: after a reload the report is still pending and the progress is whole', async () => {
      await page.reload({ waitUntil: 'domcontentloaded' });
      await showTask(page, main.taskId, 'fulltext');
      const state = await readPage(page);
      if (state.caption !== text.whole || state.queue !== 13 || state.listed !== 0) throw new Error(JSON.stringify(state));
      await openList(page);
      const rows = await waitForRows(page, 13);
      if (rows.some(item => item.status === 'not_retrieved')) throw new Error('a row still reads not retrieved');
    });
    await check('zh desk: recording it as not retrieved again takes it out of the work', async () => {
      await setRetrieval(token, main.taskId, main.missingKey, 'not_retrieved');
      await page.reload({ waitUntil: 'domcontentloaded' });
      await showTask(page, main.taskId, 'fulltext');
      await waitFor(page, value => document.getElementById('capFull').textContent.trim() === value, 'the split caption again', { arg: text.caption });
      const state = await readPage(page);
      if (state.queue !== 12 || state.listed !== 1) throw new Error(JSON.stringify(state));
    });
    await check('zh desk: a decision left on the report is shown and not counted', async () => {
      await showTask(page, old.taskId, 'fulltext');
      await waitFor(page, value => document.getElementById('capFull').textContent.trim() === value, 'the caption of the earlier decision', { arg: text.oldCaption });
      await openList(page);
      const rows = await waitForRows(page, 3);
      const row = rows.find(item => item.title === OLD);
      if (!row || row.status !== 'not_retrieved' || !row.meta.includes(text.notCounted)) throw new Error(JSON.stringify(rows));
      if (rows.some(item => item.title === MISSING)) throw new Error('a report of the previous task is still listed');
      await shot(page, 'zh-desk-earlier-decision');
    });
    await check('zh desk: an empty queue that still has such a report points to the list', async () => {
      await showTask(page, lone.taskId, 'fulltext');
      const state = await waitFor(page, () => {
        const caption = document.getElementById('capFull').textContent.trim();
        const docTitle = document.getElementById('ftDocTitle').textContent.trim();
        return caption && docTitle && docTitle !== '—' ? { caption, docTitle, queue: S.ftQueue.length, listed: (S.ftNotRetrieved || []).length } : null;
      }, 'the empty queue of the small task');
      if (state.caption !== text.emptyCaption || state.docTitle !== text.emptyTitle ||
        state.queue !== 0 || state.listed !== 1) throw new Error(JSON.stringify(state));
      await openList(page);
      const rows = await waitForRows(page, 1);
      if (rows[0].status !== 'not_retrieved' || rows[0].title !== LONE) throw new Error(JSON.stringify(rows));
      await shot(page, 'zh-desk-empty-queue');
    });
    await check('zh desk: coming back to a task shows that task again', async () => {
      await showTask(page, main.taskId, 'fulltext');
      await waitFor(page, value => document.getElementById('capFull').textContent.trim() === value, 'the caption of the main task', { arg: text.caption });
      await openList(page);
      const rows = await waitForRows(page, 13);
      if (!rows.some(item => item.title === MISSING) || rows.some(item => item.title === LONE || item.title === OLD)) throw new Error(JSON.stringify(rows.map(item => item.title)));
    });
    await check('zh desk: no script error on the way', async () => {
      if (page.scriptErrors.length) throw new Error(JSON.stringify(page.scriptErrors));
    });
    await page.context().close();
  }

  /* ---------- English and Arabic, desk width ---------- */
  for (const language of ['en', 'ar']) {
    const page = await openWorkspace(browser, token, language, DESK);
    const text = TEXT[language];
    await check(`${language} desk: the caption, the row, its button and the filter are translated`, async () => {
      await showTask(page, main.taskId, 'fulltext');
      await waitFor(page, value => document.getElementById('capFull').textContent.trim() === value, 'the translated caption', { arg: text.caption });
      if (language === 'ar' && (await readPage(page)).direction !== 'rtl') throw new Error('the Arabic page must be right to left');
      await openList(page);
      const rows = await waitForRows(page, 13);
      const last = rows[rows.length - 1];
      if (last.status !== 'not_retrieved' || !last.meta.includes(text.status) ||
        JSON.stringify(last.buttons) !== JSON.stringify([text.edit])) throw new Error(JSON.stringify(last));
      const options = await readOptions(page);
      if (options[0] !== text.all || options[options.length - 1] !== text.statusOption) throw new Error(JSON.stringify(options));
      await shot(page, `${language}-desk-list-all`);
      await shot(page, `${language}-desk-caption`, { shell: true });
      await shot(page, `${language}-desk-list-not-retrieved`, { row: true });
    });
    await check(`${language} desk: the empty-queue sentence is translated`, async () => {
      await showTask(page, lone.taskId, 'fulltext');
      const state = await waitFor(page, () => {
        const docTitle = document.getElementById('ftDocTitle').textContent.trim();
        const caption = document.getElementById('capFull').textContent.trim();
        return caption && docTitle && docTitle !== '—' ? { caption, docTitle } : null;
      }, 'the empty queue of the small task');
      if (state.caption !== text.emptyCaption || state.docTitle !== text.emptyTitle) throw new Error(JSON.stringify(state));
      await shot(page, `${language}-desk-empty-queue`);
    });
    await check(`${language} desk: no script error on the way`, async () => {
      if (page.scriptErrors.length) throw new Error(JSON.stringify(page.scriptErrors));
    });
    await page.context().close();
  }

  /* ---------- phone width ---------- */
  for (const language of ['zh-CN', 'en', 'ar']) {
    const page = await openWorkspace(browser, token, language, PHONE);
    const text = TEXT[language];
    await check(`${language} phone: the list opens on request and the row fits the screen`, async () => {
      await showTask(page, main.taskId, 'fulltext');
      await waitFor(page, value => document.getElementById('capFull').textContent.trim() === value, 'the caption', { arg: text.caption });
      const collapsed = await page.evaluate(() => document.getElementById('ftQueueToggle').getAttribute('aria-expanded') !== 'true');
      if (!collapsed) throw new Error('the list must start closed on a phone');
      await openList(page);
      const rows = await waitForRows(page, 13);
      const last = rows[rows.length - 1];
      if (last.status !== 'not_retrieved' || !last.meta.includes(text.status) ||
        JSON.stringify(last.buttons) !== JSON.stringify([text.edit])) throw new Error(JSON.stringify(last));
      const fits = await page.evaluate(selector => {
        const panel = document.querySelector(selector).getBoundingClientRect();
        const button = [...document.querySelectorAll(`${selector} .rf-reading-record-static button`)].pop().getBoundingClientRect();
        return { overflow: document.documentElement.scrollWidth - window.innerWidth,
          inside: button.left >= panel.left - 1 && button.right <= panel.right + 1 && button.width > 0 };
      }, LIST);
      if (fits.overflow > 1 || !fits.inside) throw new Error(JSON.stringify(fits));
      await shot(page, `${language}-phone-list`);
      await shot(page, `${language}-phone-not-retrieved`, { row: true });
    });
    await page.context().close();
  }

  await browser.close();
  console.log(JSON.stringify({ checks, errors: failures.length, failures: failures.map(item => item.name) }));
  process.exit(failures.length ? 1 : 0);
})().catch(error => {
  console.error('FAILED', (error && error.stack) || error);
  process.exit(2);
});

async function waitForRows(page, count) {
  return waitFor(page, ([selector, expected]) => document.querySelectorAll(`${selector} ol.rf-reading-records > li`).length === expected,
    `${count} rows in the list`, { arg: [LIST, count] }).then(() => readRows(page));
}
