'use strict';
/*
 * The page side of "on any task page you can see that another task is importing" and of the
 * note that an import was matched again (custom_frontend/index.html, custom_frontend/
 * import_history.js):
 *  - a running, queued, finished or failed import of the person shows as one line per task at
 *    the top of every task page, with how far it is; clicking the line opens that task's
 *    import page, also when the person is in that task already (then nothing else would ask
 *    the import page for the progress or the result);
 *  - a finished or failed line is shown until it was seen (the result was seen, which also
 *    happens when the line was opened) and not again after reloading the page; seen in
 *    another tab of the same browser, the line goes away here at once;
 *  - while an import runs the page asks again a second and a half later; with nothing going on
 *    it asks nothing more; after signing out it asks nothing;
 *  - an older server without the route changes nothing;
 *  - the import report and the import history say when an import was matched again;
 *  - the new sentences are in the dictionary in ten languages and in the Arabic table;
 *  - while an import goes on in the background the progress card does not cover the page, so
 *    the task can be changed; while the page waits for the server (the upload, a synchronous
 *    import) the overlay covers the page as before, also after signing out;
 *  - the notice that an import is finished comes at once; the review list is read behind it,
 *    and the import notices are asked for first when the page is entered;
 *  - the report the page drew when an import finished stays while the import history is read
 *    again, also when that read is slow or fails;
 *  - the import history shows, on the row of an import a server restart cut off, the sentence
 *    the server wrote there.
 *
 * The code under test is cut out of index.html and run with a small fake page.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the tests
 * of what was changed are red there.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const root = process.env.RF_CORE_REPO || path.resolve(__dirname, '../..');
const frontend = path.join(root, 'custom_frontend');
const html = fs.readFileSync(path.join(frontend, 'index.html'), 'utf8');
const read = name => fs.readFileSync(path.join(frontend, name), 'utf8');

const start = html.indexOf('/* ---------- 别的任务上看得到「正在导入」：所有任务页上方固定的一小块 ----------');
const end = html.indexOf('/* ---------- （结束）别的任务上的导入提示 ---------- */', start);
assert.ok(start > 0 && end > start, 'the block of the notices must be in index.html');
const script = html.slice(start, end);

const KEYS = ['{0} 正在导入：解析文件（{1}%）', '{0} 正在导入：精确去重（{1}%）', '{0} 正在导入：相似比对（{1}%）',
  '{0} 正在导入：保存结果（{1}%）', '{0} 正在导入：按最新的目录重新比对（{1}%）', '{0} 排队等待处理', '{0} 导入完成',
  '{0} 导入失败：{1}', '导入期间文献目录已更新，系统已按最新目录重新计算。'];
const RUNNING = { job_id: 'job-1', task_id: 'task-a', task_name: 'Task A', status: 'running', phase: 'fuzzy', percent: 45 };
const DONE = { ...RUNNING, status: 'done', phase: 'complete', percent: 100, finished_at: '2026-12-11T05:00:00.000+00:00' };
const FAILED = { ...RUNNING, status: 'failed', finished_at: '2026-12-11T05:00:00.000+00:00',
  error: { status: 400, body: { detail: '解析失败（broken.ris）：认不出这是一条记录' } } };
const T = (text, ...args) => args.length ? text.replace(/\{(\d+)\}/g, (_, index) => String(args[Number(index)])) : text;
const settle = async () => { for (let turn = 0; turn < 50; turn++) await Promise.resolve(); };
/* What the server writes into the history row of an import a restart cut off (custom_backend/import_jobs.py). */
const SERVER_NOTE = /^RESTART_NOTE = "(.+?)"$/m.exec(fs.readFileSync(path.join(root, 'custom_backend/import_jobs.py'), 'utf8'))[1];

/* A fake page: a main area with the block in it, the storage of the browser, the timers. */
function page({ storage } = {}) {
  const make = tag => ({ tag, id: '', children: [], listeners: {}, dataset: {}, attrs: {}, hidden: false,
    textContent: '', className: '', type: '',
    prepend(...nodes) { this.children.unshift(...nodes); }, append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; }, setAttribute(name, value) { this.attrs[name] = value; },
    addEventListener(type, handler) { this.listeners[type] = handler; },
    click() { return this.listeners.click(); } });
  const main = make('main');
  const find = (node, id) => node.id === id ? node : node.children.map(child => find(child, id)).find(Boolean);
  const local = storage || { data: {}, getItem(key) { return this.data[key] || null; }, setItem(key, value) { this.data[key] = value; } };
  const timers = [], calls = { api: [], request: [], pick: [], go: [], load: 0 };
  const S = { user: null, task: { task_id: 'task-b' },
    tasks: [{ task_id: 'task-a', name: 'Task A' }, { task_id: 'task-b', name: 'Task B' }] };
  let answer = [];
  const windowListeners = {};
  const context = { S, T, localStorage: local, runtimeMode: 'server',
    $: selector => selector === '#appMain' ? main : make('div'),
    document: { createElement: make, getElementById: id => find(main, id) || null, addEventListener() {} },
    window: { addEventListener(type, handler) { (windowListeners[type] ||= []).push(handler); } },
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout: () => { timers.length = 0; },
    api: async url => { calls.api.push(url); if (answer instanceof Error) throw answer; return { jobs: answer }; },
    apiRequest: async (url, opts = {}) => {
      calls.request.push([url, opts.answered]);
      throw Object.assign(new Error(opts.answered.body.detail), { status: opts.answered.status });
    },
    pickTask: async (id, opts) => { calls.pick.push([id, opts]); S.task = S.tasks.find(task => task.task_id === id) || null; return true; },
    go: where => { calls.go.push(where); }, loadTasks: async () => { calls.load += 1; } };
  vm.createContext(context);
  vm.runInContext(script, context);
  /* What the browser does in the other tabs of the same browser when the stored "seen" list changed. */
  const storedChange = key => { for (const handler of windowListeners.storage || []) handler({ key }); };
  return { context, S, calls, timers, storedChange, box: () => main.children[0], lines: () => main.children[0].children,
    answer: rows => { answer = rows; },
    login: async () => { S.user = { user_id: 'u1', username: 'alice' }; await context.refreshImportNotices(); } };
}

