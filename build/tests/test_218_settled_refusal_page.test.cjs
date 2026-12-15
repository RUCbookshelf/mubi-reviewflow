'use strict';
/*
 * A decision on a report that was settled meanwhile. The server refuses it with stage_completed_read_only
 * (the error code does not change); what the page does with that refusal:
 *
 *  - the report is taken as settled and read-only on the page, the way the queue brings it (completed, not
 *    writable, and why); "this report is being edited" is let go; the page moves on to the next report that
 *    is not decided and does NOT jump back to draw a card that can be clicked (a click on it is refused
 *    again). On the title/abstract page and on the full-text page. Other refusals (the workflow changed, no
 *    permission...) go on as before (switch_then_save.test.cjs).
 *  - the success toast of a switch-first save ("included") is said only once the server has confirmed the
 *    save, so a refusal never says it: only the refusal is said. What is said, and when, is pinned in
 *    test_218_success_toast_after_confirm.test.cjs; here it is what the refusal leaves on show.
 *  - the sentence on a read-only card for a settled report is chosen by what the page knows: this report
 *    (the reader still has reports to settle at this stage) or this stage (everything is settled).
 *  - a request that only reads but goes as a POST because its keys do not fit in the address (the tags of
 *    the rows of the list) says so (readOnly): it is not counted as a save on its way and is not handed to
 *    the mobile write observer; so the leave guard does not stop a click on the first moment of the page.
 *
 * The page scripts are cut out of custom_frontend/index.html and custom_frontend/workflow_controls.js
 * between their start and end markers and run on a small fake page; the requests are answered by the test
 * and the timers are run by the test. Run this file against the code before the change with
 * RF_CORE_REPO=<that tree>: every test is red there.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8');
const html = read('index.html'), controlsSource = read('workflow_controls.js');
const between = (start, end, source = html) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};
/* Every test ends in time or is red: one that never settles is marked failed, it does not hold the suite. */
const test = (name, run) => suite(name, {timeout: 5000}, run);
/* What the page scripts build comes from another realm: compare it as plain data. */
const plain = value => JSON.parse(JSON.stringify(value));
const flush = async () => { for (let round = 0; round < 4; round += 1) await new Promise(resolve => setImmediate(resolve)); };

/* ---------- a small fake page ---------- */
/* Where a node sits among the others (its parent and its neighbours) is kept out of the properties a printer
   lists (see test_218_article_tags_page.test.cjs): a failed assertion prints its two sides as they are, and
   with more than the children as the way on, the message grows into all the memory of the machine. */
