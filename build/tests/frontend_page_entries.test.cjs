'use strict';
/* Page entries over existing endpoints: editing a coding dimension's description,
   revoking a work assignment behind a confirmation, and downloading the search
   strategy appendix (server-named file, final strategies only). The reviewer
   agreement and appraisal export buttons are exercised through the same page
   code (appraisal_workspace.js) via source slices. */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8');

const clicks = [];
function makeNode(tag, attrs = {}, ...children) {
  const node = { tag, children: [], handlers: {}, isConnected: true, style: {} };
  node.append = (...added) => { for (const child of added) if (child) node.children.push(child); };
  node.prepend = (...added) => { for (const child of added.reverse()) if (child) node.children.unshift(child); };
  node.replaceChildren = (...added) => { node.children = added.filter(Boolean); };
  node.addEventListener = (type, handler) => { node.handlers[type] = handler; };
  node.setAttribute = (name, value) => { node[name] = value; };
  node.click = () => {
    if (node.disabled) return;
    clicks.push(node);
    if (node.onclick) node.onclick({ preventDefault() {}, target: node });
    else if (node.handlers.click) node.handlers.click();
  };
  node.focus = () => {};
  node.scrollIntoView = () => {};
  Object.assign(node, attrs);
  node.append(...children);
  return node;
}
// Objects built inside the vm have a different Object prototype; record plain copies.
const plain = value => JSON.parse(JSON.stringify(value));
const el = (tag, attrs, ...children) => makeNode(tag, attrs || {}, ...children);
const walk = (node, visit) => {
  if (!node || typeof node !== 'object') return;
  visit(node);
  for (const child of node.children || []) walk(child, visit);
};
const allNodes = root => { const found = []; walk(root, node => found.push(node)); return found; };
const findButton = (root, label) =>
  allNodes(root).find(node => node.tag === 'button' && (node.text === label || node.textContent === label));
const tick = async turns => { for (let turn = 0; turn < (turns || 4); turn++) await new Promise(resolve => setTimeout(resolve, 0)); };

/* ------------------------------------------------------------------ *
 * Coding scheme: the description of a dimension is editable.
 * ------------------------------------------------------------------ */
function codingSchemeHarness({ dimension, apiOutcome }) {
  const calls = [], toasts = [], confirms = [];
  let nextConfirm = false, nextApi = apiOutcome || null;
  const dimBody = makeNode('tbody');
  const elements = {
    '#dimBody': dimBody, '#addDimBtn': makeNode('button'), '#dimName': makeNode('input'),
    '#dimType': makeNode('select'), '#dimOpts': makeNode('textarea'),
    '#schemeExport2': makeNode('button'), '#schemeImportBtn': makeNode('button'), '#schemeFile': makeNode('input'),
  };
  const context = {
    S: { task: { task_id: 'task-1' }, taskVersion: 3, screener: '' }, AUTH_TOKEN: 'token',
    $: selector => elements[selector] || makeNode('div'), el,
    T: (text, ...args) => args.length ? text.replace(/\{(\d)\}/g, (_, i) => args[Number(i)]) : text,
    toast: (message, kind) => toasts.push({ message, kind }),
    RFConfirm: options => { confirms.push(plain(options)); return Promise.resolve(nextConfirm); },
    api: async (route, options = {}) => {
      calls.push({ route, options: plain(options) });
      if (nextApi) { const answer = nextApi; nextApi = null; throw answer; }
      if (route.endsWith('/coding/dimensions') && !options.method) return { dimensions: [dimension] };
      return { updated: true };
    },
    saveJson: () => {}, window: {},
  };
  vm.createContext(context);
  vm.runInContext(read('coding_scheme_workspace.js'), context);
  return {
    get loadDims() { return context.window.loadDims; },
    calls, toasts, confirms, dimBody,
    set confirm(answer) { nextConfirm = answer; },
    set failure(error) { nextApi = error; },
  };
}

const dimensionRow = harness => harness.dimBody.children[0].children.at(-1);

test('the description dialog opens with the saved text and cancel sends nothing', async () => {
  const harness = codingSchemeHarness({ dimension: { id: 5, name: '人口', dtype: 'text', description: '老年' } });
  await harness.loadDims();
  const describe = findButton(dimensionRow(harness), '描述');
  assert.ok(describe, 'each dimension row offers a description button');
  harness.confirm = false;
  describe.click();
  await tick();
  assert.deepEqual(harness.calls, [{ route: '/api/tasks/task-1/coding/dimensions', options: {} }]);
  assert.deepEqual(harness.confirms, [{ title: '编辑描述', message: '维度的描述：', input: true, value: '老年', danger: false }]);
});