test('on another task page the block lists a running import with how far it is', async () => {
  const p = page();
  p.answer([RUNNING]);
  await p.login();
  assert.equal(p.box().id, 'importNotices', 'the block sits at the top of the main area, above every task page');
  assert.equal(p.box().hidden, false);
  const [line] = p.lines();
  assert.equal(line.className, 'running');
  assert.equal(line.textContent, 'Task A 正在导入：相似比对（45%）');
  assert.equal(p.S.task.task_id, 'task-b', 'the page stays on the task it was on');
  assert.match(p.calls.api[0], /^\/api\/import-jobs\?since=/);
  const since = new Date(decodeURIComponent(p.calls.api[0].split('since=')[1])).getTime();
  assert.ok(since < Date.now() - 23 * 60 * 60 * 1000, 'it asks about what ended within the last day');
});

/* Execute a real card update between two notice polls. Release its wait and leave the task
   before another update, so the check needs neither a live import nor a timing allowance. */
async function followOnce(p, job, whileWaiting) {
  const ctx = p.context, abort = new AbortController(), card = [];
  if (!ctx.followImportJob) {
    const begin = html.indexOf('async function followImportJob(');
    const end = html.indexOf('let importResumeVersion =', begin);
    assert.ok(begin > 0 && end > begin);
    vm.runInContext(html.slice(begin, end), ctx);
  }
  Object.assign(ctx, {
    watchedImports: new WeakMap(), importAbort: abort, importVersion: 1,
    taskApi: () => '/api/tasks/' + job.task_id, scrQ: () => '', noteImportProgress: () => false,
    setImportBusy: (active, phase, percent) => card.push([phase, percent]),
    askImportJob: async () => { ctx.importVersion++; return job; }
  });
  const flow = ctx.followImportJob(job, { ticket: 1, taskId: p.S.task.task_id, screener: p.S.screener, abort });
  const next = p.timers.findIndex(timer => timer.ms === 350);
  assert.ok(next >= 0);
  const [wait] = p.timers.splice(next, 1);
  if (whileWaiting) await whileWaiting(ctx);
  wait.fn();
  await flow;
  await settle();
  return card;
}

test('a newer detail advances only its matching notice, even if an older list arrives later', async () => {
  const p = page();
  const old = { ...RUNNING, percent: 95 };
  const other = { ...RUNNING, task_id: 'task-b', task_name: 'Task B' };
  const another = { ...RUNNING, job_id: 'job-2' };
  p.answer([old, other, another]);
  await p.login();
  p.S.task = p.S.tasks[0];
  const card = await followOnce(p, { ...old, phase: 'save', percent: 97 });
  assert.deepEqual(card, [['save', 97]]);
  const expected = ['Task A 正在导入：保存结果（97%）', 'Task B 正在导入：相似比对（45%）', 'Task A 正在导入：相似比对（45%）'];
  assert.deepEqual(p.lines().map(row => row.textContent), expected);
  await p.context.refreshImportNotices();
  assert.deepEqual(p.lines().map(row => row.textContent), expected, 'the older list cannot rewind the card update');
  p.answer([DONE]);
  await p.context.refreshImportNotices();
  await followOnce(p, old);
  assert.equal(p.lines()[0].className, 'done', 'a late detail cannot reopen a finished import');
  p.context.rememberImportNotice(DONE);
  await followOnce(p, old);
  assert.ok(p.box().hidden, 'seen notices stay hidden');
});

test('a delayed card uses the more recent notice only for the same user and import', async () => {
  const p = page();
  p.answer([{ ...RUNNING, phase: 'save', percent: 97 }]);
  await p.login();
  p.S.task = p.S.tasks[0];
  assert.deepEqual(await followOnce(p, RUNNING), [['save', 97]]);
  p.S.user = { user_id: 'u2', username: 'bob' };
  p.answer([RUNNING]);
  await p.context.refreshImportNotices();
  assert.equal(p.lines()[0].textContent, 'Task A 正在导入：相似比对（45%）');
  assert.deepEqual(await followOnce(p, RUNNING), [['fuzzy', 45]]);
  p.answer([{ ...RUNNING, job_id: 'job-2', phase: 'parse', percent: 5 }]);
  await p.context.refreshImportNotices();
  await followOnce(p, { ...RUNNING, percent: 90 });
  assert.equal(p.lines()[0].textContent, 'Task A 正在导入：解析文件（5%）');
});

test('the list can advance the visible card while its next poll is pending, but not after cancellation', async () => {
  const p = page();
  p.answer([RUNNING]);
  await p.login();
  p.S.task = p.S.tasks[0];
  const card = await followOnce(p, RUNNING, async ctx => {
    p.answer([{ ...RUNNING, phase: 'save', percent: 97 }]);
    await ctx.refreshImportNotices();
    ctx.importAbort.abort();
    p.answer([{ ...RUNNING, phase: 'save', percent: 98 }]);
    await ctx.refreshImportNotices();
  });
  assert.deepEqual(card, [['fuzzy', 45], ['save', 97]]);
  assert.equal(p.lines()[0].textContent, 'Task A 正在导入：保存结果（98%）');
});

