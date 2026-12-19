'use strict';
/*
 * The page side of "importing runs in the background" (custom_frontend/index.html):
 *  - the upload says it wants the background way and takes the answer as a raw response;
 *  - a 202 is followed by job number: polled until it ends, then the very same code that
 *    the synchronous answer went through draws the report and opens the batch review;
 *  - a 200 (older server, or the switch is off) is the synchronous result, handled as before;
 *  - a failed job hands the answer the server kept (status and body) to apiRequest, so the
 *    notice is the same sentence as when the synchronous import fails (also the sentence of
 *    the single-file limit);
 *  - an interrupted job is announced with one sentence, not as a failure;
 *  - cancelling stops the polling and says where the result can be found;
 *  - opening the task again finds the import that is still running and follows it; one that
 *    ended and was not seen yet is shown once.
 *
 * The code under test is cut out of index.html and run with a small fake page.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const html = fs.readFileSync(path.join(root, 'custom_frontend/index.html'), 'utf8');
const start = html.indexOf('/* ---------- 导入在后台做：拿到任务号以后按任务号看进度');
const end = html.indexOf("$('#importBusyCancel').addEventListener", start);
assert.ok(start > 0 && end > start, 'the import block must be in index.html');
const script = html.slice(start, end);

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

/* A fake page. `upload` answers the POST; `states` answers the status polls in order. */
function page({ upload, states = [], list = null, seen = {} } = {}) {
  const nodes = {}, toasts = [], polls = [], waits = [], calls = { render: [], received: [], progress: [], refreshed: 0 };
  const handlers = {};
  let clock = 0;
  const context = {
    S: { task: { task_id: 'task-1' }, screener: 'alice', user: { username: 'alice' } },
    T: (text, ...args) => args.length ? text.replace(/\{(\d+)\}/g, (_, index) => String(args[Number(index)])) : text,
    toast: (message, kind) => toasts.push({ message, kind }),
    $: selector => nodes[selector] || (nodes[selector] = {
      style: {}, classList: { add() {}, remove() {} }, textContent: '', hidden: true, append() {} }),
    dz: { classList: { add() {} } },
    el: (tag, attrs) => ({ tag, text: attrs.text }),
    document: { addEventListener: (type, handler) => { handlers[type] = handler; }, dispatchEvent() {} },
    sessionStorage: { store: seen, getItem(key) { return this.store[key] || null; },
      setItem(key, value) { this.store[key] = value; } },
    window: { WorkflowImports: { received: async report => { calls.received.push(report); },
      assign: async () => ['auto'] }, ImportExportWorkspace: { oversize: () => false, clearQueue() {} } },
    WorkflowControls: { error: error => { throw error; } },
    ApiError,
    taskApi: () => '/api/tasks/task-1',
    scrQ: () => '?screener=alice',
    importVersion: 0, importAbort: null,
    showFileList() {}, refreshProgress: async () => { calls.refreshed += 1; },
    renderImportReport: report => { calls.render.push(report); },
    setImportBusy: (active, phase, percent) => { if (active) calls.progress.push([phase, percent]); },
    noteImportProgress: () => false,
    performance: { now: () => (clock += 5000) },
    crypto: { randomUUID: () => '11111111-1111-4111-8111-111111111111' },
    FormData: class { constructor() { this.fields = []; } append(...entry) { this.fields.push(entry); } },
    AbortController,
    CustomEvent: class { constructor(type) { this.type = type; } },
    setTimeout: (fn, ms) => { waits.push(ms); Promise.resolve().then(fn); },
    api: async (url, opts = {}) => {
      if (opts.signal && opts.signal.aborted) throw Object.assign(new Error('aborted'), { name: 'AbortError' });
      if (opts.method === 'POST') return upload(url, opts);
      if (/\/import-progress\//.test(url)) return { phase: 'starting', percent: 1 };   // the old progress file
      assert.match(url, /\/import-jobs(\/|\?|$)/, `only the job is asked: ${url}`);
      polls.push(url);
      if (/\/import-jobs\?/.test(url)) return { jobs: list };
      const next = states.length > 1 ? states.shift() : states[0];
      if (next instanceof Error) throw next;
      return next;
    },
    // The real apiRequest turns a kept answer into the same ApiError the synchronous
    // import produced; here that is the whole fake.
    apiRequest: async (url, opts = {}) => {
      assert.ok(opts.answered, 'the kept answer must go through apiRequest');
      assert.equal(opts.answered.status, 400);
      throw new ApiError(400, opts.answered.body.detail);
    },
  };
  vm.createContext(context);
  vm.runInContext(script, context);
  const settle = async () => { for (let turn = 0; turn < 400; turn++) await Promise.resolve(); };
  return { context, toasts, polls, waits, calls, handlers, settle };
}

const FILES = [{ name: 'a.ris', size: 120 }];
const RESULT = { batch_id: 'batch-1', staged: false, n_imported: 12, exact_duplicate_excess: 2, title_review_pending: 0 };
const RUNNING = { job_id: 'job-1', task_id: 'task-1', status: 'running', phase: 'fuzzy', percent: 40,
  files: FILES, batch: false };
const DONE = { ...RUNNING, status: 'done', phase: 'complete', percent: 100, result: RESULT };

async function run(page) {
  const asking = page.context.realImport(FILES);
  await page.settle();
  await asking;
  await page.settle();
}

test('the upload asks for the background way and is followed by job number until it is done', async () => {
  let posted = null;
  const world = page({
    upload: async (url, opts) => {
      posted = opts;
      return { status: 202, json: async () => ({ job_id: 'job-1', status: 'queued', status_url: '/api/tasks/task-1/import-jobs/job-1' }) };
    },
    states: [{ ...RUNNING, status: 'queued', percent: 0 }, RUNNING, DONE],
  });
  await run(world);
  assert.equal(posted.form.fields.find(([name]) => name === 'in_background')[1], 'true');
  assert.equal(posted.response, true, 'the page must see the status code of the upload');
  assert.ok(posted.signal instanceof AbortSignal);
  assert.ok(world.polls.length >= 3, `polled ${world.polls.length} times`);
  assert.ok(world.polls.every(url => url.endsWith('/import-jobs/job-1?screener=alice')));
  // (the two entries before the 202 came in are the old "uploading" display of the request itself)
  assert.deepEqual(world.calls.progress.filter(([phase]) => phase !== 'parse' && phase !== 'starting'),
    [['queued', 1], ['queued', 1], ['fuzzy', 40]]);
  assert.deepEqual(world.calls.render, [RESULT], 'the report of the result, as after a synchronous import');
  assert.deepEqual(world.calls.received, [RESULT]);
  assert.equal(world.calls.refreshed, 1);
  assert.deepEqual(world.toasts, [{ message: '导入完成：12 条，精确重复 2 条', kind: 'inc' }]);
  assert.equal(JSON.parse(world.context.sessionStorage.store.rf_import_jobs_seen)['task-1'], 'job-1',
    'the result was shown in this page');
  assert.ok(world.waits.every(ms => ms === 350), 'polled every 350 ms as before');
});

test('a 200 from an older server (or with the switch off) is the synchronous result', async () => {
  const world = page({ upload: async () => ({ status: 200, json: async () => RESULT }) });
  await run(world);
  assert.deepEqual(world.polls, [], 'nothing to follow');
  assert.deepEqual(world.calls.render, [RESULT]);
  assert.deepEqual(world.toasts.map(item => item.message), ['导入完成：12 条，精确重复 2 条']);
});

test('a failed job shows the sentence the synchronous import would have shown', async () => {
  const detail = '解析失败（a.ris）：no records found';
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [{ ...RUNNING, status: 'failed', error: { status: 400, body: { detail } } }],
  });
  await run(world);
  assert.deepEqual(world.calls.render, [], 'nothing was imported, no report');
  assert.deepEqual(world.toasts, [{ message: '导入失败：' + detail, kind: 'warn' }]);
});