test('a changed description is saved with PUT and announced', async () => {
  const harness = codingSchemeHarness({ dimension: { id: 5, name: '人口', dtype: 'text', description: '' } });
  await harness.loadDims();
  harness.confirm = '60 岁以上人群';
  findButton(dimensionRow(harness), '描述').click();
  await tick(8);
  const put = harness.calls.find(call => call.options.method === 'PUT');
  assert.ok(put, 'the edit is sent');
  assert.equal(put.route, '/api/tasks/task-1/coding/dimensions/5');
  assert.deepEqual(put.options.body, { description: '60 岁以上人群' });
  assert.deepEqual(harness.toasts, [{ message: '已更新维度「人口」', kind: 'inc' }]);
});

test('an unchanged description sends nothing and a refusal shows the server reason', async () => {
  const harness = codingSchemeHarness({ dimension: { id: 5, name: '人口', dtype: 'text', description: '老年' } });
  await harness.loadDims();
  harness.confirm = '老年';
  findButton(dimensionRow(harness), '描述').click();
  await tick();
  assert.equal(harness.calls.filter(call => call.options.method === 'PUT').length, 0);
  harness.failure = Error('维度描述过长');
  harness.confirm = '更长的描述';
  findButton(dimensionRow(harness), '描述').click();
  await tick(8);
  assert.deepEqual(harness.toasts, [{ message: '维度描述过长', kind: 'warn' }]);
});

/* ------------------------------------------------------------------ *
 * Work assignments: revoking asks first and only managers see the button.
 * ------------------------------------------------------------------ */
function assignmentsHarness({ canManage, events, revokeError }) {
  const calls = [], confirms = [];
  let nextConfirm = false;
  const api = async (route, options = {}) => {
    calls.push({ route, options: plain(options) });
    if (route.endsWith('/team-progress'))
      return { team: {}, can_manage: canManage, members: [{ user_id: 7, username: 'owner' }] };
    if (route.includes('/mine/')) return { total: 0, queue: [] };
    if (route.endsWith('/sources')) return { sources: [] };
    if (route.includes('?stage=') && route.includes('recipient=')) return { events };
    if (route.includes('/revoke')) {
      if (revokeError) { const answer = revokeError; revokeError = null; throw answer; }
      return { assignment_id: 'a1', revision: 8, revoked: true };
    }
    return {};
  };
  const shell = makeNode('details'), host = makeNode('div');
  const context = {
    document: {
      getElementById: id => (id === 'rfAssignments' ? shell : id === 'rfAssignmentsBody' ? host : null),
      createElement: tag => makeNode(tag), addEventListener() {},
    },
    S: { task: { task_id: 'task-1' } }, api,
    RFConfirm: options => { confirms.push(plain(options)); return Promise.resolve(nextConfirm); },
    window: {}, crypto: { randomUUID: () => 'id-1' },
    go: async () => true, openReadingArticle: async () => true, alert() {},
  };
  vm.createContext(context);
  vm.runInContext(read('work_assignments.js'), context);
  return {
    calls, confirms, host, shell,
    open() { shell.open = true; shell.handlers.toggle(); },
    showHistory() { findButton(host, '查看分配记录').click(); return tick(6); },
    set confirm(answer) { nextConfirm = answer; },
    set revokeFails(error) { revokeError = error; },
  };
}

const revokeButton = harness => findButton(harness.host, '撤销分配');
const statusTexts = harness => allNodes(harness.host).map(node => node.textContent).filter(Boolean);

test('revoking asks first, cancel sends nothing, confirming revokes with the revision', async () => {
  const harness = assignmentsHarness({ canManage: true,
    events: [{ assignment_id: 'a1', event: 'assign', report_ids: ['r1', 'r2'], created_at: '2026-12-11', revision: 7 }] });
  harness.open();
  await tick(6);
  await harness.showHistory();
  const revoke = revokeButton(harness);
  assert.ok(revoke, 'an active assignment offers revoke');
  harness.confirm = false;
  revoke.handlers.click();
  await tick();
  assert.equal(harness.confirms.length, 1);
  assert.match(harness.confirms[0].message, /撤回后/);
  assert.equal(harness.calls.filter(call => call.route.includes('/revoke')).length, 0, 'cancel sends nothing');
  harness.confirm = true;
  revoke.handlers.click();
  await tick(6);
  const revokeCall = harness.calls.find(call => call.route.includes('/revoke'));
  assert.ok(revokeCall, 'the confirm revokes');
  assert.equal(revokeCall.options.method, 'POST');
  assert.equal(revokeCall.route, '/api/tasks/task-1/work-assignments/a1/revoke');
  assert.deepEqual(revokeCall.options.body, { expected_revision: 7 });
  assert.ok(statusTexts(harness).includes('分配已撤销。'), 'the success note is shown');
});