test('the text follows the stage, and an import in line says so', async () => {
  const p = page();
  p.answer([{ ...RUNNING, phase: 'parse', percent: 5 }, { ...RUNNING, phase: 'exact', percent: 10 },
    { ...RUNNING, phase: 'save', percent: 97 }, { ...RUNNING, phase: 'recheck', percent: 60 },
    { ...RUNNING, status: 'queued', phase: 'queued', percent: 0 }]);
  await p.login();
  assert.deepEqual(p.lines().map(line => line.textContent), ['Task A 正在导入：解析文件（5%）', 'Task A 正在导入：精确去重（10%）',
    'Task A 正在导入：保存结果（97%）', 'Task A 正在导入：按最新的目录重新比对（60%）', 'Task A 排队等待处理']);
  assert.equal(p.lines()[4].className, 'queued');
});

test('a task name the server did not send is taken from the task list', async () => {
  const p = page();
  p.answer([{ ...RUNNING, task_name: undefined }]);
  await p.login();
  assert.equal(p.lines()[0].textContent, 'Task A 正在导入：相似比对（45%）');
});

test('clicking a line opens that task\'s import page', async () => {
  const p = page();
  p.answer([RUNNING]);
  await p.login();
  await p.lines()[0].click();
  await settle();
  assert.equal(JSON.stringify(p.calls.pick), JSON.stringify([['task-a', { silent: true }]]),
    'the task is picked quietly, the way the task selector does it');
  assert.deepEqual(p.calls.go, ['import']);
  assert.equal(p.S.task.task_id, 'task-a');
});

test('a finished import is announced once: after it was seen it is gone, also after reloading the page', async () => {
  const storage = { data: {}, getItem(key) { return this.data[key] || null; }, setItem(key, value) { this.data[key] = value; } };
  const first = page({ storage });
  first.answer([RUNNING]);
  await first.login();
  first.answer([DONE]);
  await first.context.refreshImportNotices();
  const [line] = first.lines();
  assert.equal(line.className, 'done');
  assert.equal(line.textContent, 'Task A 导入完成');
  await line.click();
  await settle();
  assert.equal(first.S.task.task_id, 'task-a');
  assert.equal(first.box().hidden, false, 'the line stays until the result was seen');
  first.context.rememberImportNotice(DONE);       // the import page has shown the result (rememberImportJob)
  await settle();
  assert.equal(first.box().hidden, true, 'the line is gone once the result was seen');
  assert.deepEqual(JSON.parse(storage.data.rf_import_notices_seen), { u1: { 'job-1': '2026-12-11T05:00:00.000+00:00' } });
  const second = page({ storage });            // 刷新页面：同一份浏览器存储
  second.answer([DONE]);
  await second.login();
  assert.equal(second.box().hidden, true, 'it is not shown a second time');
});

test('seen in another tab of the same browser: the line goes away here at once, without asking the server', async () => {
  const storage = { data: {}, getItem(key) { return this.data[key] || null; }, setItem(key, value) { this.data[key] = value; } };
  const here = page({ storage }), there = page({ storage });      // 两个标签页，同一个账号，同一份浏览器存储
  for (const tab of [here, there]) { tab.answer([DONE]); await tab.login(); }
  assert.equal(here.box().hidden, false);
  assert.equal(there.box().hidden, false);
  await there.context.rememberImportNotice(DONE);                 // 那边点开、看到了结果
  assert.equal(there.box().hidden, true);
  here.storedChange('something-else-changed');                    // 别的存储变了：不管
  await settle();
  assert.equal(here.box().hidden, false, 'until the browser tells this tab about the list of what was seen');
  const asked = here.calls.api.length;
  here.storedChange('rf_import_notices_seen');                    // 浏览器通知别的标签页：那个清单变了
  await settle();
  assert.equal(here.box().hidden, true, 'the line goes away now, not at the next refresh');
  assert.equal(here.calls.api.length, asked, 'nothing was asked of the server for it');
});

test('already on that task, clicking the line asks the import page for the progress or the result', async () => {
  const p = page();
  p.S.task = p.S.tasks[0];                      // the page is in the importing task itself
  let asked = 0;
  p.context.resumeImportJobs = () => { asked += 1; };
  p.answer([DONE]);
  await p.login();
  await p.lines()[0].click();
  await settle();
  assert.equal(asked, 1, 'no task change happens here, so the import page is asked directly');
  assert.equal(JSON.stringify(p.calls.pick), JSON.stringify([['task-a', { silent: true }]]));
  assert.deepEqual(p.calls.go, ['import']);
});

test('when the task cannot be changed the line stays, and clicking does not count as seen', async () => {
  const p = page();
  p.context.pickTask = async () => false;       // a save or an upload is still in flight
  p.answer([DONE]);
  await p.login();
  await p.lines()[0].click();
  await settle();
  assert.equal(p.box().hidden, false, 'the line is still there to be clicked again');
  assert.deepEqual(p.calls.go, []);
  assert.equal(p.context.localStorage.getItem('rf_import_notices_seen'), null, 'nothing was remembered as seen');
});

