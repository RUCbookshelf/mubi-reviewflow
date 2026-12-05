'use strict';
/* 编码进度标签（#capCode / #cbSaveProg）只有一个绘制来源：/progress（refreshProgress）。
 * 场景取自两人团队任务：本人已编码 2 篇，全队阶段完成 0 篇，编码队列 6 篇——队列载荷的
 * overall_progress 与保存回执的 progress 都可能和 /progress 不同，标签不得跟着它们走。 */
const test = require('node:test'), assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const ROOT = path.join(__dirname, '../..');
const html = fs.readFileSync(path.join(ROOT, 'custom_frontend/index.html'), 'utf8');
const evidenceSource = fs.readFileSync(path.join(ROOT, 'custom_frontend/workflow_evidence.js'), 'utf8');
const settle = async (rounds = 5) => { for (let index = 0; index < rounds; index++) await new Promise(resolve => setImmediate(resolve)); };

function slice(startMarker, endMarker) {
  const start = html.indexOf(startMarker), end = html.indexOf(endMarker, start);
  assert.ok(start >= 0 && end > start, startMarker);
  return html.slice(start, end);
}

function scene() {
  const nodes = Object.fromEntries(['barScreen', 'barFull', 'barCode', 'capScreen', 'capFull', 'capCode', 'cbSaveProg']
    .map(id => [id, { style: {}, textContent: '' }]));
  Object.assign(nodes, {
    cbForms: { addEventListener() {}, append() {}, replaceChildren() {}, textContent: '' },
    cbSave: { disabled: false, textContent: '', setAttribute() {} },
    cbStatus: { textContent: '' },
  });
  const listeners = {}, calls = [];
  const state = { progress: null, queue: null, receipt: null };
  const control = { dataset: { dim: '1' }, value: 'Lab', type: 'select-one' };
  const ctx = {
    S: { task: { task_id: 'T' }, screener: 'rev', taskVersion: 1, cbIdx: 0, cbQueue: [], codingFormReady: true },
    AUTH_TOKEN: 'token', benchRenderVersion: 0,
    workspacePositions: new Map(), workspacePositionKey: () => 'bench|T|rev',
    loadDims: async () => {}, renderBench: async () => {}, openBenchPdf() {}, syncScreeningNotices() {},
    $: selector => nodes[selector.slice(1)] || null,
    $$: selector => selector === '#cbForms .cb-v' ? [control] : [],
    el: () => ({ append() {} }),
    T: (text, ...args) => text.replace(/\{(\d+)\}/g, (_, index) => args[index]),
    toast() {}, taskApi: () => '/api/tasks/T', scrQ: () => '',
    api: async (url, options) => {
      calls.push({ url: String(url), method: options?.method || 'GET' });
      if (url.includes('/progress')) return state.progress;
      if (url.includes('/work-queue/coding')) return state.queue;
      if (url.includes('/coding/values-batch')) return state.receipt;
      throw new Error('unexpected request ' + url);
    },
    document: {
      addEventListener(type, handler) { (listeners[type] ||= []).push(handler); },
      dispatchEvent(event) { for (const handler of listeners[event.type] || []) handler(event); return true; },
    },
    CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options?.detail; } },
    WorkflowControls: {
      renderAllowed: () => true, guard: async () => true, scope: () => 'T|rev|personal', refreshing: () => false,
      version: () => 1, settings: () => ({ stages: { coding: { mode: 'active' } }, task_kind: 'team' }),
      savedWorkChecklist: () => null, item: async () => ({}), queue: async () => state.queue,
      refresh: async () => {}, updateProgress: async () => {}, render: async () => {},
      errorText: error => String(error), error: error => { throw error; }, reason: reason => String(reason),
    },
    WorkspaceUndo: { isBusy: () => false, beginSave() {}, endSave() {} },
  };
  ctx.window = ctx;
  vm.runInNewContext(slice('let progressVersion = 0;', "$('#densitySel').addEventListener"), ctx);
  vm.runInNewContext(slice('let benchPdfOpenVersion = 0;', 'let benchRenderVersion = 0;'), ctx);
  // 仅测试装配注入当前文献；保存动作与事件派发都执行产品代码。
  vm.runInNewContext(evidenceSource.replace('  E.save=async()=>{',
    '  E.__init=item=>{current=item;baseline=signature();};\n  E.save=async()=>{'), ctx);
  return { ctx, nodes, calls, state };
}

