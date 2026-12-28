'use strict';
/*
 * Real-browser gate of the coding review desk over real endpoints. The first part covers the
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
 * The second part is the whole path on a team task whose coding is under way, built through the
 * API alone (two coders include every report at both stages and save values; nothing is written
 * into a data file by hand):
 *  - the fetch and its result (the keys of the whole queue come from the bare keys endpoint),
 *    the filter and the pages of the list,
 *  - reviewing a cell: a reason is required, a coder's value is taken, and the request holds
 *    exactly what the server takes;
 *  - a value typed by hand goes out as a number; "save and go to next" moves on;
 *  - a coder changed a value while the cell was reviewed and the cell was fetched again: the
 *    server refuses, the cell is read again and what was typed stays;
 *  - a cell the coders changed after its review: fetch, then "Keep the previous result";
 *  - the same desk in English and on a window 390 pixels wide (cards instead of the table).
 *
 * The third part is what works on many cells at once, on the same task:
 *  - with a filter on the list, the fetch still takes the whole queue (the keys are read without
 *    the filter);
 *  - taking every cell the coders agree on: the question says how many and with what reason, only
 *    those cells are written (not a cell a coder cleared, not a reviewed cell), and the server
 *    holds the reason;
 *  - the keys of the desk: the order of Tab, Alt and a coder's number, Alt+S with the focus
 *    landing on the first choice of the next cell, Esc with a reason typed asking first;
 *  - the freeze dialog: its counts and its warning, the version it writes, found on the server;
 *  - a lost answer of the freeze: nothing written means "could not be confirmed", a version that
 *    was written is found in the list; the same when more versions exist than one page of the
 *    list holds (a hundred and one versions of one name, made through the interface);
 *  - the same question and the freeze dialog in English, and the freeze dialog on the phone.
 * What the page hides stays hidden is looked at on both widths (no picker row at 1440, no list
 * column and a picker row at 390).
 *
 * The fourth part, first half: the keys of the whole queue come from the bare keys endpoint;
 * the taking reads the whole queue (two agreed cells of a report the coders differ on in a third
 * are taken); the search of the titles (a pause in the typing, one request, with the state,
 * nothing found, kept through a fetch, on a phone); the question and the freeze dialog in
 * Arabic (right to left) and in French with nothing left in Chinese, and the line of the keys
 * in Arabic at 1440 and on a phone.
 *
 * The fifth part: on the analysis page, saving the synthesis offers the frozen versions of the
 * task above the save button, a version that is not the newest of its name says so, the number
 * of the version chosen goes with the save, the preview of the saved run ends with the version
 * it cites and the server's preview names it too (the effects are made through the API; in
 * Chinese, in English with "None", in Arabic from right to left, and on a phone). Then the
 * shared mode of the coding worklist (the adjudicator, a record of its second page opening the
 * desk on that record, the button of the desk; a coder and a personal task). With the switch
 * off, the worklist offers its shared mode as before the desk, without the button.
 * REVIEWFLOW_CODING_REVIEW_ONLY runs a part of the checks by hand (the fifth part makes its own
 * frozen versions when the checks before it did not run). What the desk saw and what went wrong
 * while it dressed the panels of the analysis is noted from the page (window.RFCodingReview).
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
/* By hand, a part of the checks only: REVIEWFLOW_CODING_REVIEW_ONLY holds pieces of their names,
   separated by commas (the checks that come before them did not run: the fifth part makes its own
   frozen versions when there are none). A formal run leaves it unset. */
const ONLY = (process.env.REVIEWFLOW_CODING_REVIEW_ONLY || '').split(',').map(part => part.trim()).filter(Boolean);
const PASSWORD = crypto.randomBytes(18).toString('base64url');
/* The accounts carry the mark of this run, so a run against an instance that was used before
 * (by hand) does not trip over a name that is taken. */
const RUN = '-' + crypto.randomBytes(3).toString('hex');

if (!SERVER || !DATA) {
  console.error('REVIEWFLOW_CODING_REVIEW_URL and REVIEWFLOW_CODING_REVIEW_DATA (isolated server-mode instance) are missing');
  process.exit(2);
}
fs.mkdirSync(ARTIFACTS, { recursive: true });

const TITLES = ['Review desk report on ants', 'Review desk report on birches', 'Review desk report on clouds'];
const CJK = /[\u3400-\u9fff]/;
/* The desk itself; the question with two ways out and the freeze dialog carry the same class. */
const DESK = 'dialog.rf-coding-review:not(.rf-coding-review-ask):not(.rf-coding-review-freeze):not(.rf-coding-review-records)';
const ASK = 'dialog.rf-coding-review-ask';
const FREEZE = 'dialog.rf-coding-review-freeze';
const RECORDS = 'dialog.rf-coding-review-records';
const ACCESS = '/coding/review/access';
/* What the desk says while nothing is in it, in Chinese and in English, for what the server
 * answered to the first page of the desk. Before the first fetch of a page there are no coder
 * values in the shared store: to the one who may fetch the desk says that the fetch is missing. */
const SENTENCES = {
  zh: {
    noRecords: '暂无进入编码阶段的文献。',
    noCoders: '暂无可核对的编码值。请确认团队中有成员担任「编码员」，且已在编码页保存编码。',
    notFetched: '尚未获取编码。请点击「获取最新编码」。',
    saved: '已保存核对结果。',
    pickRequired: '请选择一位编码员的编码值，或手动修改。',
    rationaleRequired: '请填写理由。',
    staleInputs: '编码员在核对期间更新了编码值。当前单元格已刷新，请核对新值后再保存。',
    fetched: (updated, unchanged, skipped) => `编码获取完成。已更新 ${updated} 格，${unchanged} 格无变化，已跳过 ${skipped} 格。`,
    range: (from, to, total) => `第 ${from}–${to} 条，共 ${total} 条`,
    title: (title, field, at, of) => `核对：${title} · ${field} 第 ${at} / ${of} 格`,
    lastResult: value => `上次核对结果为 ${value}`,
    adoptReason: '编码员取值一致，直接采纳',
    adoptAsk: count => `将采纳 ${count} 个单元格中所有编码员一致的编码值，统一记录理由为“编码员取值一致，直接采纳”。已核对的单元格保持不变。`,
    adoptDone: count => `已采纳 ${count} 格。`,
    keys: '快捷键　Alt+J 下一格 · Alt+K 上一格 · Alt+1…9 采纳对应编码员的值 · Alt+M 手动修改 · Alt+S 保存并转到下一格',
    closeUnsaved: '理由尚未保存。关闭核对台后，未保存的理由将丢失。',
    freezeCounts: (records, fields, total, inside, outside) =>
      `共 ${records} 篇文献 × ${fields} 个字段 = ${total} 格。本版将纳入已有核对结果的 ${inside} 格，未核对的 ${outside} 格不计入本版。`,
    freezeStale: count => `其中 ${count} 格的编码值在核对后有变更，本版仍采用上次核对结果。`,
    freezeDone: (name, version) => `已冻结：${name} · 第 ${version} 版。`,
    freezeUncertain: '暂时无法确认冻结是否成功。冻结列表已刷新，如列表中已有新版本，请勿重复冻结。',
  },
  en: {
    noRecords: 'No reports have reached the coding stage yet.',
    noCoders: 'Nothing to review yet. The team needs a member with the coder role who has saved coding on the coding page.',
    notFetched: 'No coding fetched yet: press "Fetch latest coding".',
    saved: 'Review result saved.',
    range: (from, to, total) => `${from}–${to} of ${total}`,
    title: (title, field, at, of) => `Review: ${title} · ${field} Cell ${at} of ${of}`,
    lastResult: value => `Last result: ${value}`,
    adoptReason: 'All coders agree.',
    adoptAsk: count => `This will record ${count} cells where all coders match as reviewed, with the reason “All coders agree.” Cells already reviewed are left alone.`,
    adoptDone: count => `${count} cells accepted.`,
    keys: 'Keys: Alt+J next cell · Alt+K previous cell · Alt+1…9 use the value of that coder · Alt+M edit · Alt+S save and next',
    freezeCounts: (records, fields, total, inside, outside) =>
      `${records} records × ${fields} fields = ${total} cells: ${inside} reviewed cells go into this version; ${outside} unreviewed cells do not.`,
    freezeStale: count => `${count} of them were changed by coders after review; this version keeps the previous results.`,
    freezeDone: (name, version) => `Frozen: ${name} · version ${version}.`,
  },
};
/* Without any report in the queue the desk says that once: there is no coder value to wait for. */
const emptySentence = (cells, language) => [cells.total > 0 ? '' : SENTENCES[language].noRecords,
  ...(cells.total > 0 && cells.coders.length === 0 ? [SENTENCES[language].notFetched] : [])].filter(Boolean).join(' ');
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
  if (ONLY.length && !ONLY.some(part => name.includes(part))) return;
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
  /* Five registrations a minute are allowed for one address: the limit is waited out. */
  let made = { status: 0 };
  for (let attempt = 0; attempt < 4 && !(made.status >= 200 && made.status < 300); attempt += 1) {
    if (attempt) await sleep(62000);
    made = await http('/api/auth/register', { method: 'POST', body: { username, password: PASSWORD } });
  }
  assert.ok(made.status >= 200 && made.status < 300, `registering ${username}: ${made.status} ${made.text.slice(0, 200)}`);
  const me = await must('/api/auth/me', { token: made.data.token });
  return { username, token: made.data.token, userId: me.user_id };
}

/* A task with reports whose source is active, so they wait in the queues: three for the desk
 * without coding (``records`` not given), or as many as ``records.count`` for the pages of the
 * list, under their own keys and DOIs. */