test('seeing the result on the import page counts as seen too', async () => {
  const p = page();
  p.answer([DONE]);
  await p.login();
  assert.equal(p.box().hidden, false);
  p.context.rememberImportNotice(DONE);         // rememberImportJob 叫的就是它
  await settle();
  assert.equal(p.box().hidden, true);
  assert.match(html, /function rememberImportJob\(job\) \{[\s\S]{0,700}?rememberImportNotice\(job\);/,
    'the place that remembers a result as shown must also remember the line as seen');
});

test('a failed import says why, with the sentence the import page shows', async () => {
  const p = page();
  p.answer([FAILED]);
  await p.login();
  const [line] = p.lines();
  assert.equal(line.className, 'failed');
  assert.equal(line.textContent, 'Task A 导入失败：解析失败（broken.ris）：认不出这是一条记录');
  assert.equal(p.calls.request[0][1].status, 400, 'the kept answer goes through the usual error handling');
});

test('with no import going on nothing is shown and nothing is asked again soon', async () => {
  const p = page();
  p.answer([DONE]);
  await p.login();                              // 做完的看过了
  p.context.rememberImportNotice(DONE);
  await settle();
  p.answer([DONE]);
  await p.context.refreshImportNotices();
  assert.equal(p.box().hidden, true);
  assert.equal(p.timers.length, 0);
});

test('while an import runs the page asks again a second and a half later, and stops when all is over', async () => {
  const p = page();
  p.answer([RUNNING]);
  await p.login();
  assert.deepEqual(p.timers.map(timer => timer.ms), [1500]);
  await p.timers[0].fn();
  assert.equal(p.calls.api.length, 2);
  p.answer([DONE]);
  await p.context.refreshImportNotices();
  assert.equal(p.timers.length, 0, 'nothing more is asked on its own');
  assert.equal(p.lines()[0].className, 'done');
});

test('after signing out nothing is asked and the block is cleared', async () => {
  const p = page();
  p.answer([RUNNING]);
  await p.login();
  const asked = p.calls.api.length;
  p.S.user = null;
  await p.context.refreshImportNotices();
  assert.equal(p.calls.api.length, asked);
  assert.equal(p.box().hidden, true);
});

test('a page that is not signed in asks nothing', async () => {
  const p = page();
  await p.context.refreshImportNotices();
  assert.deepEqual(p.calls.api, []);
  assert.equal(p.box().hidden, true);
});

test('an older server without the route changes nothing', async () => {
  const p = page();
  p.answer(new Error('404 Not Found'));
  await p.login();
  assert.equal(p.box().hidden, true);
  assert.equal(p.timers.length, 0);
});

test('changing the task takes the import overlay of the previous task away', () => {
  const from = html.indexOf('function resetImportUI() {');
  const to = html.indexOf('/* ---------- 导入在后台做', from);
  assert.ok(from > 0 && to > from, 'resetImportUI must be in index.html');
  const calls = { busy: [], aborted: false, reset: 0 };
  const node = () => ({ style: {}, classList: { remove() {} }, replaceChildren() {}, innerHTML: '' });
  const context = { importVersion: 4, importPromptHtml: '<span>drop</span>',
    importAbort: { abort: () => { calls.aborted = true; } },
    $: () => node(), setImportBusy: active => { calls.busy.push(active); },
    window: { ImportExportWorkspace: { resetPrompt: () => { calls.reset += 1; } } } };
  vm.runInNewContext(html.slice(from, to), context);
  context.resetImportUI();
  assert.equal(context.importVersion, 5, 'the import of the previous task is no longer followed');
  assert.deepEqual(calls, { busy: [false], aborted: true, reset: 1 }, 'its overlay is taken away and the page can be used again');
  context.importAbort = null;
  calls.busy.length = 0;
  context.resetImportUI();
  assert.deepEqual(calls.busy, [false]);
});

test('the import report and the import history say when an import was matched again', () => {
  const from = html.indexOf('function renderImportReport(d) {');
  const to = html.indexOf('const isBatch', from);
  assert.ok(from > 0 && to > from, 'renderImportReport must be in index.html');
  const nodes = {};
  const context = { T, $: selector => nodes[selector] || (nodes[selector] = { textContent: '' }) };
  vm.runInNewContext(`${html.slice(from, to)}\n}`, context);
  context.renderImportReport({ staged: false, rechecked: { again: 1 } });
  assert.match(nodes['#repHint'].textContent, /导入期间文献目录已更新，系统已按最新目录重新计算。$/);
  context.renderImportReport({ staged: false });
  assert.doesNotMatch(nodes['#repHint'].textContent, /中途目录变过/);
  assert.match(read('import_history.js'),
    /if\(r\.rechecked\)section\.append\(text\('p',T\('导入期间文献目录已更新，系统已按最新目录重新计算。'\)\)\)/);
});

test('the new sentences are in the dictionary in ten languages and in the Arabic table, and the page loads both afresh', () => {
  const rows = new Map();
  vm.runInNewContext(read('import_notice_locale.js'), { RFLang: { register: list => list.forEach(row => rows.set(row[0], row)) } });
  assert.deepEqual([...rows.keys()], [...KEYS, SERVER_NOTE],
    'the dictionary of the notices holds the new sentences, then the sentence of a server restart, and nothing else');
  const window = {};
  vm.runInNewContext(read('arabic_locale.js'), { window });
  for (const key of KEYS) {
    assert.ok(rows.has(key), `not in the dictionary: ${key}`);
    assert.equal(rows.get(key).length, 10, key);
    assert.ok(rows.get(key).every(cell => typeof cell === 'string' && cell.trim()), key);
    assert.ok(window.RFArabic.get(key), `not in the Arabic table: ${key}`);
  }
  /* 服务器重启的那一句是服务器写的：词典里拿它原样做键。阿拉伯文留给「十种语言的句子」那一批（现在显示英文）。 */
  assert.equal(rows.get(SERVER_NOTE)?.length, 10, 'the sentence of a server restart is in the dictionary');
  assert.ok(rows.get(SERVER_NOTE).every(cell => typeof cell === 'string' && cell.trim()));
  assert.match(html, /<script src="\.\/import_jobs_locale\.js\?v=20261211-import-jobs"><\/script>\s*<script src="\.\/import_notice_locale\.js\?v=20261212-import-notice-restart"><\/script>/,
    'the dictionary is loaded right after the one of the background import');
  // Several steps of one version change the Arabic table: the page must fetch it afresh whoever
  // bumped its token last, so only the token from before the import notices is ruled out.
  assert.match(html, /<script src="\.\/arabic_locale\.js\?v=(?!20261207-page-arbitration-arabic")[^"]+"><\/script>/);
  assert.match(html, /src="\.\/import_history\.js\?v=(?!20261212-import-history-restart")[^"]+">/,
    'the history script changed too, so the page must fetch it afresh');
});

/* ---------- 导入进行中，遮罩不拦着换任务 ---------- */

/* The code that shows and hides the overlay, cut out of index.html, and around it a page made
   of three parts that cannot be used while the overlay covers the page. */
function busyPage() {
  const from = html.indexOf('function setImportBusy('), to = html.indexOf('function fmtSize(', from);
  assert.ok(from > 0 && to > from, 'the code of the overlay must be in index.html');
  const make = () => {
    const classes = new Set();
    return { hidden: false, inert: false, style: {}, textContent: '', attrs: {}, classes, focused: 0,
      setAttribute(name, value) { this.attrs[name] = value; }, focus() { this.focused += 1; },
      classList: { contains: name => classes.has(name), toggle(name, on) { if (on) classes.add(name); else classes.delete(name); },
        remove: name => classes.delete(name) } };
  };
  const shell = make(), main = make(), toasts = make(), overlay = Object.assign(make(), { hidden: true, attrs: { 'aria-modal': 'true' } });
  const parts = {};
  const context = { importBusyPreviousInert: new Map(), importBusyTimer: null, importBusyStarted: 0,
    importProgressKey: '', importProgressChangedAt: 0, importBusyTick() {}, T,
    performance: { now: () => 0 }, document: { body: { children: [shell, main, toasts, overlay] } },
    $: selector => selector === '#importBusyOverlay' ? overlay : (parts[selector] ||= make()),
    setInterval: () => 1, clearInterval() {} };
  vm.createContext(context);
  vm.runInContext(html.slice(from, to), context);
  return { context, overlay, shell, main, toasts };
}

test('while an import goes on in the background the page stays usable; while the page waits for the server the overlay still covers it', () => {
  const p = busyPage();
  p.context.setImportBusy(true, 'parse', 1);            // 上传文件的那一段，或者同步导入：页面确实在等结果
  assert.equal(p.overlay.hidden, false);
  assert.equal(p.overlay.attrs['aria-modal'], 'true');
  assert.deepEqual([p.shell.inert, p.main.inert, p.toasts.inert], [true, true, true], 'nothing else can be used meanwhile');
  assert.equal(p.overlay.focused, 1, 'the focus is on the overlay');
  p.context.setImportBusy(true, 'fuzzy', 10, false, true);   // 服务器收下了文件：导入转到后台做
  assert.equal(p.overlay.hidden, false, 'how far the import is is still shown');
  assert.deepEqual([p.shell.inert, p.main.inert, p.toasts.inert], [false, false, false],
    'the task list, the sidebar and the notices can be used: no need to stop watching first');
  assert.equal(p.overlay.classes.has('free'), true, 'it is a card in a corner, not a sheet over the page');
  assert.equal(p.overlay.attrs['aria-modal'], 'false', 'the page does not take it for an open dialog: shortcuts work');
  p.context.setImportBusy(true, 'exact', 12, false, true);
  assert.deepEqual([p.shell.inert, p.main.inert], [false, false]);
  p.context.setImportBusy(false);
  assert.equal(p.overlay.hidden, true);
  assert.equal(p.overlay.classes.has('free'), false);
  assert.equal(p.overlay.attrs['aria-modal'], 'true');
  /* The page was opened again while the import goes on: from the start it is the kind that does
     not cover, and the focus stays where the page put it. */
  const again = busyPage();
  again.toasts.inert = true;                           // something else had made this part unusable
  again.context.setImportBusy(true, 'queued', 1, false, true);
  assert.deepEqual([again.shell.inert, again.main.inert, again.toasts.inert], [false, false, true]);
  assert.equal(again.overlay.focused, 0, 'the focus is not pulled away from the page');
  again.context.setImportBusy(true, 'parse', 1);      // the page waits for the server after all
  assert.deepEqual([again.shell.inert, again.main.inert, again.toasts.inert], [true, true, true]);
  again.context.setImportBusy(false);
  assert.deepEqual([again.shell.inert, again.main.inert, again.toasts.inert], [false, false, true],
    'what could not be used before is left as it was');
});

test('only the steps that follow an import in the background show the overlay without covering the page', () => {
  assert.match(html, /if \(job\.status === 'running'\) setImportBusy\(true, job\.phase, job\.percent, noteImportProgress\(job\.phase, job\.percent\), true\);\s*else setImportBusy\(true, 'queued', 1, false, true\);/,
    'while the page follows the job of a background import');
  assert.match(html, /setImportBusy\(true, job\.status === 'running' \? job\.phase : 'queued', job\.status === 'running' \? job\.percent : 1, false, true\);/,
    'and when the page was opened again while the import goes on');
  assert.match(html, /setImportBusy\(true, 'parse', 1\);\s*try \{\s*const request = api\(url, \{ method: 'POST', form: fd/,
    'while the files are uploaded the page waits for the answer of the server, as before');
  assert.match(html, /setImportBusy\(true, p\.phase, p\.percent, noteImportProgress\(p\.phase, p\.percent\)\);/,
    'a synchronous import covers the page until it is done, as before');
  assert.match(html, /#importBusyOverlay\.free \{[^}]*pointer-events:none/, 'the card in the corner does not catch clicks made next to it');
  assert.match(html, /#importBusyOverlay\.free #importBusyCard \{[^}]*pointer-events:auto/, 'its cancel button can still be clicked');
  assert.match(html, /<div id="importBusyOverlay" hidden tabindex="-1" role="dialog" aria-modal="true"/, 'the markup is as before');
});

test('the overlay of an import the page follows goes away also when the person signs out, and stays while a newer follow goes on', async () => {
  const from = html.indexOf('let importResumeVersion = 0;');
  const to = html.indexOf("document.addEventListener('reviewflow:task-context-changed', () => { resumeImportJobs(); });", from);
  assert.ok(from > 0 && to > from, 'resumeImportJobs must be in index.html');
  const calls = { busy: [] };
  const context = { S: { user: { user_id: 'u1' }, task: { task_id: 'task-a' }, screener: 'alice' }, AbortController, importVersion: 3,
    api: async () => ({ jobs: [{ job_id: 'job-1', status: 'running', phase: 'fuzzy', percent: 40, files: [], batch: false }] }),
    taskApi: () => '/api/tasks/task-a', scrQ: () => '', importJobsSeen: () => ({}), rememberImportJob() {}, showFileList() {},
    $: () => ({ style: {} }), toast() {}, T,
    setImportBusy: active => { calls.busy.push(active); },
    /* 跟着看：它自己结束时有人来叫 end；遮罩上的「取消导入」让它停（abort）。 */
    followImportJob: (job, { abort }) => new Promise((resolve, reject) => {
      context.endFollow = resolve;
      abort.signal.addEventListener('abort', () => reject(Object.assign(new Error('stopped following'), { name: 'AbortError' })));
    }) };
  vm.createContext(context);
  vm.runInContext(html.slice(from, to), context);
  const first = context.resumeImportJobs();
  await settle();
  assert.ok(context.importAbort, 'the cancel button of the overlay can stop this following');
  context.S.task = null;                              // 退出登录：跟着看的发现不该看了，结束
  context.endFollow();
  await first;
  assert.deepEqual(calls.busy, [true, false], 'the overlay does not stay over the login page');
  calls.busy.length = 0;
  context.S.task = { task_id: 'task-b' };             // 这个任务的导入在做：页面跟着看
  const second = context.resumeImportJobs();
  await settle();
  const endSecond = context.endFollow;
  const third = context.resumeImportJobs();           // 在这个任务上又点了一下上方那一行：再跟着看一次
  await settle();
  const endThird = context.endFollow;
  endSecond();                                        // 先结束的那一次不动后一次的进度卡
  await second;
  assert.deepEqual(calls.busy, [true, true], 'the overlay of the newer follow stays');
  endThird();
  await third;
  assert.deepEqual(calls.busy, [true, true, false], 'the last one to end takes the overlay away');
});

/* ---------- 「上次导入已完成」的提示先出来，复核列表在后台读 ---------- */

/* importFinished with the page around it: the progress card, the review list (received), the
   progress of the task and the notices of the page. */
function finishedPage(received) {
  const from = html.indexOf('async function importFinished('), to = html.indexOf('/* 问一次后台导入的状态', from);
  assert.ok(from > 0 && to > from, 'importFinished must be in index.html');
  const calls = { toasts: [], events: [], details: [], busy: [], progress: 0, list: 0 };
  const node = () => ({ style: {}, children: [], classList: { add() {} }, append(...nodes) { this.children.push(...nodes); } });
  const parts = {};
  const context = { importVersion: 3, S: { task: { task_id: 'task-a' }, screener: 'alice' }, T,
    $: selector => (parts[selector] ||= node()), el: (tag, props) => ({ tag, text: props.text }), dz: node(), renderImportReport() {},
    setImportBusy: active => { calls.busy.push(active); },
    refreshProgress: () => { calls.progress += 1; return Promise.resolve(); },
    toast: (text, kind) => { calls.toasts.push(text); },
    document: { dispatchEvent: event => { calls.events.push(event.type); calls.details.push(event.detail); } },
    CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options?.detail; } },
    window: { ImportExportWorkspace: { clearQueue() {} }, WorkflowImports: { received: report => { calls.list += 1; return received(report); } } } };
  vm.createContext(context);
  vm.runInContext(html.slice(from, to), context);
  return { context, calls, parts };
}
const FINISHED = { ticket: 3, taskId: 'task-a', screener: 'alice', files: [{ name: 'a.ris' }], batch: false };

test('the notice that the import is finished comes at once; the review list is read behind it', async () => {
  let finishList;
  const p = finishedPage(() => new Promise(resolve => { finishList = resolve; }));     // 大任务的列表要读很久
  const done = p.context.importFinished({ n_imported: 5, exact_duplicate_excess: 1 }, { ...FINISHED, again: true });
  await settle();
  assert.equal(p.calls.list, 1, 'the review list is still asked for');
  assert.deepEqual(p.calls.toasts, ['上次导入已完成。'], 'the notice does not wait for the list');
  assert.deepEqual(p.calls.events, ['reviewflow:import-completed'], 'the import page is told at once too');
  assert.deepEqual(JSON.parse(JSON.stringify(p.calls.details)), [{ report: 'drawn' }],
    'it is told that the report is drawn: the import history must leave it alone');
  assert.deepEqual(p.calls.busy, [false], 'the progress card is gone');
  assert.equal(p.parts['#goScreenBtn'].style.display, '', 'the way to the screening page is open');
  assert.equal(p.calls.progress, 1, 'the progress of the task is read again');
  finishList({});
  await done;
});

test('a review list that cannot be read does not take the notice away and throws nothing; after a task change nothing is shown', async () => {
  const p = finishedPage(async () => { throw new Error('the list could not be read'); });
  await p.context.importFinished({ n_imported: 5, exact_duplicate_excess: 1 }, FINISHED);
  assert.deepEqual(p.calls.toasts, ['导入完成：5 条，精确重复 1 条']);
  assert.equal(p.calls.list, 1);
  const q = finishedPage(() => { throw new Error('must not be asked'); });
  q.context.importVersion = 4;                        // 中途换了任务
  await q.context.importFinished({}, FINISHED);
  assert.deepEqual(q.calls.toasts, []);
  assert.equal(q.calls.list, 0);
});

test('entering the page asks for the import notices first, before the task list is read', async () => {
  const from = html.indexOf('async function enterApp() {'), reading = 'try { await loadTasks(); }';
  const at = html.indexOf(reading, from);
  assert.ok(from > 0 && at > from, 'enterApp must be in index.html');
  const calls = [];
  const node = () => ({ style: {}, textContent: '', title: '', hidden: false, disabled: false, replaceChildren() {} });
  const context = { AUTH_TOKEN: 'token-1', S: { user: null }, T,
    api: async url => { calls.push('asked ' + url); return url === '/api/auth/me' ? { username: 'alice' } : { mode: 'server' }; },
    $: () => node(), clearAuthMessage() {}, el: () => ({}),
    window: { RFAppModules: { ready: async () => {} }, RFAuthAtlas: { setHidden() {} } },
    loadTasks: () => { calls.push('task list'); return new Promise(() => {}); },      // 任务列表还在读
    refreshImportNotices: () => { calls.push('import notices'); return Promise.resolve(); } };
  vm.createContext(context);
  vm.runInContext(html.slice(from, at + reading.length) + ' finally {}\n}', context);
  const entering = context.enterApp();
  await settle();
  assert.deepEqual(calls, ['asked /api/auth/me', 'asked /api/runtime', 'import notices', 'task list'],
    'the import notices are asked for as soon as the page knows it runs on a server');
  assert.equal(context.runtimeMode, 'server');
  assert.equal(typeof entering.then, 'function');
});

/* ---------- 一次导入刚做完：报告留着，导入历史只重读列表 ---------- */

/* The reading of the import history (import_history.js) on a small fake page, with the report
   area as an import that has just finished leaves it. 'answer' says how the request for the
   history ends: 'hold' keeps it waiting until endHistory() is called, 'fail' makes it fail. */
function historyPage(answer, { active = false } = {}) {
  const source = read('import_history.js');
  const from = source.indexOf(' async function load('), to = source.indexOf("document.addEventListener('reviewflow:workspace-changed'", from);
  assert.ok(from > 0 && to > from, 'load must be in import_history.js');
  const nodes = {};
  const node = () => ({ style: {}, children: [], textContent: '', hidden: false, className: '',
    replaceChildren(...items) { this.children = items; }, setAttribute() {}, addEventListener() {} });
  const $ = selector => (nodes[selector] ||= node());
  $('#reportBody').children = ['the report of the finished import'];
  $('#repHint').textContent = '解析与去重完成：';
  $('#goScreenBtn').style.display = '';
  const asked = [];
  const listeners = {};
  let end;
  const context = {
    version: 0, offset: 0, historyScope: 'personal', sharedView: false,
    body: node(), scopeControls: node(), originals: node(), teamTab: node(), personalTab: node(), refresh: node(),
    S: { task: { task_id: 'task-a' }, screener: 'alice', user: { user_id: 1 } },
    taskApi: () => '/api/tasks/task-a', scrQ: () => '?screener=alice',
    api: url => {
      asked.push(url);
      if (!url.includes('/import-history?')) return Promise.resolve({});
      return new Promise((resolve, reject) => {
        end = () => (answer === 'fail' ? reject(new Error('no answer')) : resolve({ imports: [] }));
      });
    },
    window: { WorkflowControls: { settings: () => ({ task_kind: 'personal' }) },
      WorkflowImports: { active: () => active, remember() {} } },
    renderImportReport() { asked.push('the report drawn again from the history'); }, renderPagination() {}, renderShared() {},
    T: text => text, RFLang: { get: () => 'zh-CN' }, $,
    document: { addEventListener(type, handler) { listeners[type] = handler; } },
  };
  vm.createContext(context);
  vm.runInContext(source.slice(from, to), context);
  return { nodes, asked, context, body: context.body,
    announce: detail => listeners['reviewflow:import-completed']({ detail }),
    endHistory: () => end() };
}

test('when an import has just finished the history is read again but the report that was drawn stays, also while that read is slow or fails', async () => {
  const drawn = { report: 'drawn' };
  /* 读得慢：列表还没回来 */
  const slow = historyPage('hold');
  slow.announce(drawn);
  await settle();
  assert.ok(slow.asked.some(url => url.includes('/import-history?')), 'the history is read again');
  assert.deepEqual(slow.nodes['#reportBody'].children, ['the report of the finished import'], 'the report is not cleared');
  assert.equal(slow.nodes['#repHint'].textContent, '解析与去重完成：', 'the line of the report does not say that something is loading');
  assert.equal(slow.nodes['#goScreenBtn'].style.display, '', 'the way to the screening page stays open');
  slow.endHistory();
  await settle();
  assert.ok(!slow.asked.includes('the report drawn again from the history'),
    'the history does not draw its newest row over the report of the import');
  /* 读失败：列表那一块说读不了；报告和它那一行不动 */
  const failing = historyPage('fail');
  failing.announce(drawn);
  await settle();
  failing.endHistory();
  await settle(); await settle();
  assert.equal(failing.body.textContent, '历史加载失败，请重试。', 'the list itself says that it could not be read');
  assert.deepEqual(failing.nodes['#reportBody'].children, ['the report of the finished import'], 'the report is still there');
  assert.equal(failing.nodes['#repHint'].textContent, '解析与去重完成：', 'a history that cannot be read is not written over the report');
  /* 同一件事从别处发来（一条更正改了导入的东西）、或者点了「刷新历史」：照旧把报告区换成最新的一次导入 */
  const elsewhere = historyPage('hold');
  elsewhere.announce(undefined);
  await settle();
  assert.deepEqual(elsewhere.nodes['#reportBody'].children, [], 'without the mark the history takes over the report, as before');
  assert.equal(elsewhere.nodes['#repHint'].textContent, '正在加载…');
  assert.equal(elsewhere.nodes['#goScreenBtn'].style.display, 'none');
  const refreshed = historyPage('hold');
  refreshed.context.load({ type: 'click' });
  await settle();
  assert.deepEqual(refreshed.nodes['#reportBody'].children, [], 'refreshing the history takes over the report, as before');
  /* 一次导入刚做完时发这件事的三处都带着记号 */
  for (const [file, where] of [['index.html', 'importFinished'], ['eric_search.js', 'the ERIC search import'],
    ['zotero_import.js', 'the Zotero import']]) {
    assert.match(read(file), /dispatchEvent\(new CustomEvent\('reviewflow:import-completed', ?\{detail: ?\{report: 'drawn'\}\}\)\)/, where);
  }
  for (const [file, before] of [['import_history', '20261212-import-history-restart'], ['zotero_import', '20261121-dictionary'],
    ['eric_search', '20261102-r11eric1-polish1']]) {
    const loaded = new RegExp(`${file}\\.js\\?v=([^"]+)">`).exec(html);
    assert.ok(loaded, file + ' is loaded by the page');
    assert.notEqual(loaded[1], before, `${file}.js changed, so the page must fetch it afresh`);
  }
});

/* ---------- 导入历史的页面上显示「服务器重启，这次导入没有做完」 ---------- */

/* The personal import history, drawn by the code of import_history.js on a small fake page.
   'zh' shows the Chinese sentences; 'en' goes through the dictionary of the notices. */
function historyText(rows, language) {
  const source = read('import_history.js');
  const from = source.indexOf('for(const batch of result.imports){'), to = source.indexOf('renderPagination(result.next_offset);', from);
  assert.ok(from > 0 && to > from, 'the personal import history must be drawn in import_history.js');
  const dictionary = new Map();
  vm.runInNewContext(read('import_notice_locale.js'), { RFLang: { register: list => list.forEach(row => dictionary.set(row[0], row)) } });
  const english = key => dictionary.get(key)?.[1] ?? `[en]${key}`;
  const make = () => ({ children: [], text: '', className: '', style: {},
    append(...nodes) { this.children.push(...nodes); }, setAttribute() {}, addEventListener() {},
    get textContent() { return [this.text, ...this.children.map(child => typeof child === 'string' ? child : child.textContent)].join(''); },
    set textContent(value) { this.text = String(value); this.children = []; } });
  const text = (tag, value) => { const node = make(); node.text = String(value ?? ''); return node; };
  const el = (tag, props = {}, ...children) => { const node = Object.assign(make(), props); node.append(...children); return node; };
  const body = make();
  const context = { document: { createElement: make }, text, el, dateLabel: value => value, corrections: undefined,
    T: language === 'en' ? english : T, RFLang: { get: () => 'zh-CN' }, window: {}, URL, body };
  vm.createContext(context);
  const draw = vm.runInContext('(function (result) {' + source.slice(from, to) + '})', context);
  draw({ imports: rows, next_offset: null });
  return body.textContent;
}
const RESTART_ENGLISH = 'The server was restarted, so this import did not finish. Please import the file again.';

test('the import history shows, on the row of an import a server restart cut off, the sentence the server wrote there', () => {
  const cutOff = { id: 'row-1', created_at: '2026-12-11 10:00', files: [],
    result: { batch_id: 'batch-1', staged: true, status: 'failed', error: SERVER_NOTE, interrupted: 'server_restarted' } };
  const shown = historyText([cutOff], 'zh');
  assert.ok(shown.includes('导入失败：' + SERVER_NOTE), shown);
  assert.equal(shown.split(SERVER_NOTE).length, 2, 'the sentence is shown once');
  const english = historyText([cutOff], 'en');        // 这句话在词典里：照「导入失败：」那条路一起翻译
  assert.ok(english.includes(`[en]导入失败：${RESTART_ENGLISH}`), english);
  const other = historyText([{ ...cutOff, result: { batch_id: 'batch-2', status: 'failed', error: 'some other reason' } }], 'zh');
  assert.ok(!other.includes('导入失败：'), 'a row that was not cut off shows no reason, as before: ' + other);
});