function node(tag) {
  const classes = new Set();
  const item = {
    tag, children: [], attrs: {}, dataset: {}, listeners: {}, style: {}, hidden: false, disabled: false, open: false,
    value: '', isConnected: true, _text: '',
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    get className() { return [...classes].join(' '); },
    set className(value) { classes.clear(); String(value).split(/\s+/).filter(Boolean).forEach(name => classes.add(name)); },
    classList: {
      add: (...names) => names.forEach(name => classes.add(name)),
      remove: (...names) => names.forEach(name => classes.delete(name)),
      contains: name => classes.has(name),
      toggle(name, force) { const on = force === undefined ? !classes.has(name) : !!force; if (on) classes.add(name); else classes.delete(name); return on; },
    },
    append(...items) {
      for (const child of items.flat(Infinity)) {
        if (child === null || child === undefined) continue;
        child.remove();
        child.parentElement = this;
        child.isConnected = true;
        this.children.push(child);
      }
    },
    replaceChildren(...items) { for (const child of this.children) { child.parentElement = null; child.isConnected = false; } this.children = []; this._text = ''; this.append(...items); },
    insertBefore(child, before) {
      child.remove();
      child.parentElement = this;
      child.isConnected = true;
      const at = before ? this.children.indexOf(before) : -1;
      if (at < 0) this.children.push(child); else this.children.splice(at, 0, child);
    },
    remove() {
      const at = this.parentElement;
      if (at) at.children.splice(at.children.indexOf(this), 1);
      this.parentElement = null;
      this.isConnected = false;
    },
    setAttribute(name, value) { this.attrs[name] = String(value); if (name === 'class') this.className = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    focus() { document.activeElement = this; },
    showModal() { this.open = true; },
    close() { this.open = false; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
  };
  Object.defineProperties(item, {
    parentElement: {value: null, writable: true},
    nextElementSibling: {get() { const at = this.parentElement; return at ? at.children[at.children.indexOf(this) + 1] || null : null; }},
    lastElementChild: {get() { return this.children[this.children.length - 1] || null; }},
  });
  return item;
}
function el(tag, attrs, ...children) {
  const item = node(tag);
  if (attrs) for (const [name, value] of Object.entries(attrs)) {
    if (value === null || value === undefined) continue;
    if (name === 'class') item.className = value;
    else if (name === 'text') item.textContent = value;
    else if (name.startsWith('on') && typeof value === 'function') item.addEventListener(name.slice(2), value);
    else item.setAttribute(name, value);
  }
  item.append(...children);
  return item;
}

const SETTLED = {code: 'stage_completed_read_only', status: 409};
const refusal = (messageKey = 'team.reference_settled_read_only') =>
  Object.assign(new Error('team write blocked: stage_completed_read_only'), SETTLED, {messageKey});
const failure = status => Object.assign(new Error('request failed (' + status + ')'), {status});
const SENTENCES = {
  'team.reference_settled_read_only': '这篇文献的判定已经定下来了，不能再修改。',
  'team.stage_completed_read_only': '该阶段已完成并封存，判定为只读，不能再修改。',
};
const SETTLED_ROW = {completed: true, writable: false, reason: 'stage_completed_read_only'};

/* The parts of the page script the tests run, cut out of index.html. */
const pageScript = () => [
  between('function clearScreenAnimation()', 'function workspacePositionKey'),
  between('function nextUndecided()', 'function renderScreenHist()'),
  between('/* 「暂时跳过」回话之后就地改页面', '/* 保存后刷新队列'),
  between('const queueRefreshHeld', 'async function screenDecide('),
  between('async function screenDecide(', '/* ---------- 文献复筛 ----------'),
  between('async function fullDecide(', "\n\$('#ftReason').addEventListener"),
];

/* The fake elements and the page script close over one document of the test at a time. */
let document = null;

/* The screening pages on a small fake page. keys: the reports of the queue, all undecided. */
function harness(keys = ['A', 'B', 'C', 'D']) {
  const timers = [], sent = [], toasts = [], elements = {}, items = {}, pageOf = {}, synced = [];
  const calls = {order: [], render: 0, renderFt: 0, pdf: 0, loadScreen: 0, loadFulltext: 0};
  const $ = selector => { if (!elements[selector]) elements[selector] = node('div'); return elements[selector]; };
  for (const selector of ['#scrCard', '#scrBody', '#excReason', '#excCustomReason', '#ftReason', '#ftCustomReason', '#toasts']) $(selector);
  document = {
    body: node('body'), activeElement: null,
    getElementById: () => null,
    querySelector: selector => {
      const match = /^section\.page\[data-p="(\w+)"\]$/.exec(selector);
      return match ? (pageOf[match[1]] ||= node('section')) : null;
    },
    addEventListener() {},
  };
  const S = {
    user: {username: 'u'}, task: {task_id: 'task'}, taskVersion: 1, screener: 'u', page: 'screen', screeningEnabled: true,
    articles: keys.map(key => ({zotero_key: key, title: 'Study ' + key})), decisions: {}, screenEditingKey: null,
    screenLoadedTask: 'task', scrIdx: 0, screenSkippedKeys: new Set(),
    al: {mode: 'import', pendingKeys: new Set()},
    ftQueue: keys.map(key => ({zotero_key: key, title: 'Study ' + key})), ftDec: {}, ftDecisionRows: {}, ftUndoSaved: null,
    ftSkippedKeys: new Set(), fulltextLoadedTask: 'task', ftIdx: 0,
  };
  const toast = (message, kind) => {
    const box = node('div');
    box.message = message;
    box.kind = kind;
    $('#toasts').append(box);
    toasts.push(box);
    return box;
  };
  /* What the page says of an error: the sentence of its key, as the real controls do. */
  const controls = {
    canSave: () => true, renderAllowed: () => true,
    activeItem: stage => items[stage] ||= {key: (stage === 'screen' ? S.articles : S.ftQueue)[0].zotero_key, policy_version: 3, saved: undefined},
    scope: () => 'scope', selectedSource: () => '',
    error: error => toast(error.messageKey && SENTENCES[error.messageKey] || error.message, 'warn'),
    markDecisionClean() {},
    updateProgress: stage => { calls.order.push('refresh:' + stage); return Promise.resolve(); },
    showSkipCounts() {},
    registerDraft() {},
    guard: async () => true,
  };
  const context = {
    S, console, document, el, $, toast,
    setTimeout: (fn, ms) => { const timer = {fn, ms, handle: {}}; timers.push(timer); return timer.handle; },
    clearTimeout: handle => { const at = timers.findIndex(timer => timer.handle === handle); if (at >= 0) timers.splice(at, 1); },
    screenSaving: null, screenRequestVersion: 1, screenAnimationVersion: 0,
    window: {
      WorkflowControls: controls,
      RFModalActive: () => false,
      /* The list of the reading workspace is told that a stage changed (it draws the rows from the page). */
      RFReadingWorkspace: {sync: stage => synced.push(stage)},
      WorkspaceUndo: {isBusy: () => false, sync() {}, refresh() {}, beginSave() {}, endSave() {},
        restoreReason: (select, custom, reason) => { select.value = '__custom__'; custom.value = reason; }},
      RFServerMessage: (key, params) => SENTENCES[key] || key,
      addEventListener() {},
    },
    WorkflowControls: controls,
    /* Words come back as their key: what a sentence is, is plain to see. */
    T: (template, ...args) => template.replace(/\{(\d+)\}/g, (_, index) => args[index] ?? ''),
    DEC_KEY: {include: 'inc', exclude: 'exc'},
    taskApi: () => '/api/tasks/task', scrQ: () => '?screener=u',
    api: (route, options) => new Promise((resolve, reject) => {
      sent.push({route, options, resolve, reject});
      calls.order.push(((options?.method === 'POST') ? 'save:' : 'get:') + (options?.body?.zotero_key || ''));
    }),
    recordALDecision() {},
    renderScreenHist() {}, renderScreen: async () => { calls.render++; calls.order.push('render'); },
    loadScreen: async () => { calls.loadScreen++; },
    renderFtDoc: async () => { calls.renderFt++; calls.order.push('renderFt'); }, openFtPdf: async () => { calls.pdf++; },
    refreshALStatus() {}, refreshProgress: async () => {},
    fulltextCaption: progress => 'caption ' + progress.screened,
    pickTask: async () => true, go: async page => { S.page = page; return true; },
    showScreenReasonList() {}, closeScreenReasonList() {},
  };
  context.curFt = () => S.ftQueue[S.ftIdx] || null;
  vm.createContext(context);
  /* "Is something unsaved on the report on the screen?" is answered by the real code, cut out of the shared
     controls script (as switch_then_save.test.cjs does). */
  context.W = controls; vm.runInContext("scope = () => 'scope';", context);
  vm.runInContext(between('  const decisionBaselines={};', '  /* ---- F27', controlsSource), context);
  for (const code of pageScript()) vm.runInContext(code, context);
  vm.runInContext('saveInBackground = true', context);
  const take = ms => {
    const at = timers.findIndex(timer => timer.ms === ms);
    assert.ok(at >= 0, 'a timer of ' + ms + ' ms is waiting');
    return Promise.resolve(timers.splice(at, 1)[0].fn());
  };
  return {
    context, S, controls, items, timers, sent, toasts, elements, calls, pageOf, synced, take,
    /* Every success toast of a decision ("included" / "excluded") that was ever said, in order. */
    said: () => toasts.filter(box => /已纳入《|已排除《|复筛纳入《|复筛排除《/.test(box.message)),
    /* What is on show in the corner: the toasts that were not taken back. */
    showing: () => toasts.filter(box => box.isConnected),
    queue: () => context.window.RFSaveQueue,
    shown: () => S.articles[S.scrIdx]?.zotero_key || null,
    notice: () => (pageOf[S.page]?.children || []).find(child => child.attrs.id === 'rfSaveQueueNotice') || null,
    /* A click on "included" whose card has flown out: the next report is drawn, the save is out. */
    async decided() {
      await context.screenDecide('include');
      await take(220); await flush();
    },
  };
}
const answer = () => ({progress: {total: 4, screened: 1, include: 1}});
const settledRow = article => plain(article) && {completed: article.completed, writable: article.writable, reason: article.reason};

/* ---------- a refusal of a settled report: title/abstract page ---------- */

test('the refusal of a settled report: the report is taken as settled and read-only, the page stays on the next report and says the refusal once',
  async () => {
    const x = harness();
    x.S.screenEditingKey = 'A';            // the page still had this report as "being edited"
    await x.decided();
    assert.equal(x.shown(), 'B');
    const drawn = x.calls.render;
    assert.deepEqual(x.said(), [], 'the click says nothing yet: the save is not answered');
    x.sent[0].reject(refusal()); await flush();
    assert.deepEqual(settledRow(x.S.articles[0]), SETTLED_ROW, 'the refused report is as the queue brings a settled one');
    assert.equal(x.S.decisions.A, undefined, 'the decision of the click is taken back');
    assert.equal(x.S.screenEditingKey, null, 'the page no longer has this report as being edited');
    assert.equal(x.shown(), 'B', 'the page stays on the report it had moved to');
    assert.equal(x.calls.render, drawn, 'that report is not drawn again (a reason picked on it is kept)');
    assert.deepEqual(x.synced, ['screen'], 'the list of the workspace draws the row as completed');
    assert.deepEqual(x.calls.order.filter(step => step.startsWith('refresh:')), ['refresh:screen'], 'the scope line is read again, as after a save');
    assert.equal(x.queue().pending(), false, 'the refused decision is not left as "not saved": it can never be saved');
    assert.equal(x.notice(), null, 'no lasting notice');
    assert.deepEqual(x.showing().map(box => [box.kind, box.message]), [['warn', SENTENCES['team.reference_settled_read_only']]],
      'only the refusal is said, with the sentence the server chose (this report)');
    assert.deepEqual(x.said(), [], 'the success was never said, from the click on');
    assert.equal(x.context.nextUndecided(), 1, 'the next undecided report is after the settled one');
  });

test('the refusal says the sentence the server chose: the stage when everything at this stage is settled', async () => {
  const x = harness(['A', 'B']);
  x.S.decisions.B = {decision: 'include', reason: ''};
  await x.decided();
  x.sent[0].reject(refusal('team.stage_completed_read_only')); await flush();
  assert.deepEqual(x.showing().map(box => box.message), [SENTENCES['team.stage_completed_read_only']]);
  assert.deepEqual(settledRow(x.S.articles[0]), SETTLED_ROW);
  assert.equal(x.S.scrIdx, -1, 'nothing is left to decide: the page shows that this stage is done');
  assert.deepEqual(x.said(), []);
});

test('the refusal comes while the card of the refused report is still on its way out: the flight stops and the page moves on',
  async () => {
    const x = harness();
    await x.context.screenDecide('include');
    x.context.clearScreenAnimation();      // the change to the next report is called off: the save goes out by itself
    await x.take(2000); await flush();
    assert.equal(x.shown(), 'A', 'the page is still on the refused report');
    x.sent[0].reject(refusal()); await flush();
    assert.deepEqual(settledRow(x.S.articles[0]), SETTLED_ROW);
    assert.equal(x.shown(), 'B', 'it moves on to the next report that is not decided');
    assert.equal(x.elements['#scrCard'].classList.contains('out'), false, 'the card is not left flying out');
    assert.equal(x.S.screenEditingKey, null, 'and no card of the settled report is drawn again to be clicked');
    assert.equal(x.showing().length, 1);
    assert.deepEqual(x.said(), []);
  });

test('the refused report is the last one to decide: the page moves on to nothing, as when the stage is done', async () => {
  const x = harness(['A', 'B']);
  x.S.decisions.B = {decision: 'include', reason: ''};
  x.S.articles.splice(1, 1);              // B decided: only A is left, and it is settled
  await x.decided();
  x.sent[0].reject(refusal()); await flush();
  assert.equal(x.S.scrIdx, -1);
  assert.deepEqual(settledRow(x.S.articles[0]), SETTLED_ROW);
  assert.equal(x.queue().pending(), false);
  assert.equal(x.showing().length, 1);
});

test('the reader is on another page when the refusal comes: the report is settled on the page all the same, nothing is left as not saved',
  async () => {
    const x = harness();
    await x.decided();
    x.S.page = 'export';
    x.sent[0].reject(refusal()); await flush();
    assert.deepEqual(settledRow(x.S.articles[0]), SETTLED_ROW, 'the queue of the page knows the report is settled');
    assert.equal(x.S.decisions.A, undefined);
    assert.equal(x.queue().pending(), false, 'nothing waits for the reader as "not saved"');
    assert.equal(x.notice(), null);
    assert.deepEqual(x.said(), [], 'the success was never said, all the same');
  });

test('another task is open when the refusal comes: its queue is not touched, the refusal goes the old way', async () => {
  const x = harness();
  await x.decided();
  x.S.task = {task_id: 'other'};
  x.S.page = 'screen';
  x.sent[0].reject(refusal()); await flush();
  assert.deepEqual(settledRow(x.S.articles[0]), {completed: undefined, writable: undefined, reason: undefined},
    'the reports on the page belong to another queue now');
  assert.equal(x.synced.length, 0);
  assert.equal(x.showing().length, 1, 'the refusal is said');
  assert.deepEqual(x.said(), []);
});

/* ---------- a refusal of a settled report: full-text page ---------- */

test('full text: the refusal of a settled report takes it as settled and read-only; the page stays on the next report; one sentence',
  async () => {
    const x = harness();
    x.S.page = 'fulltext';
    await x.context.fullDecide('include');
    assert.equal(x.S.ftIdx, 1, 'the next report is shown first');
    const drawn = x.calls.renderFt;
    assert.deepEqual(x.said(), [], 'the click says nothing yet: the save is not answered');
    x.sent[0].reject(refusal()); await flush();
    assert.deepEqual(settledRow(x.S.ftQueue[0]), SETTLED_ROW, 'the refused report is as the queue brings a settled one');
    assert.equal(x.S.ftDec.A, undefined, 'the decision of the click is taken back');
    assert.equal(x.S.ftIdx, 1, 'the page stays on the report it had moved to');
    assert.equal(x.calls.renderFt, drawn, 'that report is not drawn again');
    assert.equal(x.calls.pdf, 1, 'and its PDF is not opened again');
    assert.deepEqual(x.synced, ['fulltext']);
    assert.deepEqual(x.calls.order.filter(step => step.startsWith('refresh:')), ['refresh:fulltext']);
    assert.equal(x.queue().pending(), false);
    assert.deepEqual(x.showing().map(box => box.message), [SENTENCES['team.reference_settled_read_only']]);
    assert.deepEqual(x.said(), []);
  });

test('full text: the refused report is on show when the refusal comes (the reader went back to it): the page moves on from it',
  async () => {
    const x = harness();
    x.S.page = 'fulltext';
    await x.context.fullDecide('include');
    x.S.ftIdx = 0;                         // the reader opened the refused report again while its save was on its way
    x.sent[0].reject(refusal()); await flush();
    assert.deepEqual(settledRow(x.S.ftQueue[0]), SETTLED_ROW);
    assert.equal(x.S.ftIdx, 1, 'the next report that is not decided is shown');
    assert.equal(x.calls.renderFt, 2, 'it is drawn');
    assert.equal(x.calls.pdf, 2, 'and its PDF is opened');
    assert.equal(x.showing().length, 1);
  });

test('full text: with the refused report it is the last one to decide, the page moves on to nothing', async () => {
  const x = harness(['A', 'B']);
  x.S.page = 'fulltext';
  x.S.ftDec.B = 'include';
  await x.context.fullDecide('include');
  x.S.ftIdx = 0;
  x.sent[0].reject(refusal('team.stage_completed_read_only')); await flush();
  assert.deepEqual(settledRow(x.S.ftQueue[0]), SETTLED_ROW);
  assert.equal(x.S.ftIdx, -1, 'nothing is left to decide');
  assert.equal(x.calls.pdf, 0, 'no PDF is opened for no report');
  assert.ok(x.showing().some(box => box.message === SENTENCES['team.stage_completed_read_only']), 'the refusal says the stage');
  assert.deepEqual(x.said(), []);
  assert.equal(x.queue().pending(), false);
});

/* ---------- other refusals are not taken as a settled report ---------- */

test('a refusal with another code does not settle the report on the page', async () => {
  const x = harness();
  await x.decided();
  x.sent[0].reject(failure(409)); await flush();
  assert.equal(x.S.articles[0].completed, undefined, 'the report is not taken as settled');
  assert.equal(x.shown(), 'A', 'as before: the page jumps back to the report that was not saved');
  assert.equal(x.synced.length, 0);
  assert.deepEqual(x.calls.order.filter(step => step.startsWith('refresh:')), [], 'and no scope line is read for it');
});

/* ---------- the success toast is never said when the server refuses the save ---------- */

test('a refusal by the server (4xx): the success is never said, from the click on; only the refusal is on show', async () => {
  for (const status of [400, 403, 404, 409, 422]) {
    const x = harness();
    await x.decided();
    assert.deepEqual(x.said(), [], status + ': nothing is said before the answer');
    x.sent[0].reject(failure(status)); await flush();
    assert.deepEqual(x.said(), [], status + ': the success was never said');
    assert.equal(x.showing().length, 1, status + ': only the refusal is on show');
    assert.equal(x.showing()[0].kind, 'warn');
  }
});

test('full text: a refusal by the server never says the success either; only the refusal is on show', async () => {
  const x = harness();
  x.S.page = 'fulltext';
  await x.context.fullDecide('include');
  x.sent[0].reject(failure(409)); await flush();
  assert.deepEqual(x.said(), []);
  assert.equal(x.showing().length, 1);
});

test('a save that succeeds says the success once, after the answer', async () => {
  for (const page of ['screen', 'fulltext']) {
    const x = harness();
    x.S.page = page;
    if (page === 'screen') await x.decided(); else await x.context.fullDecide('include');
    assert.deepEqual(x.said(), [], page + ': nothing is said before the answer');
    x.sent[0].resolve(answer()); await flush();
    assert.equal(x.said().length, 1, page + ': said once');
    assert.equal(x.said()[0].isConnected, true, page + ': it is on show');
    assert.equal(x.showing().length, 1);
    assert.match(x.said()[0].message, page === 'screen' ? /已纳入/ : /复筛纳入/);
  }
});

test('a failure that is not a refusal (offline, 5xx): the success is not said while the save is unanswered, nor once it has failed', async () => {
  const x = harness();
  await x.decided();
  assert.deepEqual(x.said(), [], 'nothing is said before the answer');
  x.sent[0].reject(failure(503)); await flush();     // the first try fails: tried again in a second
  await x.take(1000); await flush();
  x.sent[1].reject(failure(503)); await flush();
  await x.take(2000); await flush();
  x.sent[2].reject(failure(503)); await flush();
  await x.take(4000); await flush();
  x.sent[3].reject(failure(503)); await flush();     // the last try
  assert.equal(x.sent.length, 5, 'three more tries, then the server is asked what it holds');
  assert.ok(x.sent[4].route.includes('/work-items/'));
  assert.deepEqual(x.said(), [], 'nothing is said while the save is tried again');
  x.sent[4].resolve({article: {zotero_key: 'A'}}); await flush();
  assert.deepEqual(x.said(), [], 'the server does not hold it: the success is not said');
});

test('the reader opened the refused report again while its save was on its way: "being edited" is let go and the page moves on',
  async () => {
    const x = harness();
    await x.decided();
    x.S.screenEditingKey = 'A'; x.S.scrIdx = 0;      // opened from the list or the history meanwhile
    x.sent[0].reject(refusal()); await flush();
    assert.equal(x.S.screenEditingKey, null, 'the page no longer has the settled report as being edited');
    assert.equal(x.shown(), 'B', 'the next report that is not decided is on show');
    assert.deepEqual(settledRow(x.S.articles[0]), SETTLED_ROW);
    assert.equal(x.showing().length, 1);
  });

/* ---------- the sentence on a read-only card ---------- */

/* The words of the shared controls script for the reason of a read-only item (cut out of workflow_controls.js). */
function reasonOf(queue) {
  const context = {S: {articles: queue.screen || [], ftQueue: queue.fulltext || []}, T: (key) => key,
    window: {RFServerMessage: () => null}};
  context.W = {};
  vm.createContext(context);
  vm.runInContext(between('  const reasonLabels={', '  W.sourceLabel =', controlsSource), context);
  return context.W.reason;
}

test('the sentence of a read-only card for a settled report says this report while the reader still has reports to settle', () => {
  const reason = reasonOf({screen: [{zotero_key: 'A', completed: true}, {zotero_key: 'B'}]});
  assert.equal(reason('stage_completed_read_only', 'screen'), '这篇文献的判定已经定下来了，不能再修改。');
  const both = reasonOf({screen: [{completed: true}], fulltext: [{completed: true}, {}]});
  assert.equal(both('stage_completed_read_only', 'screen'), '该阶段已完成并封存，判定为只读，不能再修改。', 'screen: everything is settled');
  assert.equal(both('stage_completed_read_only', 'fulltext'), '这篇文献的判定已经定下来了，不能再修改。', 'full text: one report is left');
});

test('the sentence of a read-only card says the stage when everything at this stage is settled; other reasons are unchanged', () => {
  const reason = reasonOf({screen: [{completed: true}, {completed: true}], fulltext: [{completed: true}]});
  assert.equal(reason('stage_completed_read_only', 'screen'), '该阶段已完成并封存，判定为只读，不能再修改。');
  assert.equal(reason('stage_completed_read_only', 'fulltext'), '该阶段已完成并封存，判定为只读，不能再修改。');
  assert.equal(reason('stage_paused', 'screen'), 'This stage is paused.', 'another reason: its own words');
  assert.equal(reason('article_outside_scope', 'fulltext'), 'This article is outside the permitted sources.');
  assert.equal(reason('', 'screen'), '', 'no reason: nothing');
  /* Without a stage (a page that does not say which queue it asks about) the sentence of the stage is given. */
  assert.equal(reason('stage_completed_read_only'), '该阶段已完成并封存，判定为只读，不能再修改。');
});

/* W.decorateStage of the shared controls script (cut out of workflow_controls.js): the words on the
   tools line of a read-only card. The words come back as their key, so that it is plain to see
   which sentence was asked of the dictionary. */
function noticeOf(reason) {
  const asked = [], notice = node('p');
  const context = {
    S: {articles: [{zotero_key: 'A'}], ftQueue: [], cbQueue: [], scrIdx: 0}, settings: {stages: {}},
    items: {screen: {key: 'A', writable: false, reason, policy_version: 1}}, console,
    document: {createTextNode: text => { const item = node('#text'); item.textContent = text; return item; }},
    $: () => null,
    T: key => key,
  };
  context.window = context;
  context.tools = () => ({querySelector: selector => selector === '.wf-readonly' ? notice : null});
  context.n = (tag, text) => { asked.push(text); return el(tag, {text}); };
  context.W = {reason: value => value === 'stage_completed_read_only' ? '这篇文献的判定已经定下来了，不能再修改。' : 'REASON ' + value,
    decorateReasons() {}};
  vm.createContext(context);
  vm.runInContext(between('  W.decorateStage=stage=>{', '  W.canSave=', controlsSource), context);
  context.W.decorateStage('screen');
  return {text: notice.textContent, asked};
}

test('the words on a read-only card of a settled report are the reason alone: no lead in front of it', () => {
  const {text, asked} = noticeOf('stage_completed_read_only');
  assert.equal(text, '这篇文献的判定已经定下来了，不能再修改。');
  assert.ok(!asked.includes('只读：当前策略或来源范围不允许保存。'), 'the lead is not asked: "the policy does not allow saving" is not what happened');
});

test('the words on a read-only card for any other reason keep the lead, and the lead is asked of the dictionary', () => {
  const {text, asked} = noticeOf('stage_paused');
  assert.equal(text, '只读：当前策略或来源范围不允许保存。 REASON stage_paused');
  assert.ok(asked.includes('只读：当前策略或来源范围不允许保存。'), 'the lead goes by its Chinese sentence, which every language has');
  assert.ok(!asked.some(words => /^Read-only: current policy/.test(words)),
    'the English sentence is not handed over as a key: on a page that is not Chinese it stayed English');
  /* The sentence is in the dictionary of the ten languages, and now in the Arabic one as well. */
  for (const name of ['workflow_locale.js', 'arabic_locale.js']) {
    assert.ok(read(name).includes('只读：当前策略或来源范围不允许保存。'), name + ' has the lead');
  }
});

/* ---------- the card of a settled report follows the queue ---------- */

/* W.item of the shared controls script (cut out of workflow_controls.js): what the card of a report is
   drawn from. The single read of a title/abstract report does not look at whether the team settled it; it
   answers "can be written" here. */
function itemOf(articles) {
  const reads = [];
  const context = {S: {articles, ftQueue: []}, T: key => key, taskApi: () => '/api/tasks/T',
    scope: () => 'scope', tickets: {screen: 0, fulltext: 0, coding: 0}, items: {}, readOnlyKeys: {},
    api: async route => { reads.push(route); return {writable: true, reason: null, saved: undefined, policy_version: 3, article: {}}; }};
  context.W = {renderAllowed: () => true};
  vm.createContext(context);
  vm.runInContext(between('  W.item=async(stage,key)=>{', '  W.updateProgress=async stage=>{', controlsSource), context);
  return {item: (stage, key) => context.W.item(stage, key), reads, items: context.items};
}

test('the card of a report the queue takes as settled is read-only, though the single read of the report says it can be written',
  async () => {
    const page = itemOf([{zotero_key: 'A', completed: true, writable: false, reason: 'stage_completed_read_only'}, {zotero_key: 'B', completed: false}]);
    const settled = await page.item('screen', 'A');
    assert.equal(settled.writable, false, 'the card cannot be clicked');
    assert.equal(settled.reason, 'stage_completed_read_only', 'and says why (the words are chosen by the queue)');
    assert.equal(page.items.screen.writable, false, 'what the page keeps of the report is read-only too');
    assert.deepEqual(page.reads, ['/api/tasks/T/work-items/screen/A'], 'nothing more is asked');
    const open = await page.item('screen', 'B');
    assert.equal(open.writable, true, 'a report the queue does not take as settled is what its read says');
  });

test('a report the reader decided in a task of their own, or a queue that knows nothing of the report, is left to its read', async () => {
  /* Alone in a task: completed means the reader's own decision; the report stays one they can decide again. */
  const own = itemOf([{zotero_key: 'A', completed: true, writable: true, reason: null}]);
  assert.equal((await own.item('screen', 'A')).writable, true);
  /* The queue of the page has no row for the report (or no queue was loaded). */
  for (const articles of [[], undefined]) {
    const page = itemOf(articles);
    assert.equal((await page.item('screen', 'A')).writable, true, 'nothing to follow: the read decides');
  }
  /* The full-text page follows its own queue the same way. */
  const context = {S: {articles: [], ftQueue: [{zotero_key: 'F', completed: true, writable: false, reason: 'stage_completed_read_only'}]},
    T: key => key, taskApi: () => '/api/tasks/T', scope: () => 'scope', tickets: {screen: 0, fulltext: 0, coding: 0}, items: {}, readOnlyKeys: {},
    api: async () => ({writable: true, reason: null, policy_version: 3, article: {}})};
  context.W = {renderAllowed: () => true};
  vm.createContext(context);
  vm.runInContext(between('  W.item=async(stage,key)=>{', '  W.updateProgress=async stage=>{', controlsSource), context);
  const settled = await context.W.item('fulltext', 'F');
  assert.equal(settled.writable, false);
  assert.equal(settled.reason, 'stage_completed_read_only');
});

/* ---------- a read that goes as a POST ---------- */

/* api() of the page, cut out of index.html, on a fake request layer. */
function apiPage() {
  const asks = [], mobile = [];
  const context = {
    apiRequest: (path, opts) => new Promise((resolve, reject) => { asks.push({path, opts, resolve, reject}); }),
  };
  context.window = {RFMobileMotion: {beginWrite: (path, opts) => { const watch = {path, opts, finished: []}; mobile.push(watch);
    return {finish: (ok, value) => watch.finished.push([ok, value])}; }}};
  vm.createContext(context);
  vm.runInContext('let apiPendingWrites = 0;', context);
  vm.runInContext(between('async function api(path, opts = {}) {', 'async function apiRequest('), context);
  return {asks, mobile, pending: () => vm.runInContext('apiPendingWrites', context),
    api: (path, opts) => vm.runInContext('api', context)(path, opts)};
}

test('a request marked readOnly goes as it was asked (POST) but is not counted as a save on its way', async () => {
  const page = apiPage();
  const read = page.api('/api/tasks/T/article-tags/marks/keyed', {method: 'POST', readOnly: true, body: {zotero_keys: ['K1', 'K2']}});
  assert.equal(page.pending(), 0, 'nothing counts as a save on its way');
  assert.equal(page.mobile.length, 0, 'the mobile write observer is not told');
  assert.equal(page.asks[0].opts.method, 'POST', 'the request itself is not changed');
  assert.equal(page.asks[0].opts.body.zotero_keys.length, 2);
  page.asks[0].resolve({marks: {}}); await read;
  assert.equal(page.pending(), 0);
});

test('a read marked readOnly that fails counts as nothing either', async () => {
  const page = apiPage();
  const read = page.api('/api/tasks/T/article-tags/marks/keyed', {method: 'POST', readOnly: true, body: {}});
  page.asks[0].reject(new Error('offline'));
  await assert.rejects(read, /offline/);
  assert.equal(page.pending(), 0, 'the counter is not left above zero');
  assert.equal(page.mobile.length, 0);
});

test('a write without the mark is counted as a save on its way, and handed to the mobile observer, as before', async () => {
  const page = apiPage();
  const saving = page.api('/api/tasks/T/decisions', {method: 'POST', body: {zotero_key: 'K1'}});
  assert.equal(page.pending(), 1, 'a save is on its way');
  assert.equal(page.mobile.length, 1, 'the mobile write observer is told');
  page.asks[0].resolve({ok: true}); await saving;
  assert.equal(page.pending(), 0, 'and it is done');
  assert.deepEqual(page.mobile[0].finished, [[true, {ok: true}]]);
  const putting = page.api('/api/tasks/T/article-tags/marks/K1', {method: 'PUT', body: {add: ['a']}});
  assert.equal(page.pending(), 1, 'other methods count as before');
  page.asks[1].reject(new Error('refused'));
  await assert.rejects(putting, /refused/);
  assert.equal(page.pending(), 0);
});

test('a plain read (GET) is not counted, as before', async () => {
  const page = apiPage();
  const reading = page.api('/api/tasks/T/work-queue/screen');
  assert.equal(page.pending(), 0);
  assert.equal(page.mobile.length, 0);
  page.asks[0].resolve({queue: []}); await reading;
});

test('the page script hands the readOnly mark only to the read of the tags of the rows, and api() knows the mark', () => {
  assert.match(between('async function api(path, opts = {}) {', 'async function apiRequest('),
    /const isWrite = !opts\.readOnly && /, 'api() lets a request marked readOnly out of the count of saves');
  const tags = read('article_tags.js');
  const at = tags.indexOf("tagsPath() + '/marks/keyed'");
  if (at < 0) return assert.fail('the read of the tags of the rows is not found');
  const call = tags.slice(at, tags.indexOf('});', at));
  assert.match(call, /method: 'POST', readOnly: true/, 'the read of the tags of the rows carries the mark');
  /* Two reads of the tags of the rows now: the rows a list drew, and the whole of a list the page
     keeps in memory (the conflict page). Both carry the mark, and nothing else does. */
  const reads = [...tags.matchAll(/tagsPath\(\) \+ '\/marks\/keyed', \{method: 'POST', readOnly: true/g)];
  assert.equal(reads.length, 2, 'both reads of the tags of the rows carry the mark');
  assert.equal((tags.match(/readOnly: true/g) || []).length, 2, 'no other request of the tags carries it');
});