test('a revoked-now-stale assignment shows the server reason', async () => {
  const harness = assignmentsHarness({ canManage: true,
    events: [{ assignment_id: 'a1', event: 'assign', report_ids: ['r1'], created_at: '2026-12-11', revision: 7 }] });
  harness.open();
  await tick(6);
  await harness.showHistory();
  harness.revokeFails = Error('assignment changed or does not exist');
  harness.confirm = true;
  revokeButton(harness).handlers.click();
  await tick(6);
  assert.equal(harness.calls.filter(call => call.route.includes('/revoke')).length, 1);
  assert.ok(statusTexts(harness).includes('assignment changed or does not exist'), 'the refusal is shown');
});

test('a member without management rights never sees the revoke button', async () => {
  const harness = assignmentsHarness({ canManage: false, events: [] });
  harness.open();
  await tick(6);
  assert.equal(revokeButton(harness), undefined, 'no revoke button');
  assert.equal(harness.calls.some(call => call.route.endsWith('/sources')), false, 'the manager form is not built');
  assert.equal(harness.confirms.length, 0);
});

/* ------------------------------------------------------------------ *
 * Search strategy: the appendix download names the file after the
 * server answer and is offered only once a strategy is final.
 * ------------------------------------------------------------------ */
function strategyHarness({ strategies }) {
  const calls = [], downloads = [];
  const team = makeNode('aside');
  const context = {
    events: {},
    document: {
      getElementById: id => (id === 'teamPanel' ? team : null), head: { append() {} },
      addEventListener(type, handler) { context.events[type] = handler; },
      documentElement: { lang: 'zh-CN' },
    },
    S: { task: null }, runtimeMode: 'server', taskApi: () => '/api/tasks/task-1',
    el, T: text => text, toast() {}, go: async () => true,
    window: { WorkflowControls: { homeTab() {} } },
    URL: { createObjectURL: () => 'blob:x', revokeObjectURL() {} },
    navigator: { clipboard: { writeText: async () => {} } },
    api: async (route, options = {}) => {
      calls.push({ route, options: plain(options) });
      if (route.endsWith('/strategies')) return { strategies, can_manage: true };
      if (route.endsWith('/snapshots')) return { snapshots: [] };
      if (route.includes('/appendix')) {
        return { headers: { get: name => name === 'Content-Disposition' ? 'attachment; filename="search-strategy-appendix.csv"' : null },
          blob: async () => ({ size: 3 }) };
      }
      return {};
    },
  };
  const plainEl = el;
  context.el = (tag, attrs, ...children) => {
    const node = plainEl(tag, attrs, ...children);
    if (tag === 'a' && attrs && attrs.download) downloads.push(node);
    return node;
  };
  vm.createContext(context);
  vm.runInContext(read('search_strategy.js'), context);
  return {
    context, calls, downloads, team,
    async showLibrary() {
      context.S.task = { task_id: 'task-1' };
      context.events['reviewflow:task-context-changed']();
      await context.window.SearchStrategyManager.open();
      await tick(6);
      findButton(team, 'search_strategy.library').click();
      await tick();
    },
  };
}

test('without a final strategy the appendix buttons are disabled and say why', async () => {
  const harness = strategyHarness({ strategies: [{ id: 1, status: 'draft', database: 'pubmed', query_text: 'q',
    title: 'T', version: 1, subscribe: false, hit_count: null, prev_id: null }] });
  await harness.showLibrary();
  const text = findButton(harness.team, 'search_strategy.appendix_text');
  const csv = findButton(harness.team, 'search_strategy.appendix_csv');
  assert.ok(text.disabled, 'TXT button is disabled');
  assert.ok(csv.disabled, 'CSV button is disabled');
  assert.ok(allNodes(harness.team).some(node => node.text === 'search_strategy.no_final_strategies'),
    'the reason is shown next to the buttons');
  text.click();
  await tick();
  assert.equal(harness.calls.some(call => call.route.includes('/appendix')), false, 'a disabled button sends nothing');
});

test('the appendix download follows the name in the server answer', async () => {
  const harness = strategyHarness({ strategies: [{ id: 1, status: 'final', database: 'pubmed', query_text: 'q',
    title: 'T', version: 1, subscribe: false, hit_count: null, prev_id: null }] });
  await harness.showLibrary();
  const csv = findButton(harness.team, 'search_strategy.appendix_csv');
  assert.ok(!csv.disabled, 'a final strategy enables the download');
  csv.click();
  await tick(8);
  const call = harness.calls.find(item => item.route.includes('/appendix'));
  assert.ok(call, 'the download asks the appendix endpoint');
  assert.equal(call.route, '/api/tasks/task-1/search-strategy/appendix?format=csv');
  assert.equal(call.options.method, undefined, 'the download is a GET');
  assert.equal(harness.downloads.at(-1).download, 'search-strategy-appendix.csv');
});

/* ------------------------------------------------------------------ *
 * Appraisal: the team card offers agreement (server mode) and export.
 * ------------------------------------------------------------------ */