const codingQueue = () => ({
  queue: Array.from({ length: 6 }, (_, index) => ({ key: 'K' + index, zotero_key: 'K' + index, writable: true, completed: false })),
  total: 6, pending: 6, skipped_pending: 0,
  scope_progress: { total: 6, completed: 0, pending: 6 },
  overall_progress: { total: 6, completed: 0, pending: 6 },
  policy_version: 1, allowed_sources: [], paused: false,
});
const progress = coding => ({ screening_enabled: true,
  stage1: { total: 8, screened: 8, include: 6 }, stage2: { total: 6, screened: 6, include: 6 }, coding });
const progressCalls = calls => calls.filter(call => call.url.includes('/progress')).length;

test('opening the coding page paints the label from /progress, not from the queue completion count', async () => {
  const { ctx, nodes, state, calls } = scene();
  state.progress = progress({ completed: 2, coded: 2, total: 6, remaining: 4 });
  state.queue = codingQueue();
  await ctx.loadBench();
  await settle();
  assert.equal(nodes.cbSaveProg.textContent, '编码进度 2 / 6');
  assert.equal(nodes.capCode.textContent, '编码进度 2 / 6');
  assert.equal(nodes.barCode.style.width, '33.3%');
  assert.equal(progressCalls(calls), 1, 'the page load reads the progress endpoint once');
});

test('reopening the coding page keeps the same source (reload, member switch)', async () => {
  const { ctx, nodes, state } = scene();
  state.queue = codingQueue();
  state.progress = progress({ completed: 2, coded: 2, total: 6, remaining: 4 });
  await ctx.loadBench();
  await settle();
  state.progress = progress({ completed: 3, coded: 3, total: 6, remaining: 3 });
  await ctx.loadBench();
  await settle();
  assert.equal(nodes.cbSaveProg.textContent, '编码进度 3 / 6');
  assert.equal(nodes.capCode.textContent, '编码进度 3 / 6');
});

test('after a save the label follows /progress again, not the receipt totals', async () => {
  const { ctx, nodes, calls, state } = scene();
  state.progress = progress({ completed: 2, coded: 2, total: 6, remaining: 4 });
  state.queue = codingQueue();
  // the receipt is counted inside the write window: its total can differ from /progress
  state.receipt = { complete: true, evidence: {}, progress: { total: 9, coded: 3, remaining: 6 } };
  const evidence = ctx.window.WorkflowEvidence;
  evidence.__init({ article: { zotero_key: 'K5' }, writable: true, policy_version: 1 });
  state.progress = progress({ completed: 3, coded: 3, total: 6, remaining: 3 });
  assert.equal(await evidence.save(), true);
  await settle();
  assert.equal(nodes.cbSaveProg.textContent, '编码进度 3 / 6');
  assert.equal(nodes.capCode.textContent, '编码进度 3 / 6');
  assert.equal(progressCalls(calls), 1, 'the save refreshes the label from the progress endpoint');
});

test('a single-user task keeps its label (queue completion and own progress agree)', async () => {
  const { ctx, nodes, state } = scene();
  state.queue = { ...codingQueue(), overall_progress: { total: 6, completed: 2, pending: 4 } };
  state.progress = progress({ completed: 2, coded: 2, total: 6, remaining: 4 });
  await ctx.loadBench();
  await settle();
  assert.equal(nodes.cbSaveProg.textContent, '编码进度 2 / 6');
  assert.equal(nodes.capCode.textContent, '编码进度 2 / 6');
});

/* 范围行（.wf-scope-progress）与进度标签同屏：团队任务里它数的是全队已封存的篇数，
 * 文案写明「全队」；单人任务与证据提交队列的文案不变。运行两处真实的绘制代码。 */
