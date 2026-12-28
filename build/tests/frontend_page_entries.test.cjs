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
  let nextConfirm = false, nextApi = apiOutcome || null, confirmQueue = [];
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
    RFConfirm: options => {
      confirms.push(plain(options));
      return Promise.resolve(confirmQueue.length ? confirmQueue.shift() : nextConfirm);
    },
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
    set confirmQueue(answers) { confirmQueue = answers.slice(); },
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

test('an unchanged description sends nothing', async () => {
  const harness = codingSchemeHarness({ dimension: { id: 5, name: '人口', dtype: 'text', description: '老年' } });
  await harness.loadDims();
  harness.confirm = '老年';
  findButton(dimensionRow(harness), '描述').click();
  await tick();
  assert.equal(harness.calls.filter(call => call.options.method === 'PUT').length, 0);
  assert.deepEqual(harness.toasts, []);
});

test('a refused description reopens the dialog with the text and the reason', async () => {
  const harness = codingSchemeHarness({ dimension: { id: 5, name: '人口', dtype: 'text', description: '老年' } });
  await harness.loadDims();
  harness.failure = Error('维度描述过长');
  harness.confirmQueue = ['更长的描述', false];
  findButton(dimensionRow(harness), '描述').click();
  await tick(8);
  assert.equal(harness.calls.filter(call => call.options.method === 'PUT').length, 1);
  assert.equal(harness.confirms.length, 2, 'the dialog is reopened after the refusal');
  assert.equal(harness.confirms[1].value, '更长的描述', 'the typed text is kept');
  assert.equal(harness.confirms[1].message, '维度的描述：\n维度描述过长', 'the server reason is shown in the dialog');
  assert.deepEqual(harness.toasts, [], 'no stray toast on top of the reopened dialog');
});