test('a file over the limit is announced with the same sentence as before', async () => {
  const detail = '文件超过大小上限（100 MB）。';
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [{ ...RUNNING, status: 'failed', error: { status: 413, body: { detail } } }],
  });
  // The default fake insists on 400; here the kept answer is a 413.
  world.context.apiRequest = async (url, opts) => {
    assert.equal(opts.answered.status, 413);
    throw new ApiError(opts.answered.status, opts.answered.body.detail);
  };
  await run(world);
  assert.deepEqual(world.toasts, [{ message: '导入失败：' + detail, kind: 'warn' }]);
});

test('an import the server dropped is announced with one sentence, not as a failure', async () => {
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [{ ...RUNNING, status: 'interrupted', reason: 'server_restarted' }],
  });
  await run(world);
  assert.deepEqual(world.toasts, [{ message: '服务器重启了，这次导入没有完成，请重新导入。', kind: 'warn' }]);
});

/* While the task is being deleted the server answers 409 to everything asked about it;
 * once it is deleted the answer is 404 "the task is not there". */
const DELETING = new ApiError(409, '任务正在被删除，请稍后重试。');
const GONE = new ApiError(404, '任务不存在。');

test('a deleted task is announced with one sentence, also when the page asked during the delete', async () => {
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [RUNNING, DELETING, DELETING, GONE],
  });
  await run(world);
  assert.equal(world.polls.length, 4, 'the two 409s are followed by asking again');
  assert.deepEqual(world.toasts, [{ message: '任务被删除时这次导入停了，没有导入任何文献。', kind: 'warn' }]);
  assert.deepEqual(world.calls.render, []);
});

