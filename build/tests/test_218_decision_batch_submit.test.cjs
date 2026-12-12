'use strict';
/*
 * Decisions ticked in the list of the reading workspace go out in one request per 50 of them when the server
 * says it takes them (the item /api/runtime reports); otherwise the dialog sends them one by one as before.
 * Closing the dialog no longer reloads the page: what was saved is put on the page in place, and a decision
 * made again unchanged keeps the criterion it had.
 *
 * The dialog is cut out of custom_frontend/reading_workspace.js; the request helper, the in-place update
 * and the way one saved decision is put on the page are cut out of custom_frontend/index.html. They run on
 * a small fake page and the requests are answered by the test.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>: the markers are
 * missing there, so every test is red.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const html = read('index.html');
const workspace = read('reading_workspace.js');
const between = (start, end, source) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};
const BASE = '/api/tasks/t1';
/* What /api/runtime answers about submitting decisions in batches. */
const RUNTIME_ANSWER = {on: {decision_batch_submit: true}, off: {decision_batch_submit: false}, absent: {}, unreadable: null};
const PROGRESS = {total: 200, screened: 120, include: 40};
const REFUSED = {status: 409, error: {detail: '预览已失效，请重新核对。'}};
const UNKNOWN = '结果未知，判定仍在本机等待同步。';
const BODY_FIELDS = ['decision', 'expected_policy_version', 'notes', 'preview_token', 'reason', 'zotero_key'];
const settle = () => new Promise(resolve => setImmediate(resolve));