test('after a refusal a corrected description saves', async () => {
  const harness = codingSchemeHarness({ dimension: { id: 5, name: '人口', dtype: 'text', description: '' } });
  await harness.loadDims();
  harness.failure = Error('描述 太长：最多 2000 个字符');
  harness.confirmQueue = ['太长的文本', '合法的文本'];
  findButton(dimensionRow(harness), '描述').click();
  await tick(8);
  const puts = harness.calls.filter(call => call.options.method === 'PUT');
  assert.equal(puts.length, 2, 'the refusal is retried');
  assert.deepEqual(puts[1].options.body, { description: '合法的文本' });
  assert.deepEqual(harness.toasts, [{ message: '已更新维度「人口」', kind: 'inc' }]);
  assert.deepEqual(harness.confirms.map(item => item.value), ['', '太长的文本'],
    'the reopen carries the text of the refused attempt');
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
    calls, confirms, host, shell, events,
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
  assert.match(harness.confirms[0].message, /撤销分配后.*已保存的记录和成员权限均不受影响/);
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

test('a 409 refusal re-reads the history so the row follows the server', async () => {
  const harness = assignmentsHarness({ canManage: true,
    events: [{ assignment_id: 'a1', event: 'assign', report_ids: ['r1'], created_at: '2026-12-11', revision: 7 }] });
  harness.open();
  await tick(6);
  await harness.showHistory();
  assert.ok(revokeButton(harness), 'the active row offers revoke');
  harness.revokeFails = Object.assign(Error('assignment changed or does not exist'), { status: 409 });
  harness.confirm = true;
  revokeButton(harness).handlers.click();
  harness.events.splice(0, harness.events.length,
    { assignment_id: 'a1', event: 'revoke', report_ids: ['r1'], created_at: '2026-12-11', revision: 8 });
  await tick(6);
  const audits = harness.calls.filter(call => call.route.includes('?stage=')).length;
  assert.equal(audits, 2, 'the history is re-read once after the 409');
  assert.ok(statusTexts(harness).includes('assignment changed or does not exist'), 'the refusal is still shown');
  assert.ok(allNodes(harness.host).some(node => String(node.textContent || '').startsWith('已撤销')),
    'the row shows the server state');
  assert.equal(revokeButton(harness), undefined, 'the stale revoke button is gone');
});

test('a refusal without a 409 leaves the row alone', async () => {
  const harness = assignmentsHarness({ canManage: true,
    events: [{ assignment_id: 'a1', event: 'assign', report_ids: ['r1'], created_at: '2026-12-11', revision: 7 }] });
  harness.open();
  await tick(6);
  await harness.showHistory();
  harness.revokeFails = Error('network unreachable');
  harness.confirm = true;
  revokeButton(harness).handlers.click();
  await tick(6);
  const audits = harness.calls.filter(call => call.route.includes('?stage=')).length;
  assert.equal(audits, 1, 'no re-read on a plain failure');
  assert.ok(statusTexts(harness).includes('network unreachable'), 'the reason is shown');
  assert.ok(revokeButton(harness), 'the row and its button stay as they were');
});

/* ------------------------------------------------------------------ *
 * Search strategy: the appendix download names the file after the
 * server answer and is offered only once a strategy is final.
 * ------------------------------------------------------------------ */
function strategyHarness({ strategies }) {
  const calls = [], downloads = [];
  let appendixError = null;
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
        if (appendixError) { const answer = appendixError; appendixError = null; throw answer; }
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
    context, calls, downloads, team, strategies,
    set appendixFails(error) { appendixError = error; },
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

test('a 409 no_final_strategies refusal re-reads the listing and refreshes the panel', async () => {
  const harness = strategyHarness({ strategies: [{ id: 1, status: 'final', database: 'pubmed', query_text: 'q',
    title: 'T', version: 1, subscribe: false, hit_count: null, prev_id: null }] });
  await harness.showLibrary();
  assert.ok(!findButton(harness.team, 'search_strategy.appendix_csv').disabled, 'the download starts enabled');
  harness.appendixFails = Object.assign(Error('search_strategy.no_final_strategies'),
    { status: 409, messageKey: 'search_strategy.no_final_strategies' });
  harness.strategies.splice(0, harness.strategies.length,
    { id: 1, status: 'draft', database: 'pubmed', query_text: 'q', title: 'T', version: 1, subscribe: false, hit_count: null, prev_id: null });
  findButton(harness.team, 'search_strategy.appendix_csv').click();
  await tick(8);
  const reads = harness.calls.filter(call => call.route.endsWith('/strategies')).length;
  assert.equal(reads, 2, 'the listing is re-read once after the 409');
  assert.ok(findButton(harness.team, 'search_strategy.appendix_csv').disabled, 'the CSV button follows the refreshed listing');
  assert.ok(findButton(harness.team, 'search_strategy.appendix_text').disabled, 'the TXT button follows too');
  assert.ok(allNodes(harness.team).some(node => node.text === 'search_strategy.no_final_strategies'),
    'the gate hint is rendered again');
  const status = allNodes(harness.team).find(node => node.role === 'status');
  assert.equal(status.textContent, 'search_strategy.no_final_strategies', 'the refusal notice is kept');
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

/* ------------------------------------------------------------------ *
 * Static guards over index.html and the page scripts: cache markers
 * only move forward, the Korean wording keeps the two words apart,
 * 422 messages label known fields, and the boolean-attribute wrapper
 * normalizes before el() instead of correcting afterwards.
 * ------------------------------------------------------------------ */
const indexHtml = read('index.html');
const markerOf = name => (indexHtml.match(new RegExp(name.replace('.', '\\.') + '\\?v=([^"]+)')) || [])[1];

/* Markers these files carried in past commits (from git history); a marker
   must never move back to one of them — a reused marker hands browsers a
   24-hour-stale script or dictionary. */
const USED_MARKERS = {
  'arabic_locale.js': ['20261212-arb-team-panel', '20261212-arb-pause-guide', '20261212-arb-conflict-rename',
    '20261212-hints-and-merge-locking', '20261212-cluster-line-beside', '20261212-settled-rule-toast',
    '20261212-appraisal-task-updated', '20261212-removed-routes', '20261212-repair-stage',
    '20261211-team-rob-errors', '20261211-arabic-block-closers', '20261211-entries1', '20261211-entries2-ar',
    '20261211-switch-then-save', '20261211-settled-rule-loosening', '20261211-library-file-missing-arabic',
    '20261211-library-reregister-arabic', '20261211-settled-rule-import-notice-arabic-library-reregister',
    '20261211-settled-rule-import-notice-arabic', '20261211-import-notice-arabic',
    '20261207-page-arbitration-arabic', '20261207-figure-options-arabic', '20261207-draft-source-arabic',
    '20261207-not-retrieved-arabic', '20261206-reconciliation-prompts', '20261206-keyword-editor-arabic',
    '20261206-arabic-dedupe-and-workspace', '20261206-arabic-prisma-wizard', '20261206-arabic-network-trace',
    '20261206-arabic-import-appraisal', '20261206-arabic-export-prisma', '20261206-arabic-analysis-coding',
    '20261206-arabic-navigation-methods', '20261206-commandbar-arabic', '20261206-workflow-progress-arabic',
    '20261206-design-preview-arabic', '20261206-server-sentences-arabic-correction-captions',
    '20261206-server-sentences-correction-captions', '20261206-server-keys', '20261206-corrections-arabic',
    '20261206-correction-captions', '20261205-correction-labels', '20261205-r2ui', '5', '4', '3', '2'],
  'coding_scheme_workspace.js': ['20261211-entries1', '20261210-dimension-rename', '20261121-product-audit'],
  'work_assignments.js': ['20261211-entries1', 'localized'],
  'search_strategy.js': ['20261211-entries3', '20261126-quality6', '20261110-215-polish1', '20261110-215'],
  'import_export_workspace.js': ['20261212-entries-followups1', '20261206-import-context-gap', '20261126-irl-corrections-r2', '20261101-r10u2',
    '20261030-r8fl5', '2.1.3', '2.1.2.2', '2.1.2.1', '2.1.1.9', '2.1.1.8'],
  'import_review_ai.js': ['20261126-irl-identity-r2', '20261112-ui-polish', '20261112-aiux',
    '20261110-215-polish2', '20261110-215-polish1', '20261110-215'],
};

test('cache markers of the touched assets never reuse a past value', () => {
  for (const [name, used] of Object.entries(USED_MARKERS)) {
    const marker = markerOf(name);
    assert.ok(marker, name + ' is referenced with a ?v= marker');
    assert.ok(!used.includes(marker),
      name + ' marker must be a string never carried before, got: ' + marker);
  }
});

test('the Korean wording of the two description words stays apart', () => {
  const slot = key => {
    const row = indexHtml.split('\n').find(line => line.trimStart().startsWith('["' + key + '",'));
    assert.ok(row, 'a dictionary row for ' + key + ' exists');
    const last = row.match(/"([^"]*)"\s*\]\s*,?\s*$/);
    assert.ok(last, 'the row of ' + key + ' has a final (Korean) slot');
    return last[1];
  };
  const description = slot('描述'), note = slot('说明');
  assert.notEqual(description, note, '描述 and 说明 must not render as the same Korean word');
  assert.equal(description, '상세 설명', 'the natural distinct wording is used');
});

test('422 messages label the fields the pages submit by their page names', () => {
  assert.match(indexHtml, /const FIELD_LABELS = \{ name: '名称', description: '描述' \};/);
  assert.match(indexHtml, /FIELD_LABELS\[field\] \? T\(FIELD_LABELS\[field\]\) : field/);
});

test('the import/export node wrapper normalizes booleans before el()', () => {
  const source = read('import_export_workspace.js');
  assert.ok(!source.includes('node[name]=!!attrs[name]'), 'no after-the-fact correction is left');
  assert.match(source, /fixed\[name\]=fixed\[name\]\?true:null/, 'booleans become true or null before el()');
});