test('a deleted task is announced the same way when the delete was over before the page asked again', async () => {
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [RUNNING, GONE],
  });
  await run(world);
  assert.deepEqual(world.toasts, [{ message: '任务被删除时这次导入停了，没有导入任何文献。', kind: 'warn' }]);
});

/* On refresh, pickTask changes the selection, increments the generation and aborts the poll.
 * The request for the old task must use its ID, even if another task is now displayed. */
async function changeDuringImport({ resumed = false, visible = false, noOther = false,
                                   refresh = true, reply = GONE, late = '', reopen = false } = {}) {
  const world = page({ upload: async () => ({ status: 202, json: async () => RUNNING }), list: [RUNNING] });
  const ctx = world.context, oldApi = ctx.api;
  const checks = [];
  let beforeSwitch = false;
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const other = { task_id: 'task-2' };
  ctx.S.tasks = [ctx.S.task, other];
  ctx.api = async (url, opts = {}) => {
    if (opts.signal && url.includes('/import-jobs/job-1')) {
      ctx.S.tasks = visible ? [ctx.S.task, other] : noOther ? [] : [other];
      if (refresh) world.handlers['reviewflow:task-list-changed']?.();
      ctx.S.task = noOther ? null : other;
      ctx.importVersion++;
      ctx.importAbort.abort();
      ctx.importAbort = null;
      throw Object.assign(new Error('stopped'), { name: 'AbortError' });
    }
    if (url.includes('/import-jobs?limit=1')) {
      beforeSwitch = ctx.S.task?.task_id === 'task-1';
      checks.push(url);
      if (late) await pending;
      if (late === 'logout') ctx.S.user = null;
      if (late === 'another user') ctx.S.user = { username: 'bob' };
      if (late === 'new import') ctx.importVersion++;
      if (late === 'restored') ctx.S.tasks.push({ task_id: 'task-1' });
      if (reply instanceof Error) throw reply;
      return reply;
    }
    return oldApi(url, opts);
  };
  if (resumed) await ctx.resumeImportJobs();
  else await run(world);
  release();
  await world.settle();
  if (reopen) {
    assert.equal(world.toasts.length, 1);
    await reopenDeletedJob(world);
  } else if (!world.toasts.length) {
    assert.equal(ctx.importJobsSeen()['task-1'], undefined, 'no visible notice means the result is still unseen');
  }
  return { checks, beforeSwitch, toasts: world.toasts };
}