/* ---------- a small fake page ---------- */
const made = [];
function element(tag) {
  const item = {
    tag, children: [], attrs: {}, listeners: {}, style: {}, dataset: {}, parentElement: null,
    value: '', hidden: false, disabled: false, checked: false, open: false, _text: '',
    get textContent() { return this._text + this.children.map(child => typeof child === 'string' ? child : child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    append(...nodes) {
      for (const node of nodes.flat(Infinity)) if (node !== null && node !== undefined) {
        if (typeof node === 'object') node.parentElement = this;
        this.children.push(node);
      }
    },
    before(node) {
      const list = this.parentElement.children;
      list.splice(list.indexOf(this), 0, node);
      node.parentElement = this.parentElement;
    },
    after(node) {
      const list = this.parentElement.children;
      list.splice(list.indexOf(this) + 1, 0, node);
      node.parentElement = this.parentElement;
    },
    remove() {
      if (this.parentElement) this.parentElement.children = this.parentElement.children.filter(child => child !== this);
      this.parentElement = null;
    },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { for (const handler of this.listeners[event.type] || []) handler(event); },
    showModal() { this.open = true; },
    close() {
      if (!this.open) return;
      this.open = false;
      for (const handler of this.listeners.close || []) handler({type: 'close'});
    },
    querySelectorAll(selector) {
      const found = [];
      const visit = node => {
        for (const child of node.children) {
          if (typeof child === 'string') continue;
          const matches = selector.split(',').some(part => {
            const [name, attribute] = part.trim().split('[');
            if (child.tag !== name) return false;
            if (!attribute) return true;
            const [key, value] = attribute.replace(']', '').split('=');
            return child.attrs[key] === value.replace(/"/g, '');
          });
          if (matches) found.push(child);
          visit(child);
        }
      };
      visit(this);
      return found;
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
  };
  made.push(item);
  return item;
}
function el(tag, attrs, ...children) {
  const item = element(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined) continue;
    if (name === 'class') item.setAttribute('class', value);
    else if (name === 'text') item.textContent = value;
    else item.setAttribute(name, value);
  }
  item.append(...children);
  // A select on a real page shows its first option until the user picks another one.
  if (tag === 'select') item.value = (item.children.find(child => child.tag === 'option') || { attrs: {} }).attrs.value || '';
  return item;
}

/* ---------- the server the test answers with ----------
 * existing: decisions the server already holds (the dialog hides their lines until the reader asks for them). */
function serverFor({refuse = () => null, loseBatch = () => false, refuseBatch = () => null, existing = []} = {}) {
  let undoIds = 0;
  const held = key => existing.find(row => row.zotero_key === key);
  return async call => {
    const {path, method, body} = call;
    if (method === 'GET' && path === '/workflow-settings') return {status: 200, body: {version: 7}};
    if (method === 'GET' && (path === '/decisions' || path === '/stage2/decisions')) {
      return {status: 200, body: {decisions: existing}};
    }
    if (path === '/batch-decision-preview') return {status: 200, body: {policy_version: 7, items: body.keys.map(key => ({
      zotero_key: key, decision: held(key)?.decision ?? null, reason: held(key)?.exclusion_reason || '',
      notes: held(key)?.notes || '', tags: held(key)?.tags || '', updated_at: null,
      criterion: held(key)?.criterion ?? null, preview_token: 'preview-' + key}))}};
    if (path === '/decisions/batch' || path === '/stage2/decisions/batch') {
      if (loseBatch(body)) throw new TypeError('Failed to fetch');       // the request never got an answer
      const whole = refuseBatch(body);
      if (whole) return whole;                                          // the request itself is refused
      return {status: 200, body: {progress: PROGRESS, results: body.items.map(entry => {
        const refusal = refuse(entry.body.zotero_key);
        return refusal
          ? {zotero_key: entry.body.zotero_key, request_id: entry.request_id, saved: false, ...refusal}
          : {zotero_key: entry.body.zotero_key, request_id: entry.request_id, saved: true, undo_entry_id: ++undoIds};
      })}};
    }
    if (method === 'POST' && (path === '/decisions' || path === '/stage2/decisions')) {
      const refusal = refuse(body.zotero_key);
      if (refusal) return {status: refusal.status, body: refusal.error};
      return {status: 200, body: {saved: true, progress: PROGRESS, undo_entry_id: ++undoIds}};
    }
    if (path.startsWith('/undo/')) return {status: 200, body: {}};
    throw new Error('unexpected request ' + method + ' ' + path);
  };
}

/* ---------- the dialog on the fake page ----------
 * count: how many reports the list shows (all ticked unless "ticked" says fewer); stage: which workspace;
 * runtimeItem: what /api/runtime answers about batches when the page enters the app ("on": the server
 * takes them, "off": the server's switch is off, "absent": an older server without the item,
 * "unreadable": the answer cannot be read); pending: what the local list of decisions waiting for a
 * sync holds; refuse: which decisions the server refuses and with what answer; loseBatch: which batch
 * requests never get an answer; refuseBatch: which batch requests are refused as a whole; existing: decisions
 * the server already holds and the page already shows (their lines are shown and can then be ticked). */
async function harness({count = 3, stage = 'screen', runtimeItem = 'on', pending = null, refuse, loseBatch,
                        refuseBatch, ticked, showing = 'SHOWING', existing = []} = {}) {
  made.length = 0;
  const keys = Array.from({length: count}, (_, index) => 'K' + (index + 1));
  const calls = [];
  const effects = {scope: [], undo: [], sync: [], render: [], history: 0, al: []};
  const reloads = [];
  let ids = 0;
  const store = {
    value: pending,
    async read() { return this.value; },
    async compareAndSwap(expected, next) {
      if (JSON.stringify(this.value) !== JSON.stringify(expected)) return false;
      this.value = next;
      return true;
    },
  };
  const bars = Object.fromEntries(['#barScreen', '#capScreen', '#barFull', '#capFull'].map(name => {
    const bar = element('span');
    bar.setAttribute('id', name);
    return [name, bar];
  }));
  const loaded = Object.fromEntries(existing.map(row => [row.zotero_key, row]));
  const S = {user: {user_id: 1}, task: {task_id: 't1'}, page: stage, decisions: {}, ftDec: {}, ftDecisionRows: {},
    articles: [{zotero_key: showing}], scrIdx: 0, ftQueue: [{zotero_key: showing}], ftIdx: 0, al: {mode: 'import'}};
  if (stage === 'screen') S.decisions = loaded; else { S.ftDecisionRows = loaded; S.ftDec = Object.fromEntries(existing.map(row => [row.zotero_key, row.decision])); }
  const sandbox = {
    console, setTimeout, clearTimeout, crypto: {randomUUID: () => 'request-' + (++ids)}, navigator: {},
    document: {body: {append() {}}, createTextNode: text => text},
    location: {reload() { reloads.push('reload'); }},
    Event: class { constructor(type) { this.type = type; } },
    AUTH_TOKEN: 'token', API_BASE: '', apiPendingWrites: 0, authExpiryNoticeToken: null, runtimeMode: 'server',
    taskApi: () => BASE, workspacePositionKey: () => 'position',
    S, runtime: RUNTIME_ANSWER[runtimeItem],
    T: (key, ...args) => String(key).replace(/\{(\d+)\}/g, (_, index) => args[index] ?? '{' + index + '}'),
    toast() {}, el, readingListFilter: () => ({}),
    WorkflowControls: {selectedSource: () => null, order: () => 'import'},
    RFPendingScreening: store,
    logout() {}, RFServerMessage: () => null,
    $: selector => bars[selector],
    fulltextCaption: progress => 'fulltext ' + progress.screened + '/' + progress.total,
    refreshALStatus() {}, RFDailyNudge: {refreshStatus() {}}, PilotScreening: {decisionSaved() {}},
    refreshQueueAfterSave: which => effects.scope.push(which),
    renderScreen: () => effects.render.push('screen'), renderFtDoc: () => effects.render.push('fulltext'),
    renderScreenHist: () => { effects.history++; }, recordALDecision: key => effects.al.push(key),
    curFt: () => S.ftQueue[S.ftIdx],
    WorkspaceUndo: {refresh: which => effects.undo.push(which)},
    RFReadingWorkspace: {sync: which => effects.sync.push(which)},
  };
  sandbox.window = sandbox;
  const server = serverFor({refuse, loseBatch, refuseBatch, existing});
  sandbox.fetch = async (url, init = {}) => {
    const call = {path: String(url).slice(BASE.length), method: (init.method || 'GET').toUpperCase(),
      body: init.body ? JSON.parse(init.body) : undefined, requestId: init.headers?.['X-Request-ID']};
    calls.push(call);
    const answer = await server(call);
    if (answer instanceof Error) throw answer;
    return {ok: answer.status < 400, status: answer.status, headers: {get: () => null},
      json: async () => answer.body};
  };
  const context = vm.createContext(sandbox);
  // The page's own lines that read the item once when it enters the app: its start value, then what it
  // does with the answer (or when the answer cannot be read).
  const line = start => {
    const at = html.indexOf(start);
    assert.ok(at >= 0, 'start marker: ' + start);
    return html.slice(at, html.indexOf('\n', at));
  };
  const entering = runtimeItem === 'unreadable'
    ? /decisionBatchSubmit = [^;]+;/.exec(line('} catch (_) { runtimeMode'))[0]
    : line('decisionBatchSubmit = runtime.decision_batch_submit');
  // The dialog asks the view's source for the page on screen, the account and the source; the page answers
  // through the same state as the rest of this fake page.
  const pageSource = {
    showing: () => S.page === stage, token: () => sandbox.AUTH_TOKEN,
    owner: () => ({userId: S.user.user_id, taskId: S.task.task_id}), sourceId: () => null,
  };
  vm.runInContext([
    line('let decisionBatchSubmit = '),
    entering,
    between('class ApiError extends Error {', 'function clearStoredToken()', html),
    between('function batchDecisionApply(', '/* 保存后刷新队列', html),
    between('function decisionSaveApply(job) {', 'function decisionSaveRevert(job) {', html),
    between('async function openBatchScreening(view, allMatches = false) {', '  function mount(source, toggleId) {',
      workspace),
  ].join('\n'), context, {filename: 'batch-dialog.js'});
  await sandbox.openBatchScreening({stage, source: pageSource, catalogVisible: keys.map(key => ({key, title: 'Report ' + key}))}, false);
  await settle();
  const dialog = made.find(node => node.tag === 'dialog');
  const button = text => made.find(node => node.tag === 'button' && node.textContent === text);
  const boxes = () => dialog.querySelectorAll('input[type="checkbox"]');
  // Each report is a line that holds its label (the box and the title) and, last, the receipt.
  const receipts = () => boxes().map(box => box.parentElement.parentElement.children.at(-1).textContent);
  // What the reader does before the preview: picks "exclude" and gives the reason.
  const choose = (reason = 'Not relevant') => {
    const select = dialog.querySelector('select');
    select.value = 'exclude';
    select.dispatchEvent({type: 'change'});
    made.find(node => node.tag === 'input' && !node.attrs.type && node.parentElement === dialog).value = reason;
  };
  const fire = async (node, type = 'click') => {
    assert.ok(node, 'the dialog does not have this control');
    for (const handler of (node.listeners[type] || []).slice()) await handler({currentTarget: node, preventDefault() {}});
    await settle();
  };
  for (const box of boxes().slice(0, ticked ?? count)) box.checked = true;
  if (existing.length) {
    // The lines of the decisions already made are shown only after "show the decisions already made" is ticked.
    const show = made.find(node => node.tag === 'label' && node.textContent === '显示已有判定，可逐条选择覆盖').children[0];
    show.checked = true;
    show.dispatchEvent({type: 'change'});
  }
  return {
    keys, calls, store, dialog, button, effects, reloads, S, bars,
    status: () => made.find(node => node.tag === 'p' && node.attrs.role === 'status').textContent,
    receipts,
    // Arrays of this realm: the ones the dialog builds belong to the realm of the script under test.
    waiting: () => Array.from(store.value ? store.value.items : [], item => item.body.zotero_key),
    preview: () => { choose(); return fire(button('预览待提交判定')); },
    confirm: () => fire(button('确认提交判定')),
    retry: () => fire(button('重试待同步判定')),
    undo: () => fire(button('撤销本批已保存判定')),
    close: () => fire(button('关闭')),
    posts: path => calls.filter(call => call.method === 'POST' && call.path === path),
    batches: () => calls.filter(call => call.method === 'POST' && call.path.endsWith('/batch')),
  };
}

test('when the server takes batches, 120 ticked reports go out as three requests of 50, 50 and 20', async () => {
  const page = await harness({count: 120});
  await page.preview();
  await page.confirm();
  const batches = page.batches();
  assert.deepEqual(batches.map(call => [call.path, call.body.items.length]),
    [['/decisions/batch', 50], ['/decisions/batch', 50], ['/decisions/batch', 20]]);
  assert.equal(page.posts('/decisions').length, 0, 'nothing is sent one by one');
  const seen = [];
  for (const call of batches) {
    assert.deepEqual(Object.keys(call.body), ['items']);
    assert.ok(call.requestId, 'the request itself still carries a request id in its header');
    for (const entry of call.body.items) {
      assert.deepEqual(Object.keys(entry).sort(), ['body', 'request_id']);
      assert.match(entry.request_id, /^request-\d+$/);
      assert.deepEqual(Object.keys(entry.body).sort(), BODY_FIELDS);
      assert.deepEqual([entry.body.decision, entry.body.expected_policy_version, entry.body.preview_token,
        entry.body.reason, entry.body.notes, entry.body.tags],
      ['exclude', 7, 'preview-' + entry.body.zotero_key, 'Not relevant', '', undefined]);
      seen.push(entry.body.zotero_key);
    }
  }
  assert.deepEqual(seen, page.keys, 'every ticked report goes out once, in the order of the list');
  assert.deepEqual([...new Set(page.receipts())], ['已保存']);
  assert.equal(page.status(), '已保存 120 / 120 条判定。');
  assert.deepEqual(page.waiting(), [], 'nothing is left waiting for a sync');
});

test('only the ticked reports go out, in one request', async () => {
  const page = await harness({count: 5, ticked: 3});
  await page.preview();
  await page.confirm();
  assert.deepEqual(page.batches().map(call => call.body.items.map(entry => entry.body.zotero_key)),
    [['K1', 'K2', 'K3']]);
  assert.deepEqual(page.receipts().slice(0, 3), ['已保存', '已保存', '已保存']);
});

test('when the server does not take batches the dialog sends one by one, as it did before', async () => {
  // The server's switch is off; an older server that does not report the item; an answer that cannot be read.
  for (const runtimeItem of ['off', 'absent', 'unreadable']) {
    const page = await harness({count: 3, runtimeItem});
    await page.preview();
    await page.confirm();
    assert.equal(page.batches().length, 0, 'no batch request when /api/runtime is ' + runtimeItem);
    const singles = page.posts('/decisions');
    assert.deepEqual(singles.map(call => call.body.zotero_key), ['K1', 'K2', 'K3']);
    const ticked = page.keys;
    for (const [index, call] of singles.entries()) {
      assert.match(call.requestId, /^request-\d+$/, 'each request has its own request id');
      assert.deepEqual(Object.keys(call.body).sort(), BODY_FIELDS);
      assert.equal(call.body.zotero_key, ticked[index]);
    }
    assert.deepEqual(page.receipts(), ['已保存', '已保存', '已保存']);
    assert.deepEqual(page.waiting(), []);
  }
});

test('a decision the server refuses is named on its row and keeps waiting; the others are saved', async () => {
  const refuse = key => (key === 'K2' ? REFUSED : null);
  const page = await harness({count: 3, refuse});
  await page.preview();
  await page.confirm();
  assert.equal(page.batches().length, 1);
  assert.deepEqual(page.receipts(), ['已保存', '预览已失效，请重新核对。', '已保存']);
  assert.equal(page.status(), '已保存 2 / 3 条判定。');
  assert.deepEqual(page.waiting(), ['K2']);
  assert.deepEqual(Array.from(page.store.value.items, item => item.requestId),
    page.batches()[0].body.items.map(entry => entry.request_id).slice(1, 2),
    'the waiting decision keeps the request id it was first sent with');
  // The sentence is the one the dialog shows when it sends the same decision one by one.
  const oneByOne = await harness({count: 3, runtimeItem: 'off', refuse});
  await oneByOne.preview();
  await oneByOne.confirm();
  assert.equal(oneByOne.receipts()[1], page.receipts()[1]);
  assert.deepEqual(oneByOne.waiting(), ['K2']);
});

test('a batch request that gets no answer leaves its whole group waiting for a sync', async () => {
  const page = await harness({count: 120, loseBatch: body => body.items[0].body.zotero_key === 'K51'});
  await page.preview();
  await page.confirm();
  assert.equal(page.batches().length, 3, 'the other groups are still sent');
  const one = values => [...new Set(values)];
  assert.deepEqual(one(page.receipts().slice(0, 50)), ['已保存']);
  assert.deepEqual(one(page.receipts().slice(50, 100)), [UNKNOWN]);
  assert.deepEqual(one(page.receipts().slice(100)), ['已保存']);
  assert.deepEqual(page.waiting(), page.keys.slice(50, 100));
  assert.equal(page.status(), '已保存 70 / 120 条判定。');
});

test('a batch request the server refuses as a whole names the reason on every row of the group', async () => {
  const page = await harness({count: 3, refuseBatch: () => ({
    status: 403, body: {detail: 'Screening is limited to your own workspace.'}})});
  await page.preview();
  await page.confirm();
  assert.equal(page.batches().length, 1);
  assert.deepEqual(page.receipts(), ['Screening is limited to your own workspace.',
    'Screening is limited to your own workspace.', 'Screening is limited to your own workspace.']);
  assert.deepEqual(page.waiting(), ['K1', 'K2', 'K3']);
});

test('closing the dialog no longer reloads the page: what was saved is put on the page in place', async () => {
  const page = await harness({count: 3});
  await page.preview();
  await page.confirm();
  assert.deepEqual(Object.keys(page.S.decisions), [], 'the page behind the dialog waits for the dialog to close');
  await page.close();
  assert.deepEqual(page.reloads, [], 'no reload');
  assert.deepEqual(Object.keys(page.S.decisions).sort(), ['K1', 'K2', 'K3']);
  assert.deepEqual(JSON.parse(JSON.stringify(page.S.decisions.K2)),
    {zotero_key: 'K2', decision: 'exclude', exclusion_reason: 'Not relevant',
    reason: 'Not relevant', notes: '', tags: null, criterion: null});
  assert.deepEqual(page.effects.scope, ['screen'], 'the line "scope: done x / y" is read again once');
  assert.deepEqual(page.effects.undo, ['screen']);
  assert.deepEqual(page.effects.sync, ['screen'], 'the list is drawn again from what the page now holds');
  assert.ok(page.effects.history >= 1, 'the chips of the decisions made so far are drawn again');
  assert.equal(page.bars['#barScreen'].style.width, '60.0%');
  assert.equal(page.bars['#capScreen'].textContent, '初筛进度 120 / 200 · 纳入 40');
  assert.deepEqual(page.effects.render, [], 'the report on the screen was not one of those saved');
});

test('a decision made again with the same decision and reason keeps its criterion on the page, as the server keeps it', async () => {
  // The dialog submits without a criterion. For a decision it overwrites, the server keeps the criterion the
  // decision had when the decision and the reason are both the same, and drops it when either changes.
  const criterion = {version_id: 3, clause_id: '2b', kind: 'exclusion', text: 'Wrong population'};
  const page = await harness({count: 3, ticked: 0, existing: [
    {zotero_key: 'K1', decision: 'exclude', exclusion_reason: 'Not relevant', notes: '', tags: '', criterion},
    {zotero_key: 'K2', decision: 'exclude', exclusion_reason: 'Wrong design', notes: '', tags: '', criterion},
    {zotero_key: 'K3', decision: 'include', exclusion_reason: '', notes: 'kept', tags: '', criterion},
  ]});
  // The boxes of the reports' lines; the first box of the dialog is "show the decisions already made".
  const lines = Array.from(page.dialog.querySelectorAll('input[type="checkbox"]'))
    .filter(box => box.parentElement.textContent !== '显示已有判定，可逐条选择覆盖').slice(0, 3);
  assert.deepEqual(lines.map(line => [line.disabled, line.parentElement.hidden]),
    [[false, false], [false, false], [false, false]], 'the lines of the decisions already made can be ticked');
  lines[0].checked = lines[2].checked = true;
  await page.preview();
  await page.confirm();
  assert.deepEqual(page.batches()[0].body.items.map(entry => entry.body.zotero_key), ['K1', 'K3']);
  assert.ok(page.batches()[0].body.items.every(entry => !('criterion' in entry.body)), 'the dialog sends no criterion');
  await page.close();
  const plain = value => JSON.parse(JSON.stringify(value));
  assert.deepEqual(plain(page.S.decisions.K1),
    {zotero_key: 'K1', decision: 'exclude', exclusion_reason: 'Not relevant', reason: 'Not relevant',
      notes: '', tags: '', criterion},
    'the same decision and the same reason: the criterion stays');
  assert.equal(plain(page.S.decisions.K3).criterion, null, 'another decision: the criterion goes');
  assert.equal(plain(page.S.decisions.K3).notes, 'kept');
  assert.deepEqual(plain(page.S.decisions.K2).criterion, criterion, 'a line that was not in the batch is not touched');
});

test('the report on the screen is drawn again when it is one of those saved', async () => {
  const page = await harness({count: 3, showing: 'K3'});
  await page.preview();
  await page.confirm();
  await page.close();
  assert.deepEqual(page.effects.render, ['screen']);
});

test('the full-text workspace sends its batches to its own route and updates its own tables', async () => {
  const page = await harness({count: 3, stage: 'fulltext', showing: 'K1'});
  await page.preview();
  await page.confirm();
  assert.deepEqual(page.batches().map(call => call.path), ['/stage2/decisions/batch']);
  assert.equal(page.posts('/stage2/decisions').length, 0);
  await page.close();
  assert.deepEqual(page.reloads, []);
  assert.deepEqual(Object.keys(page.S.ftDec).sort(), ['K1', 'K2', 'K3']);
  assert.equal(page.S.ftDec.K1, 'exclude');
  assert.equal(page.S.ftDecisionRows.K1.exclusion_reason, 'Not relevant');
  assert.deepEqual(Object.keys(page.S.decisions), []);
  assert.equal(page.bars['#barFull'].style.width, '60.0%');
  assert.equal(page.bars['#capFull'].textContent, 'fulltext 120/200');
  assert.deepEqual([page.effects.scope, page.effects.undo, page.effects.sync, page.effects.render],
    [['fulltext'], ['fulltext'], ['fulltext'], ['fulltext']]);
});

test('closing the dialog does not reload the page when the decisions went one by one either', async () => {
  const page = await harness({count: 2, runtimeItem: 'off'});
  await page.preview();
  await page.confirm();
  await page.close();
  assert.deepEqual(page.reloads, []);
  assert.deepEqual(Object.keys(page.S.decisions), ['K1', 'K2']);
  assert.deepEqual(page.effects.scope, ['screen']);
});

test('undo still takes the saved decisions back one by one, and what was taken back is not put on the page', async () => {
  const page = await harness({count: 3});
  await page.preview();
  await page.confirm();
  await page.undo();
  const undos = page.posts('/undo/screen');
  assert.equal(undos.length, 3, 'one request for each saved decision');
  assert.deepEqual(undos.map(call => call.body.entry_id), [3, 2, 1], 'the last one saved goes first');
  assert.equal(new Set(undos.map(call => call.requestId)).size, 3, 'each has its own request id');
  assert.ok(undos.every(call => call.body.expected_policy_version === 7));
  assert.deepEqual(page.receipts(), ['已撤销', '已撤销', '已撤销']);
  assert.equal(page.status(), '已撤销 3 条判定。');
  await page.close();
  assert.deepEqual(page.reloads, []);
  assert.deepEqual(Object.keys(page.S.decisions), []);
});

test('decisions waiting for a sync are sent again in one batch request when they are retried', async () => {
  const pending = {scope: [1, 't1', 'screen'], items: ['K1', 'K2', 'K3'].map((key, index) => ({
    requestId: 'first-' + index,
    body: {zotero_key: key, decision: 'exclude', reason: 'Not relevant', notes: '',
      preview_token: 'preview-' + key, expected_policy_version: 7}}))};
  const page = await harness({count: 3, pending});
  assert.equal(page.posts('/decisions').length, 0);
  await page.retry();
  const [call] = page.batches();
  assert.ok(call, 'the retry is one batch request');
  assert.deepEqual(call.body.items.map(entry => [entry.body.zotero_key, entry.request_id]),
    [['K1', 'first-0'], ['K2', 'first-1'], ['K3', 'first-2']],
    'each decision keeps the request id it was first sent with, so the server replays its receipt');
  assert.deepEqual(page.receipts(), ['已保存', '已保存', '已保存']);
  assert.equal(page.store.value, null);
});

test('the page reads whether it may submit in batches from /api/runtime once, and loads the list script afresh', () => {
  const enter = between('async function enterApp() {', "\n  $('#rf-restart-button')", html);
  assert.match(enter, /decisionBatchSubmit = runtime\.decision_batch_submit === true;/);
  assert.match(enter, /saveInBackground = false; decisionBatchSubmit = false; \}/,
    'when the runtime cannot be read the dialog sends one by one');
  assert.match(html, /let decisionBatchSubmit = false;/);
  const tag = /src="\.\/reading_workspace\.js\?v=([^"]+)"/.exec(html);
  assert.ok(tag, 'the list script is loaded with a version token');
  assert.notEqual(tag[1], '20261207-not-retrieved-list', 'the token changed with the script');
});