const controls = fs.readFileSync(path.join(ROOT, 'custom_frontend/workflow_controls.js'), 'utf8');
const locale = fs.readFileSync(path.join(ROOT, 'custom_frontend/workflow_locale.js'), 'utf8');

function scopeScene(taskKind, mode = 'personal') {
  const hosts = {};
  const tools = stage => hosts[stage] || (hosts[stage] = {
    progress: { textContent: '' }, readonly: { textContent: '' },
    select: { options: [], replaceChildren(option) { this.options = [option]; }, append(option) { this.options.push(option); } },
    querySelector(selector) { return selector === 'select' ? this.select : selector === '.wf-scope-progress' ? this.progress : this.readonly; },
  });
  const counts = { screen: 0, fulltext: 0, coding: 0 };
  const W = { renderAllowed: () => true, clearRecovery() {}, errorText: error => error.message };
  const c = {
    W, S: { task: { task_id: 'A' } }, scope: () => 'A|user', selected: { screen: '', fulltext: '', coding: '' },
    order: 'import', tickets: { ...counts }, progressTickets: { ...counts }, progressApplied: { ...counts }, mode,
    settings: { version: 1, sources: [], task_kind: taskKind }, autoReload: true, pendingStages: new Set(),
    pendingPolicyRefresh: false, queues: {}, items: {}, readOnlyKeys: {}, URLSearchParams, tools,
    queueIndicator: (host, selector) => host.querySelector(selector), queueSelect: (stage, host) => host.select,
    taskApi: () => '/task/A', T: (text, a, b) => text.replace('{0}', a).replace('{1}', b),
    n: (tag, text, attrs) => ({ value: attrs?.value || '' }), el: () => ({}), showSkipPending() {},
    api: async () => ({ policy_version: 1, allowed_sources: [], scope_progress: { completed: 0, total: 6 }, pending: 0 }),
  };
  c.progressModeCurrent = (stage, evidenceOnly) => stage !== 'coding' || (c.mode === 'evidence') === evidenceOnly;
  const start = '  W.queue=async(stage,', end = '  W.item=async(stage,key)=>{';
  vm.runInNewContext(controls.slice(controls.indexOf(start), controls.indexOf(end)) +
    controls.slice(controls.indexOf('  W.updateProgress=async stage=>{'), controls.indexOf('  W.decorateStage=stage=>{')), c);
  return { W, hosts };
}

test('a team task names the team in the scope row at both paint points', async () => {
  const team = scopeScene('team');
  await team.W.queue('coding');
  assert.equal(team.hosts.coding.progress.textContent, 'Scope: team complete 0 / 6');
  await team.W.updateProgress('coding');
  assert.equal(team.hosts.coding.progress.textContent, 'Scope: team complete 0 / 6');
});

test('a single-user or legacy task keeps the scope row text', async () => {
  for (const kind of ['personal', undefined]) {
    const solo = scopeScene(kind);
    await solo.W.queue('coding');
    assert.equal(solo.hosts.coding.progress.textContent, 'Scope: 0 / 6 complete');
    await solo.W.updateProgress('coding');
    assert.equal(solo.hosts.coding.progress.textContent, 'Scope: 0 / 6 complete');
  }
});

test('the shared-evidence queue keeps its own scope row text in a team task', async () => {
  const team = scopeScene('team', 'evidence');
  await team.W.queue('coding', { evidenceOnly: true, url: '/evidence' });
  assert.equal(team.hosts.coding.progress.textContent, 'Evidence scope: 0 / 6 requirements complete');
});

test('the team scope row is translated in every interface language', () => {
  const at = locale.indexOf('"Scope: team complete {0} / {1}"');
  assert.ok(at >= 0, 'the dictionary carries the team scope row');
  const columns = vm.runInNewContext('(' + locale.slice(locale.lastIndexOf('[', at), locale.indexOf(']', at) + 1) + ')');
  assert.equal(columns.length, 10);
  assert.equal(columns[0], '当前范围：全队已完成 {0}／{1}');
  for (const column of columns) {
    assert.match(column, /\{0\}/);
    assert.match(column, /\{1\}/);
  }
});