async function reopenDeletedJob(world) {
  const ctx = world.context;
  ctx.S.task = { task_id: 'task-1' };
  ctx.S.tasks = [ctx.S.task];
  const state = { ...RUNNING, status: 'interrupted', reason: 'task_deleted' };
  ctx.api = async () => ({ jobs: [state] });
  await ctx.resumeImportJobs();
  await ctx.resumeImportJobs();
  assert.deepEqual(world.toasts, [{ message: '任务被删除时这次导入停了，没有导入任何文献。', kind: 'warn' }]);
  ctx.api = async () => ({ jobs: [{ ...DONE, job_id: 'job-2' }] });
  await ctx.resumeImportJobs();
  assert.deepEqual(world.calls.render, [RESULT], 'another import still has its own result');
}

test('restoring after the status request saw deletion does not repeat the notice', { timeout: 5000 }, async () => {
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [GONE],
  });
  await run(world);
  assert.equal(world.toasts.length, 1);
  await reopenDeletedJob(world);
});

test('restoring a deleted import that was being followed again is quiet', { timeout: 5000 }, async () => {
  const world = page({ list: [RUNNING], states: [GONE] });
  await world.context.resumeImportJobs();
  assert.equal(world.toasts.length, 1);
  await reopenDeletedJob(world);
});

test('list-first deletion is not announced again when the task returns', { timeout: 5000 }, async () => {
  for (const resumed of [false, true]) {
    await changeDuringImport({ resumed, reopen: true });
  }
});

test('a task switched before polling starts remembers the accepted job on deletion', { timeout: 5000 }, async () => {
  const world = page({ upload: async () => {
    const ctx = world.context;
    ctx.S.task = { task_id: 'task-2' };
    ctx.S.tasks = [ctx.S.task];
    ctx.importVersion++;
    ctx.importAbort.abort();
    return { status: 202, json: async () => ({ job_id: 'job-1' }) };
  } });
  const api = world.context.api;
  world.context.api = async (url, opts) => {
    if (url.includes('/import-jobs?limit=1')) throw GONE;
    return api(url, opts);
  };
  await run(world);
  assert.equal(world.toasts.length, 1);
  await reopenDeletedJob(world);
});

test('deletion before reading the accepted response body remembers only that import', { timeout: 5000 }, async t => {
  // Keep the real response body incomplete until switching tasks aborts the fetch.
  const server = require('node:http').createServer((req, res) => {
    res.writeHead(202, { 'Content-Type': 'application/json', 'X-ReviewFlow-Import-Job-Id': 'job-1' });
    res.write('{"job_id":');
  });
  t.after(() => { server.close(); server.closeAllConnections(); });
  server.listen(0, '127.0.0.1');
  await require('node:events').once(server, 'listening');

  let response;
  const world = page({ upload: async (url, opts) => {
    response = await fetch('http://127.0.0.1:' + server.address().port + url, {
      method: 'POST', signal: opts.signal,
    });
    const ctx = world.context;
    ctx.S.task = { task_id: 'task-2' };
    ctx.S.tasks = [ctx.S.task];
    ctx.importVersion++;
    ctx.importAbort.abort();
    return response;
  } });
  // The fake page normally fast-forwards all timers in microtasks. Let the socket run.
  world.context.setTimeout = fn => setTimeout(fn, 10);
  const api = world.context.api;
  world.context.api = async (url, opts) => {
    if (url.includes('/import-jobs?limit=1')) throw GONE;
    return api(url, opts);
  };
  await run(world);
  assert.equal(response.status, 202);
  assert.equal(world.toasts.length, 1);
  assert.equal(world.context.importJobsSeen()['task-1'], 'job-1');
  await reopenDeletedJob(world);
});