const appraisal = read('appraisal_workspace.js');
const between = (source, start, end) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, end);
  return source.slice(at, to);
};

function appraisalHarness({ canTeam }) {
  const calls = [], results = [];
  const shared = {
    el, T: text => text, S: { task: { task_id: 'task-1' } },
    canTeam, toolId: 'rob2', runtimeMode: 'server',
    node: (tag, text, attrs, ...children) => el(tag, { ...(attrs || {}), text }, ...children),
    endpoint: () => '/api/tasks/task-1/appraisal',
    scope: () => 'task-1|1|7|',
    queryTool: id => '?tool=' + id,
    unavailable: 'appraisal.unavailable',
    resultMessage: (data, fallback) => (data && data.message_key) || fallback,
    RFServerMessage: () => null,
    api: async (route, options = {}) => { calls.push({ route, options: plain(options) }); return results.shift() || {}; },
    fileResponse: async (route, options, fallback) => { calls.push({ route, options: plain(options), fallback }); },
    document: { documentElement: { lang: 'zh-CN' } },
  };
  const stubs = {
    T: text => text,
    tr: (tag, key, attrs) => shared.node(tag, shared.T(key), attrs),
    raw: (tag, text, attrs) => shared.node(tag, String(text ?? ''), { ...(attrs || {}), translate: 'no' }),
    button: (key, onclick, primary) => el('button', { text: shared.T(key), onclick, primary }),
    statusLine: () => { const p = el('p', { class: 'hint', role: 'status' }); p.textContent = ''; return p; },
    grid: (headers, rows) => el('div', { class: 'rf-assessment-table', headers, rows }),
  };
  const agreementSlice = between(appraisal, '  const kappa = (value', '  function gradeResult(data');
  const teamSlice = between(appraisal, '  function teamActions()', '  function render(retryAction');
  const agreementContext = vm.createContext({ ...shared, ...stubs });
  vm.runInContext(agreementSlice, agreementContext);
  const renderedBoxes = [];
  shared.agreementResult = data => {
    agreementContext.data = data;
    const box = vm.runInContext('agreementResult(data)', agreementContext);
    renderedBoxes.push(box);
    return box;
  };
  const teamContext = vm.createContext({ ...shared, ...stubs });
  vm.runInContext(teamSlice, teamContext);
  const teamActions = () => vm.runInContext('teamActions()', teamContext);
  return { calls, results, teamActions, teamContext, renderedBoxes };
}

test('the team card shows agreement only in server mode and export always', () => {
  for (const runtimeMode of ['server', 'desktop']) {
    const harness = appraisalHarness({ canTeam: true });
    harness.teamContext.runtimeMode = runtimeMode;
    const card = harness.teamActions();
    const labels = allNodes(card).filter(node => node.tag === 'button').map(node => node.text);
    if (runtimeMode === 'server') {
      assert.deepEqual(labels, ['appraisal.agreement', 'appraisal.export', 'appraisal.grade_input']);
    } else {
      assert.deepEqual(labels, ['appraisal.export', 'appraisal.grade_input']);
    }
  }
});

test('without manage or reconciler rights the team card is not rendered', () => {
  const harness = appraisalHarness({ canTeam: false });
  assert.equal(harness.teamActions(), null);
});

test('agreement with too few raters shows the reason; failure names the problem', async () => {
  const harness = appraisalHarness({ canTeam: true });
  const card = harness.teamActions();
  const agreement = findButton(card, 'appraisal.agreement');
  harness.results.push({ available: true, insufficient_raters: true, mean_cohen_kappa: null,
    raters: [], pairwise: [], items: [], disagreements: [] });
  agreement.click();
  await tick();
  assert.equal(harness.calls[0].route, '/api/tasks/task-1/appraisal/agreement?tool=rob2');
  assert.equal(harness.renderedBoxes.length, 1, 'the agreement table is rendered');
  const box = harness.renderedBoxes[0];
  assert.deepEqual(box.children.slice(0, 2).map(child => child.text), ['appraisal.two_raters', 'appraisal.mean_kappa']);
  harness.results.push({ available: false, message_key: 'appraisal.agreement_unavailable' });
  agreement.click();
  await tick();
  const status = allNodes(card).find(node => node.role === 'status');
  assert.equal(status.textContent, 'appraisal.agreement_unavailable');
});

test('export asks the export endpoint and offers the server file name as fallback', async () => {
  const harness = appraisalHarness({ canTeam: true });
  const card = harness.teamActions();
  findButton(card, 'appraisal.export').click();
  await tick();
  const call = harness.calls[0];
  assert.equal(call.route, '/api/tasks/task-1/appraisal/export?tool=rob2');
  assert.equal(call.fallback, 'appraisal-task-1-rob2.csv');
});
