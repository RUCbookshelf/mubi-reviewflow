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
 *  - the new sentences are in the dictionary in ten languages and in the Arabic table.
 *
 * The code under test is cut out of index.html and run with a small fake page.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const frontend = path.join(root, 'custom_frontend');
const html = fs.readFileSync(path.join(frontend, 'index.html'), 'utf8');
const read = name => fs.readFileSync(path.join(frontend, name), 'utf8');

const start = html.indexOf('/* ---------- 别的任务上看得到「正在导入」：所有任务页上方固定的一小块 ----------');
const end = html.indexOf('/* ---------- （结束）别的任务上的导入提示 ---------- */', start);
assert.ok(start > 0 && end > start, 'the block of the notices must be in index.html');
const script = html.slice(start, end);

const KEYS = ['{0} 正在导入：解析文件（{1}%）', '{0} 正在导入：精确去重（{1}%）', '{0} 正在导入：相似比对（{1}%）',
  '{0} 正在导入：保存结果（{1}%）', '{0} 正在导入：按最新的目录重新比对（{1}%）', '{0} 排队等待处理', '{0} 导入完成',
  '{0} 导入失败：{1}', '中途目录变过，已按最新的目录自动重算。'];
const RUNNING = { job_id: 'job-1', task_id: 'task-a', task_name: 'Task A', status: 'running', phase: 'fuzzy', percent: 45 };
const DONE = { ...RUNNING, status: 'done', phase: 'complete', percent: 100, finished_at: '2026-12-11T05:00:00.000+00:00' };
const FAILED = { ...RUNNING, status: 'failed', finished_at: '2026-12-11T05:00:00.000+00:00',
  error: { status: 400, body: { detail: '解析失败（broken.ris）：认不出这是一条记录' } } };
const T = (text, ...args) => args.length ? text.replace(/\{(\d+)\}/g, (_, index) => String(args[Number(index)])) : text;
const settle = async () => { for (let turn = 0; turn < 50; turn++) await Promise.resolve(); };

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
  assert.match(nodes['#repHint'].textContent, /中途目录变过，已按最新的目录自动重算。$/);
  context.renderImportReport({ staged: false });
  assert.doesNotMatch(nodes['#repHint'].textContent, /中途目录变过/);
  assert.match(read('import_history.js'),
    /if\(r\.rechecked\)section\.append\(text\('p',T\('中途目录变过，已按最新的目录自动重算。'\)\)\)/);
});

test('the new sentences are in the dictionary in ten languages and in the Arabic table, and the page loads both afresh', () => {
  const rows = new Map();
  vm.runInNewContext(read('import_notice_locale.js'), { RFLang: { register: list => list.forEach(row => rows.set(row[0], row)) } });
  assert.deepEqual([...rows.keys()], KEYS, 'the dictionary of the notices holds the new sentences and nothing else');
  const window = {};
  vm.runInNewContext(read('arabic_locale.js'), { window });
  for (const key of KEYS) {
    assert.ok(rows.has(key), `not in the dictionary: ${key}`);
    assert.equal(rows.get(key).length, 10, key);
    assert.ok(rows.get(key).every(cell => typeof cell === 'string' && cell.trim()), key);
    assert.ok(window.RFArabic.get(key), `not in the Arabic table: ${key}`);
  }
  assert.match(html, /<script src="\.\/import_jobs_locale\.js\?v=20261211-import-jobs"><\/script>\s*<script src="\.\/import_notice_locale\.js\?v=20261211-import-notice"><\/script>/,
    'the new dictionary is loaded right after the one of the background import');
  // Several steps of one version change the Arabic table: the page must fetch it afresh whoever
  // bumped its token last, so only the token from before the import notices is ruled out.
  assert.match(html, /<script src="\.\/arabic_locale\.js\?v=(?!20261207-page-arbitration-arabic")[^"]+"><\/script>/);
  assert.match(html, /src="\.\/import_history\.js\?v=20261211-import-notice-history">/,
    'the history script changed too, so the page must fetch it afresh');
});