test('when the list switches away first, a deleted task is announced exactly once', async () => {
  for (const resumed of [false, true]) for (const noOther of [false, true]) {
    const { checks, toasts, beforeSwitch } = await changeDuringImport({ resumed, noOther });
    assert.equal(beforeSwitch, true, 'check before the other task starts loading its history');
    assert.deepEqual(toasts, [{ message: '任务被删除时这次导入停了，没有导入任何文献。', kind: 'warn' }]);
    assert.equal(checks.length, 1);
    assert.match(checks[0], /^\/api\/tasks\/task-1\/import-jobs(?:\?|$)/);
  }
});

test('an import aborted before it saw the list update still checks the missing task', async () => {
  const { checks, toasts } = await changeDuringImport({ refresh: false });
  assert.equal(checks.length, 1);
  assert.deepEqual(toasts, [{ message: '任务被删除时这次导入停了，没有导入任何文献。', kind: 'warn' }]);
});

test('a normal switch stops watching quietly, without an extra request for the previous task', async () => {
  for (const resumed of [false, true])
    assert.deepEqual(await changeDuringImport({ resumed, visible: true }), { checks: [], beforeSwitch: false, toasts: [] });
});

test('permission, a missing job and a transient error are not confirmation of deletion', async () => {
  for (const reply of [new ApiError(403, '仅任务参与者可访问该任务。'), new ApiError(404, '找不到这次导入。'),
                       new ApiError(409, '暂时无法确认'), new ApiError(0, '连接中断'), { jobs: [] }]) {
    const { checks, toasts } = await changeDuringImport({ reply });
    assert.equal(checks.length, 1);
    assert.deepEqual(toasts, []);
  }
  const world = page({ upload: async () => ({ status: 202, json: async () => RUNNING }),
    states: [new ApiError(404, '找不到这次导入。')] });
  await run(world);
  assert.deepEqual(world.toasts, [{ message: '导入失败：找不到这次导入。', kind: 'warn' }]);
});

test('a late deletion answer is ignored after logout, a user change, a new import or restoration', async () => {
  for (const late of ['logout', 'another user', 'new import', 'restored']) {
    const { checks, toasts } = await changeDuringImport({ late });
    assert.equal(checks.length, 1);
    assert.deepEqual(toasts, []);
  }
});

test('a delete that was refused ends nothing: the page goes on following the import', async () => {
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [RUNNING, DELETING, RUNNING, DONE],
  });
  await run(world);
  assert.deepEqual(world.calls.render, [RESULT]);
  assert.deepEqual(world.toasts, [{ message: '导入完成：12 条，精确重复 2 条', kind: 'inc' }]);
});

test('a 409 that does not go away is reported as before', async () => {
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [RUNNING, ...Array(200).fill(DELETING)],
  });
  const asking = world.context.realImport(FILES);
  for (let turn = 0; turn < 6; turn++) await world.settle();
  await asking.catch(() => {});
  await world.settle();
  assert.deepEqual(world.toasts, [{ message: '导入失败：任务正在被删除，请稍后重试。', kind: 'warn' }]);
  assert.ok(world.polls.length >= 60 && world.polls.length < 70, `asked ${world.polls.length} times`);
});