async function newTask(token, label, records = null) {
  const titles = records ? Array.from({ length: records.count }, (_, index) => `Review ${records.label} report ${index + 1} on ${String.fromCharCode(65 + index % 26)}`)
    : TITLES;
  const ris = titles.map((title, index) => [
    'TY  - JOUR', `ID  - ${records ? records.prefix : 'DESK'}${index + 1}`, `TI  - ${title}`, 'AU  - Open, Author',
    `DO  - 10.9999/${records ? records.doi : 'coding-review'}.${index + 1}`, 'PY  - 2024', 'ER  - ', ''].join('\n')).join('\n');
  const file = (records ? records.label : 'review-desk') + '.ris';
  const task = await must('/api/tasks', { method: 'POST', token, body: { name: 'review-desk-' + label + '-' + hex(3) } });
  const base = `/api/tasks/${task.task_id}`;
  const form = new FormData();
  form.append('file', new Blob([ris], { type: 'text/plain' }), file);
  await must(base + '/import', { method: 'POST', token, body: form });
  const deadline = Date.now() + 30000;
  let articles = [];
  while (Date.now() < deadline) {
    articles = (await must(base + '/articles', { token })).articles || [];
    if (articles.length >= titles.length) break;
    await sleep(200);
  }
  assert.equal(articles.length, titles.length, 'the task must hold the synthetic reports');
  const settings = await must(base + '/workflow-settings', { token });
  const source = settings.sources.find(item => item.name === file);
  await must(base + `/sources/${source.id}`, { method: 'PUT', token, body: {
    name: source.name, active: true, source_type: 'database', expected_version: settings.version } });
  return { taskId: task.task_id, base, titles, keys: articles.map(article => article.zotero_key) };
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

/* A team task whose coding is under way, built through the API the way the team works: the
 * owner (an adjudicator) invites ``coders`` as coders and gives them the coder role; the owner
 * and every coder define the same fields in their own library; both coders include every report
 * at both stages (stage by stage: the second stage of a report opens when every member is
 * through with the first), which brings the reports into the coding queue; then they save
 * values. The first report is debated (the coders disagree on its design), the second has the
 * same value from both. Returns the keys of the reports, the numbers of the fields of each
 * account and the first page of the desk as the server answers it before anything was fetched. */
const CODED_DIMS = [
  { name: 'Study design', dtype: 'choice', options: ['RCT', 'Cohort', 'Case report'] },
  { name: 'Sample size', dtype: 'numeric', unit: 'people' },
  { name: 'Population', dtype: 'choice', options: ['Adults', 'Children'], multi_select: true },
];
const CODED_COUNT = 55;
async function codedTeam(owner, coders, { label, count = CODED_COUNT } = {}) {
  const task = await newTask(owner.token, label, { count, prefix: 'CELL', label: 'cell',
    doi: 'coding-review-cell' });
  await must(task.base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
  await must(task.base + '/team-progress', { token: owner.token });
  for (const coder of coders) {
    await must(task.base + '/collaboration/invite', { method: 'POST', token: owner.token, body: { username: coder.username, role: 'coder' } });
    await must(task.base + '/collaboration/business-role/' + coder.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
    await must('/api/tasks?include_archived=true', { token: coder.token });
    await must(task.base + '/team-progress', { token: coder.token });
  }
  const ids = {};
  for (const who of [owner, ...coders]) {
    ids[who.username] = {};
    for (const dim of CODED_DIMS) {
      const made = await must(task.base + '/coding/dimensions', { method: 'POST', token: who.token, body: dim });
      ids[who.username][dim.name] = made.id;
    }
  }
  /* A decision the server cannot take yet (the other member is not that far) is taken a moment
   * later: one more attempt. */
  /* The second stage of a report opens when every member is through with the first: wait out the
     moment between two decisions of the same report if the server is not that far yet. */
  const decide = async (coder, key, route) => {
    let result = await http(task.base + route, { method: 'POST', token: coder.token,
      body: { zotero_key: key, decision: 'include', reason: '', notes: '', tags: null } });
    if (result.status !== 200) {
      await sleep(600);
      result = await http(task.base + route, { method: 'POST', token: coder.token,
        body: { zotero_key: key, decision: 'include', reason: '', notes: '', tags: null } });
    }
    assert.equal(result.status, 200, `${route} ${coder.username} ${key}: ${result.text.slice(0, 200)}`);
  };
  for (const route of ['/decisions', '/stage2/decisions']) {
    for (const key of task.keys) for (const coder of coders) await decide(coder, key, route);
  }
  const saveValue = (coder, key, name, value) => must(task.base + '/coding/values', { method: 'POST', token: coder.token,
    body: { draft: false, dim_id: ids[coder.username][name], zotero_key: key, value } });
  const [first, second] = task.keys;
  for (const [index, coder] of coders.entries()) {
    await saveValue(coder, first, 'Study design', index === 0 ? 'RCT' : 'Cohort');
    await saveValue(coder, first, 'Sample size', '120');
    await saveValue(coder, first, 'Population', 'Adults|Children');
    await saveValue(coder, second, 'Study design', 'Cohort');
  }
  /* What the shared store holds for a report is brought there by the fetch only. */
  const fetchCells = (keys, token = owner.token) => must(task.base + '/coding/review/snapshot', { method: 'POST', token,
    headers: { 'X-Request-ID': crypto.randomUUID() }, body: { item_keys: keys } });
  return {...task, ids, saveValue, fetchCells,
    cells: await must(task.base + '/coding/review/cells?offset=0&limit=50', { token: owner.token })};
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
/* A wait for a response the next step is about to ask for. The wait is held by the step after it;
   when that step fails first (a page that did not come up in time), the wait is left on its own,
   and its giving up later must not bring the whole run down before the check can say what went
   wrong: the rejection is taken here, and the step that awaits the wait still gets it. */
function expecting(page, match, options) {
  const waiting = page.waitForResponse(match, options);
  waiting.catch(() => {});
  return waiting;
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
  /* Every request of the review routes with what went out: its way, its address, its body and
   * the request number the page gave it. */
  page.on('request', request => {
    const url = new URL(request.url());
    const route = url.pathname;
    if (route.includes('/coding/review/') || route.includes('/coding/consensus') || route.includes('/coding/freezes')) {
      let body = null;
      try { body = request.postDataJSON(); } catch { /* no body: a read */ }
      page.reviewRequests.push({ method: request.method(), path: route + url.search, body,
        requestId: request.headers()['x-request-id'] || null });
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
/* The coding page of the task. Returns the answer the server gave to the entry verdict — unless
   ``verdict`` is false: with the server's switch off the page asks nothing of the review routes,
   so there is no answer to wait for. */
async function codingPage(page, task, { verdict = true } = {}) {
  await pickTheTask(page, task);
  if (!verdict) {
    await nav(page, 'bench');
    await quiet(page);
    await page.waitForTimeout(400);
    return { status: null, verdict: null };
  }
  const answered = expecting(page, response => new URL(response.url()).pathname.endsWith(ACCESS), { timeout: 20000 });
  await nav(page, 'bench');
  const response = await answered;
  let verdictRead = null;
  try { verdictRead = await response.json(); } catch { /* not JSON: the status says enough */ }
  await quiet(page);
  /* The verdict is put on the button in the steps after the answer. */
  await page.waitForTimeout(400);
  return { status: response.status(), verdict: verdictRead };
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
/* What a status line says while its dialog is still reading from the server, in every language
   the gate looks at. */
const STILL_LOADING = /载入|Loading|Chargement|Загрузка|Cargando|読み込み|Carregando|Wird geladen|Učitavanje|불러오는|التحميل/;
/* Opens the desk and waits until its page was read: until then the status line says "Loading…"
   in whatever language the page is in. */
async function openDesk(page) {
  await quiet(page);
  /* The click first asks the server who may open (access), and the dialog opens only once that
     answer is back; the page of the desk is read right after the dialog opens. Wait for the
     answer of this click before the dialog, and for the page's answer after it. */
  const allowed = expecting(page, response => new URL(response.url()).pathname.endsWith(ACCESS), { timeout: 20000 });
  const answered = expecting(page, response => new URL(response.url()).pathname.endsWith('/coding/review/cells'), { timeout: 20000 });
  await page.locator('#rfCodingReviewEntry').click();
  await allowed;
  await page.locator(DESK + '[open]').waitFor({ state: 'visible', timeout: 12000 });
  await answered;
  /* The predicate runs inside the page: the still-loading pattern travels in as an argument. */
  await waitFor(page, ([selector, pattern]) => !(new RegExp(pattern)).test(document.querySelector(selector + ' p[role="status"]').textContent),
    'the desk has read its page', { arg: [DESK, STILL_LOADING.source] });
  await page.waitForTimeout(250);
  return page.evaluate(deskShown);
}
async function closeDesk(page) {
  await quiet(page);
  await page.locator(DESK + ' .rf-coding-review-head button').click();
  await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the desk is gone', { arg: DESK });
}

/* ---------- the desk with coding in it ---------- */
const AREA = DESK + ' .rf-coding-review-area';
const LIST = DESK + ' .rf-coding-review-list';
const statusText = page => page.locator(DESK + ' p[role="status"]').textContent();
/* Waits until the status line matches and returns it. */
const waitStatus = (page, source, label) => waitFor(page, ([selector, pattern]) => {
  const text = document.querySelector(selector + ' p[role="status"]').textContent;
  return new RegExp(pattern).test(text) ? text : null;
}, label, { arg: [DESK, source] });
const sentTo = (page, part) => page.reviewRequests.filter(request => request.path.includes(part));
const listCount = page => page.locator(LIST + ' > li').count();
const rangeText = page => page.locator(DESK + ' .rf-coding-review-list-pane .rf-coding-review-pager .hint').textContent();
const listRangeIs = (page, expected) => waitFor(page, ([selector, text]) =>
  document.querySelector(selector + ' .rf-coding-review-list-pane .rf-coding-review-pager .hint').textContent === text,
  'the range of the list reads ' + expected, { arg: [DESK, expected] });
const listHas = (page, count) => waitFor(page, ([selector, size]) =>
  document.querySelectorAll(selector + ' .rf-coding-review-list > li').length === size,
  'the list holds ' + count + ' records', { arg: [DESK, count] });
/* The table of the record on screen: the text of every cell of every row. */
const tableText = page => page.evaluate(selector => [...document.querySelectorAll(selector + ' .rf-coding-review-table tbody tr')]
  .map(row => [...row.children].map(cell => cell.textContent.trim())), DESK);
/* The row of a field of the record on screen. */
const rowOf = (page, name) => page.locator(DESK + ' .rf-coding-review-table tbody tr')
  .filter({ has: page.locator('td:first-child button', { hasText: name }) });
const rowStatus = async (page, name) => (await rowOf(page, name).locator('td').last().textContent()).trim();
const cellButton = (page, name) => rowOf(page, name).locator('td').first().locator('button');
const action = (page, text) => page.locator(AREA + ' button', { hasText: text });
/* The freeze dialog has read its counts: its status line is empty and the count is written.
   Returns what it counted. */
const freezeCounted = page => waitFor(page, selector => {
  const dialog = document.querySelector(selector);
  const parts = dialog.querySelectorAll('p');
  return parts[1].textContent !== '' && dialog.querySelector('p[role="status"]').textContent === '' ? parts[1].textContent : null;
}, 'the freeze dialog has counted', { arg: FREEZE });
/* Opens the freeze dialog from the desk and waits for its counts. */
async function openFreeze(page) {
  await quiet(page);
  await page.locator(DESK + ' #rf-coding-review-freeze').click();
  await page.locator(FREEZE + '[open]').waitFor({ state: 'visible', timeout: 12000 });
  return freezeCounted(page);
}
/* The question with two ways out is open and says ``text``; the focus is on the way out that
   changes nothing. */
async function questionIs(page, language, text) {
  await page.locator(ASK + '[open]').waitFor({ state: 'visible', timeout: 12000 });
  const shown = await page.locator(ASK + ' p').textContent();
  note('the question the desk asks', shown);
  assert.equal(shown, text);
  assert.equal(await page.evaluate(() => document.activeElement?.textContent), language === 'en' ? 'Cancel' : '取消',
    'the focus is on the way that changes nothing');
  assert.equal(await page.locator(ASK + ' .rf-coding-review-actions button').count(), 2);
}
const gone = (page, selector, label) => waitFor(page, part => !document.querySelector(part + '[open]'), label, { arg: selector });
const versions = (coded, token) => must(coded.base + '/coding/freezes?offset=0&limit=100', { token });

/* ---------- the frozen versions: the list, one version, two compared ---------- */

/* A moment as the desk writes it: month-day hour:minute of this computer. */
const clock = text => {
  const date = new Date(text);
  const two = number => String(number).padStart(2, '0');
  return `${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`;
};
/* What the dialog of the versions shows: its title, the status line, the text of the view on
   screen, its direction, what is left in Chinese, and what is left in Chinese outside the rows
   of its tables (the reasons and the names in the rows are the users' own words, written in the
   language of the day they were written). */
async function recordsShown(page) {
  return page.evaluate(selector => {
    const dialog = document.querySelector(selector);
    const view = [...dialog.querySelectorAll('.rf-coding-review-records-view')].find(node => !node.hidden);
    const chineseOf = text => (text.match(new RegExp('[\\u3400-\\u9fff]', 'g')) || []).join('');
    let spoken = '';
    if (view) {
      const walker = document.createTreeWalker(view, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (node.parentElement.closest('tbody, select, option')) continue;
        spoken += chineseOf(node.textContent);
      }
    }
    return { title: dialog.querySelector('h3').textContent, status: dialog.querySelector('p[role="status"]').textContent,
      text: view ? view.textContent : '', direction: getComputedStyle(dialog).direction,
      chinese: chineseOf(dialog.textContent), spoken };
  }, RECORDS);
}
/* The cells of every row of the list, group by group; the first row of a group starts with the name. */
const listRows = page => page.evaluate(selector => [...document.querySelectorAll(selector + ' .rf-coding-review-versions tbody')]
  .map(group => [...group.querySelectorAll('tr')].map(row => [...row.querySelectorAll('td')].map(cell => cell.textContent.trim()))), RECORDS);
/* The cells of every row (the head first) of a table of the dialog. */
const tableTexts = (page, table) => page.evaluate(([selector, part]) => [...document.querySelectorAll(selector + ' ' + part + ' tr')]
  .map(row => [...row.querySelectorAll('th,td')].map(cell => cell.textContent.trim())), [RECORDS, table]);
/* Opens the dialog of the versions from the desk and waits for its rows. */
async function openRecords(page, rows = 4) {
  await quiet(page);
  await page.locator(DESK + ' #rf-coding-review-records').click();
  await page.locator(RECORDS + '[open]').waitFor({ state: 'visible', timeout: 12000 });
  await waitFor(page, ([selector, count]) => document.querySelectorAll(selector + ' .rf-coding-review-versions tbody tr').length === count,
    'the versions are listed', { arg: [RECORDS, rows] });
}
/* Opens from the list the version whose button reads ``text`` and waits for its cells. */
async function openVersion(page, group, text) {
  await page.locator(RECORDS + ' .rf-coding-review-versions tbody').nth(group).locator('button', { hasText: text }).first().click();
  await waitFor(page, selector => document.querySelector(selector + ' h3').textContent !== '冻结记录'
    && document.querySelector(selector + ' h3').textContent !== 'Frozen versions'
    && document.querySelector(selector + ' h3').textContent !== 'سجلات التجميد'
    && document.querySelectorAll(selector + ' .rf-coding-review-version tbody tr').length > 0, 'the version is on screen', { arg: RECORDS });
}
const versionStated = (page, start) => waitFor(page, ([selector, words]) => (document.querySelector(selector + ' .rf-coding-review-records-view:not([hidden]) > p.hint')?.textContent || '').startsWith(words),
  'the version asked for is on screen', { arg: [RECORDS, start] });
const compareShown = (page, words) => waitFor(page, ([selector, part]) => (document.querySelector(selector + ' .rf-coding-review-records-view:not([hidden]) > p:not(.hint)')?.textContent || '').includes(part),
  'the comparison is on screen', { arg: [RECORDS, words] });
const noteShown = page => waitFor(page, selector => (document.querySelector(selector + ' p[role="note"]:not([hidden])')?.textContent || '').length > 0,
  'the note of the comparison is on screen', { arg: RECORDS });
async function closeRecords(page) {
  await page.locator(RECORDS + ' .rf-coding-review-head button').click();
  await gone(page, RECORDS, 'the dialog of the versions is closed');
}

/* ---------- the fifth part: citing a frozen version when a synthesis is saved; the shared mode of the coding worklist ---------- */

const PANEL = 'dialog.analysis-r-dialog';
const CITE = PANEL + ' .rf-coding-review-cite';
/* The class of the worklist's dialog is one many dialogs share: its label names it. */
const WORKLIST = 'dialog[aria-labelledby="rf-coding-worklist-title"]';
/* What the choice of the version says, and what the button of the desk and the shared mode of the
   worklist are called. */
const CITED_WORDS = {
  zh: { none: '不引用', cited: '引用的编码冻结版本', hint: '本次分析仅将冻结版本记录为编码已定稿的凭证，计算结果不受影响。',
    newer: number => `该名称下已有更新版本（第 ${number} 版）。`,
    option: (name, version, when) => `${name} · 第 ${version} 版 · ${when}`,
    openDesk: '打开核对台', shared: '团队编码核对（需权限）' },
  en: { none: 'None', cited: 'Coding freeze cited',
    newer: number => `A newer version ${number} exists for this name.`,
    option: (name, version, when) => `${name} · version ${version} · ${when}`,
    openDesk: 'Open the coding review desk', shared: 'Team coding review (authorized)' },
  ar: { none: 'بدون', cited: 'تجميد الترميز المستند إليه', newer: number => `يوجد إصدار أحدث ${number} لهذا الاسم.`,
    option: (name, version, when) => `${name} · الإصدار ${version} · ${when}`, openDesk: 'افتح مكتب مراجعة الترميز' },
};
/* The versions as the choice offers them, from what the server lists: "none", then the names by
   the moment of the version frozen last in each, the newest version of a name first. Also the one
   chosen to begin with (the newest version of a name, the one frozen last of them), the version
   frozen last among those that are not the newest of their name, and the newest one of its name. */
function offerOf(freezes, language) {
  const words = CITED_WORDS[language];
  const newer = (one, other) => String(one.created_at) < String(other.created_at) ? 1 : String(one.created_at) > String(other.created_at) ? -1 : 0;
  const groups = [...new Set(freezes.map(row => String(row.name ?? '')))].map(name => {
    const versions = freezes.filter(row => String(row.name ?? '') === name).sort((one, other) => (Number(other.version) || 0) - (Number(one.version) || 0));
    return { name, versions, latest: versions[0], last: versions.slice().sort(newer)[0] };
  }).sort((one, other) => newer(one.last, other.last));
  const options = ['=' + words.none];
  for (const group of groups) {
    for (const row of group.versions) options.push(String(row.id) + '=' + words.option(group.name, row.version, clock(row.created_at)));
  }
  const chosen = groups.map(group => group.latest).sort(newer)[0] || null;
  const superseded = groups.flatMap(group => group.versions.slice(1)).sort(newer)[0] || null;
  return { options, chosen: chosen ? String(chosen.id) : '', superseded,
    latestOfSuperseded: superseded ? groups.find(group => group.versions.includes(superseded)).latest : null };
}
/* Freezes a version through the API alone: the adjudicator takes the value of the first coder for
   a cell of the first record and freezes that result under ``name``. */
async function freezeThroughApi(coded, token, name) {
  const key = coded.keys[0];
  await coded.fetchCells([key]);
  const cells = await must(coded.base + '/coding/review/cells?offset=0&limit=50', { token });
  const field = cells.items.find(item => item.item_key === key).fields.find(one => one.raters.length > 0);
  assert.ok(field, 'the first record has a cell with the values of the coders');
  const made = await http(coded.base + '/coding/consensus', { method: 'POST', token, body: { item_key: key, field_key: String(field.field_key),
    value: field.raters[0].value, source: { page: 'coding_review' }, rationale: 'The first coder read it right',
    rater_record_ids: field.raters.map(rater => rater.record_id) } });
  assert.ok(made.status >= 200 && made.status < 300, 'the review result through the API: ' + made.text.slice(0, 300));
  return must(coded.base + '/coding/freezes', { method: 'POST', token, body: { name, consensus_ids: [made.data.id] } });
}
/* Two studies with one effect each, made through the API as the owner (once): the synthesis on
   the analysis page is run for them (comparison C, outcome O, time point T, mean difference). */
async function analysisEffects(coded, token) {
  const made = [['GATE-S1', 'Study one', 0, 1.0], ['GATE-S2', 'Study two', 1, 1.5]];
  const studies = (await must(coded.base + '/analysis/studies', { token })).studies;
  for (const [id, label, at] of made) {
    if (!studies.some(study => study.id === id)) {
      await must(coded.base + '/analysis/studies', { method: 'POST', token, body: { id, label, reports: [coded.keys[at]] } });
    }
  }
  const effects = (await must(coded.base + '/analysis/effects', { token })).effects;
  for (const [id, , at, estimate] of made) {
    if (effects.some(effect => effect.study_id === id && effect.comparison === 'C')) continue;
    await must(coded.base + '/analysis/effects', { method: 'POST', token, body: { study_id: id, comparison: 'C', outcome: 'O', timepoint: 'T',
      measure: 'MD', estimate, se: 0.2, source_key: coded.keys[at], effect_direction: 'first_vs_second' } });
  }
}
/* The analysis page of the task with a synthesis run for the effects made through the API: the
   view of the synthesis is chosen, the scope is written, the measure, the model and the interval
   are chosen, and the synthesis runs. What the page says when it did not is the error. */
async function synthesisOn(page, task) {
  /* Use the same settled scope as the complex models. Task initialisation can
     still clear the fields after the analysis page first becomes visible. */
  await scopeOn(page, task);
  await page.locator('#anSynthesize').waitFor({ state: 'visible', timeout: 8000 });
  /* The model and the interval are chosen in the editor of the model settings and applied from
     there, the way the page works. */
  await page.locator('#anEditModel').click();
  await page.locator('#anApplyModel').waitFor({ state: 'visible', timeout: 12000 });
  await page.locator('#anDraftModel').selectOption('fixed');
  await page.locator('#anDraftCiMethod').selectOption('normal');
  await page.locator('#anApplyModel').click();
  await waitFor(page, () => document.getElementById('anModel').value === 'fixed' && document.getElementById('anCiMethod').value === 'normal',
    'the model and the interval are applied');
  await quiet(page);
  assert.deepEqual(await page.evaluate(() => [S.task?.task_id, ...['anComparison', 'anOutcome', 'anTimepoint',
    'anMeasure', 'anModel', 'anCiMethod'].map(anValue)]), [task.taskId, 'C', 'O', 'T', 'MD', 'fixed', 'normal'],
    'the current task and all six fields match before the single synthesis request');
  /* What the server answered to the synthesis, and what the page says if it did not run. */
  let answered = null;
  const onResponse = response => {
    const url = new URL(response.url());
    if (!url.pathname.endsWith('/analysis/synthesis')) return;
    answered = response.status();
    note('the scope actually sent for the synthesis', { status: answered, query: Object.fromEntries(url.searchParams) });
  };
  page.on('response', onResponse);
  await page.locator('#anSynthesize').click();
  let ran = null;
  try {
    ran = await waitFor(page, () => {
      if (!document.getElementById('anSynthesisOverview').hidden) return 'ran';
      const text = document.getElementById('anSynthesisResult').textContent;
      return /请先选择|未完成|失败|错误|Error|error|failed|choose|cannot|invalid|not found|No /i.test(text) && !/已等待/.test(text) ? 'the page says: ' + text.slice(0, 400) : null;
    }, 'the synthesis ran on the analysis page', { timeout: 40000 });
  } catch (error) {
    ran = 'the page says nothing of it within the time: ' + error.message;
  }
  page.off('response', onResponse);
  if (ran !== 'ran') {
    const seen = await page.evaluate(() => ({ result: document.getElementById('anSynthesisResult').textContent.slice(0, 300),
      effects: anEffects.map(row => [row.study_id, row.comparison, row.outcome, row.timepoint, row.measure]),
      toasts: [...document.querySelectorAll('#toasts .toast')].map(node => node.textContent) }));
    throw new Error('the synthesis did not run on the analysis page: ' + ran + '; the server answered ' + answered + '; ' + JSON.stringify(seen));
  }
  await waitFor(page, () => document.getElementById('anReproduction').disabled === false, 'the panel of the saved run can be opened');
  /* Whatever the page still had to say after the synthesis is said by now. */
  await quiet(page);
  await page.waitForTimeout(800);
}
/* What the desk saw and what went wrong while it dressed the panels of the analysis; whether the
   saving of a synthesis and the request helper of the page pass through the desk (the gate notes
   it: nothing is swallowed). */
const deskSeen = page => page.evaluate(() => ({ looks: window.RFCodingReview.looks(), faults: window.RFCodingReview.faults(),
  synthesisPassesThrough: String(window.anRunSynthesis).includes('chosenCitation'),
  requestHelperPassesThrough: String(window.api).includes('provenance') }));
/* Waits until the desk has looked at the preview of ``run`` on screen: it says what the run cites
   (and the row is there), or that it cites nothing, or that something went wrong. */
const deskSettled = (page, run) => waitFor(page, id => {
  const faults = window.RFCodingReview.faults();
  return faults.length ? 'fault: ' + faults.join(' | ') : (window.RFCodingReview.looks().find(line => line.includes(id)) || null);
}, 'the desk has looked at the preview of the saved run', { arg: run, timeout: 60000 });
/* Opens the panel that saves the synthesis and waits until its save button is free (the choice of
   the frozen version is there by then, or there is none). The page can still be settling after a
   synthesis — in the first check of a run a late word from the page closed the panel a moment
   after it opened — so the panel is looked at again a moment later, and opened again when it went. */
const saveReady = page => waitFor(page, selector => {
  const save = document.querySelector(selector + ' .analysis-r-content > button.b-go');
  return !!save && !save.disabled;
}, 'the save button of the panel is ready', { arg: PANEL });
async function openSavePanel(page) {
  for (let attempt = 0; attempt < 3; attempt++) {
    await quiet(page);
    /* Opening the panel asks the server who may cite a frozen version here (access): wait for
       the answer of this click before the panel and its choice are looked at. */
    const allowed = expecting(page, response => new URL(response.url()).pathname.endsWith(ACCESS), { timeout: 20000 });
    await page.locator('#anReproduction').click();
    await page.locator(PANEL + '[open]').waitFor({ state: 'visible', timeout: 12000 });
    await allowed;
    await saveReady(page);
    await page.waitForTimeout(700);
    if (await page.locator(PANEL + '[open]').count() === 1) {
      await saveReady(page);
      if (attempt) note('the panel that saves the synthesis closed by itself before it was opened again', { times: attempt });
      return;
    }
  }
  throw new Error('the panel that saves the synthesis closed three times by itself');
}
/* What the choice of the frozen version shows in the panel. */
function citeShown() {
  const dialog = document.querySelector('dialog.analysis-r-dialog');
  const block = dialog.querySelector('.rf-coding-review-cite');
  if (!block) return { exists: false, content: dialog.querySelector('.analysis-r-content').textContent.slice(0, 400) };
  const select = block.querySelector('select');
  const note = block.querySelector('p[role="note"]');
  const rect = node => { const box = node.getBoundingClientRect(); return { left: Math.round(box.left), top: Math.round(box.top), width: Math.round(box.width), height: Math.round(box.height) }; };
  return { exists: true, title: block.querySelector('label span').textContent, hint: block.querySelector('p:not([role])').textContent,
    options: [...select.options].map(option => option.value + '=' + option.textContent), chosen: select.value,
    note: note.textContent, noteHidden: note.hidden, direction: getComputedStyle(dialog).direction,
    select: rect(select), noteRect: rect(note), block: rect(block), viewport: { width: innerWidth, height: innerHeight },
    chinese: (block.textContent.match(new RegExp('[\\u3400-\\u9fff]', 'g')) || []).join('') };
}
/* Saves the synthesis from the panel with the version chosen now. Returns the status, what went
   to the server, the number of the run and the facts its preview shows; what the panel says
   when the save did not go is the error. */
async function saveFromPanel(page) {
  const saved = expecting(page, response => response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/analysis/runs'), { timeout: 30000 });
  await page.locator(PANEL + ' .analysis-r-content > button.b-go').click();
  const response = await saved;
  let answer = null;
  try { answer = await response.json(); } catch { /* not JSON */ }
  let body = null;
  try { body = response.request().postDataJSON(); } catch { /* no body */ }
  const shown = await waitFor(page, selector => {
    const content = document.querySelector(selector + ' .analysis-r-content');
    if (content.querySelector('dl.analysis-r-facts')) return 'preview';
    const alert = content.querySelector('p[role="alert"]');
    return alert ? 'the panel says: ' + alert.textContent : null;
  }, 'the preview of the saved run is on screen', { arg: PANEL, timeout: 60000 });
  if (shown !== 'preview') throw new Error('the save from the panel: ' + shown + ' (status ' + response.status() + ')');
  /* The desk says what it saw for this run before the facts are read: the row is there by then,
     or the run cites nothing, or something went wrong. */
  const settled = await deskSettled(page, answer?.run_id);
  note('what the desk says about the saved run', settled);
  assert.doesNotMatch(settled, /^fault:/, 'nothing went wrong while the preview was dressed');
  const facts = await page.evaluate(selector => [...document.querySelector(selector + ' dl.analysis-r-facts').children]
    .map(node => [node.localName, node.textContent, node.getAttribute('translate')]), PANEL);
  return { status: response.status(), body, runId: answer?.run_id, facts,
    /* What the desk saw and what went wrong while it dressed the panel: kept by the desk for the page to read. */
    looks: await page.evaluate(() => window.RFCodingReview.looks()), faults: await page.evaluate(() => window.RFCodingReview.faults()) };
}
/* What the coding worklist shows: its mode, its modes, the button of the desk, its status line,
   the titles of its rows, and its direction. */
function worklistShown() {
  const dialog = document.querySelector('dialog[aria-labelledby="rf-coding-worklist-title"]');
  const select = dialog.querySelector('select');
  const button = dialog.querySelector('#rf-coding-review-open');
  const rect = node => { const box = node.getBoundingClientRect(); return { left: Math.round(box.left), top: Math.round(box.top), width: Math.round(box.width), height: Math.round(box.height) }; };
  return { open: dialog.open, mode: select.value, options: [...select.options].map(option => option.value + '=' + option.textContent),
    button: button ? { text: button.textContent, hidden: button.hidden, visible: !!(button.offsetWidth || button.offsetHeight), rect: rect(button) } : null,
    status: dialog.querySelector('p[role="status"]').textContent,
    rows: [...dialog.querySelectorAll('ul > li > button')].map(node => node.textContent),
    direction: getComputedStyle(dialog).direction };
}
async function openWorklist(page) {
  await quiet(page);
  await page.locator('#rfCodingWorklist').click();
  await page.locator(WORKLIST + '[open]').waitFor({ state: 'visible', timeout: 12000 });
  /* The rows are read from the server after the dialog opens: wait until the status line no
     longer says that it is loading (in Chinese, in English, in whatever language the page is
     in), so that a snapshot taken now shows the list and not the loading word. The predicate
     runs inside the page: the still-loading pattern travels in as an argument. */
  await waitFor(page, ([selector, pattern]) => !(new RegExp(pattern)).test(document.querySelector(selector + ' p[role="status"]').textContent),
    'the worklist has read its rows', { arg: [WORKLIST, STILL_LOADING.source] });
}
const worklistListed = page => waitFor(page, selector => document.querySelectorAll(selector + ' ul > li').length > 0, 'the worklist lists records', { arg: WORKLIST });
/* The coding page of the task has asked and got the entry verdict. */
const benchOf = async (browser, task, token, options) => {
  const opened = await open(browser, token, options);
  await codingPage(opened, task);
  return opened;
};

/* ---------- the sixth part: the two models that take effects with a design; the role of the reviewer taken away ---------- */
/* The cards of the two models on the analysis page, by the name of the model the panel saves. */
const MODEL_VIEW = { 'dependent-gls': 'dependent-effects', 'multilevel-reml': 'multilevel' };
/* The save button of the panel of one of the two models: the last row of its form. */
const saveOfModel = PANEL + ' fieldset.analysis-run-form div.row > button.b-go';
const panelStatus = page => page.locator(PANEL + ' .analysis-run-status').textContent();
/* Effects with a design, as the two models need them, made through the API as ``who``: the two
   effects of the synthesis (two studies, one outcome each) and four more (a second outcome for each
   of them, and a third study with both), every effect of a study in the cluster of its study. The
   effects are returned as the panel of the two models reads them. */
async function designedEffects(coded, who) {
  const token = who.token;
  await analysisEffects(coded, token);
  const studies = (await must(coded.base + '/analysis/studies', { token })).studies;
  if (!studies.some(study => study.id === 'GATE-S3')) {
    await must(coded.base + '/analysis/studies', { method: 'POST', token, body: { id: 'GATE-S3', label: 'Study three', reports: [coded.keys[2]] } });
  }
  const effects = (await must(coded.base + '/analysis/effects', { token })).effects;
  for (const [id, at, estimate] of [['GATE-S1', 0, 1.0], ['GATE-S2', 1, 1.5], ['GATE-S3', 2, 2.0]]) {
    for (const [outcome, bump] of [['O', 0], ['O2', 0.1]]) {
      if (effects.some(effect => effect.study_id === id && effect.outcome === outcome)) continue;
      await must(coded.base + '/analysis/effects', { method: 'POST', token, body: { study_id: id, comparison: 'C', outcome, timepoint: 'T',
        measure: 'MD', estimate: estimate + bump, se: 0.2, source_key: coded.keys[at], effect_direction: 'first_vs_second' } });
    }
  }
  const inputs = coded.base + '/analysis/complex-run-inputs?comparison=C&measure=MD';
  for (const row of (await must(inputs, { token })).effects) {
    if (row.design) continue;
    await must(coded.base + '/analysis/effects/' + row.result_id + '/design', { method: 'PUT', token, body: { cluster_id: row.study_id,
      sample_id: row.study_id, structure_note: 'One sample for the outcomes of a study', expected_revision: 0 } });
  }
  return (await must(inputs, { token })).effects;
}
/* Whether the form of the model is shown and its save button is free: by then the choice of the
   frozen version is there, or there is none. */
const modelReady = page => waitFor(page, selector => {
  const save = document.querySelector(selector);
  return !!save && !save.disabled && !save.closest('fieldset').hidden;
}, 'the form of the model is shown and its save button is free', { arg: saveOfModel });
/* The analysis page of the task with its scope chosen (comparison C, outcome O, time point T,
   measure MD) and the view of the pooled effect shown. No synthesis is run, and the settings of
   the model are not touched: a member may not change them. */
/* What the analysis page is like at this moment: whether it is shown and can be used, what its
   measure box is like, and what stands open over it. Told when the page did not get ready. */
function analysisState() {
  const section = document.querySelector('.page[data-p="analysis"]');
  const measure = document.getElementById('anMeasure');
  return { task: S.task?.task_id, shown: !!section?.classList.contains('on'), inert: !!section?.inert,
    appInert: !!document.getElementById('appMain')?.inert,
    measure: measure ? { disabled: measure.disabled, options: measure.options.length } : null,
    dialogs: [...document.querySelectorAll('dialog[open]')].map(node => String(node.getAttribute('aria-labelledby') || node.className || '').slice(0, 60)),
    toasts: [...document.querySelectorAll('#toasts .toast')].map(node => node.textContent.slice(0, 120)) };
}
async function scopeOn(page, coded) {
  await pickTheTask(page, coded);
  await nav(page, 'analysis');
  /* The page can be a long time coming when the machine is busy: it is waited for twice as long,
     and what it is like is told when it did not get ready. */
  let ready = false;
  for (let attempt = 0; attempt < 2 && !ready; attempt += 1) {
    if (attempt) {
      note('the analysis page was not ready the first time', await page.evaluate(analysisState));
      await nav(page, 'analysis');
    }
    ready = await waitFor(page, () => {
      const section = document.querySelector('.page[data-p="analysis"]');
      const measure = document.getElementById('anMeasure');
      return !!(section && section.classList.contains('on') && !section.inert && measure && !measure.disabled);
    }, 'the analysis page has loaded and knows its measures', { timeout: 45000 }).catch(() => false);
  }
  if (!ready) {
    note('the analysis page did not get ready', await page.evaluate(analysisState));
    throw new Error('the analysis page did not get ready: ' + JSON.stringify(await page.evaluate(analysisState)));
  }
  await page.evaluate(() => window.RFWorkspaceShell.navigate({ page: 'analysis', group: 'synthesis', tool: 'pooled-effect' }));
  await page.locator('#anComparison').waitFor({ state: 'visible', timeout: 12000 });
  /* The page empties its boxes again when the word that the task changed reaches it, which can be
     a moment after the page is shown: the scope is written once the page has gone quiet, and
     again when the page had emptied a box on the way. */
  for (let attempt = 0; attempt < 6; attempt += 1) {
    await page.waitForLoadState('networkidle', { timeout: 15000 }).catch(() => {});
    await pageScope(page);
    await quiet(page);
    await page.waitForTimeout(1000);
    /* The scope is the page's own when it stayed. */
    const actual = await page.evaluate(() => [S.task?.task_id, ...['anComparison', 'anOutcome', 'anTimepoint', 'anMeasure'].map(anValue)]);
    assert.equal(actual[0], coded.taskId, 'the scope belongs to the intended task');
    if (actual[1] === 'C' && actual[2] === 'O' && actual[3] === 'T' && actual[4] === 'MD') return;
    note('the scope changed before the model was chosen', { attempt, actual });
  }
  throw new Error('the scope did not stay on the analysis page: ' + JSON.stringify(await page.evaluate(() => [anValue('anComparison'), anValue('anOutcome'), anValue('anTimepoint'), anValue('anMeasure')])));
}
/* Writes the scope into the boxes of the synthesis page, the way the page takes it. */
async function pageScope(page) {
  for (const [id, value] of [['anComparison', 'C'], ['anOutcome', 'O'], ['anTimepoint', 'T']]) {
    await page.locator('#' + id).fill(value);
    await page.locator('#' + id).dispatchEvent('change');
  }
  await page.locator('#anMeasure').selectOption('MD');
}
/* The panel of one of the two models, open on the analysis page of the task: the scope is chosen
   on the synthesis page, the card of the model is shown, its button is pressed, and the panel is
   waited for until its effects are read. The panel takes the scope from the boxes of the page and
   asks nothing while a box is empty: the scope is looked at again once the card is shown, and
   written once more when the page had emptied a box on the way. */
async function complexPanelOn(page, coded, model) {
  await scopeOn(page, coded);
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await page.evaluate(tool => window.RFWorkspaceShell.navigate({ page: 'analysis', group: 'synthesis', tool }), MODEL_VIEW[model]);
    /* The card of the multilevel model is a closed details until its summary is pressed. */
    if (model === 'multilevel-reml' && !(await page.locator('#anMultilevelPanel').evaluate(node => node.open))) await page.locator('#anMultilevelPanel > summary').click();
    if (!(await page.evaluate(() => anValue('anComparison') && anValue('anMeasure')))) {
      await page.evaluate(() => window.RFWorkspaceShell.navigate({ page: 'analysis', group: 'synthesis', tool: 'pooled-effect' }));
      await page.locator('#anComparison').waitFor({ state: 'visible', timeout: 12000 });
      await scopeOn(page, coded);
      continue;
    }
    const read = expecting(page, response => new URL(response.url()).pathname.endsWith('/analysis/complex-run-inputs'), { timeout: 20000 });
    await page.locator('[data-analysis-complex-run="' + model + '"]').click();
    await page.locator(PANEL + '[open]').waitFor({ state: 'visible', timeout: 12000 });
    await read;
    try {
      await modelReady(page);
    } catch (error) {
      /* What the panel and the desk say, to tell a panel without effects from a choice on its way. */
      note('the panel of the model that did not get ready', await page.evaluate(() => {
        const panel = document.querySelector('dialog.analysis-r-dialog');
        const save = panel.querySelector('fieldset.analysis-run-form div.row > button.b-go');
        return { text: panel.textContent.slice(0, 600), hidden: panel.querySelector('fieldset').hidden, disabled: save.disabled,
          looks: window.RFCodingReview.looks(), faults: window.RFCodingReview.faults() };
      }));
      throw error;
    }
    await page.waitForTimeout(700);
    return;
  }
  throw new Error('the scope of the analysis page did not reach the panel of the model');
}
/* Closes the panel of the analysis that is open. */
async function closePanel(page) {
  await page.keyboard.press('Escape');
  await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the panel is closed', { arg: PANEL });
}
/* The versions of the task as ``who`` lists them, with at least a name that has two: by hand,
   without the checks before, two versions are made through the API as that account. */
async function versionsOf(coded, who) {
  let listed = await versions(coded, who.token);
  if (!listed.freezes.some(row => listed.freezes.some(other => other !== row && other.name === row.name))) {
    await freezeThroughApi(coded, who.token, 'Gate pass');
    await freezeThroughApi(coded, who.token, 'Gate pass');
    listed = await versions(coded, who.token);
  }
  return listed;
}
/* Saves from the panel of one of the two models: every effect that has a version is ticked, the
   construct is said to be confirmed and the covariance is set to independent; then the save button
   is pressed. Returns the status, what went to the server, the number of the run (when there is
   one), what the panel says once it has answered, and what the desk saw and what went wrong there. */
async function saveFromModel(page, model) {
  const boxes = page.locator(PANEL + ' .analysis-run-effects input[type="checkbox"]:not([disabled])');
  for (let at = 0, count = await boxes.count(); at < count; at += 1) {
    if (!(await boxes.nth(at).isChecked())) await boxes.nth(at).check();
  }
  const confirmed = page.locator(PANEL + ' fieldset.analysis-run-form > label > input[type="checkbox"]');
  if (!(await confirmed.isChecked())) await confirmed.check();
  await page.locator(PANEL + ' fieldset.analysis-run-form > label > select').selectOption('independent');
  await modelReady(page);
  const posted = expecting(page, response => response.request().method() === 'POST'
    && new URL(response.url()).pathname.endsWith('/analysis/' + model + '/runs'), { timeout: 90000 });
  await page.locator(saveOfModel).click();
  const response = await posted;
  let answer = null;
  try { answer = await response.json(); } catch { /* not JSON */ }
  let body = null;
  try { body = response.request().postDataJSON(); } catch { /* no body */ }
  /* The page has had its answer and has said what came of it in the status line of the panel. */
  await quiet(page);
  await page.waitForTimeout(500);
  return { status: response.status(), body, runId: answer?.run_id, said: await panelStatus(page),
    looks: await page.evaluate(() => window.RFCodingReview.looks()), faults: await page.evaluate(() => window.RFCodingReview.faults()) };
}
/* What the panel of a model places around its save button: the class of what stands right above
   the row of the button, whether that row is the last of the form, and where the one ends and the
   other begins. */
function aboveTheSave() {
  const save = document.querySelector('dialog.analysis-r-dialog fieldset.analysis-run-form div.row > button.b-go');
  const row = save.parentElement;
  const above = row.previousElementSibling;
  return { aboveClass: above.className, last: save.closest('fieldset').lastElementChild === row,
    aboveBottom: Math.round(above.getBoundingClientRect().bottom), rowTop: Math.round(row.getBoundingClientRect().top) };
}

/* ---------- the instance with the switch off ---------- */
async function offRun(browser) {
  const owner = await account('review-off-owner' + RUN);
  const member = await account('review-off-coder' + RUN);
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

    await check('the server with the switch off: the coding worklist offers its shared mode as before the desk, without the button of the desk, and the desk is not opened from it', async () => {
      const page = await open(browser, owner.token);
      pages.push(page);
      const { verdict } = await codingPage(page, team, { verdict: false });
      note('the coding page with the switch off', { entryVerdict: verdict, asked: page.reviewRequests.length });
      await openWorklist(page);
      let shown = await page.evaluate(worklistShown);
      note('the coding worklist with the switch off, in the coding mode', shown);
      assert.deepEqual(shown.options, ['coding=数据提取与编码', 'appraisal=文献评价', 'shared=' + CITED_WORDS.zh.shared],
        'the shared mode is offered as before the desk existed');
      assert.equal(await page.locator(WORKLIST + ' #rf-coding-review-open').isHidden(), true, 'no button of the desk in the coding mode');
      await page.locator(WORKLIST + ' select').first().selectOption('shared');
      shown = await page.evaluate(worklistShown);
      note('the coding worklist with the switch off, in the shared mode', shown);
      assert.equal(shown.mode, 'shared');
      assert.equal(await page.locator(WORKLIST + ' #rf-coding-review-open').isHidden(), true, 'no button of the desk while the switch is off');
      assert.equal(await page.evaluate(key => window.RFCodingReview.openAt(key), team.keys[0]), false, 'the desk is not opened from a record');
      assert.equal(await deskOpen(page), false);
      assert.equal(await page.locator(WORKLIST + '[open]').count(), 1, 'the worklist stays open');
      await shot(page, 'coding-review-11-switch-off-worklist');
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });
  } finally {
    for (const opened of pages) await opened.context().close().catch(() => {});
  }
}

/* ---------- the instance with the switch on ---------- */
async function onRun(browser) {
  const owner = await account('review-owner' + RUN);
  const member = await account('review-coder' + RUN);
  const plain = await account('review-plain-owner' + RUN);
  const second = await account('review-coder-two' + RUN);
  const team = await teamTask(owner, member, { label: 'team' });
  const owned = await teamTask(plain, member, { label: 'owned', adjudicator: false });
  const personal = await newTask(owner.token, 'personal');
  /* A team task whose coding is under way, built through the API alone. */
  const coders = [member, second];
  const coded = await codedTeam(owner, coders, { label: 'coded' });
  note('the team task with coding, as the server answers it before anything was fetched', {
    total: coded.cells.total, coders: coded.cells.coders.length, items: coded.cells.items.length,
    first: coded.cells.items[0].fields.map(field => [field.name, field.status]) });
  let order = [];       /* the coders as the desk lists them */
  let firstRecords = [];  /* the numbers of the coder records of the debated cell */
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

  /* Finished pages still receive task events. Close their contexts between independent
   * groups, before the next role change or the batch of writes. Keep the page error
   * arrays for the final assertion, including errors from the earliest groups. */
  async function closeFinishedPages() {
    for (const context of browser.contexts()) await context.close();
  }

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
      /* Enter on the focused button asks the server who may open (access) and the dialog opens
         once that answer is back: wait for the answer of this press before the dialog. */
      const allowed = expecting(page, response => new URL(response.url()).pathname.endsWith(ACCESS), { timeout: 20000 });
      await page.keyboard.press('Enter');
      await page.waitForTimeout(800);
      note('Enter on the focused entry button', await page.evaluate(() => ({
        clicks: window.__entryClicks, focused: document.activeElement?.id,
        open: !!document.querySelector('dialog.rf-coding-review[open]')})));
      await allowed;
      await page.locator(DESK + '[open]').waitFor({ state: 'visible', timeout: 12000 });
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
      /* What the page hides stays hidden, on the width where it is hidden: no picker row without
         a record, no pager row. */
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-picker').isHidden(), true, 'no picker row without any record');
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-list-pane').isHidden(), true, 'no list column on a phone');
      assert.equal(desk.status, SENTENCES.zh.noRecords, 'one sentence when nothing is in the queue');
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
      assert.equal(desk.notice, '任务负责人可查看核对进度和冻结记录。保存核对结果或冻结版本需要「裁决员」角色。');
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
      assert.equal(desk.status, '', 'nothing is announced: records and coders are there');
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

    await closeFinishedPages();
    /* ---------- the whole path on the task with coding ---------- */
    await check('the desk says the fetch is missing; "Fetch latest coding" brings the values of the coders and tells the result', async () => {
      page = await open(browser, owner.token);
      pages.push(page);
      const { verdict } = await codingPage(page, coded);
      assert.equal(verdict.can_write, true, JSON.stringify(verdict));
      assert.equal(coded.cells.total, CODED_COUNT, 'every report reached the coding queue');
      assert.equal(coded.cells.coders.length, 0, 'nothing is in the shared store before a fetch');
      const desk = await openDesk(page);
      note('the desk with coding that was not fetched yet', desk);
      /* What the page hides stays hidden: on a wide window the list column is there and the
         picker row, which has a display rule of its own, is not. */
      assert.equal(await page.locator(DESK + ' .rf-coding-review-list-pane').isVisible(), true, 'the list column is shown at 1440');
      assert.equal(await page.locator(DESK + ' .rf-coding-review-picker').isHidden(), true, 'no picker row at 1440');
      assert.equal(desk.status, SENTENCES.zh.notFetched, 'the fetch is what is missing, said to the one who may fetch');
      assert.equal(desk.coders, '', 'no coder is named before anything was fetched');
      assert.equal(await listCount(page), 50, 'a page of the list holds fifty records');
      assert.equal(await rangeText(page), SENTENCES.zh.range(1, 50, CODED_COUNT));
      assert.deepEqual(await tableText(page), [['Study design', '尚无人填写'], ['Sample size（people）', '尚无人填写'], ['Population', '尚无人填写']],
        'without the coders the table has the field and the state only');
      assert.equal(await page.locator(DESK + ' .rf-coding-review-tools .hint').textContent(), '', 'no moment of a fetch yet');
      await shot(page, 'coding-review-11a-not-fetched-zh');
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-fetch').click();
      const said = await waitStatus(page, '编码获取完成|获取编码未完成', 'the fetch is done');
      note('the line after the fetch', said);
      assert.equal(said, SENTENCES.zh.fetched(8, 0, 0), 'four cells of two coders were brought');
      assert.match(await page.locator(DESK + ' .rf-coding-review-tools .hint').textContent(), /^数据截至 \d\d:\d\d$/, 'the moment of the fetch');
      const named = (await page.locator(DESK + ' .rf-coding-review-coders').textContent()).replace('编码员：', '').split(' · ');
      assert.deepEqual(named.sort(), coders.map(coder => coder.username).sort(), 'both coders are named');
      /* What went out: the keys of the whole queue, asked for once from the bare keys endpoint,
         then the keys in one request; nothing else. */
      const fetches = sentTo(page, '/coding/review/snapshot');
      assert.equal(fetches.length, 1, 'one request: the queue fits in one');
      assert.deepEqual(fetches[0].body, { item_keys: coded.keys });
      assert.match(fetches[0].requestId, /^[\da-f-]{36}$/, 'the request carries its number');
      assert.deepEqual(sentTo(page, '/coding/review/keys').map(request => [request.method, request.path, request.body]),
        [['GET', coded.base + '/coding/review/keys', null]], 'the keys are read once, from the bare keys endpoint');
      assert.deepEqual(sentTo(page, '/coding/review/cells?').map(request => request.path.replace(/^.*\?/, '')),
        ['offset=0&limit=50', 'offset=0&limit=50'], 'the page of the list, then the page again: no page of cells is read for the keys');
      /* The table of the first record, as the server answers it now. */
      const after = await must(coded.base + '/coding/review/cells?offset=0&limit=50', { token: owner.token });
      order = after.coders.map(coder => coder.name);
      const debated = after.items.find(item => item.item_key === coded.keys[0]).fields.find(field => field.name === 'Study design');
      firstRecords = debated.raters.map(rater => rater.record_id);
      assert.equal(debated.status, 'disagreement');
      await page.waitForTimeout(300);
      assert.deepEqual(await tableText(page), [
        ['Study design', ...order.map(name => (name === coders[0].username ? 'RCT' : 'Cohort')), '有分歧'],
        ['Sample size（people）', '120', '120', '尚未核对'],
        ['Population', 'Adults, Children', 'Adults, Children', '尚未核对'],
      ]);
      assert.deepEqual(await page.locator(DESK + ' .rf-coding-review-table thead th').allTextContents(), ['字段', ...order, '状态']);
      await shot(page, 'coding-review-11b-fetched-zh');
    });

    await check('the filter of the state and the pages of the list ask the server for what is shown', async () => {
      const filter = page.locator(DESK + ' .rf-coding-review-filters select').first();
      assert.deepEqual(await filter.locator('option').allTextContents(), ['全部状态', '有分歧', '编码员在核对后修改了编码', '尚未核对', '字段已变更，需重新核对', '尚无人填写', '已核对']);
      await quiet(page);
      await filter.selectOption('disagreement');
      await listHas(page, 1);
      assert.equal(await rangeText(page), SENTENCES.zh.range(1, 1, 1));
      const only = await page.locator(LIST + ' button').allTextContents();
      assert.ok(only[0].includes(coded.titles[0]) && only[0].endsWith('有分歧'), only[0]);
      assert.ok(sentTo(page, '/coding/review/cells?').some(request => request.path.endsWith('offset=0&limit=50&status=disagreement')),
        'the server is asked with the state');
      await shot(page, 'coding-review-12a-filter-disagreement-zh');
      await filter.selectOption('');
      await listHas(page, 50);
      const pager = page.locator(DESK + ' .rf-coding-review-list-pane .rf-coding-review-pager button');
      assert.equal(await pager.first().isDisabled(), true, 'there is no page before the first');
      await pager.last().click();
      await listRangeIs(page, SENTENCES.zh.range(51, 55, 55));
      assert.equal(await listCount(page), 5, 'the last page holds what is left');
      assert.ok(sentTo(page, '/coding/review/cells?').some(request => request.path.endsWith('offset=50&limit=50')),
        'the next page is asked for by its offset');
      assert.deepEqual(await tableText(page), [['Study design', '未填写', '未填写', '尚无人填写'], ['Sample size（people）', '未填写', '未填写', '尚无人填写'],
        ['Population', '未填写', '未填写', '尚无人填写']], 'a record nobody coded yet');
      await shot(page, 'coding-review-12b-page-two-zh');
      await pager.first().click();
      await listRangeIs(page, SENTENCES.zh.range(1, 50, 55));
    });

    await check('reviewing a cell: the reason is required, a coder\'s value is taken, and the request holds exactly what the server takes', async () => {
      const [first] = coded.keys;
      const title = coded.titles[0];
      await quiet(page);
      await page.locator(LIST + ' button', { hasText: title }).click();
      assert.equal(await page.locator(DESK + ' .rf-coding-review-detail-head').textContent(), title);
      await cellButton(page, 'Study design').click();
      assert.equal(await page.locator(AREA + ' h4').textContent(), SENTENCES.zh.title(title, 'Study design', 1, 3));
      assert.equal(await page.locator(AREA + ' textarea').getAttribute('placeholder'), '请说明选用该值的理由');
      assert.equal(await action(page, '沿用上次核对结果').count(), 0, 'nothing to keep before any review');
      await shot(page, 'coding-review-13a-cell-to-review-zh');
      await action(page, '保存当前单元格').click();
      assert.equal(await statusText(page), SENTENCES.zh.pickRequired);
      /* The radio of the second coder as the desk lists them. */
      await page.locator(AREA + ' input[type="radio"]').nth(1).check();
      await action(page, '保存当前单元格').click();
      assert.equal(await statusText(page), SENTENCES.zh.rationaleRequired);
      assert.equal(sentTo(page, '/coding/consensus').length, 0, 'nothing went out without a reason');
      const reason = 'The second coder read the methods section more closely';
      await page.locator(AREA + ' textarea').fill(reason);
      await action(page, '保存当前单元格').click();
      assert.equal(await waitStatus(page, '已保存核对结果'), SENTENCES.zh.saved);
      const [saved] = sentTo(page, '/coding/consensus');
      note('what the page sent to save the cell', saved);
      assert.equal(saved.method, 'POST');
      const fieldKey = (await must(coded.base + '/coding/review/cells?offset=0&limit=50', { token: owner.token }))
        .items.find(item => item.item_key === first).fields.find(field => field.name === 'Study design').field_key;
      assert.deepEqual(saved.body, { item_key: first, field_key: String(fieldKey), value: 'Cohort',
        source: { page: 'coding_review' }, rationale: reason, rater_record_ids: saved.body.rater_record_ids });
      assert.deepEqual([...saved.body.rater_record_ids].sort(), [...firstRecords].sort(), 'the numbers of the coder records that were seen');
      assert.match(saved.requestId, /^[\da-f-]{36}$/, 'the request carries its number');
      assert.equal(await rowStatus(page, 'Study design'), '已核对');
      assert.equal(await page.locator(DESK + ' .rf-coding-review-notes').first().textContent(), SENTENCES.zh.lastResult('Cohort'));
      assert.ok((await page.locator(AREA).textContent()).includes(SENTENCES.zh.lastResult('Cohort')), 'the review area says what was decided before');
      await shot(page, 'coding-review-13b-cell-saved-zh');
    });

    await check('a value typed by hand goes out as a number; "save and go to next cell" shows the next cell that waits', async () => {
      await cellButton(page, 'Sample size').click();
      await page.locator(AREA + ' input[type="radio"][value="manual"]').check();
      await page.locator(AREA + ' input[type="number"]').fill('125');
      await page.locator(AREA + ' textarea').fill('Counted again from the flow diagram');
      await action(page, '保存并转到下一格').click();
      assert.equal(await waitStatus(page, '已保存核对结果'), SENTENCES.zh.saved);
      const sent = sentTo(page, '/coding/consensus').at(-1);
      assert.deepEqual(sent.body, { item_key: coded.keys[0], field_key: String(coded.ids[owner.username]['Sample size']),
        value: 125, source: { page: 'coding_review' }, rationale: 'Counted again from the flow diagram', rater_record_ids: sent.body.rater_record_ids });
      assert.equal(sent.body.rater_record_ids.length, 2);
      assert.equal(await page.locator(AREA + ' h4').textContent(), SENTENCES.zh.title(coded.titles[0], 'Population', 3, 3),
        'the cell after it waits for a review');
      assert.equal(await page.locator(AREA + ' textarea').inputValue(), '', 'the reason starts empty for the next cell');
      assert.equal(await rowStatus(page, 'Sample size'), '已核对');
      assert.equal(await rowStatus(page, 'Study design'), '已核对');
      await shot(page, 'coding-review-14-manual-and-next-zh');
    });

    await check('a coder changed a value while the cell was reviewed and the cell was fetched again: the server refuses, the cell is read again and what was typed stays', async () => {
      const second = coded.keys[1];
      await page.locator(LIST + ' button', { hasText: coded.titles[1] }).click();
      await cellButton(page, 'Study design').click();
      await page.locator(AREA + ' input[type="radio"]').first().check();
      await page.locator(AREA + ' textarea').fill('A reason that must survive the refresh');
      /* Meanwhile, in another window of the same account: the coder changes the value and the
         fetch brings it into the shared store. */
      await coded.saveValue(coders[0], second, 'Study design', 'RCT');
      await coded.fetchCells([second]);
      await quiet(page);
      await action(page, '保存当前单元格').click();
      assert.equal(await waitStatus(page, '核对期间更新了'), SENTENCES.zh.staleInputs);
      assert.equal(await page.locator(AREA + ' textarea').inputValue(), 'A reason that must survive the refresh', 'what was typed stays');
      assert.equal(await page.locator(AREA + ' input[type="radio"]:checked').count(), 0, 'the record picked is taken back: it is no longer the latest one');
      assert.ok((await page.locator(AREA).textContent()).includes('RCT'), 'the new value is on screen');
      assert.equal(await rowStatus(page, 'Study design'), '有分歧');
      assert.equal(sentTo(page, '/coding/consensus').length, 3, 'the refused save is not sent again by itself');
      await shot(page, 'coding-review-15a-refused-while-reviewing-zh');
      /* The new value was seen: the second coder\'s is taken. */
      await page.locator(AREA + ' input[type="radio"]').nth(1).check();
      await action(page, '保存当前单元格').click();
      assert.equal(await waitStatus(page, '已保存核对结果'), SENTENCES.zh.saved);
      assert.equal(sentTo(page, '/coding/consensus').length, 4);
      assert.equal(await rowStatus(page, 'Study design'), '已核对');
    });

    await check('a cell the coders changed after its review: the fetch marks it, and "Keep the previous result" writes that result once more', async () => {
      const [first] = coded.keys;
      await coded.saveValue(coders[0], first, 'Study design', 'Case report');
      await page.locator(LIST + ' button', { hasText: coded.titles[0] }).click();
      assert.equal(await rowStatus(page, 'Study design'), '已核对', 'nothing is known of the change before the fetch');
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-fetch').click();
      const said = await waitStatus(page, '编码获取完成', 'the second fetch is done');
      note('the line after the second fetch', said);
      assert.match(said, /^编码获取完成。已更新 1 格，\d+ 格无变化，已跳过 0 格。$/);
      assert.equal(await rowStatus(page, 'Study design'), '编码员在核对后修改了编码', 'the cell is marked as changed after its review');
      await cellButton(page, 'Study design').click();
      assert.equal(await action(page, '沿用上次核对结果').count(), 1, 'the result of the last review can be kept');
      await shot(page, 'coding-review-16a-stale-keep-previous-zh');
      await action(page, '沿用上次核对结果').click();
      assert.equal(await waitStatus(page, '已保存核对结果'), SENTENCES.zh.saved);
      const kept = sentTo(page, '/coding/consensus').at(-1);
      assert.equal(kept.body.value, 'Cohort');
      assert.equal(kept.body.rationale, 'The second coder read the methods section more closely');
      assert.equal(await rowStatus(page, 'Study design'), '已核对');
      assert.equal(await action(page, '沿用上次核对结果').count(), 0, 'nothing to keep once it is reviewed');
      await shot(page, 'coding-review-16b-kept-zh');
      await closeDesk(page);
    });

    await check('the English interface shows the desk with coding in English: the list, the table and the review area', async () => {
      const english = await open(browser, owner.token, { language: 'en' });
      pages.push(english);
      await codingPage(english, coded);
      const desk = await openDesk(english);
      note('the desk with coding on the English interface', desk);
      assert.equal(desk.title, 'Coding review desk');
      assert.equal(await rangeText(english), SENTENCES.en.range(1, 50, CODED_COUNT));
      const rows = await english.locator(LIST + ' > li').allTextContents();
      assert.ok(rows[0].includes(coded.titles[0]) && rows[0].endsWith('Not reviewed yet'), rows[0]);
      assert.ok(rows[1].includes(coded.titles[1]) && rows[1].endsWith('Not started'), rows[1]);
      assert.ok(rows[2].endsWith('Not started'), rows[2]);
      assert.deepEqual(await english.locator(DESK + ' .rf-coding-review-filters select').first().locator('option').allTextContents(),
        ['All statuses', 'Disagreement', 'Coders changed after review', 'Not reviewed yet', 'Field changed; review again', 'Not started', 'Reviewed']);
      assert.deepEqual(await english.locator(DESK + ' .rf-coding-review-table thead th').allTextContents(), ['Field', ...order, 'Status']);
      assert.deepEqual((await english.locator(DESK + ' .rf-coding-review-table tbody td').allTextContents()).slice(0, 4),
        ['Study design', ...order.map(name => (name === coders[0].username ? 'Case report' : 'Cohort')), 'Reviewed']);
      assert.equal(await english.locator(DESK + ' .rf-coding-review-notes').first().textContent(), SENTENCES.en.lastResult('Cohort'));
      assert.equal(await english.locator(DESK + ' #rf-coding-review-fetch').textContent(), 'Fetch latest coding');
      await cellButton(english, 'Population').click();
      assert.equal(await english.locator(AREA + ' h4').textContent(), SENTENCES.en.title(coded.titles[0], 'Population', 3, 3));
      const area = await english.locator(AREA).textContent();
      for (const sentence of ['Values the coders saved', `Use the value of ${coders[0].username}: Adults, Children`, `Use the value of ${coders[1].username}: Adults, Children`,
        'Edit manually', 'Reason (required)']) assert.ok(area.includes(sentence), sentence);
      assert.equal((await english.locator(AREA + ' label').first().textContent()).includes('’'), false, 'no curly apostrophe in the words of a choice');
      assert.equal(await english.locator(AREA + ' textarea').getAttribute('placeholder'), 'Say why this value was chosen');
      assert.equal(await action(english, 'Save cell').count(), 1);
      assert.equal(await action(english, 'Save and go to next cell').count(), 1);
      assert.equal((await english.evaluate(deskShown)).chinese, '', 'no Chinese sentence is left in the desk');
      await shot(english, 'coding-review-17-english-with-coding');
      await closeDesk(english);
      assert.deepEqual(english.pageErrors, [], english.pageErrors.join('\n'));
    });

    await check('on a window 390 pixels wide the desk shows the record as cards and reviews a cell from one of them', async () => {
      const phone = await open(browser, owner.token, { width: 390, height: 844 });
      pages.push(phone);
      await codingPage(phone, coded);
      const desk = await openDesk(phone);
      note('the desk with coding on the phone', desk);
      assert.ok(desk.rect.width >= desk.viewport.width - 0.5 && desk.rect.height >= desk.viewport.height - 0.5, 'the desk fills the window: ' + JSON.stringify(desk.rect));
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-list-pane').isHidden(), true, 'no list on a phone');
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-picker').isVisible(), true, 'a picker in its place');
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-picker select option').count(), 50, 'the picker holds the page');
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-table').count(), 0, 'no table on a phone');
      const cards = phone.locator(DESK + ' .rf-coding-review-card');
      assert.equal(await cards.count(), 3, 'one card per field');
      const first = await cards.first().textContent();
      assert.ok(first.includes('Study design') && first.includes('Case report') && first.includes('Cohort') && first.includes('已核对'), first);
      await shot(phone, 'coding-review-18a-phone-cards-390');
      await cards.nth(2).getByRole('button', { name: '核对当前单元格' }).click();
      assert.equal(await phone.locator(AREA + ' h4').textContent(), SENTENCES.zh.title(coded.titles[0], 'Population', 3, 3));
      assert.equal(await action(phone, '保存当前单元格').isVisible(), true, 'the review area is there, below the cards');
      const box = await phone.locator(AREA).boundingBox();
      assert.ok(box.x >= -0.5 && box.x + box.width <= 390.5, 'the review area is as wide as the window, not wider: ' + JSON.stringify(box));
      await shot(phone, 'coding-review-18b-phone-review-390');
      await closeDesk(phone);
      assert.deepEqual(phone.pageErrors, [], phone.pageErrors.join('\n'));
    });

    await check('the Arabic interface shows the desk from right to left, every sentence in Arabic', async () => {
      const arabic = await open(browser, owner.token, { language: 'ar' });
      pages.push(arabic);
      const { verdict } = await codingPage(arabic, coded);
      assert.equal(verdict.can_write, true, JSON.stringify(verdict));
      const entry = await arabic.evaluate(entryShown);
      assert.equal(entry.text, 'مكتب مراجعة الترميز', JSON.stringify(entry));
      const desk = await openDesk(arabic);
      note('the desk on the Arabic interface', desk);
      assert.equal(desk.title, 'مكتب مراجعة الترميز');
      assert.equal(desk.chinese, '', 'no Chinese sentence is left in the desk');
      const direction = await arabic.evaluate(selector => ({
        page: document.documentElement.dir, desk: getComputedStyle(document.querySelector(selector)).direction,
        fetch: getComputedStyle(document.querySelector('#rf-coding-review-fetch')).direction,
        close: document.querySelector(selector + ' .rf-coding-review-head button').getBoundingClientRect().left
          < document.querySelector(selector + ' h3').getBoundingClientRect().left,
      }), DESK);
      note('the direction of the desk on the Arabic interface', direction);
      assert.deepEqual(direction, { page: 'rtl', desk: 'rtl', fetch: 'rtl', close: true }, 'right to left, the close button on the left of the title');
      assert.equal(await arabic.locator(DESK + ' #rf-coding-review-fetch').textContent(), 'جلب أحدث الترميز');
      assert.deepEqual(await arabic.locator(DESK + ' .rf-coding-review-filters select').first().locator('option').allTextContents(),
        ['كل الحالات', 'اختلاف', 'غيّر المرمّزون بعد المراجعة', 'لم تُراجع بعد', 'تغيّر الحقل؛ راجع مرة أخرى', 'لم تبدأ', 'تمت المراجعة']);
      const rows = await arabic.locator(LIST + ' > li').allTextContents();
      assert.ok(rows[0].includes(coded.titles[0]) && rows[0].endsWith('لم تُراجع بعد'), rows[0]);
      assert.ok(rows[2].endsWith('لم تبدأ'), rows[2]);
      await shot(arabic, 'coding-review-19a-arabic-list');
      await cellButton(arabic, 'Study design').click();
      assert.equal(await arabic.locator(AREA + ' h4').textContent(), `مراجعة: ${coded.titles[0]} · Study design الخانة 1 من 3`);
      const area = await arabic.locator(AREA).textContent();
      for (const sentence of ['القيم التي حفظها المرمّزون', `اعتماد قيمة ${coders[0].username}: Case report`, `اعتماد قيمة ${coders[1].username}: Cohort`,
        'تعديل يدوي', 'السبب (مطلوب)', 'حفظ هذه الخانة', 'حفظ والانتقال إلى الخانة التالية', 'آخر نتيجة: Cohort']) {
        assert.ok(area.includes(sentence), sentence);
      }
      assert.equal(await arabic.locator(AREA + ' textarea').getAttribute('placeholder'), 'اذكر سبب اختيار هذه القيمة');
      assert.equal((await arabic.evaluate(deskShown)).chinese, '', 'still no Chinese sentence once a cell is reviewed');
      await shot(arabic, 'coding-review-19b-arabic-review');
      await closeDesk(arabic);
      assert.deepEqual(arabic.pageErrors, [], arabic.pageErrors.join('\n'));
    });

    await check('the French interface shows the desk in French', async () => {
      const french = await open(browser, owner.token, { language: 'fr' });
      pages.push(french);
      await codingPage(french, coded);
      const entry = await french.evaluate(entryShown);
      assert.equal(entry.text, 'Bureau de vérification du codage', JSON.stringify(entry));
      const desk = await openDesk(french);
      note('the desk on the French interface', desk);
      assert.equal(desk.title, 'Bureau de vérification du codage');
      assert.equal(desk.chinese, '', 'no Chinese sentence is left in the desk');
      assert.equal(await rangeText(french), '1–50 sur 55', 'the sentence of the coding worklist');
      assert.equal(await french.locator(DESK + ' #rf-coding-review-fetch').textContent(), 'Récupérer le dernier codage');
      assert.deepEqual(await french.locator(DESK + ' .rf-coding-review-filters select').first().locator('option').allTextContents(),
        ['Tous les statuts', 'Désaccord', 'Modifiés par les codeurs après vérification', 'Pas encore vérifié', 'Champ modifié ; à revérifier', 'Pas commencé', 'Vérifié']);
      const rows = await french.locator(LIST + ' > li').allTextContents();
      assert.ok(rows[0].includes(coded.titles[0]) && rows[0].endsWith('Pas encore vérifié'), rows[0]);
      await cellButton(french, 'Study design').click();
      assert.equal(await french.locator(AREA + ' h4').textContent(), `Vérification : ${coded.titles[0]} · Study design Cellule 1 sur 3`);
      const area = await french.locator(AREA).textContent();
      for (const sentence of ['Valeurs enregistrées par les codeurs', `Prendre la valeur de ${coders[0].username}: Case report`, 'Saisir soi-même',
        'Motif (obligatoire)', 'Enregistrer cette cellule', 'Enregistrer et passer à la cellule suivante', 'Dernier résultat : Cohort']) {
        assert.ok(area.includes(sentence), sentence);
      }
      assert.equal(await french.locator(AREA + ' textarea').getAttribute('placeholder'), 'Dites pourquoi cette valeur a été choisie');
      await shot(french, 'coding-review-20-french-review');
      await closeDesk(french);
      assert.deepEqual(french.pageErrors, [], french.pageErrors.join('\n'));
    });

    await closeFinishedPages();
    /* ---------- the whole queue, every agreed cell, the keys, a version ---------- */
    await check('with a filter on the list, "Fetch latest coding" still takes the whole queue: the keys are read without the filter', async () => {
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      await openDesk(page);
      const filter = page.locator(DESK + ' .rf-coding-review-filters select').first();
      await filter.selectOption('disagreement');
      assert.equal(await waitStatus(page, '没有符合当前筛选条件的文献', 'nothing is left to disagree on'), '没有符合当前筛选条件的文献。');
      assert.equal(await page.locator(DESK + ' .rf-coding-review-list-pane .rf-coding-review-pager').isHidden(), true, 'no pager row under a filter that shows nothing');
      await quiet(page);
      const before = sentTo(page, '/coding/review/cells?').length;
      await page.locator(DESK + ' #rf-coding-review-fetch').click();
      await waitStatus(page, '编码获取完成|获取编码未完成', 'the fetch under a filter is done');
      assert.deepEqual(sentTo(page, '/coding/review/cells?').slice(before).map(request => request.path.replace(/^.*\?/, '')),
        ['offset=0&limit=50&status=disagreement'], 'the list under its filter again: the keys do not come from the cells');
      assert.deepEqual(sentTo(page, '/coding/review/keys').map(request => request.path), [coded.base + '/coding/review/keys'],
        'the keys of the whole queue are asked for once, without the filter');
      assert.deepEqual(sentTo(page, '/coding/review/snapshot').at(-1).body, { item_keys: coded.keys }, 'every report of the queue goes out');
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('taking every cell the coders agree on: the question says how many and with what reason, then only those cells are written, and what was reviewed before is not touched', async () => {
      /* More cells every coder filled alike, and one that a coder cleared after it was fetched. */
      const alike = coded.keys.slice(2, 8);
      for (const key of alike) for (const coder of coders) await coded.saveValue(coder, key, 'Study design', 'Cohort');
      const cleared = coded.keys[8];
      for (const coder of coders) await coded.saveValue(coder, cleared, 'Study design', 'Cohort');
      await coded.fetchCells([...alike, cleared]);
      await coded.saveValue(coders[1], cleared, 'Study design', '');
      /* A report the coders differ on in one cell and agree on in two others: its two agreed cells
         are taken too, although the report as a whole is "disagreement". */
      const mixed = coded.keys[9];
      await coded.saveValue(coders[0], mixed, 'Study design', 'RCT');
      await coded.saveValue(coders[1], mixed, 'Study design', 'Cohort');
      for (const coder of coders) {
        await coded.saveValue(coder, mixed, 'Sample size', '90');
        await coded.saveValue(coder, mixed, 'Population', 'Adults|Children');
      }
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      await openDesk(page);
      assert.equal(await page.locator(DESK + ' #rf-coding-review-adopt').textContent(), '批量采纳一致的编码值');
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-fetch').click();
      await waitStatus(page, '编码获取完成', 'the fetch is done');
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-adopt').click();
      /* Six cells alike, the population of the first report, and two cells of the report the coders
         differ on in another cell; the cleared cell and the differing cell are left alone. */
      await questionIs(page, 'zh', SENTENCES.zh.adoptAsk(9));
      assert.deepEqual(await page.locator(ASK + ' .rf-coding-review-actions button').allTextContents(), ['取消', '批量采纳一致的编码值']);
      assert.equal(sentTo(page, '/coding/consensus/batch').length, 0, 'nothing is written before the answer');
      await shot(page, 'coding-review-21a-take-all-question-zh');
      await page.locator(ASK + ' .rf-coding-review-actions button').last().click();
      assert.equal(await waitStatus(page, '已采纳|批量采纳未完成|暂无可批量采纳', 'the taking is done'), SENTENCES.zh.adoptDone(9));
      await gone(page, ASK, 'the question is gone');
      const [batch] = sentTo(page, '/coding/consensus/batch');
      note('what the page sent to take the cells', batch);
      assert.equal(batch.method, 'POST');
      assert.match(batch.requestId, /^[\da-f-]{36}$/, 'the request carries its number');
      assert.deepEqual([...Object.keys(batch.body)].sort(), ['cells', 'reason']);
      assert.equal(batch.body.reason, SENTENCES.zh.adoptReason, 'the reason is the sentence the question quoted');
      const fieldNumberOf = name => String(coded.ids[owner.username][name]);
      assert.deepEqual(batch.body.cells.map(cell => [cell.item_key, cell.field_key]).sort(),
        [...alike.map(key => [key, fieldNumberOf('Study design')]), [coded.keys[0], fieldNumberOf('Population')],
          [mixed, fieldNumberOf('Sample size')], [mixed, fieldNumberOf('Population')]].sort(),
        'the cells alike, the population of the first report and the two agreed cells of the differing report; not the cleared cell, not the differing one');
      for (const cell of batch.body.cells) {
        assert.deepEqual([...Object.keys(cell)].sort(), ['field_key', 'item_key', 'rater_record_ids', 'source', 'value']);
        assert.deepEqual(cell.source, { page: 'coding_review' });
        assert.equal(cell.rater_record_ids.length, 2, 'what was seen: the records of both coders');
      }
      /* The server: the taken cells carry that reason, the cell reviewed before keeps its own. */
      const after = await must(coded.base + '/coding/review/cells?offset=0&limit=50', { token: owner.token });
      const cellOf = (answer, key, name) => answer.items.find(item => item.item_key === key).fields.find(field => field.name === name);
      assert.equal(cellOf(after, alike[0], 'Study design').status, 'consensus');
      assert.deepEqual([cellOf(after, alike[0], 'Study design').consensus.value, cellOf(after, alike[0], 'Study design').consensus.rationale],
        ['Cohort', SENTENCES.zh.adoptReason]);
      assert.equal(cellOf(after, coded.keys[0], 'Population').status, 'consensus');
      assert.equal(cellOf(after, coded.keys[0], 'Study design').consensus.rationale, 'The second coder read the methods section more closely', 'the cell reviewed by hand keeps its own reason');
      assert.notEqual(cellOf(after, cleared, 'Study design').status, 'consensus', 'the cell a coder cleared was not taken');
      assert.equal(cellOf(after, mixed, 'Study design').status, 'disagreement', 'the cell the coders differ on is not touched');
      assert.deepEqual([cellOf(after, mixed, 'Sample size').status, cellOf(after, mixed, 'Population').status], ['consensus', 'consensus'],
        'the other two cells of that report were taken');
      assert.equal(cellOf(after, mixed, 'Sample size').consensus.rationale, SENTENCES.zh.adoptReason);
      await page.locator(LIST + ' button', { hasText: coded.titles[0] }).click();
      assert.equal(await rowStatus(page, 'Population'), '已核对', 'the list on screen shows what was taken');
      await page.locator(LIST + ' button', { hasText: coded.titles[9] }).click();
      assert.deepEqual(await Promise.all(['Study design', 'Sample size', 'Population'].map(name => rowStatus(page, name))),
        ['有分歧', '已核对', '已核对'], 'on screen too: two cells reviewed, the differing one still waits');
      assert.ok((await page.locator(LIST + ' button', { hasText: coded.titles[9] }).textContent()).endsWith('有分歧'), 'and the report itself still waits for a review');
      await shot(page, 'coding-review-21b-taken-zh');
      /* Nothing alike is left: asking again says so. */
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-adopt').click();
      assert.equal(await waitStatus(page, '暂无可批量采纳', 'nothing is left to take'), '暂无可批量采纳的编码值。');
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('the keys of the desk: Tab reaches the controls in their order, Alt and a number picks a coder, Alt+S saves and goes on with the focus following, and Esc with a reason typed asks first', async () => {
      const key = coded.keys[20];
      await coded.saveValue(coders[0], key, 'Study design', 'RCT');
      await coded.saveValue(coders[1], key, 'Study design', 'Cohort');
      await coded.saveValue(coders[0], key, 'Sample size', '80');
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      const desk = await openDesk(page);
      assert.equal(desk.focusIsTitle, true, 'the focus is on the title when the desk opens');
      assert.equal(await page.locator(DESK + ' .rf-coding-review-foot .hint').textContent(), SENTENCES.zh.keys, 'the keys are told under the desk');
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-fetch').click();
      await waitStatus(page, '编码获取完成', 'the fetch is done');
      assert.equal(await page.evaluate(() => document.activeElement?.id), 'rf-coding-review-fetch', 'the focus comes back to the button that started the fetch');
      /* The order of the keyboard from the title: the close button, the fetch, the taking of cells. */
      const order = [];
      await page.evaluate(() => document.querySelector('dialog.rf-coding-review h3').focus());
      for (let step = 0; step < 3; step += 1) {
        await page.keyboard.press('Tab');
        order.push(await page.evaluate(() => document.activeElement?.id || document.activeElement?.textContent));
      }
      note('where Tab goes from the title of the desk', order);
      assert.deepEqual(order, ['关闭', 'rf-coding-review-fetch', 'rf-coding-review-adopt']);
      await page.locator(LIST + ' button', { hasText: coded.titles[20] }).click();
      await cellButton(page, 'Study design').click();
      assert.equal(await page.locator(AREA + ' input[type="radio"]:checked').count(), 0, 'the coders differ: nothing is picked to begin with');
      await page.keyboard.press('Alt+j');
      assert.equal(await page.locator(AREA + ' h4').textContent(), SENTENCES.zh.title(coded.titles[20], 'Sample size', 2, 3), 'Alt+J goes to the next cell');
      await page.keyboard.press('Alt+k');
      assert.equal(await page.locator(AREA + ' h4').textContent(), SENTENCES.zh.title(coded.titles[20], 'Study design', 1, 3), 'Alt+K comes back');
      assert.equal(await page.evaluate(selector => document.activeElement === document.querySelector(selector + ' input[type="radio"]'), AREA), true,
        'the focus is on the first choice of the cell the key went to');
      await page.keyboard.press('Alt+2');
      assert.equal(await page.locator(AREA + ' input[type="radio"]').nth(1).isChecked(), true, 'Alt+2 picks the second coder as the desk lists them');
      await page.locator(AREA + ' textarea').fill('The second coder read the methods section');
      await quiet(page);
      await page.keyboard.press('Alt+s');
      assert.equal(await waitStatus(page, '已保存核对结果', 'Alt+S saved the cell'), SENTENCES.zh.saved);
      const sent = sentTo(page, '/coding/consensus').at(-1);
      assert.deepEqual([sent.body.value, sent.body.rationale], ['Cohort', 'The second coder read the methods section']);
      assert.equal(await page.locator(AREA + ' h4').textContent(), SENTENCES.zh.title(coded.titles[20], 'Sample size', 2, 3), 'and went on to the next cell that waits');
      assert.equal(await page.evaluate(selector => document.activeElement === document.querySelector(selector + ' input[type="radio"]'), AREA), true,
        'the focus lands on the first choice of the new cell, not on a button that is gone');
      /* The line the screen readers speak says the same. */
      assert.equal(await page.locator(DESK + ' p[role="status"]').getAttribute('role'), 'status');
      await shot(page, 'coding-review-22a-keys-saved-zh');
      /* Esc with a reason that was typed: the desk asks before it closes. How the question and
         the desk close is written down, in the order the page tells it. */
      await page.evaluate(([ask, desk]) => {
        window.__closings = [];
        for (const [name, selector] of [['question', ask], ['desk', desk]]) {
          const node = document.querySelector(selector);
          node.addEventListener('close', () => window.__closings.push(name + ' closed with "' + node.returnValue + '"'));
          node.addEventListener('cancel', () => window.__closings.push(name + ' asked to close'));
        }
      }, [ASK, DESK]);
      await page.locator(AREA + ' textarea').fill('Not saved yet');
      await page.keyboard.press('Escape');
      await questionIs(page, 'zh', SENTENCES.zh.closeUnsaved);
      assert.equal(await deskOpen(page), true, 'the desk is still open behind the question');
      await shot(page, 'coding-review-22b-esc-asks-zh');
      await page.keyboard.press('Enter');
      await gone(page, ASK, 'the question is answered with the way that changes nothing');
      assert.equal(await deskOpen(page), true, 'declining keeps the desk open');
      assert.equal(await page.locator(AREA + ' textarea').inputValue(), 'Not saved yet', 'and what was typed');
      await page.keyboard.press('Escape');
      await questionIs(page, 'zh', SENTENCES.zh.closeUnsaved);
      await page.locator(ASK + ' .rf-coding-review-actions button').last().click();
      await page.waitForTimeout(600);
      note('how the question and the desk closed, in the order the page told it', await page.evaluate(() => window.__closings));
      await gone(page, DESK, 'the desk is closed');
    });

    await check('the freeze dialog: it counts what goes into the version and what does not, warns about the cells coders changed since, and the version it writes is on the server', async () => {
      /* A reviewed cell is changed by a coder afterwards: the version keeps the result of the review. */
      await coded.saveValue(coders[0], coded.keys[2], 'Study design', 'RCT');
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      await openDesk(page);
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-fetch').click();
      await waitStatus(page, '编码获取完成', 'the fetch is done');
      const latest = await must(coded.base + '/coding/review/latest-consensus', { token: owner.token });
      const reviewed = latest.total_cells;
      note('the latest review results as the server answers them', { reviewed, stale: latest.cells.filter(cell => cell.is_stale).length });
      assert.ok(reviewed > 7, 'cells were reviewed before: ' + reviewed);
      assert.equal(latest.cells.filter(cell => cell.is_stale).length, 1, 'one reviewed cell was changed by a coder since');
      assert.equal(await page.locator(DESK + ' #rf-coding-review-freeze').textContent(), '冻结当前版本…');
      const counted = await openFreeze(page);
      note('what the freeze dialog says', await page.locator(FREEZE).textContent());
      assert.equal(counted, SENTENCES.zh.freezeCounts(CODED_COUNT, 3, CODED_COUNT * 3, reviewed, CODED_COUNT * 3 - reviewed));
      assert.equal(await page.locator(FREEZE + ' p[role="note"]').isVisible(), true, 'the warning is shown');
      assert.equal(await page.locator(FREEZE + ' p[role="note"]').textContent(), SENTENCES.zh.freezeStale(1));
      assert.equal(await page.locator(FREEZE + ' p').nth(3).textContent(), '冻结后无法修改或删除。');
      assert.equal(await page.evaluate(() => document.activeElement?.id), 'rf-coding-review-freeze-name', 'the focus is in the box of the name');
      await shot(page, 'coding-review-23a-freeze-dialog-zh');
      /* Without a name nothing is written. */
      await page.locator(FREEZE + ' #rf-coding-review-freeze-send').click();
      assert.equal(await page.locator(FREEZE + ' p[role="status"]').textContent(), '请输入版本名称。');
      assert.equal(sentTo(page, '/coding/freezes').filter(request => request.method === 'POST').length, 0, 'nothing is written without a name');
      await page.locator(FREEZE + ' #rf-coding-review-freeze-name').fill('First pass');
      await page.locator(FREEZE + ' #rf-coding-review-freeze-send').click();
      await gone(page, FREEZE, 'the freeze dialog is closed');
      assert.equal(await waitStatus(page, '已冻结', 'the desk says which version it is'), SENTENCES.zh.freezeDone('First pass', 1));
      const sent = sentTo(page, '/coding/freezes').find(request => request.method === 'POST');
      note('what the page sent to freeze', sent);
      assert.deepEqual(sent.body, { name: 'First pass', consensus_ids: latest.cells.map(cell => cell.consensus_id) });
      assert.match(sent.requestId, /^[\da-f-]{36}$/);
      const listed = await versions(coded, owner.token);
      note('the versions the server lists', listed);
      assert.equal(listed.total, 1);
      assert.equal(listed.freezes[0].name, 'First pass');
      assert.equal(listed.freezes[0].version, 1);
      await shot(page, 'coding-review-23b-frozen-zh');
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('when the answer of the freeze is lost: no new version on the server means the dialog says it could not be confirmed; a version that was written is found in the list', async () => {
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      await openDesk(page);
      await openFreeze(page);
      /* The page counts the versions of that name before it writes: those reads go through whatever is
         set here, only the request that writes is lost, once in each way. The first never reaches the
         server; the second is written by the server, but its answer is lost on the way back. */
      let lose = 'before';
      const writes = url => url.pathname.endsWith('/coding/freezes');
      await page.route(writes, async route => {
        if (route.request().method() !== 'POST' || !lose) return route.continue();
        const how = lose;
        lose = null;
        if (how === 'before') return route.abort('failed');
        await route.fetch();
        await route.abort('failed');
      });
      await page.locator(FREEZE + ' #rf-coding-review-freeze-name').fill('First pass');
      await page.locator(FREEZE + ' #rf-coding-review-freeze-send').click();
      assert.equal(await waitFor(page, selector => document.querySelector(selector + ' p[role="status"]').textContent || null,
        'the freeze dialog says that it could not confirm', { arg: FREEZE }), SENTENCES.zh.freezeUncertain);
      assert.equal(await page.locator(FREEZE + '[open]').count(), 1, 'the dialog stays: the outcome is not known');
      assert.equal(await page.locator(FREEZE + ' #rf-coding-review-freeze-name').inputValue(), 'First pass', 'the name stays for another try');
      assert.equal((await versions(coded, owner.token)).total, 1, 'nothing was written');
      await shot(page, 'coding-review-24a-freeze-unconfirmed-zh');
      lose = 'after';
      await page.locator(FREEZE + ' #rf-coding-review-freeze-send').click();
      await gone(page, FREEZE, 'the freeze dialog is closed');
      assert.equal(await waitStatus(page, '已冻结', 'the desk says which version it is'), SENTENCES.zh.freezeDone('First pass', 2), 'the version was found in the list');
      const listed = await versions(coded, owner.token);
      assert.deepEqual(listed.freezes.map(row => [row.name, row.version]), [['First pass', 1], ['First pass', 2]], 'the list names the oldest first');
      await shot(page, 'coding-review-24b-freeze-found-zh');
      await page.unroute(writes);
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('in English: the question of taking every agreed cell quotes the English reason, the keys are told, and the freeze dialog speaks English', async () => {
      const more = coded.keys.slice(30, 33);
      for (const key of more) for (const coder of coders) await coded.saveValue(coder, key, 'Study design', 'Cohort');
      const english = await open(browser, owner.token, { language: 'en' });
      pages.push(english);
      await codingPage(english, coded);
      await openDesk(english);
      assert.equal(await english.locator(DESK + ' #rf-coding-review-adopt').textContent(), 'Accept all matching cells');
      assert.equal(await english.locator(DESK + ' #rf-coding-review-freeze').textContent(), 'Freeze a version…');
      assert.equal(await english.locator(DESK + ' .rf-coding-review-foot .hint').textContent(), SENTENCES.en.keys);
      assert.equal(await english.locator(DESK + ' #rf-coding-review-search').getAttribute('placeholder'), 'Search titles');
      await quiet(english);
      await english.locator(DESK + ' #rf-coding-review-fetch').click();
      assert.match(await waitStatus(english, '^Fetched', 'the fetch is done'), /^Fetched: /);
      await english.locator(DESK + ' #rf-coding-review-adopt').click();
      await questionIs(english, 'en', SENTENCES.en.adoptAsk(3));
      await shot(english, 'coding-review-25a-take-all-question-en');
      await english.locator(ASK + ' .rf-coding-review-actions button').first().click();
      await gone(english, ASK, 'the question is answered with Cancel');
      assert.equal(sentTo(english, '/coding/consensus/batch').length, 0, 'nothing was written');
      const latest = await must(coded.base + '/coding/review/latest-consensus', { token: owner.token });
      const counted = await openFreeze(english);
      note('what the freeze dialog says in English', await english.locator(FREEZE).textContent());
      assert.equal(counted, SENTENCES.en.freezeCounts(CODED_COUNT, 3, CODED_COUNT * 3, latest.total_cells, CODED_COUNT * 3 - latest.total_cells));
      assert.equal(await english.locator(FREEZE + ' p[role="note"]').textContent(), SENTENCES.en.freezeStale(1));
      assert.equal(await english.locator(FREEZE + ' #rf-coding-review-freeze-send').textContent(), 'Freeze');
      assert.equal((await english.evaluate(deskShown)).chinese, '', 'no Chinese sentence is left in the desk');
      assert.equal(await english.locator(FREEZE).evaluate(node => /[\u3400-\u9fff]/.test(node.textContent)), false, 'nor in the freeze dialog');
      await shot(english, 'coding-review-25b-freeze-dialog-en');
      await english.keyboard.press('Escape');
      await gone(english, FREEZE, 'the freeze dialog closes by Esc when nothing is being written');
      assert.equal(await deskOpen(english), true, 'the desk stays open');
      await closeDesk(english);
      assert.deepEqual(english.pageErrors, [], english.pageErrors.join('\n'));
    });

    await check('on a window 390 pixels wide: no picker and no pager under a filter that shows nothing, and the freeze dialog fills the window', async () => {
      const phone = await open(browser, owner.token, { width: 390, height: 844 });
      pages.push(phone);
      await codingPage(phone, coded);
      await openDesk(phone);
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-list-pane').isHidden(), true, 'no list column on a phone');
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-picker').isVisible(), true, 'the picker row is there in its place');
      const filter = phone.locator(DESK + ' .rf-coding-review-filters select').first();
      /* The state no cell is in, whatever the checks before wrote. */
      await filter.selectOption('revision_mismatch');
      assert.equal(await waitStatus(phone, '没有符合当前筛选条件的文献', 'nothing under the filter'), '没有符合当前筛选条件的文献。');
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-picker').isHidden(), true, 'no picker when the filter shows nothing');
      await filter.selectOption('');
      await phone.locator(DESK + ' .rf-coding-review-picker').waitFor({ state: 'visible', timeout: 12000 });
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-picker').isVisible(), true, 'the picker is back with the records');
      const latest = await must(coded.base + '/coding/review/latest-consensus', { token: owner.token });
      const counted = await openFreeze(phone);
      assert.equal(counted, SENTENCES.zh.freezeCounts(CODED_COUNT, 3, CODED_COUNT * 3, latest.total_cells, CODED_COUNT * 3 - latest.total_cells));
      const rect = await phone.locator(FREEZE).boundingBox();
      note('the freeze dialog on the phone', rect);
      assert.ok(rect.x <= 0.5 && rect.y <= 0.5 && rect.width >= 390 - 0.5 && rect.height >= 844 - 0.5, 'the freeze dialog fills the window: ' + JSON.stringify(rect));
      assert.equal(await phone.locator(FREEZE + ' #rf-coding-review-freeze-name').isVisible(), true);
      await shot(phone, 'coding-review-26a-freeze-phone-390');
      await phone.keyboard.press('Escape');
      await gone(phone, FREEZE, 'the freeze dialog is closed');
      await shot(phone, 'coding-review-26b-desk-phone-390');
      /* The search box sits with the filters, as wide as the window at most; the picker holds
         what was found and counts it. */
      const box = phone.locator(DESK + ' #rf-coding-review-search');
      assert.equal(await box.isVisible(), true, 'the search box is there on a phone');
      const place = await box.boundingBox();
      assert.ok(place.x >= -0.5 && place.x + place.width <= 390.5, 'as wide as the window at most: ' + JSON.stringify(place));
      await box.fill('report 1');
      await waitFor(phone, ([selector, size]) => document.querySelectorAll(selector + ' .rf-coding-review-picker select option').length === size,
        'the picker holds what was found', { arg: [DESK, 11] });
      assert.equal(await phone.locator(DESK + ' .rf-coding-review-picker .hint').textContent(), '第 1 / 11 篇', 'and counts it');
      await shot(phone, 'coding-review-26c-phone-search-390');
      await closeDesk(phone);
      assert.deepEqual(phone.pageErrors, [], phone.pageErrors.join('\n'));
    });

/* What a dialog says and in which direction: its text, what is left in Chinese in it, and the
   direction it is laid out in. */
function said(selector) {
  const node = document.querySelector(selector);
  const text = node.textContent;
  return { text, chinese: (text.match(/[\u3400-\u9fff]/g) || []).join(''), direction: getComputedStyle(node).direction,
    buttons: [...node.querySelectorAll('button')].map(button => button.textContent) };
}
/* What the line of the keys under the desk takes: how many lines (by the tops of its line
   boxes) and whether it stays inside the desk. */
function keysLine(selector) {
  const node = document.querySelector(selector + ' .rf-coding-review-foot .hint');
  const rect = node.getBoundingClientRect();
  const desk = node.closest('dialog').getBoundingClientRect();
  const range = document.createRange();
  range.selectNodeContents(node);
  const tops = new Set([...range.getClientRects()].map(box => Math.round(box.top / 4)));
  return { lines: tops.size, height: Math.round(rect.height), left: Math.round(rect.left), right: Math.round(rect.right),
    deskLeft: Math.round(desk.left), deskRight: Math.round(desk.right), width: Math.round(rect.width), text: node.textContent };
}

    await closeFinishedPages();
    /* ---------- the fourth part, first half: the search of the titles, the two dialogs in Arabic and in French ---------- */
    await check('the search of the titles: it waits for a pause in the typing and asks once, counts what it found, goes with the state, says so when nothing is found, and stays through a fetch', async () => {
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      await openDesk(page);
      const box = page.locator(DESK + ' #rf-coding-review-search');
      assert.equal(await box.getAttribute('placeholder'), '搜索题名');
      /* Where the box sits: in the row of the filters, after the two of them. */
      const place = await page.evaluate(selector => {
        const row = document.querySelector(selector + ' .rf-coding-review-filters');
        const parts = [...row.children].map(node => { const rect = node.getBoundingClientRect(); return {left: Math.round(rect.left), top: Math.round(rect.top), width: Math.round(rect.width), right: Math.round(rect.right)}; });
        return { parts, deskRight: Math.round(document.querySelector(selector).getBoundingClientRect().right) };
      }, DESK);
      note('the row of the filters: state, source, search', place);
      assert.equal(place.parts.length, 3, 'state, source and search in one row');
      assert.ok(Math.abs(place.parts[2].top - place.parts[0].top) < 30, 'on the same line as the filters at 1440: ' + JSON.stringify(place.parts));
      assert.ok(place.parts[2].left >= place.parts[1].right, 'the box comes after the two filters');
      assert.ok(place.parts[2].right <= place.deskRight, 'and does not run past the desk');
      /* Typed with short pauses between the keys: one request when the typing pauses. */
      const before = sentTo(page, '/coding/review/cells?').length;
      const foundBy = async query => (await must(coded.base + '/coding/review/cells?offset=0&limit=50&q=' + encodeURIComponent(query), { token: owner.token })).total;
      const found = await foundBy('report 3');
      assert.ok(found > 1 && found < CODED_COUNT, 'the words match some of the reports: ' + found);
      await box.click();
      await page.keyboard.type('report 3', { delay: 60 });
      await listRangeIs(page, SENTENCES.zh.range(1, found, found));
      assert.equal(sentTo(page, '/coding/review/cells?').length - before, 1, 'one request for the whole phrase, after the pause');
      assert.ok(sentTo(page, '/coding/review/cells?').at(-1).path.endsWith('&q=report+3'), 'with the words: ' + sentTo(page, '/coding/review/cells?').at(-1).path);
      assert.equal(await listCount(page), found);
      assert.deepEqual((await page.locator(LIST + ' > li').allTextContents()).filter(text => !text.includes('report 3')), [], 'every record shown holds the words');
      await shot(page, 'coding-review-27a-search-zh');
      /* With the state: the state first, then the words. "report 1" also names the report the
         coders differ on in one cell (the tenth), so something is found under that state too. */
      const filter = page.locator(DESK + ' .rf-coding-review-filters select').first();
      await filter.selectOption('disagreement');
      await box.fill('report 1');
      const both = (await must(coded.base + '/coding/review/cells?offset=0&limit=50&status=disagreement&q=' + encodeURIComponent('report 1'), { token: owner.token })).total;
      assert.ok(both >= 1, 'a report the coders differ on holds the words too: ' + both);
      await listRangeIs(page, SENTENCES.zh.range(1, both, both));
      assert.ok(sentTo(page, '/coding/review/cells?').at(-1).path.endsWith('&status=disagreement&q=report+1'), 'the words follow the state: ' + sentTo(page, '/coding/review/cells?').at(-1).path);
      await filter.selectOption('');
      const some = await foundBy('report 1');
      assert.ok(some > both, 'without the state more reports hold the words');
      await listRangeIs(page, SENTENCES.zh.range(1, some, some));
      /* Nothing found. */
      await box.fill('no such title anywhere');
      assert.equal(await waitStatus(page, '没有符合当前筛选条件的文献', 'nothing found'), '没有符合当前筛选条件的文献。');
      assert.equal(await page.locator(DESK + ' .rf-coding-review-list-pane .rf-coding-review-pager').isHidden(), true, 'no pager row');
      assert.equal(await listCount(page), 0);
      await shot(page, 'coding-review-27b-search-nothing-zh');
      /* The fetch reads the list as it is searched, and the box keeps its words. */
      const again = await foundBy('report 1');
      await box.fill('report 1');
      await listRangeIs(page, SENTENCES.zh.range(1, again, again));
      await quiet(page);
      await page.locator(DESK + ' #rf-coding-review-fetch').click();
      await waitStatus(page, '编码获取完成', 'the fetch is done');
      assert.ok(sentTo(page, '/coding/review/cells?').at(-1).path.endsWith('&q=report+1'), 'the list is read again as it is searched');
      assert.equal(await box.inputValue(), 'report 1', 'the box keeps its words');
      assert.equal(await rangeText(page), SENTENCES.zh.range(1, again, again));
      await shot(page, 'coding-review-27c-search-kept-after-fetch-zh');
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('in Arabic, from right to left: the question and the freeze dialog speak Arabic with nothing left in Chinese, and the line of the keys stays inside the desk', async () => {
      const arabic = await open(browser, owner.token, { language: 'ar' });
      pages.push(arabic);
      await codingPage(arabic, coded);
      await openDesk(arabic);
      assert.equal(await arabic.locator(DESK + ' #rf-coding-review-search').getAttribute('placeholder'), 'البحث في العناوين');
      /* The cells the English check left alone are alike: the question can be asked. */
      await arabic.locator(DESK + ' #rf-coding-review-adopt').click();
      await arabic.locator(ASK + '[open]').waitFor({ state: 'visible', timeout: 12000 });
      const question = await arabic.evaluate(said, ASK);
      note('the question in Arabic', question);
      assert.equal(question.chinese, '', 'nothing left in Chinese in the question');
      assert.equal(question.direction, 'rtl');
      assert.equal(question.buttons.length, 2);
      await shot(arabic, 'coding-review-28a-question-arabic');
      await arabic.keyboard.press('Escape');
      await gone(arabic, ASK, 'the question is closed');
      const counted = await openFreeze(arabic);
      const freeze = await arabic.evaluate(said, FREEZE);
      note('the freeze dialog in Arabic', freeze);
      assert.equal(freeze.chinese, '', 'nothing left in Chinese in the freeze dialog');
      assert.equal(freeze.direction, 'rtl');
      assert.ok(counted.startsWith('55 '), 'the counts are there: ' + counted);
      await shot(arabic, 'coding-review-28b-freeze-arabic');
      await arabic.keyboard.press('Escape');
      await gone(arabic, FREEZE, 'the freeze dialog is closed');
      const hint = await arabic.evaluate(keysLine, DESK);
      note('the line of the keys in Arabic at 1440', hint);
      assert.ok(hint.lines >= 1 && hint.lines <= 2, 'one line, or two: ' + hint.lines);
      assert.ok(hint.left >= hint.deskLeft - 0.5 && hint.right <= hint.deskRight + 0.5, 'it stays inside the desk');
      assert.equal((await arabic.evaluate(deskShown)).chinese, '', 'still nothing in Chinese in the desk');
      await shot(arabic, 'coding-review-28c-desk-arabic');
      await closeDesk(arabic);
      assert.deepEqual(arabic.pageErrors, [], arabic.pageErrors.join('\n'));
    });

    await check('in French: the question and the freeze dialog speak French with nothing left in Chinese', async () => {
      const french = await open(browser, owner.token, { language: 'fr' });
      pages.push(french);
      await codingPage(french, coded);
      await openDesk(french);
      assert.equal(await french.locator(DESK + ' #rf-coding-review-search').getAttribute('placeholder'), 'Chercher un titre');
      await french.locator(DESK + ' #rf-coding-review-adopt').click();
      await french.locator(ASK + '[open]').waitFor({ state: 'visible', timeout: 12000 });
      const question = await french.evaluate(said, ASK);
      note('the question in French', question);
      assert.equal(question.chinese, '', 'nothing left in Chinese in the question');
      assert.ok(question.text.includes('« Tous les codeurs sont d’accord. »'), 'the reason is quoted in French');
      await shot(french, 'coding-review-29a-question-french');
      await french.keyboard.press('Escape');
      await gone(french, ASK, 'the question is closed');
      const counted = await openFreeze(french);
      const freeze = await french.evaluate(said, FREEZE);
      note('the freeze dialog in French', freeze);
      assert.equal(freeze.chinese, '', 'nothing left in Chinese in the freeze dialog');
      assert.ok(counted.startsWith('55 rapports × 3 champs = 165 cellules'), 'the counts are there: ' + counted);
      await shot(french, 'coding-review-29b-freeze-french');
      await french.keyboard.press('Escape');
      await gone(french, FREEZE, 'the freeze dialog is closed');
      assert.equal((await french.evaluate(deskShown)).chinese, '', 'still nothing in Chinese in the desk');
      await closeDesk(french);
      assert.deepEqual(french.pageErrors, [], french.pageErrors.join('\n'));
    });

    await check('on a phone in Arabic: the line of the keys wraps inside the desk and the search box is as wide as the window at most', async () => {
      const phone = await open(browser, owner.token, { language: 'ar', width: 390, height: 844 });
      pages.push(phone);
      await codingPage(phone, coded);
      await openDesk(phone);
      const hint = await phone.evaluate(keysLine, DESK);
      note('the line of the keys in Arabic on the phone', hint);
      assert.ok(hint.lines >= 2 && hint.lines <= 6, 'a few lines, not a letter a line: ' + hint.lines);
      assert.ok(hint.left >= hint.deskLeft - 0.5 && hint.right <= hint.deskRight + 0.5, 'it stays inside the desk');
      const box = phone.locator(DESK + ' #rf-coding-review-search');
      const place = await box.boundingBox();
      assert.equal(await box.isVisible(), true);
      assert.ok(place.x >= -0.5 && place.x + place.width <= 390.5, 'the search box is as wide as the window at most: ' + JSON.stringify(place));
      await box.fill('report 3');
      await waitFor(phone, ([selector, words]) => [...document.querySelectorAll(selector + ' .rf-coding-review-picker select option')].length > 0
        && [...document.querySelectorAll(selector + ' .rf-coding-review-picker select option')].every(option => option.textContent.includes(words)),
      'the picker holds what was found', { arg: [DESK, 'report 3'] });
      assert.ok((await phone.locator(DESK + ' .rf-coding-review-picker .hint').textContent()).includes('11'), 'and counts it');
      await shot(phone, 'coding-review-30-phone-arabic-search-390');
      await closeDesk(phone);
      assert.deepEqual(phone.pageErrors, [], phone.pageErrors.join('\n'));
    });

    await closeFinishedPages();
    /* The cell whose review result was changed between the second and the third version, and the
       report it belongs to: the other languages compare the same two versions. */
    let comparedCell = null;
    await check('the frozen versions in Chinese: the list groups the versions by their name and marks the latest of each; a version opens with the value and the reason of its cells and goes to the version before it; the comparison of two versions tells the four numbers and lists the difference', async () => {
      /* One reviewed cell gets another value, and two more versions are frozen through the
         interface: the third of "First pass", which differs from the second in that one cell, and
         the first of another name. */
      const table = await must(coded.base + '/coding/review/cells?offset=0&limit=100', { token: owner.token });
      const record = table.items.find(one => one.fields.some(field => field.name === 'Sample size' && field.status === 'consensus'));
      const sized = record.fields.find(field => field.name === 'Sample size');
      const was = String(sized.consensus.value);
      await must(coded.base + '/coding/consensus/batch', { method: 'POST', token: owner.token, body: {
        cells: [{ item_key: record.item_key, field_key: sized.field_key, value: 121, rater_record_ids: [], source: { page: 'coding_review' } }],
        reason: 'Counted again.' } });
      const latest = await must(coded.base + '/coding/review/latest-consensus', { token: owner.token });
      for (const name of ['First pass', 'Final cut']) {
        await must(coded.base + '/coding/freezes', { method: 'POST', token: owner.token, body: { name, consensus_ids: latest.cells.map(cell => cell.consensus_id) } });
      }
      const listed = await versions(coded, owner.token);
      note('the versions the server lists now', listed.freezes.map(row => [row.id, row.name, row.version, row.n_items, row.n_fields, row.n_records, row.frozen_by_display]));
      assert.deepEqual(listed.freezes.map(row => [row.name, row.version]), [['Final cut', 1], ['First pass', 1], ['First pass', 2], ['First pass', 3]]);
      const [final, first, second, third] = listed.freezes;
      const scale = row => `${row.n_items} 篇 · ${row.n_fields} 个字段 · ${row.n_records} 格`;
      const digest = row => row.content_sha256.slice(0, 6) + '…';
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      await openDesk(page);
      await openRecords(page);
      assert.equal(await page.locator(RECORDS + ' h3').textContent(), '冻结记录');
      assert.deepEqual((await page.locator(RECORDS + ' .rf-coding-review-versions th').allTextContents()).map(text => text.trim()), ['名称', '版本', '冻结人', '时间', '规模', '校验码']);
      const rows = await listRows(page);
      note('the rows of the list', rows);
      assert.equal(rows.length, 2, 'one group for each name');
      assert.deepEqual(rows[0], [['Final cut', '第 1 版 最新', final.frozen_by_display, clock(final.created_at), scale(final), digest(final)]]);
      assert.deepEqual(rows[1], [
        ['First pass', '第 3 版 最新', third.frozen_by_display, clock(third.created_at), scale(third), digest(third)],
        ['第 2 版 已有第 3 版', second.frozen_by_display, clock(second.created_at), scale(second), digest(second)],
        ['第 1 版 已有第 3 版', first.frozen_by_display, clock(first.created_at), scale(first), digest(first)]]);
      assert.equal(await page.evaluate(selector => document.activeElement?.tagName, RECORDS), 'H3', 'the focus is on the title');
      await shot(page, 'coding-review-31a-versions-list-zh');
      /* The third version. */
      const title = coded.titles[coded.keys.indexOf(record.item_key)];
      comparedCell = { was, title };
      await openVersion(page, 1, '第 3 版');
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-records-view:not([hidden]) > p.hint').textContent(),
        ['First pass · 第 3 版', `${third.frozen_by_display} 冻结`, clock(third.created_at), scale(third), `校验码 ${digest(third)}`].join(' · '));
      assert.equal(await page.locator(RECORDS + ' #rf-coding-review-compare').isEnabled(), true, 'the comparison can open');
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-actions button').nth(1).isVisible(), true, 'the second version is before it');
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-actions button').nth(2).isVisible(), false, 'no version after the third');
      await page.locator(RECORDS + ' .rf-coding-review-picker select').selectOption({ label: title });
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-detail-head').textContent(), title);
      assert.match(await page.locator(RECORDS + ' .rf-coding-review-picker .hint').textContent(), /^第 \d+ \/ \d+ 篇$/);
      let cells = await tableTexts(page, '.rf-coding-review-version');
      note('the cells of the report in the third version', cells);
      assert.deepEqual(cells[0], ['字段', '核对结果', '理由']);
      assert.ok(cells.some(row => row[0] === 'Sample size' && row[1] === '121' && row[2] === 'Counted again.'),
        'the changed cell with its value and its reason: ' + JSON.stringify(cells));
      await shot(page, 'coding-review-31b-version-zh');
      /* The version before it holds the cell as it was. */
      await page.locator(RECORDS + ' .rf-coding-review-actions button').nth(1).click();
      await versionStated(page, 'First pass · 第 2 版');
      await page.locator(RECORDS + ' .rf-coding-review-picker select').selectOption({ label: title });
      cells = await tableTexts(page, '.rf-coding-review-version');
      assert.ok(cells.some(row => row[0] === 'Sample size' && row[1] === was), 'the cell as it was: ' + JSON.stringify(cells));
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-actions button').nth(2).isVisible(), true, 'the third version is after it');
      /* Back to the third version: its comparison is with the second, the one before it under the same name. */
      await page.locator(RECORDS + ' .rf-coding-review-actions button').nth(2).click();
      await versionStated(page, 'First pass · 第 3 版');
      await page.locator(RECORDS + ' #rf-coding-review-compare').click();
      await compareShown(page, '已修改');
      assert.equal(await page.locator(RECORDS + ' h3').textContent(), '与其他版本对比');
      assert.deepEqual((await page.locator(RECORDS + ' .rf-coding-review-filters label > span').allTextContents()).map(text => text.trim()), ['旧版本', '新版本']);
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-filters select').nth(0).locator('option:checked').textContent(), 'First pass · 第 2 版');
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-filters select').nth(1).locator('option:checked').textContent(), 'First pass · 第 3 版');
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-records-view:not([hidden]) > p:not(.hint)').textContent(),
        `未变更 ${third.n_records - 1} 格 · 已修改 1 格 · 新增 0 格 · 已移除 0 格`);
      const differences = await tableTexts(page, '.rf-coding-review-diff');
      note('the differences', differences);
      assert.deepEqual(differences, [['种类', '文献 · 字段', '旧值', '', '新值', '理由'],
        ['已修改', `${title} · Sample size`, was, '→', '121', 'Counted again.']], 'a head names the columns, then the difference');
      await shot(page, 'coding-review-31c-compare-zh');
      /* Another version on the earlier side: compared again with it. */
      await page.locator(RECORDS + ' .rf-coding-review-filters select').nth(0).selectOption({ label: 'Final cut · 第 1 版' });
      await noteShown(page);
      assert.equal(await page.locator(RECORDS + ' p[role="note"]').textContent(), '两个版本的内容完全一致。');
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-records-view:not([hidden]) > p:not(.hint)').textContent(),
        `未变更 ${third.n_records} 格 · 已修改 0 格 · 新增 0 格 · 已移除 0 格`);
      assert.equal(await page.locator(RECORDS + ' .rf-coding-review-diff tr').count(), 0);
      await closeRecords(page);
      assert.equal(await page.locator(DESK + '[open]').count(), 1, 'the desk stays open under it');
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('in English: the list of the versions, one version and the comparison speak English with nothing left in Chinese', async () => {
      const english = await open(browser, owner.token, { language: 'en' });
      pages.push(english);
      await codingPage(english, coded);
      await openDesk(english);
      await openRecords(english);
      const list = await recordsShown(english);
      note('the list of the versions in English', list.text);
      assert.equal(list.title, 'Frozen versions');
      assert.equal(list.chinese, '', 'nothing left in Chinese in the list');
      assert.deepEqual((await english.locator(RECORDS + ' th').allTextContents()).map(text => text.trim()), ['Name', 'Version', 'Frozen by', 'Time', 'Size', 'Checksum']);
      assert.equal((await english.locator(RECORDS + ' .rf-coding-review-versions tbody').nth(1).locator('tr').nth(0).locator('td').nth(1).textContent()).trim(), 'Version 3 Latest');
      assert.equal((await english.locator(RECORDS + ' .rf-coding-review-versions tbody').nth(1).locator('tr').nth(1).locator('td').first().textContent()).trim(), 'Version 2 Superseded by version 3');
      await shot(english, 'coding-review-32a-versions-list-en');
      await openVersion(english, 1, 'Version 3');
      const version = await recordsShown(english);
      assert.equal(version.title, 'Frozen version');
      assert.equal(version.spoken, '', 'nothing left in Chinese in the version, but the reasons the coders wrote');
      assert.match(version.text, /^First pass · version 3 · Frozen by \S+ · \d{2}-\d{2} \d{2}:\d{2} · \d+ records · 3 fields · \d+ cells · Checksum [0-9a-f]{6}…/);
      assert.deepEqual((await tableTexts(english, '.rf-coding-review-version'))[0], ['Field', 'Final value', 'Reason']);
      await shot(english, 'coding-review-32b-version-en');
      await english.locator(RECORDS + ' #rf-coding-review-compare').click();
      await compareShown(english, 'changed');
      const compared = await recordsShown(english);
      assert.equal(compared.title, 'Compare with another version');
      assert.equal(compared.spoken, '', 'nothing left in Chinese in the comparison, but the reasons the coders wrote');
      assert.match(compared.text, /Unchanged \d+ · changed 1 · added 0 · removed 0/);
      const differences = await tableTexts(english, '.rf-coding-review-diff');
      assert.equal(differences.length, 2, 'the head and the one difference');
      assert.deepEqual(differences[0], ['Kind', 'Report · field', 'Old value', '', 'New value', 'Reason'], 'the head speaks English');
      assert.deepEqual(differences[1], ['Changed', `${comparedCell.title} · Sample size`, comparedCell.was, '→', '121', 'Counted again.']);
      await shot(english, 'coding-review-32c-compare-en');
      await closeRecords(english);
      await closeDesk(english);
      assert.deepEqual(english.pageErrors, [], english.pageErrors.join('\n'));
    });

    await check('in Arabic, from right to left: the range of the pager of the desk speaks Arabic, and the list of the versions, one version and the comparison speak Arabic with nothing left in Chinese; the arrow of a difference points the other way', async () => {
      const arabic = await open(browser, owner.token, { language: 'ar' });
      pages.push(arabic);
      await codingPage(arabic, coded);
      await openDesk(arabic);
      await quiet(arabic);
      const range = (await arabic.locator(DESK + ' .rf-coding-review-list-pane .rf-coding-review-pager .hint').textContent()).trim();
      note('the range of the pager in Arabic', range);
      assert.equal(/[A-Za-z]/.test(range), false, 'no English left in the range of the pager: ' + range);
      assert.match(range, /1–50 من 55/);
      await shot(arabic, 'coding-review-33a-desk-pager-arabic');
      await openRecords(arabic);
      const list = await recordsShown(arabic);
      note('the list of the versions in Arabic', list.text);
      assert.equal(list.title, 'سجلات التجميد');
      assert.equal(list.direction, 'rtl');
      assert.equal(list.chinese, '', 'nothing left in Chinese in the list');
      await shot(arabic, 'coding-review-33b-versions-list-arabic');
      await openVersion(arabic, 1, 'الإصدار 3');
      const version = await recordsShown(arabic);
      assert.equal(version.title, 'تفاصيل التجميد');
      assert.equal(version.spoken, '', 'nothing left in Chinese in the version, but the reasons the coders wrote');
      assert.equal(version.direction, 'rtl');
      await shot(arabic, 'coding-review-33c-version-arabic');
      await arabic.locator(RECORDS + ' #rf-coding-review-compare').click();
      await compareShown(arabic, 'تغيّرت');
      const compared = await recordsShown(arabic);
      assert.equal(compared.title, 'المقارنة مع إصدار آخر');
      assert.equal(compared.spoken, '', 'nothing left in Chinese in the comparison, but the reasons the coders wrote');
      const differences = await tableTexts(arabic, '.rf-coding-review-diff');
      note('the differences in Arabic', differences);
      assert.equal(differences.length, 2, 'the head and the one difference');
      assert.deepEqual(differences[0].slice(0, 5), ['النوع', 'التقرير · الحقل', 'القيمة السابقة', '', 'القيمة الجديدة'], 'the head speaks Arabic, with the word of the desk for a report');
      assert.equal(/[A-Za-z]/.test(differences[0][5]), false, 'the word of the reason speaks Arabic too: ' + differences[0][5]);
      assert.equal(differences[1][0], 'تغيّرت');
      assert.equal(differences[1][3], '←', 'from right to left the arrow points from the old value to the new one');
      /* From right to left the head reads from the right: the old value is the third column from
         the right and the new value the third from the left, as the cells of the difference. */
      const columns = await arabic.evaluate(selector => {
        const row = document.querySelector(selector + ' .rf-coding-review-diff tbody tr');
        const head = document.querySelector(selector + ' .rf-coding-review-diff thead tr');
        const middle = cell => { const box = cell.getBoundingClientRect(); return (box.left + box.right) / 2; };
        const cells = [...row.querySelectorAll('td')], heads = [...head.querySelectorAll('th')];
        return [middle(heads[2]) > middle(heads[4]), middle(cells[2]) > middle(cells[4])];
      }, RECORDS);
      assert.deepEqual(columns, [true, true], 'the old value stands on the right in the head and in the difference');
      /* The reason is the user's own words: on a page read from right to left it keeps its own
         direction, so a Latin sentence keeps its full stop on its right. */
      const reason = arabic.locator(RECORDS + ' .rf-coding-review-diff tbody tr td').nth(5);
      assert.equal(await reason.getAttribute('dir'), 'auto');
      assert.equal(await reason.evaluate(node => getComputedStyle(node).direction), 'ltr');
      await shot(arabic, 'coding-review-33d-compare-arabic');
      await closeRecords(arabic);
      await closeDesk(arabic);
      assert.deepEqual(arabic.pageErrors, [], arabic.pageErrors.join('\n'));
    });

    await check('on a window 390 pixels wide: the list of the versions does without the checksum column, and one version and the comparison stay inside the window', async () => {
      const phone = await open(browser, owner.token, { width: 390, height: 844 });
      pages.push(phone);
      await codingPage(phone, coded);
      await openDesk(phone);
      await openRecords(phone);
      assert.equal(await phone.locator(RECORDS + ' th').last().isVisible(), false, 'the checksum column is not shown on a phone');
      assert.equal(await phone.locator(RECORDS + ' th').first().isVisible(), true);
      const inside = async label => {
        const box = await phone.locator(RECORDS).boundingBox();
        assert.ok(box.x >= -0.5 && box.x + box.width <= 390.5, label + ': the dialog is as wide as the window at most: ' + JSON.stringify(box));
      };
      await inside('the list');
      await shot(phone, 'coding-review-34a-versions-phone-390');
      await openVersion(phone, 1, '第 3 版');
      await phone.locator(RECORDS + ' .rf-coding-review-records-view:not([hidden]) > p.hint').waitFor({ state: 'visible', timeout: 12000 });
      assert.equal(await phone.locator(RECORDS + ' .rf-coding-review-version tbody tr').count() > 0, true);
      await inside('the version');
      await shot(phone, 'coding-review-34b-version-phone-390');
      await phone.locator(RECORDS + ' #rf-coding-review-compare').click();
      await compareShown(phone, '已修改');
      await inside('the comparison');
      assert.equal(await phone.locator(RECORDS + ' .rf-coding-review-diff tbody tr').count(), 1);
      await shot(phone, 'coding-review-34c-compare-phone-390');
      /* Narrower than 700px a difference is a card of its own: nothing scrolls sideways, the
         old value, the arrow and the new value share one line (the old one first), the reason
         comes last behind its word. */
      const card = await phone.evaluate(selector => {
        const row = document.querySelector(selector + ' .rf-coding-review-diff tbody tr');
        const cells = [...row.querySelectorAll('td')].map(cell => { const box = cell.getBoundingClientRect(); return {top: Math.round(box.top), left: Math.round(box.left), right: Math.round(box.right), width: Math.round(box.width)}; });
        const box = row.getBoundingClientRect();
        const grid = document.querySelector(selector + ' .rf-coding-review-diff').parentElement;
        return {cells, row: [Math.round(box.left), Math.round(box.right)], scroll: [grid.scrollWidth, grid.clientWidth], layout: getComputedStyle(row).display,
          reasonWord: getComputedStyle(row.querySelectorAll('td')[5], '::before').content,
          headShown: getComputedStyle(document.querySelector(selector + ' .rf-coding-review-diff thead')).display};
      }, RECORDS);
      note('the card of the difference on the phone', card);
      assert.equal(card.layout, 'grid', 'a difference is laid out as a card, not as a row of a table');
      assert.equal(card.headShown, 'none', 'the head of the table is not shown on a phone');
      assert.ok(card.scroll[0] <= card.scroll[1] + 1, 'nothing scrolls sideways: ' + card.scroll.join(' / '));
      assert.ok(card.row[0] >= -0.5 && card.row[1] <= 390.5, 'the card stays inside the window: ' + card.row.join('..'));
      assert.ok(Math.abs(card.cells[2].top - card.cells[4].top) <= 1 && card.cells[2].right <= card.cells[3].left && card.cells[3].right <= card.cells[4].left,
        'the old value, the arrow and the new value share one line, the old one first: ' + JSON.stringify(card.cells.slice(2, 5)));
      assert.ok(card.cells[5].top >= card.cells[4].top + 8, 'the reason comes under the line of the values');
      assert.ok(card.reasonWord.includes('理由'), 'the card says the word of the reason in front of the sentence: ' + card.reasonWord);
      /* The same card from right to left: the old value stands on the right and the new one on
         the left, the arrow points from the old to the new, the word of the reason is Arabic. */
      await phone.evaluate(() => RFLang.set('ar'));
      await waitFor(phone, selector => (document.querySelector(selector + ' h3')?.textContent || '') === 'المقارنة مع إصدار آخر',
        'the comparison speaks Arabic', { arg: RECORDS });
      const fromRight = await phone.evaluate(selector => {
        const row = document.querySelector(selector + ' .rf-coding-review-diff tbody tr');
        const cells = [...row.querySelectorAll('td')].map(cell => { const box = cell.getBoundingClientRect(); return {left: Math.round(box.left), top: Math.round(box.top)}; });
        const grid = document.querySelector(selector + ' .rf-coding-review-diff').parentElement;
        return {cells, arrow: row.querySelectorAll('td')[3].textContent, direction: getComputedStyle(row).direction,
          word: getComputedStyle(row.querySelectorAll('td')[5], '::before').content, scroll: [grid.scrollWidth, grid.clientWidth]};
      }, RECORDS);
      note('the card of the difference from right to left on the phone', fromRight);
      assert.equal(await phone.evaluate(() => document.documentElement.dir), 'rtl');
      assert.equal(fromRight.direction, 'rtl', 'the card is laid out from right to left');
      assert.equal(fromRight.arrow, '←', 'the arrow points from the old value to the new one');
      assert.ok(Math.abs(fromRight.cells[2].top - fromRight.cells[4].top) <= 1 && fromRight.cells[2].left > fromRight.cells[4].left,
        'the old value on the right and the new one on the left, on one line: ' + JSON.stringify(fromRight.cells.slice(2, 5)));
      assert.ok(fromRight.scroll[0] <= fromRight.scroll[1] + 1, 'nothing scrolls sideways from right to left: ' + fromRight.scroll.join(' / '));
      assert.ok(fromRight.word.includes('السبب'), 'the word of the reason speaks Arabic: ' + fromRight.word);
      await shot(phone, 'coding-review-34d-compare-phone-arabic');
      await closeRecords(phone);
      await closeDesk(phone);
      assert.deepEqual(phone.pageErrors, [], phone.pageErrors.join('\n'));
    });

    await closeFinishedPages();
    /* ---------- the extraction panel of the coding page ---------- */

    await check('on the coding page the four inputs of the diagnostic template are on screen under that template only: what the panel hides is out of sight', async () => {
      const page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      const head = page.locator('.rf-extract-head');
      await head.waitFor({ state: 'visible', timeout: 15000 });
      if ((await head.getAttribute('aria-expanded')) !== 'true') await head.click();
      await waitFor(page, () => document.querySelectorAll('#rfXTpl option').length > 1, 'the templates of the panel are listed', { timeout: 15000 });
      /* The row of the four inputs of the diagnostic template is found by what it holds. */
      await page.evaluate(() => {
        for (const row of document.querySelectorAll('#rfExtractPanel .rf-x-row')) {
          const marks = [...row.querySelectorAll('input')].map(input => input.getAttribute('placeholder') || '');
          if (marks.length === 4 && marks.some(text => /index_test/.test(text))) row.id = 'gate-extract-dta-row';
        }
      });
      const row = page.locator('#gate-extract-dta-row');
      assert.equal(await row.count(), 1, 'the row of the four inputs of the diagnostic template is there');
      const templates = await page.locator('#rfXTpl option').evaluateAll(nodes => nodes.map(node => node.value).filter(Boolean));
      note('the templates of the extraction panel', templates);
      assert.ok(templates.includes('diagnostic_2x2') && templates.length >= 4, 'the four templates are offered: ' + JSON.stringify(templates));
      for (const value of templates) {
        await page.evaluate(wanted => {
          const select = document.getElementById('rfXTpl');
          select.value = wanted;
          select.dispatchEvent(new Event('change', { bubbles: true }));
        }, value);
        await page.waitForTimeout(400);
        /* Seen or not seen, as a visitor would: the box of each input, never the attribute alone. */
        const shown = [];
        for (let index = 0; index < 4; index += 1) shown.push(await row.locator('input').nth(index).isVisible());
        if (value === 'diagnostic_2x2') assert.deepEqual(shown, [true, true, true, true], 'under the diagnostic template the four inputs are on screen');
        else assert.deepEqual(shown, [false, false, false, false], `under ${value} the inputs of the diagnostic template are out of sight`);
      }
      /* Everything else the panel hides is out of sight too. */
      const laidOut = await page.evaluate(() => [...document.querySelectorAll('#rfExtractPanel [hidden]')]
        .filter(node => { const box = node.getBoundingClientRect(); return getComputedStyle(node).display !== 'none' && (box.width > 0 || box.height > 0); })
        .map(node => node.tagName.toLowerCase() + '.' + [...node.classList].join('.')));
      assert.deepEqual(laidOut, [], 'nothing that carries "hidden" holds a place on the page');
      await page.locator('.rf-extract-head').click();
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
      await page.context().close();
    });

    await closeFinishedPages();
    /* ---------- the fifth part ---------- */

    await check('the analysis page in Chinese: saving the synthesis offers the frozen versions above the save button, a version that is not the newest of its name says so, and the saved run cites the version chosen', async () => {
      let listed = await versions(coded, owner.token);
      /* By hand, without the checks before: the task has no version, or none with an older one. */
      if (!listed.freezes.some(row => listed.freezes.some(other => other !== row && other.name === row.name))) {
        await freezeThroughApi(coded, owner.token, 'Gate pass');
        await freezeThroughApi(coded, owner.token, 'Gate pass');
        listed = await versions(coded, owner.token);
      }
      const offer = offerOf(listed.freezes, 'zh');
      note('the frozen versions the analysis page offers, and what is expected', {
        versions: listed.freezes.map(row => [row.id, row.name, row.version, row.created_at]), offer });
      await analysisEffects(coded, owner.token);
      page = await open(browser, owner.token);
      pages.push(page);
      await synthesisOn(page, coded);
      await openSavePanel(page);
      note('what the desk saw while the panel was dressed, and whether the saving of a synthesis passes through it', await deskSeen(page));
      assert.deepEqual(await page.evaluate(() => window.RFCodingReview.faults()), [], 'nothing went wrong while the panel was dressed');
      const shown = await page.evaluate(citeShown);
      note('the choice of the frozen version, in Chinese', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel that saves: ' + shown.content);
      assert.equal(shown.title, CITED_WORDS.zh.cited);
      assert.equal(shown.hint, CITED_WORDS.zh.hint);
      assert.deepEqual(shown.options, offer.options);
      assert.equal(shown.chosen, offer.chosen, 'the newest version of a name is chosen to begin with');
      assert.equal(await page.locator(CITE + ' p[role="note"]').isHidden(), true, 'nothing is said about the version chosen to begin with');
      /* The choice sits above the save button, and the button is free. */
      const place = await page.evaluate(selector => {
        const content = document.querySelector(selector + ' .analysis-r-content');
        const block = content.querySelector('.rf-coding-review-cite');
        const save = content.querySelector('button.b-go');
        return { classes: [...content.children].map(node => node.className), blockBottom: Math.round(block.getBoundingClientRect().bottom),
          saveTop: Math.round(save.getBoundingClientRect().top), disabled: save.disabled };
      }, PANEL);
      note('the children of the panel, the bottom of the choice, the top of the save button, whether it is disabled', place);
      assert.deepEqual(place.classes, ['', 'rf-coding-review-cite', 'btn b-go'], 'the explanation, the choice, the save button');
      assert.ok(place.blockBottom <= place.saveTop + 1, 'the choice is above the save button');
      assert.equal(place.disabled, false, 'the save button can be used');
      await shot(page, 'coding-review-35a-analysis-cite-zh');
      /* A version that is not the newest of its name says which one is. */
      assert.ok(offer.superseded, 'the task has a version that is not the newest of its name');
      await page.locator(CITE + ' select').selectOption(String(offer.superseded.id));
      const noted = await page.evaluate(citeShown);
      note('the choice with a version that is not the newest', noted.note);
      assert.equal(noted.noteHidden, false);
      assert.equal(noted.note, CITED_WORDS.zh.newer(offer.latestOfSuperseded.version));
      await shot(page, 'coding-review-35b-analysis-not-latest-zh');
      await page.locator(CITE + ' select').selectOption(offer.chosen);
      assert.equal(await page.locator(CITE + ' p[role="note"]').isHidden(), true, 'the note is gone for the newest version');
      /* Saved with the version chosen: the number goes with the save, and the preview of the run
         ends with the version it cites. */
      const saved = await saveFromPanel(page);
      note('what went to the server to save the synthesis, and the facts of the saved run', saved);
      assert.ok(saved.status >= 200 && saved.status < 300, 'the save went through: ' + saved.status);
      assert.ok(saved.body, 'the body of the save was read');
      assert.equal(saved.body.coding_freeze_id, Number(offer.chosen));
      const chosen = listed.freezes.find(row => String(row.id) === offer.chosen);
      assert.deepEqual(saved.facts.slice(-2), [['dt', CITED_WORDS.zh.cited, null],
        ['dd', CITED_WORDS.zh.option(chosen.name, chosen.version, clock(chosen.created_at)), 'no']], 'the last fact of the run is the version it cites');
      assert.equal(await page.locator(PANEL + ' .rf-coding-review-cite').count(), 0, 'the choice went with the save button');
      assert.deepEqual(saved.faults, [], 'nothing went wrong while the preview was dressed');
      assert.ok(saved.looks.some(line => /cites version \d+: the row was added/.test(line)), 'the desk says it added the row: ' + JSON.stringify(saved.looks));
      await shot(page, 'coding-review-35c-analysis-saved-zh');
      const preview = await must(coded.base + '/analysis/runs/' + encodeURIComponent(saved.runId) + '/reproduction?language=r', { token: owner.token });
      note('what the server keeps of the saved run', { run: saved.runId, freeze: preview.provenance?.coding_freeze });
      assert.equal(preview.provenance?.coding_freeze?.id, Number(offer.chosen), 'the run on the server cites the version');
      await page.keyboard.press('Escape');
      await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the panel is closed', { arg: PANEL });
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('in English: the choice speaks English, and saving with "None" saves without a version: the run cites nothing and its preview has no such fact', async () => {
      const listed = await versions(coded, owner.token);
      const offer = offerOf(listed.freezes, 'en');
      const english = await open(browser, owner.token, { language: 'en' });
      pages.push(english);
      await synthesisOn(english, coded);
      await openSavePanel(english);
      const shown = await english.evaluate(citeShown);
      note('the choice of the frozen version, in English', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel: ' + shown.content);
      assert.equal(shown.title, CITED_WORDS.en.cited);
      assert.deepEqual(shown.options, offer.options);
      assert.equal(shown.chosen, offer.chosen);
      assert.equal(shown.chinese, '', 'nothing is left in Chinese in the choice');
      await shot(english, 'coding-review-36a-analysis-cite-en');
      assert.ok(offer.superseded, 'the task has a version that is not the newest of its name');
      await english.locator(CITE + ' select').selectOption(String(offer.superseded.id));
      assert.equal(await english.locator(CITE + ' p[role="note"]').isVisible(), true);
      assert.equal(await english.locator(CITE + ' p[role="note"]').textContent(), CITED_WORDS.en.newer(offer.latestOfSuperseded.version));
      await english.locator(CITE + ' select').selectOption('');
      assert.equal(await english.locator(CITE + ' p[role="note"]').isHidden(), true, '"None" cites nothing, so nothing is said');
      await shot(english, 'coding-review-36b-analysis-none-en');
      const saved = await saveFromPanel(english);
      note('what went to the server to save the synthesis without a version', saved);
      assert.equal(saved.body && 'coding_freeze_id' in saved.body, false, 'no number of a version goes with the save');
      assert.match(saved.looks.at(-1), /cites no frozen version: no row$/, 'the desk looked at the run and found nothing cited');
      assert.equal(saved.facts.some(([tag, text]) => text === CITED_WORDS.en.cited), false, 'the preview has no fact of a version');
      const preview = await must(coded.base + '/analysis/runs/' + encodeURIComponent(saved.runId) + '/reproduction?language=r', { token: owner.token });
      assert.equal(preview.provenance?.coding_freeze ?? null, null, 'the run on the server cites no version');
      await shot(english, 'coding-review-36c-analysis-saved-en');
      assert.deepEqual(english.pageErrors, [], english.pageErrors.join('\n'));
    });

    await check('in Arabic, from right to left: the choice and its note speak Arabic with nothing left in Chinese', async () => {
      const listed = await versions(coded, owner.token);
      const offer = offerOf(listed.freezes, 'ar');
      const arabic = await open(browser, owner.token, { language: 'ar' });
      pages.push(arabic);
      await synthesisOn(arabic, coded);
      await openSavePanel(arabic);
      const shown = await arabic.evaluate(citeShown);
      note('the choice of the frozen version, in Arabic', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel: ' + shown.content);
      assert.equal(shown.direction, 'rtl', 'the panel reads from right to left');
      assert.equal(shown.title, CITED_WORDS.ar.cited);
      assert.deepEqual(shown.options, offer.options);
      assert.equal(shown.chinese, '', 'nothing is left in Chinese in the choice');
      assert.equal(shown.chosen, offer.chosen);
      await shot(arabic, 'coding-review-37a-analysis-cite-ar');
      assert.ok(offer.superseded, 'the task has a version that is not the newest of its name');
      await arabic.locator(CITE + ' select').selectOption(String(offer.superseded.id));
      assert.equal(await arabic.locator(CITE + ' p[role="note"]').isVisible(), true);
      assert.equal(await arabic.locator(CITE + ' p[role="note"]').textContent(), CITED_WORDS.ar.newer(offer.latestOfSuperseded.version));
      await shot(arabic, 'coding-review-37b-analysis-not-latest-ar');
      assert.deepEqual(arabic.pageErrors, [], arabic.pageErrors.join('\n'));
    });

    await check('on a window 390 pixels wide: the choice of the frozen version stays inside the panel and its note is written under it', async () => {
      const phone = await open(browser, owner.token, { width: 390, height: 844 });
      pages.push(phone);
      await synthesisOn(phone, coded);
      await openSavePanel(phone);
      const listed = await versions(coded, owner.token);
      const offer = offerOf(listed.freezes, 'zh');
      let shown = await phone.evaluate(citeShown);
      note('the choice of the frozen version on the phone', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel: ' + shown.content);
      assert.deepEqual(shown.options, offer.options);
      assert.ok(shown.select.left >= -0.5 && shown.select.left + shown.select.width <= shown.viewport.width + 0.5,
        'the select is as wide as the window at most: ' + JSON.stringify(shown.select));
      await shot(phone, 'coding-review-38a-analysis-cite-phone-390');
      await phone.locator(CITE + ' select').selectOption(String(offer.superseded.id));
      shown = await phone.evaluate(citeShown);
      assert.equal(shown.noteHidden, false);
      assert.equal(shown.note, CITED_WORDS.zh.newer(offer.latestOfSuperseded.version));
      assert.ok(shown.noteRect.left >= -0.5 && shown.noteRect.left + shown.noteRect.width <= shown.viewport.width + 0.5,
        'the note is as wide as the window at most: ' + JSON.stringify(shown.noteRect));
      await shot(phone, 'coding-review-38b-analysis-not-latest-phone-390');
      assert.deepEqual(phone.pageErrors, [], phone.pageErrors.join('\n'));
    });

    await closeFinishedPages();
    await check('the coding worklist: the adjudicator is offered the shared mode with the button of the desk, a record of its second page opens the desk on that record, and the button opens the desk', async () => {
      page = await benchOf(browser, coded, owner.token);
      pages.push(page);
      await openWorklist(page);
      let shown = await page.evaluate(worklistShown);
      note('the coding worklist of the adjudicator, in the coding mode', shown);
      assert.equal(shown.mode, 'coding');
      assert.deepEqual(shown.options, ['coding=数据提取与编码', 'appraisal=文献评价', 'shared=' + CITED_WORDS.zh.shared], 'the adjudicator is offered the shared mode');
      assert.ok(shown.button, 'the button of the desk is in the worklist');
      assert.equal(shown.button.text, CITED_WORDS.zh.openDesk);
      assert.equal(await page.locator(WORKLIST + ' #rf-coding-review-open').isHidden(), true, 'not shown in the coding mode');
      await shot(page, 'coding-review-39a-worklist-coding-zh');
      await page.locator(WORKLIST + ' select').first().selectOption('shared');
      await worklistListed(page);
      shown = await page.evaluate(worklistShown);
      note('the coding worklist of the adjudicator, in the shared mode', shown);
      assert.equal(shown.mode, 'shared');
      assert.equal(await page.locator(WORKLIST + ' #rf-coding-review-open').isVisible(), true, 'the button of the desk shows in the shared mode');
      await shot(page, 'coding-review-39b-worklist-shared-zh');
      /* To the second page of the worklist, and from there into the desk: the desk turns to the
         page that holds the record. */
      const next = page.locator(WORKLIST + ' > .row > button').nth(1);
      assert.equal(await next.isEnabled(), true, 'the worklist has a second page: more records than one page holds');
      await next.click();
      await page.waitForFunction(selector => !/载入|Loading/.test(document.querySelector(selector + ' p[role="status"]').textContent), WORKLIST, { timeout: 10000 });
      const before = page.reviewRequests.length;
      const title = (await page.evaluate(worklistShown)).rows[0];
      assert.ok(title, 'the worklist lists a record on this page');
      const cellsRead = expecting(page, response => new URL(response.url()).pathname.endsWith('/coding/review/cells'), { timeout: 20000 });
      await page.locator(WORKLIST + ' ul > li > button', { hasText: title }).first().click();
      await cellsRead;
      await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the worklist is closed', { arg: WORKLIST });
      /* The desk opened from the record first asked who may open (access); its answer was back
         before the page of the desk was read, so the dialog is up by the time the cells answer
         has arrived. */
      await page.locator(DESK + '[open]').waitFor({ state: 'visible', timeout: 12000 });
      /* The desk reads the page of its opening, then the page that holds the record: wait for a
         list that is not loading any more with the record on screen. */
      await waitFor(page, selector => {
        const desk = document.querySelector(selector);
        return desk.querySelectorAll('.rf-coding-review-list > li').length > 0
          && !/载入|Loading/.test(desk.querySelector('p[role="status"]').textContent)
          && (desk.querySelector('.rf-coding-review-detail-head')?.textContent || '') !== '';
      }, 'the desk opened from the worklist has read its page and shows the record', { arg: DESK });
      const desk = await page.evaluate(deskShown);
      note('the desk opened from the worklist', { status: desk.status, range: await rangeText(page), title: await page.locator(DESK + ' .rf-coding-review-detail-head').textContent(),
        asked: page.reviewRequests.slice(before).map(request => request.method + ' ' + request.path) });
      assert.equal(await page.locator(DESK + ' .rf-coding-review-detail-head').textContent(), title, 'the desk is on the record clicked');
      assert.deepEqual(page.reviewRequests.slice(before).filter(request => request.path.includes('/workspace-worklist') === false && !request.path.includes('/coding/review/')).map(request => request.path), [],
        'nothing else than the review routes was asked');
      await shot(page, 'coding-review-39c-desk-from-worklist-zh');
      await closeDesk(page);
      /* The button of the desk closes the worklist and opens the desk. */
      await openWorklist(page);
      await page.locator(WORKLIST + ' select').first().selectOption('shared');
      /* The button of the worklist asks who may open (access) before the desk opens: wait for
         the answer of this click before the dialog. */
      const allowed = expecting(page, response => new URL(response.url()).pathname.endsWith(ACCESS), { timeout: 20000 });
      await page.locator(WORKLIST + ' #rf-coding-review-open').click();
      await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the worklist is closed', { arg: WORKLIST });
      await allowed;
      await page.locator(DESK + '[open]').waitFor({ state: 'visible', timeout: 12000 });
      assert.equal(await deskOpen(page), true, 'the desk opened by its button');
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('the coding worklist: a coder of the team and a task that is not a team task have no shared mode and no button of the desk', async () => {
      for (const [who, task, why] of [[member, coded, 'a coder of the team'], [owner, personal, 'a task that is not a team task']]) {
        const opened = await benchOf(browser, task, who.token);
        pages.push(opened);
        await openWorklist(opened);
        const shown = await opened.evaluate(worklistShown);
        note('the coding worklist for ' + why, shown);
        assert.deepEqual(shown.options, ['coding=数据提取与编码', 'appraisal=文献评价'], why + ': no shared mode');
        assert.equal(await opened.locator(WORKLIST + ' #rf-coding-review-open').isHidden(), true, why + ': no button of the desk');
        assert.equal(shown.mode, 'coding');
        await shot(opened, 'coding-review-40-worklist-' + (who === member ? 'coder' : 'personal') + '-zh');
        await opened.context().close().catch(() => {});
      }
    });

    await closeFinishedPages();
    /* ---------- the sixth part ---------- */

    await check('in Chinese: the panel that saves the dependent GLS offers the frozen versions right above the row of its save button, the version frozen last of all is chosen to begin with, and the run it saves cites that version', async () => {
      const effects = await designedEffects(coded, owner);
      note('the effects with a design the panel of the two models reads', effects.map(row => [row.result_id, row.study_id, row.outcome, !!row.design]));
      const listed = await versionsOf(coded, owner);
      const offer = offerOf(listed.freezes, 'zh');
      page = await open(browser, owner.token);
      pages.push(page);
      await complexPanelOn(page, coded, 'dependent-gls');
      assert.deepEqual(await page.evaluate(() => window.RFCodingReview.faults()), []);
      const shown = await page.evaluate(citeShown);
      note('the choice of the frozen version in the panel of the dependent GLS, in Chinese', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel: ' + shown.content);
      assert.equal(shown.title, CITED_WORDS.zh.cited);
      assert.equal(shown.hint, CITED_WORDS.zh.hint);
      assert.deepEqual(shown.options, offer.options);
      assert.equal(shown.chosen, offer.chosen, 'the newest version of a name is chosen to begin with');
      assert.equal(await page.locator(CITE + ' select').isVisible(), true);
      assert.equal(await page.locator(CITE + ' p[role="note"]').isVisible(), false, 'nothing is said about the version chosen to begin with');
      const place = await page.evaluate(aboveTheSave);
      note('what stands right above the row of the save button of the dependent GLS', place);
      assert.equal(place.aboveClass, 'rf-coding-review-cite', 'the choice is right above the row of the save button');
      assert.equal(place.last, true, 'the row of the save button is still the last one of the form');
      assert.ok(place.aboveBottom <= place.rowTop + 1, 'nothing stands between the choice and the row of the button');
      await shot(page, 'coding-review-41a-gls-cite-zh');
      /* A version that is not the newest of its name says which one is. */
      assert.ok(offer.superseded, 'the task has a version that is not the newest of its name');
      await page.locator(CITE + ' select').selectOption(String(offer.superseded.id));
      assert.equal(await page.locator(CITE + ' p[role="note"]').isVisible(), true);
      assert.equal(await page.locator(CITE + ' p[role="note"]').textContent(), CITED_WORDS.zh.newer(offer.latestOfSuperseded.version));
      await page.locator(CITE + ' select').selectOption(offer.chosen);
      assert.equal(await page.locator(CITE + ' p[role="note"]').isVisible(), false, 'nothing is said for the newest version');
      /* Saved with the version chosen: its number goes with the request of the model, and the run
         on the server cites it. */
      const saved = await saveFromModel(page, 'dependent-gls');
      note('what went to the server to save the dependent GLS, and what the panel says', { status: saved.status, body: saved.body, said: saved.said });
      assert.ok(saved.status >= 200 && saved.status < 300, 'the save went through: ' + saved.status + ' ' + saved.said);
      assert.equal(saved.body.coding_freeze_id, Number(offer.chosen), 'the number of the version chosen goes with the save');
      assert.deepEqual(Object.keys(saved.body).sort(), ['coding_freeze_id', 'construct_confirmed', 'design_columns', 'design_effect_ids',
        'design_matrix', 'effect_refs', 'expected_design_revisions', 'measure', 'working_covariance'].sort(), 'nothing else is added to the request of the model');
      assert.equal(saved.body.effect_refs.length, effects.length, 'every effect read is saved');
      const preview = await must(coded.base + '/analysis/runs/' + encodeURIComponent(saved.runId) + '/reproduction?language=r', { token: owner.token });
      note('what the server keeps of the saved run of the dependent GLS', { run: saved.runId, freeze: preview.provenance?.coding_freeze });
      assert.equal(preview.provenance?.coding_freeze?.id, Number(offer.chosen), 'the run on the server cites the version');
      assert.deepEqual(saved.faults, [], 'nothing went wrong while the panel was dressed');
      await shot(page, 'coding-review-41b-gls-saved-zh');
      await closePanel(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('in English: the panel that saves the multilevel model speaks English, and saving with "None" saves without a version: the run cites nothing', async () => {
      await designedEffects(coded, owner);
      const listed = await versionsOf(coded, owner);
      const offer = offerOf(listed.freezes, 'en');
      const english = await open(browser, owner.token, { language: 'en' });
      pages.push(english);
      await complexPanelOn(english, coded, 'multilevel-reml');
      const shown = await english.evaluate(citeShown);
      note('the choice of the frozen version in the panel of the multilevel model, in English', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel: ' + shown.content);
      assert.equal(shown.title, CITED_WORDS.en.cited);
      assert.deepEqual(shown.options, offer.options);
      assert.equal(shown.chosen, offer.chosen);
      assert.equal(shown.chinese, '', 'nothing is left in Chinese in the choice');
      await shot(english, 'coding-review-42a-multilevel-cite-en');
      await english.locator(CITE + ' select').selectOption('');
      assert.equal(await english.locator(CITE + ' p[role="note"]').isHidden(), true, '"None" cites nothing, so nothing is said');
      const saved = await saveFromModel(english, 'multilevel-reml');
      note('what went to the server to save the multilevel model without a version', { status: saved.status, body: saved.body, said: saved.said });
      assert.ok(saved.status >= 200 && saved.status < 300, 'the save went through: ' + saved.status + ' ' + saved.said);
      assert.equal(saved.body && 'coding_freeze_id' in saved.body, false, 'no number of a version goes with the save');
      assert.deepEqual(Object.keys(saved.body).sort(), ['construct_confirmed', 'effect_refs', 'expected_design_revisions', 'measure', 'working_covariance'].sort());
      const preview = await must(coded.base + '/analysis/runs/' + encodeURIComponent(saved.runId) + '/reproduction?language=r', { token: owner.token });
      assert.equal(preview.provenance?.coding_freeze, null, 'the run on the server cites nothing');
      assert.deepEqual(saved.faults, []);
      await shot(english, 'coding-review-42b-multilevel-saved-en');
      await closePanel(english);
      assert.deepEqual(english.pageErrors, [], english.pageErrors.join('\n'));
    });

    await check('in Arabic, from right to left: the choice in the panel of the dependent GLS speaks Arabic with nothing left in Chinese, and a version that is not the newest says so in Arabic', async () => {
      await designedEffects(coded, owner);
      const listed = await versionsOf(coded, owner);
      const offer = offerOf(listed.freezes, 'ar');
      const arabic = await open(browser, owner.token, { language: 'ar' });
      pages.push(arabic);
      await complexPanelOn(arabic, coded, 'dependent-gls');
      const shown = await arabic.evaluate(citeShown);
      note('the choice of the frozen version in the panel of the dependent GLS, in Arabic', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel: ' + shown.content);
      assert.equal(shown.direction, 'rtl', 'the panel reads from right to left');
      assert.equal(shown.title, CITED_WORDS.ar.cited);
      assert.deepEqual(shown.options, offer.options);
      assert.equal(shown.chinese, '', 'nothing is left in Chinese in the choice');
      assert.ok(offer.superseded, 'the task has a version that is not the newest of its name');
      await arabic.locator(CITE + ' select').selectOption(String(offer.superseded.id));
      assert.equal(await arabic.locator(CITE + ' p[role="note"]').isVisible(), true);
      assert.equal(await arabic.locator(CITE + ' p[role="note"]').textContent(), CITED_WORDS.ar.newer(offer.latestOfSuperseded.version));
      await shot(arabic, 'coding-review-43-gls-cite-ar');
      await closePanel(arabic);
      assert.deepEqual(arabic.pageErrors, [], arabic.pageErrors.join('\n'));
    });

    await check('on a window 390 pixels wide: the choice in the panel of the multilevel model stays inside the panel and the window', async () => {
      await designedEffects(coded, owner);
      const phone = await open(browser, owner.token, { width: 390, height: 844 });
      pages.push(phone);
      await complexPanelOn(phone, coded, 'multilevel-reml');
      const shown = await phone.evaluate(citeShown);
      note('the choice of the frozen version in the panel of the multilevel model, on a phone', shown);
      assert.equal(shown.exists, true, 'the choice is in the panel: ' + shown.content);
      assert.ok(shown.block.width > 0 && shown.block.left >= 0 && shown.block.left + shown.block.width <= shown.viewport.width + 1,
        'the choice is inside the window: ' + JSON.stringify(shown.block));
      assert.ok(shown.select.width > 0 && shown.select.left >= 0 && shown.select.left + shown.select.width <= shown.viewport.width + 1,
        'the dropdown is inside the window: ' + JSON.stringify(shown.select));
      assert.equal(await phone.locator(CITE + ' select').isVisible(), true);
      await shot(phone, 'coding-review-44-multilevel-cite-390');
      await closePanel(phone);
      assert.deepEqual(phone.pageErrors, [], phone.pageErrors.join('\n'));
    });

    await closeFinishedPages();
    await check('a member who was given the role of the reviewer loses it: the save from the panel that still offers the choice is refused with 403 and the choice goes from the panel; the entry button, the desk, the shared mode of the worklist and the choice on the analysis page are not visible any more', async () => {
      await must(coded.base + '/collaboration/business-role/' + second.userId, { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
      await designedEffects(coded, second);
      const listed = await versionsOf(coded, second);
      const offer = offerOf(listed.freezes, 'zh');
      const theirs = await open(browser, second.token);
      pages.push(theirs);
      await complexPanelOn(theirs, coded, 'dependent-gls');
      const before = await theirs.evaluate(citeShown);
      note('the choice of the frozen version for the member who is a reviewer', before);
      assert.equal(before.exists, true, 'the member with the role of the reviewer is offered the choice');
      assert.equal(await theirs.locator(CITE + ' select').isVisible(), true);
      await shot(theirs, 'coding-review-45a-member-reviewer-zh');
      /* The role is taken away while the panel is open with its choice. */
      await must(coded.base + '/collaboration/business-role/' + second.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
      const verdict = await must(coded.base + ACCESS, { token: second.token });
      note('the entry verdict of the member after the role was taken away', verdict);
      assert.equal(verdict.can_reference_in_analysis, false);
      const refused = await saveFromModel(theirs, 'dependent-gls');
      note('the save that still cited a version, refused', { status: refused.status, body: refused.body, said: refused.said, looks: refused.looks });
      assert.equal(refused.status, 403, 'the save that cites a version is refused: ' + refused.said);
      assert.equal(refused.body.coding_freeze_id, Number(offer.chosen), 'the request still carried the version chosen before');
      assert.ok(refused.said.length > 0, 'the panel says what the server said');
      assert.equal(await theirs.locator(CITE).count(), 0, 'the choice is gone from the panel');
      assert.equal(await theirs.locator(CITE).isVisible(), false, 'the choice is not visible any more');
      assert.match(refused.looks.at(-1), /the choice of a frozen version was taken away/, JSON.stringify(refused.looks));
      assert.deepEqual(refused.faults, [], 'nothing went wrong while that happened');
      await shot(theirs, 'coding-review-45b-member-refused-zh');
      /* The same save goes on without a version. */
      const plain = await saveFromModel(theirs, 'dependent-gls');
      note('the save without a version, after the refusal', { status: plain.status, body: plain.body, said: plain.said });
      assert.ok(plain.status >= 200 && plain.status < 300, 'the save without a version went through: ' + plain.status + ' ' + plain.said);
      assert.equal(plain.body && 'coding_freeze_id' in plain.body, false);
      await closePanel(theirs);
      /* The analysis page opened again offers no choice. */
      await complexPanelOn(theirs, coded, 'multilevel-reml');
      assert.equal(await theirs.locator(CITE).count(), 0, 'no choice in a panel opened after the role was taken away');
      assert.deepEqual(await theirs.evaluate(() => window.RFCodingReview.looks()).then(lines => lines.slice(-1)),
        ['no choice: this account may not cite a frozen version here']);
      await closePanel(theirs);
      /* The coding page: no entry button, and no shared mode in the worklist. */
      const seen = await codingPage(theirs, coded);
      assert.equal(seen.verdict.can_open, false, JSON.stringify(seen.verdict));
      assert.equal(await theirs.locator('#rfCodingReviewEntry').isVisible(), false, 'the entry button is not visible');
      assert.equal(await deskOpen(theirs), false, 'no desk is open');
      await openWorklist(theirs);
      const worklist = await theirs.evaluate(worklistShown);
      note('the coding worklist of the member after the role was taken away', worklist);
      assert.deepEqual(worklist.options, ['coding=数据提取与编码', 'appraisal=文献评价'], 'no shared mode is offered');
      assert.equal(await theirs.locator(WORKLIST + ' #rf-coding-review-open').isVisible(), false, 'no button of the desk');
      await shot(theirs, 'coding-review-45c-member-worklist-zh');
      await theirs.keyboard.press('Escape');
      await waitFor(theirs, selector => !document.querySelector(selector + '[open]'), 'the worklist is closed', { arg: WORKLIST });
      assert.deepEqual(theirs.pageErrors, [], theirs.pageErrors.join('\n'));
    });

    await closeFinishedPages();
    await check('the owner loses the role of the reviewer: the save that cites a version is refused with 403 and the choice goes; the owner keeps the entry button marked read-only, a desk with nothing to write, the shared mode of the worklist, and gets no choice on the analysis page', async () => {
      await designedEffects(coded, owner);
      const listed = await versionsOf(coded, owner);
      const offer = offerOf(listed.freezes, 'zh');
      page = await open(browser, owner.token);
      pages.push(page);
      await complexPanelOn(page, coded, 'dependent-gls');
      assert.equal(await page.locator(CITE + ' select').isVisible(), true, 'the owner who is a reviewer is offered the choice');
      /* The role is taken away while the panel is open with its choice. */
      await must(coded.base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'coder' } });
      const verdict = await must(coded.base + ACCESS, { token: owner.token });
      note('the entry verdict of the owner after the role was taken away', verdict);
      assert.equal(verdict.can_open, true, 'the owner may still look');
      assert.equal(verdict.can_write, false);
      assert.equal(verdict.can_reference_in_analysis, false);
      const refused = await saveFromModel(page, 'dependent-gls');
      note('the save of the owner that still cited a version, refused', { status: refused.status, body: refused.body, said: refused.said, looks: refused.looks });
      assert.equal(refused.status, 403, 'the save that cites a version is refused: ' + refused.said);
      assert.equal(refused.body.coding_freeze_id, Number(offer.chosen));
      assert.equal(await page.locator(CITE).count(), 0, 'the choice is gone from the panel');
      assert.equal(await page.locator(CITE).isVisible(), false, 'the choice is not visible any more');
      assert.deepEqual(refused.faults, []);
      await shot(page, 'coding-review-46a-owner-refused-zh');
      await closePanel(page);
      /* The panel that saves the synthesis, opened after: no choice. */
      await synthesisOn(page, coded);
      await openSavePanel(page);
      assert.equal(await page.locator(CITE).count(), 0, 'no choice in the panel that saves the synthesis');
      assert.equal(await page.locator(CITE).isVisible(), false);
      assert.equal(await page.locator(PANEL + ' .analysis-r-content > button.b-go').isVisible(), true, 'the save button is there, as before the desk');
      await shot(page, 'coding-review-46b-owner-synthesis-no-choice-zh');
      await closePanel(page);
      /* The coding page: the button is marked read-only; the desk opens with nothing to write. */
      const seen = await codingPage(page, coded);
      assert.equal(seen.verdict.can_open, true, JSON.stringify(seen.verdict));
      assert.equal(await page.locator('#rfCodingReviewEntry').isVisible(), true, 'the entry button is there for the owner');
      assert.equal(await page.locator('#rfCodingReviewEntry').textContent(), '编码核对台（只读）');
      await shot(page, 'coding-review-46c-owner-entry-readonly-zh');
      const desk = await openDesk(page);
      note('the desk of the owner who is not a reviewer any more', desk);
      assert.equal(desk.readOnly, true);
      assert.equal(desk.noticeHidden, false, 'the sentence for the owner is said');
      for (const [selector, what] of [['#rf-coding-review-fetch', 'the fetch button'], ['#rf-coding-review-adopt', 'taking every agreed cell'],
        ['#rf-coding-review-freeze', 'the freeze button']]) {
        assert.equal(await page.locator(DESK + ' ' + selector).isVisible(), false, what + ' is not visible');
      }
      assert.equal(await page.locator(DESK + ' #rf-coding-review-records').isVisible(), true, 'the frozen versions can still be looked at');
      await shot(page, 'coding-review-46d-owner-desk-readonly-zh');
      await closeDesk(page);
      /* The worklist: the shared mode is still offered to the owner, who may read the shared list. */
      await openWorklist(page);
      const worklist = await page.evaluate(worklistShown);
      note('the coding worklist of the owner after the role was taken away', worklist);
      assert.deepEqual(worklist.options, ['coding=数据提取与编码', 'appraisal=文献评价', 'shared=' + CITED_WORDS.zh.shared], 'the owner is still offered the shared mode');
      await page.locator(WORKLIST + ' select').first().selectOption('shared');
      await worklistListed(page);
      assert.equal(await page.locator(WORKLIST + ' #rf-coding-review-open').isVisible(), true, 'the button of the desk shows in the shared mode');
      await shot(page, 'coding-review-46e-owner-worklist-shared-zh');
      await page.keyboard.press('Escape');
      await waitFor(page, selector => !document.querySelector(selector + '[open]'), 'the worklist is closed', { arg: WORKLIST });
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await closeFinishedPages();
    await check('when more versions exist than one page of their list holds and the answer of the freeze is lost after the server wrote the version, the desk still says which version it is', async () => {
      assert.equal(browser.contexts().length, 0, 'finished pages must not reload the task during the batch of freezes');
      /* The check before this one took the role of the reviewer away from the owner, and the ones before
         it chose the version frozen last of all out of the versions there were: a hundred new versions
         belong after them. The owner gets the role back to freeze. */
      await must(coded.base + '/collaboration/business-role/' + owner.userId, { method: 'PUT', token: owner.token, body: { business_role: 'reconciler' } });
      /* The list of every version is ordered by name, a hundred on a page, so with more versions than
         that the new one is not on the first page (the case the independent review found with 101
         versions of one name). The versions of that name are asked for instead: counted before the
         request, and the row after that count is read when the answer is lost. */
      const latest = await must(coded.base + '/coding/review/latest-consensus', { token: owner.token });
      const before = await must(coded.base + '/coding/freezes?offset=0&limit=1', { token: owner.token });
      const started = Date.now();
      /* Each of them keeps one reviewed cell only: what matters here is how many versions there are, and
         a version of the whole queue would take a while to write, a hundred times over. */
      const one = latest.cells[0].consensus_id;
      /* The hundred and one requests go out eight at a time instead of one after another: the
         server holds the writes of one task behind its own lock and the store numbers the
         versions inside its write transaction, so every version still takes the next number
         and none is lost; only the wall time of the setup shrinks. */
      for (let from = 0; from < 101; from += 8) {
        await Promise.all(Array.from({ length: Math.min(8, 101 - from) }, () =>
          must(coded.base + '/coding/freezes', { method: 'POST', token: owner.token, body: { name: 'Bulk', consensus_ids: [one] } })));
      }
      const counted = await must(coded.base + '/coding/freezes?name=Bulk&offset=0&limit=1', { token: owner.token });
      note('versions made through the interface for this check', { before: before.total, ofThatName: counted.total, ms: Date.now() - started });
      assert.equal(counted.total, 101, 'a hundred and one versions of that name exist');
      page = await open(browser, owner.token);
      pages.push(page);
      await codingPage(page, coded);
      await openDesk(page);
      await openFreeze(page);
      /* The request is written by the server; its answer is lost on the way back. */
      const writes = url => url.pathname.endsWith('/coding/freezes');
      await page.route(writes, async route => {
        if (route.request().method() !== 'POST') return route.continue();
        await route.fetch();
        await route.abort('failed');
      });
      await page.locator(FREEZE + ' #rf-coding-review-freeze-name').fill('Bulk');
      await page.locator(FREEZE + ' #rf-coding-review-freeze-send').click();
      await gone(page, FREEZE, 'the freeze dialog is closed');
      assert.equal(await waitStatus(page, '已冻结', 'the desk says which version it is'), SENTENCES.zh.freezeDone('Bulk', 102), 'the version was found although it is not on the first page');
      const reads = sentTo(page, '/coding/freezes').filter(request => request.method === 'GET').map(request => request.path.split('/coding/freezes')[1]);
      note('what the page read of the versions for that freeze', reads);
      assert.deepEqual(reads, ['?name=Bulk&offset=0&limit=1', '?name=Bulk&offset=101&limit=1'],
        'the versions of that name are counted before the request and the row after them is read: two reads, whatever the number of versions');
      await shot(page, 'coding-review-46a-freeze-found-beyond-the-first-page-zh');
      await page.unroute(writes);
      const after = await must(coded.base + '/coding/freezes?offset=0&limit=1', { token: owner.token });
      const newest = await must(coded.base + '/coding/freezes?name=Bulk&offset=101&limit=1', { token: owner.token });
      note('the versions the server holds afterwards', { total: after.total, newestOfThatName: newest.freezes.map(row => [row.name, row.version]) });
      assert.equal(after.total, before.total + 102, 'one version more than the hundred and one made beforehand, and no other');
      assert.deepEqual(newest.freezes.map(row => [row.name, row.version]), [['Bulk', 102]], 'the 102nd version of that name');
      await closeDesk(page);
      assert.deepEqual(page.pageErrors, [], page.pageErrors.join('\n'));
    });

    await check('no script error on the way, on every page that was opened', async () => {
      const errors = pages.flatMap((opened, index) => opened.pageErrors.map(message => 'page ' + index + ': ' + message));
      assert.deepEqual(errors, [], errors.join('\n'));
    });
  } finally {
    for (const context of browser.contexts()) await context.close().catch(() => {});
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