test('cancelling after the server took the files stops the polling and says where the result will be', async () => {
  let afterCancel = 0;
  const world = page({
    upload: async () => ({ status: 202, json: async () => ({ job_id: 'job-1' }) }),
    states: [...Array(200).fill(RUNNING), DONE],
  });
  const asking = world.context.realImport(FILES);
  await world.settle();
  assert.ok(world.polls.length >= 2, `polled ${world.polls.length} times before cancelling`);
  world.context.importAbort.abort();
  await asking.catch(() => {});
  afterCancel = world.polls.length;
  await world.settle();
  assert.equal(world.polls.length, afterCancel, 'no polling after cancelling');
  assert.deepEqual(world.calls.render, [], 'the result is not drawn by a page that stopped watching');
  assert.equal(world.toasts.length, 1);
  assert.match(world.toasts[0].message, /^已停止查看进度。导入在服务器上继续进行/);
  assert.equal(world.context.importAbort, null);
});

test('cancelling while the files are still being sent keeps the old notice', async () => {
  const world = page({
    upload: (url, opts) => new Promise((resolve, reject) => {
      opts.signal.addEventListener('abort', () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' })));
    }),
  });
  const asking = world.context.realImport(FILES);
  await world.settle();
  world.context.importAbort.abort();
  await asking.catch(() => {});
  await world.settle();
  assert.deepEqual(world.toasts, [{ message: '已取消等待导入结果。已上传的文件可能仍在服务器处理，稍后可在导入批次列表查看。', kind: 'warn' }]);
});

test('opening the task again follows the import that is still running', async () => {
  const world = page({ states: [RUNNING, DONE], list: [RUNNING] });
  await world.handlers['reviewflow:task-context-changed']();
  await world.settle();
  assert.equal(world.polls[0], '/api/tasks/task-1/import-jobs?screener=alice', 'first asks for the recent imports');
  assert.ok(world.polls.length >= 3);
  assert.deepEqual(world.calls.progress[0], ['fuzzy', 40], 'the progress is shown again at once');
  assert.deepEqual(world.calls.render, [RESULT]);
  assert.deepEqual(world.toasts.map(item => item.message), ['导入完成：12 条，精确重复 2 条']);
});

test('an import that ended unseen is shown once when the task is opened again', async () => {
  const world = page({ list: [DONE] });
  await world.handlers['reviewflow:task-context-changed']();
  await world.settle();
  assert.deepEqual(world.calls.render, [RESULT], 'the report of the last import is drawn');
  assert.deepEqual(world.calls.received, [RESULT]);
  assert.deepEqual(world.toasts, [{ message: '上次导入已完成。', kind: 'inc' }]);
  await world.handlers['reviewflow:task-context-changed']();
  await world.settle();
  assert.deepEqual(world.calls.render, [RESULT], 'not a second time');
  assert.equal(world.toasts.length, 1);
});

test('a failure that was not seen yet is announced when the task is opened again', async () => {
  const failed = { ...DONE, status: 'failed', error: { status: 400, body: { detail: '解析失败（a.ris）：no records found' } } };
  const world = page({ list: [failed] });
  await world.handlers['reviewflow:task-context-changed']();
  await world.settle();
  assert.deepEqual(world.toasts, [{ message: '导入失败：解析失败（a.ris）：no records found', kind: 'warn' }]);
  assert.deepEqual(world.calls.render, []);
});

test('a task without background imports changes nothing when it is opened', async () => {
  const world = page({ list: [] });
  await world.handlers['reviewflow:task-context-changed']();
  await world.settle();
  assert.deepEqual(world.toasts, []);
  assert.deepEqual(world.calls.render, []);
  // An older server has no such route: that must not disturb opening the task.
  const older = page({ list: null });
  older.context.api = async () => { throw new ApiError(404, '找不到'); };
  await older.handlers['reviewflow:task-context-changed']();
  await older.settle();
  assert.deepEqual(older.toasts, []);
});

test('a second click while the first import is still running sends only the newly selected file', async () => {
  // The import page decides what a click sends. Its helper is cut out of the page script and
  // connected to the real realImport of this file.
  const pageScript = fs.readFileSync(path.join(root, 'custom_frontend/import_export_workspace.js'), 'utf8');
  const helperStart = pageScript.indexOf('const inFlight=new Set();');
  const helperEnd = pageScript.indexOf('function renderQueue(){', helperStart);
  assert.ok(helperStart > 0 && helperEnd > helperStart, 'the import page must decide which files a click sends');
  assert.match(pageScript, /'Parse files and import',\(\)=>startImport\(\)/, 'the button goes through that decision');
  const sent = [], forms = [], releases = [], askings = [];
  const world = page({
    upload: (url, opts) => {
      sent.push(opts.form.fields.filter(([name]) => name === 'file' || name === 'files').map(entry => entry[2]));
      forms.push(opts.form.fields.map(([name]) => name));
      // Every upload stays in the air until the test lets it go.
      return new Promise(resolve => { releases.push(resolve); })
        .then(() => ({ status: 202, json: async () => ({ job_id: 'job-' + sent.length }) }));
    },
    states: [DONE],
  });
  const first = { name: 'a.ris', size: 120 }, second = { name: 'b.ris', size: 130 };
  Object.assign(world.context, { queued: [first], holdLabel: { hidden: true }, hold: { checked: false } });
  // The real page empties its selection when an import is finished; the fake page does the same here.
  world.context.window.ImportExportWorkspace.clearQueue = () => { world.context.queued.length = 0; };
  vm.runInContext(pageScript.slice(helperStart, helperEnd), world.context);
  const click = () => { askings.push(world.context.startImport()); };
  try {
    click();
    await world.settle();
    assert.deepEqual(sent, [['a.ris']], 'the first click sends the selected file');
    world.context.queued.push(second);
    Object.assign(world.context, { holdLabel: { hidden: false }, hold: { checked: true } });
    click();
    await world.settle();
    assert.deepEqual(sent, [['a.ris'], ['b.ris']],
      'the second click sends only the file selected after the first import began');
    assert.ok(forms[1].includes('hold_for_replacement'), 'the replacement option is still passed on');
    click();
    await world.settle();
    assert.equal(sent.length, 2,
      'nothing new is selected while every selected file is already being imported: nothing is sent');
    releases[1]();
    await world.settle();
    assert.deepEqual(world.calls.render, [RESULT], 'the second import is followed to its end');
    assert.deepEqual(world.context.queued, [], 'a finished import empties the selection, as before');
    releases[0]();
    await Promise.all(askings);
    world.context.queued.push(first, second);
    click();
    await world.settle();
    assert.deepEqual(sent, [['a.ris'], ['b.ris'], ['a.ris', 'b.ris']],
      'once nothing is in flight any more, a click sends the whole selection again');
  } finally {
    // Let every import end, also when an assertion above failed: a page that waits forever
    // would keep this process alive.
    for (const release of releases) release();
    await Promise.all(askings.map(asking => Promise.resolve(asking).catch(() => {})));
  }
});

test('the new sentences are registered in ten languages and the page loads the dictionary', () => {
  const rows = fs.readFileSync(path.join(root, 'custom_frontend/import_jobs_locale.js'), 'utf8')
    .split('\n').filter(line => line.trim().startsWith('[')).map(line => JSON.parse(line.trim().replace(/,$/, '')));
  const sources = ['文件已收到，排队等待处理…', '文献目录在比对期间变了，正在按最新的目录重新比对…',
    '已停止查看进度。导入在服务器上继续进行；完成后打开这个任务的「导入」页就能看到结果。', '上次导入已完成。',
    '任务被删除时这次导入停了，没有导入任何文献。', '服务器重启了，这次导入没有完成，请重新导入。'];
  assert.deepEqual(rows.map(row => row[0]), sources);
  for (const row of rows) {
    assert.equal(row.length, 10, row[0]);
    assert.ok(row.every(slot => typeof slot === 'string' && slot.trim()), row[0]);
  }
  assert.match(html, /<script src="\.\/import_jobs_locale\.js\?v=[^"]+"><\/script>/);
  for (const source of sources) assert.ok(html.includes(source), `used by the page: ${source}`);
});
