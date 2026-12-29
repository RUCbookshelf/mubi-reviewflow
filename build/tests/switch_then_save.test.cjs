'use strict';
/*
 * Decisions are switched to first and saved in the background; "Skip for now" no longer
 * reloads the whole queue. A switch on the server turns both off: the page then works as before.
 * A decision whose answer was lost is checked against the server before it counts as not saved
 * or is discarded; a failed save jumps back unless the reader is editing the record on the screen.
 *
 * The page script is cut out of custom_frontend/index.html (and the leave guard out of
 * custom_frontend/workflow_controls.js) between its start and end markers and run on a
 * small fake page: the requests are answered by the test, the timers are run by the test.
 *
 * Run the same file against the code before the change with RF_CORE_REPO=<that tree>:
 * the markers are missing there, so every test is red.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8');
const html = read('index.html').replace(/\r\n/g, '\n');
const between = (start, end, source = html) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};

/* ---------- a small fake page ---------- */
const active = { element: null };
function node(tag) {
  const classes = new Set();
  const item = {
    tag, children: [], attrs: {}, listeners: {}, isConnected: true, parentElement: null, hidden: false, disabled: false,
    value: '', dataset: {}, style: {}, _text: '',
    classList: {
      add: (...names) => names.forEach(name => classes.add(name)),
      remove: (...names) => names.forEach(name => classes.delete(name)),
      contains: name => classes.has(name),
      toggle(name, force) { const on = force === undefined ? !classes.has(name) : !!force; if (on) classes.add(name); else classes.delete(name); },
    },
    get className() { return [...classes].join(' '); },
    set className(value) { classes.clear(); String(value).split(/\s+/).filter(Boolean).forEach(name => classes.add(name)); },
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    append(...items) { for (const child of items.flat(Infinity)) if (child !== null && child !== undefined) { child.parentElement = this; this.children.push(child); } },
    replaceChildren(...items) { this.children = []; this._text = ''; this.append(...items); },
    insertBefore(child, before) {
      if (child.parentElement) child.parentElement.children = child.parentElement.children.filter(item => item !== child);
      child.parentElement = this;
      const at = before ? this.children.indexOf(before) : -1;
      if (at < 0) this.children.push(child); else this.children.splice(at, 0, child);
    },
    remove() {
      this.isConnected = false;
      if (this.parentElement) this.parentElement.children = this.parentElement.children.filter(child => child !== this);
      this.parentElement = null;
    },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    removeAttribute(name) { delete this.attrs[name]; },
    hasAttribute(name) { return name in this.attrs; },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    focus() { active.element = this; },
    showModal() { this.open = true; },
    close() { this.open = false; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
  };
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
const doc = { get activeElement() { return active.element; } };

/* The parts of the page script, cut out when a test first needs them (so that every test is
   red on its own against a page script that does not have them yet). */
const KEYS = between('const reasonSlideStart = new WeakMap();', '/* ---------- 登录');
const pageScript = () => [
  between('function clearScreenAnimation()', 'function workspacePositionKey'),
  between('function nextUndecided()', 'function renderScreenHist()'),
  between('async function skipFormalScreening(', '/* 「暂时跳过」回话之后就地改页面'),
  between('/* 「暂时跳过」回话之后就地改页面', '/* 保存后刷新队列'),
  between('const queueRefreshHeld', 'async function screenDecide('),
  between('async function screenDecide(', '/* ---------- 文献复筛 ----------'),
  between('async function fullDecideSync(', 'async function fullDecide('),
  between('async function fullDecide(', "\n\$('#ftReason').addEventListener"),
  KEYS,
];
const flush = () => new Promise(resolve => setImmediate(resolve));

/* on: the server's switch for saving in the background is on (the page reads it once when it enters the app). */
function harness(keys = ['A', 'B', 'C', 'D'], { on = true } = {}) {
  const timers = [], sent = [], toasts = [], handlers = {}, drafts = new Map(), elements = {}, items = {};
  const calls = { order: [], render: 0, loadScreen: 0, loadFulltext: 0, renderFt: 0, pdf: 0, al: 0, undoSync: 0, opened: [], go: [], pickTask: 0, progress: 0 };
  const $ = selector => { if (!elements[selector]) elements[selector] = node('div'); return elements[selector]; };
  for (const selector of ['#scrCard', '#scrBody', '#excReason', '#excCustomReason', '#ftReason', '#ftCustomReason']) $(selector);
  const pageOf = {};
  /* Every test has a page body of its own: a dialog left open by a test that failed is not found by the next one. */
  const document = {
    body: node('body'), get activeElement() { return active.element; },
    getElementById: id => (id === 'rfPilotGate' ? elements.pilotGate : null),
    querySelector: selector => {
      const match = /^section\.page\[data-p="(\w+)"\]$/.exec(selector);
      return match ? (pageOf[match[1]] ||= node('section')) : null;
    },
    addEventListener(type, handler) { (handlers[type] ||= []).push(handler); },
  };
  const S = {
    user: { username: 'u' }, task: { task_id: 'task' }, taskVersion: 1, screener: 'u', page: 'screen', screeningEnabled: true,
    articles: keys.map(key => ({ zotero_key: key, title: 'Study ' + key })), decisions: {}, screenEditingKey: null,
    screenLoadedTask: 'task', scrIdx: 0, screenSkippedKeys: new Set(),
    al: { mode: 'import', pendingKeys: new Set() },
    ftQueue: keys.map(key => ({ zotero_key: key, title: 'Study ' + key })), ftDec: {}, ftDecisionRows: {}, ftUndoSaved: null,
    ftSkippedKeys: new Set(), fulltextLoadedTask: 'task', ftIdx: 0,
  };
  const controls = {
    canSave: () => true, renderAllowed: () => true,
    activeItem: stage => items[stage] ||= { key: S.articles[0].zotero_key, policy_version: 3, saved: undefined },
    scope: () => 'scope', selectedSource: () => '',
    error: error => toasts.push(['error', error]), markDecisionClean() {},
    updateProgress: stage => { calls.order.push('refresh:' + stage); return Promise.resolve(); },
    showSkipCounts: (stage, pending, skipped) => { calls.skipCounts = { stage, pending, skipped }; },
    registerDraft: (name, draft) => drafts.set(name, draft),
    guard: async () => true,
  };
  const context = {
    S, console,
    setTimeout: (fn, ms) => { const timer = { fn, ms, handle: {} }; timers.push(timer); return timer.handle; },
    clearTimeout: handle => { const at = timers.findIndex(timer => timer.handle === handle); if (at >= 0) timers.splice(at, 1); },
    screenSaving: null, screenRequestVersion: 1, screenAnimationVersion: 0,
    window: {
      WorkflowControls: controls,
      /* A dialog is open on the page when the test opened one. */
      RFModalActive: () => !!elements.dialog?.open,
      WorkspaceUndo: {
        isBusy: () => false, sync() { calls.undoSync++; }, refresh() {}, beginSave() {}, endSave() {},
        restoreReason: (select, custom, reason) => {
          select.value = '__custom__';           // the fake page has no list of reasons: every reason is a custom one
          custom.value = reason;
        },
      },
      addEventListener() {},
    },
    WorkflowControls: controls, document, el, $,
    T: (template, ...args) => template.replace(/\{(\d+)\}/g, (_, index) => args[index] ?? ''),
    /* The real toast() hands back its box (or nothing); this one hands back nothing. */
    toast: (message, kind) => { toasts.push([kind, message]); }, DEC_KEY: { include: 'inc', exclude: 'exc' },
    taskApi: () => '/api/tasks/task', scrQ: () => '?screener=u',
    api: (route, options) => new Promise((resolve, reject) => {
      sent.push({ route, options, resolve, reject });
      calls.order.push(((options?.method === 'POST') ? 'save:' : 'get:') + (options?.body?.zotero_key || ''));
    }),
    recordALDecision: () => {},
    renderScreenHist() {}, renderScreen: async () => { calls.render++; calls.order.push('render'); },
    loadScreen: async () => { calls.loadScreen++; }, loadFulltext: async () => { calls.loadFulltext++; },
    renderFtDoc: async () => { calls.renderFt++; }, openFtPdf: async () => { calls.pdf++; }, refreshALStatus() { calls.al++; },
    fulltextCaption: progress => 'caption ' + progress.screened,
    pickTask: async () => { calls.pickTask++; return true; }, go: async page => { calls.go.push(page); S.page = page; return true; },
    openReadingArticle: async (stage, key) => { calls.opened.push([stage, key]); return true; },
    refreshProgress: async () => { calls.progress++; },
    showScreenReasonList() {}, closeScreenReasonList() {},
  };
  context.curFt = () => S.ftQueue[S.ftIdx] || null;
  vm.createContext(context);
  /* "Is something unsaved on the record on the screen?" is answered by the real code, cut out of the shared
     controls script (not by a stand-in that always says no). The two helpers only count what the page asked for. */
  context.W = controls; vm.runInContext("scope = () => 'scope';", context);
  vm.runInContext(between('  const decisionBaselines={};', '  /* ---- F27', read('workflow_controls.js')), context);
  const putBack = controls.markReasonDraft, restore = controls.restoreDecisionBaseline;
  controls.markReasonDraft = stage => { calls.reasonDraft = stage; putBack(stage); };
  controls.restoreDecisionBaseline = (stage, value) => { calls.restored = value; restore(stage, value); };
  for (const code of pageScript()) vm.runInContext(code, context);
  vm.runInContext('saveInBackground = ' + on, context);
  return {
    context, S, controls, items, timers, sent, toasts, drafts, elements, calls, handlers, pageOf,
    openDialog() { elements.dialog ||= node('dialog'); elements.dialog.showModal(); },
    closeDialog() { elements.dialog?.close(); },
    /* The record on the screen has been drawn with nothing picked on it (what drawing a record does at its end). */
    drawn: () => { controls.markDecisionClean('screen'); controls.markDecisionClean('fulltext'); },
    take: ms => {
      const at = timers.findIndex(timer => timer.ms === ms);
      assert.ok(at >= 0, 'a timer of ' + ms + ' ms is waiting');
      return Promise.resolve(timers.splice(at, 1)[0].fn());
    },
    waiting: ms => timers.filter(timer => timer.ms === ms).length,
    notice: () => (pageOf[S.page]?.children || []).find(child => child.attrs.id === 'rfSaveQueueNotice') || null,
    keyOf: request => request.options.body.zotero_key,
    queue: () => context.window.RFSaveQueue,
    shown: () => S.articles[S.scrIdx]?.zotero_key,
    /* A failed save asks the server for the decision of that record; answering it is a separate step. */
    asking: () => sent.filter(request => request.route.includes('/work-items/')).at(-1) || null,
  };
}
const answer = (extra = {}) => ({ progress: { total: 4, screened: 1, include: 1 }, ...extra });
const failure = status => Object.assign(new Error('request failed (' + status + ')'), { status });
/* Objects made inside the page's context have another prototype: compare what they hold. */
const plain = value => JSON.parse(JSON.stringify(value));
const errors = x => x.toasts.filter(item => item[0] === 'error').length;

/* ---------- screening page: switch first, save in the background ---------- */

test('a click records the decision at once and changes to the next record before the request is answered', async () => {
  const x = harness();
  await x.context.screenDecide('include');
  assert.deepEqual(plain(x.S.decisions.A), { decision: 'include', reason: '', criterion: null }, 'the record counts as decided on the page at once');
  assert.equal(x.sent.length, 0, 'its save is not sent yet: the next record is asked for first');
  assert.equal(x.queue().pending(), true, 'but it counts as not saved yet');
  assert.ok(x.elements['#scrCard'].classList.contains('out'), 'the card flies out');
  assert.equal(x.shown(), 'A', 'the next record is asked for once the card has flown out');
  assert.equal(x.waiting(220), 1);
  await x.take(220); await flush();
  assert.deepEqual(x.calls.order, ['render', 'save:A'], 'the request for the next record goes out before the save (both use the same task lock on the server)');
  assert.equal(x.keyOf(x.sent[0]), 'A');
  assert.deepEqual(plain(x.sent[0].options.body), { zotero_key: 'A', decision: 'include', reason: '', expected_policy_version: 3, criterion: null });
  assert.equal(x.sent[0].route, '/api/tasks/task/decisions?screener=u');
  assert.equal(x.shown(), 'B', 'the next record is selected while the save is still unanswered');
  assert.equal(x.timers.length, 0, 'the fallback timer of the held save is gone once it is sent');
  assert.equal(x.sent.length, 1, 'nothing else was asked for before the save');
  assert.equal(x.queue().busy(), true);
  assert.equal(x.queue().pending(), true);
  assert.equal(x.calls.order.filter(step => step.startsWith('refresh:')).length, 0, 'the queue is not refreshed before the save is answered');
  x.sent[0].resolve(answer()); await flush();
  assert.equal(x.calls.order.filter(step => step.startsWith('refresh:')).length, 1, 'the queue is refreshed once the save has answered and the next card is there');
  assert.equal(x.queue().pending(), false);
});

test('a save that is still waiting for the change to the next record goes out by itself two seconds later', async () => {
  const x = harness();
  await x.context.screenDecide('include');
  x.context.clearScreenAnimation();                   // the change to the next record is called off
  assert.equal(x.waiting(2000), 1);
  await x.take(2000); await flush();
  assert.equal(x.sent.length, 1, 'the decision is saved anyway');
  x.sent[0].resolve(answer()); await flush();
  assert.equal(x.queue().pending(), false);
});

test('the card does not count again while it flies out, so holding a key cannot decide a batch', async () => {
  const x = harness();
  await x.context.screenDecide('include');
  await x.context.screenDecide('include');
  assert.deepEqual(Object.keys(x.S.decisions), ['A'], 'a second click during the flight of the card does not count');
  await x.take(220); await flush();
  assert.equal(x.sent.length, 1);
});

test('saves are sent one at a time in the order of the clicks', async () => {
  const x = harness(['A', 'B', 'C', 'D']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.elements['#excReason'].value = '人群不符';
  await x.context.screenDecide('exclude');
  await x.take(220); await flush();
  x.elements['#excReason'].value = '';
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  assert.equal(x.shown(), 'D');
  assert.equal(x.sent.length, 1, 'only the first save is out: the others wait for its answer');
  assert.equal(x.calls.undoSync, 1, 'the undo button knows that a save is on its way');
  x.sent[0].resolve(answer()); await flush();
  assert.deepEqual(x.sent.map(x.keyOf), ['A', 'B'], 'the second save goes out once the first has answered');
  assert.equal(x.sent[1].options.body.reason, '人群不符');
  assert.equal(x.sent[1].options.body.decision, 'exclude');
  x.sent[1].resolve(answer()); await flush();
  assert.deepEqual(x.sent.map(x.keyOf), ['A', 'B', 'C']);
  x.sent[2].resolve(answer()); await flush();
  assert.equal(x.queue().busy(), false);
  assert.equal(x.calls.undoSync, 2, 'and that nothing is on its way any more');
  for (const key of ['A', 'B', 'C']) assert.ok(x.S.decisions[key], key + ' is decided on the page');
});

test('what is sent is what was on the page at the click, not what is there when the request goes out', async () => {
  const x = harness(['A', 'B']);
  x.elements['#excReason'].value = '人群不符';
  await x.context.screenDecide('exclude');
  // The reader moves on; the form of the next record shows another reason and the policy moves on.
  await x.take(220); await flush();
  x.elements['#excReason'].value = '重复文献';
  x.controls.activeItem('screen').policy_version = 9;
  x.sent[0].resolve(answer()); await flush();
  assert.equal(x.sent[0].options.body.reason, '人群不符');
  assert.equal(x.sent[0].options.body.expected_policy_version, 3);
});

test('a saved answer moves the progress bar and the scope line', async () => {
  const x = harness();
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.sent[0].resolve(answer({ progress: { total: 40, screened: 10, include: 4 } }));
  await flush();
  assert.equal(x.elements['#barScreen'].style.width, '25.0%');
  assert.equal(x.elements['#capScreen'].textContent, '初筛进度 10 / 40 · 纳入 4');
  assert.deepEqual(x.calls.order.filter(step => step.startsWith('refresh:')), ['refresh:screen'], 'the scope line is refreshed after the next card is there');
  assert.equal(x.calls.al, 1);
});

/* The server handles the read behind the scope line and the read of the next record one after the other, and on a
   task of many thousands of references that read is long: it must not be made behind every save of a run. */
const scopeReadsOf = x => x.calls.order.filter(step => step.startsWith('refresh:'));
test('while the reader keeps deciding, the scope line is not read behind every save: once when the reader stops', async () => {
  const x = harness(['A', 'B', 'C', 'D', 'E']);
  let now = 1700000000000;
  x.context.now = () => now;
  vm.runInContext('Date.now = now', x.context);
  const decide = async key => {
    await x.context.screenDecide('include');
    await x.take(220); await flush();
    assert.equal(x.keyOf(x.sent.at(-1)), key);
    x.sent.at(-1).resolve(answer()); await flush();
  };
  await decide('A');                                       // nothing came before it: read right after the save, as before
  assert.deepEqual(scopeReadsOf(x), ['refresh:screen']);
  now += 600; await decide('B');                           // 0.6 s after the one before: a run
  now += 600; await decide('C');
  assert.deepEqual(scopeReadsOf(x), ['refresh:screen'], 'nothing more is read while the reader keeps deciding');
  assert.equal(x.elements['#capScreen'].textContent, '初筛进度 1 / 4 · 纳入 1', 'the progress bar does not wait for that read');
  assert.equal(x.waiting(2300), 1, 'one read is set for 2.3 s after the last click');
  now += 2299;
  assert.equal(x.waiting(2300), 1);
  now += 1;
  await x.take(2300); await flush();
  assert.deepEqual(scopeReadsOf(x), ['refresh:screen', 'refresh:screen'], 'the line is read once for the run');
  now += 2000; await decide('D');                          // 2 s after the one before: a decision that stands alone
  assert.deepEqual(scopeReadsOf(x), ['refresh:screen', 'refresh:screen', 'refresh:screen'], 'read right after its save');
  assert.equal(x.waiting(2300), 0);
});

test('a run that goes on and on still reads the scope line every half minute, and a read set for a run is dropped when the task is left', async () => {
  const keys = Array.from({ length: 56 }, (_, index) => 'K' + index);
  const x = harness(keys);
  let now = 1700000000000;
  x.context.now = () => now;
  vm.runInContext('Date.now = now', x.context);
  const decide = async key => {
    await x.context.screenDecide('include');
    await x.take(220); await flush();
    x.sent.at(-1).resolve(answer()); await flush();
  };
  for (const key of keys.slice(0, 51)) { now += 600; await decide(key); }   // half a minute of deciding, 0.6 s apart
  assert.equal(scopeReadsOf(x).length, 1, 'the first decision, then nothing: the reader has not stopped');
  now += 600; await decide(keys[51]);                       // 30.6 s since the last read
  assert.equal(scopeReadsOf(x).length, 2, 'read again: the line must not stay on old numbers all session');
  assert.equal(x.waiting(2300), 0, 'read at once, not later');
  for (const key of keys.slice(52)) { now += 600; await decide(key); }
  assert.equal(scopeReadsOf(x).length, 2);
  assert.equal(x.waiting(2300), 1, 'the run goes on: the next read waits for the pause');
  x.S.task = { task_id: 'another task' };                  // the reader left the task before that moment
  now += 2300;
  await x.take(2300); await flush();
  assert.equal(scopeReadsOf(x).length, 2, 'nothing is read for a task the reader has left');
});

test('a save that fails while the reader is still on the record cancels the change and reports the error as before', async () => {
  // In the usual way the save is only sent once the card has flown out, so this happens with the synchronous way (pilot gate).
  const x = harness(['A', 'B', 'C', 'D']);
  x.elements.pilotGate = node('div');
  x.elements['#excReason'].value = '人群不符';
  const deciding = x.context.screenDecide('exclude');
  await flush();
  assert.ok(x.elements['#scrBody'].children.some(child => child.attrs.id === 'scrSaveStatus'));
  x.sent[0].reject(failure(403)); await deciding; await flush();
  assert.equal(x.elements['#scrCard'].classList.contains('out'), false, 'the card comes back');
  assert.equal(x.shown(), 'A', 'the reader stays on the record');
  assert.equal(x.S.decisions.A, undefined, 'the record is undecided again');
  assert.equal(errors(x), 1, 'the error is reported');
  assert.equal(x.elements['#excReason'].value, '人群不符', 'the form is left as it was');
  assert.equal(x.notice(), null, 'no lasting notice: the reader is still here and has been told');
  assert.equal(x.queue().pending(), false, 'nothing is left in the queue');
  assert.equal(x.waiting(220), 0, 'the change to the next record that was cancelled does not happen later');
  assert.equal(x.shown(), 'A', 'the change to the next record that was cancelled does not happen later');
  assert.equal(x.calls.render, 0);
  assert.equal(x.calls.order.filter(step => step.startsWith('refresh:')).length, 0, 'a failed save does not refresh the queue');
});

test('a save that fails after the reader has moved on takes the decision back and jumps to that record', async () => {
  const x = harness(['A', 'B', 'C']);
  x.elements['#excReason'].value = '人群不符';
  await x.context.screenDecide('exclude');
  await x.take(220); await flush();
  assert.equal(x.shown(), 'B');
  x.elements['#excReason'].value = '';                  // the form of the next record
  x.sent[0].reject(failure(403)); await flush(); await flush();
  assert.equal(x.shown(), 'A', 'the page is back on the record that was not saved');
  assert.equal(x.S.decisions.A, undefined, 'the record is undecided again');
  assert.equal(x.context.nextUndecided(), 0, 'and is back at its place in the queue');
  assert.equal(x.calls.render, 2, 'the record is drawn again');
  assert.equal(x.elements['#excCustomReason'].value, '人群不符', 'the reason chosen at the click is back in the form');
  assert.equal(x.calls.reasonDraft, 'screen', 'the reason counts as an unsaved draft: after a 409 the page must not draw the record again, that would wipe it');
  assert.equal(x.calls.restored, undefined, 'the baseline from before the click is not put back: a reason was chosen, so it is a draft');
  assert.equal(errors(x), 1, 'the error is reported');
  assert.equal(x.notice(), null, 'no lasting notice: the reader is on the record');
  assert.equal(x.queue().busy(), false);
  assert.equal(x.queue().pending(), false, 'nothing is left in the queue for this decision');
  assert.equal(x.elements['#scrCard'].classList.contains('out'), false);
  // Deciding it again saves it and goes to the next undecided record.
  await x.context.screenDecide('exclude'); await x.take(220); await flush();
  assert.equal(x.shown(), 'B');
  x.sent[1].resolve(answer()); await flush();
  assert.equal(x.S.decisions.A.decision, 'exclude');
});

test('the reason put back on the record the page jumped to is an unsaved draft, even when it is the reason carried over from the record before', () => {
  // After a 409 the page reads the current policy again; a record without a draft is drawn again, and the carried
  // default is not applied when a record is reopened, so the reason would be gone.
  const x = harness(['A', 'B']);
  const controls = x.controls;                             // the harness loads this part of the shared controls script
  controls.markDecisionClean('screen');                     // the record is drawn, nothing is picked
  assert.equal(controls.decisionDirty(), false);
  x.elements['#excReason'].value = '人群不符';
  assert.equal(controls.decisionDirty(), true, 'a reason picked on the record is a draft');
  controls.markDecisionClean('screen');                     // the page has just carried it over as the default
  assert.equal(controls.decisionDirty(), false);
  controls.markReasonDraft('screen');                       // the page jumped back to the record and put the reason back
  assert.equal(controls.decisionDirty(), true, 'it is a draft again: the record is not drawn again');
  assert.equal(x.elements['#excReason'].value, '人群不符', 'the reason itself is not touched');
  controls.markDecisionClean('screen');
  assert.equal(controls.decisionDirty(), false, 'deciding it makes the record clean again');
});

test('when the reader is writing something on another record, a failed save does not jump back: a lasting notice stays and "Go to it" opens the record', async () => {
  const x = harness(['A', 'B', 'C']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.drawn();                                                        // the next record is on the screen with nothing picked
  x.elements['#excReason'].value = '人群不符';          // a reason is picked, a note is being written: not saved yet
  x.sent[0].reject(failure(403)); await flush(); await flush();
  assert.equal(x.shown(), 'B', 'the reader stays where they are: what they are writing is not lost');
  assert.equal(x.elements['#excReason'].value, '人群不符');
  assert.equal(x.calls.render, 1, 'the record on the screen is not drawn again');
  assert.equal(x.S.decisions.A, undefined, 'the failed record is undecided again');
  assert.equal(errors(x), 1);
  const notice = x.notice();
  assert.ok(notice, 'a notice is on the page');
  assert.equal(notice.textContent, '有 1 条筛选决定尚未保存：《Study A…》查看未保存的决定');
  assert.equal(notice.attrs.role, 'status');
  assert.equal(x.queue().busy(), false, 'nothing is on its way');
  assert.equal(x.queue().pending(), true, 'but there is an unsaved decision');
  assert.deepEqual(plain(x.queue().failed()), ['《Study A…》']);
  assert.equal(x.waiting(2600) + x.waiting(4500), 0, 'the notice does not fade like a toast');
  // The notice follows the reader to the other screening page.
  x.S.page = 'fulltext'; x.context.renderDecisionSaveNotice();
  assert.equal(x.notice().textContent, '有 1 条筛选决定尚未保存：《Study A…》查看未保存的决定');
  // "Go to it" goes back to the screening page and opens the record.
  const button = x.notice().children.find(child => child.tag === 'button');
  assert.equal(button.textContent, '查看未保存的决定');
  await button.listeners.click[0]();
  assert.deepEqual(x.calls.go, ['screen']);
  assert.deepEqual(x.calls.opened, [['screen', 'A']], 'the failed record is opened');
  x.S.scrIdx = 0; x.items.screen.key = 'A';            // what the real openReadingArticle does
  assert.ok(x.notice(), 'the decision still counts as not saved until it is decided again');
  // Deciding it again takes over from the failed save.
  await x.context.screenDecide('include');
  assert.equal(x.notice(), null, 'the notice goes with the new attempt');
  assert.deepEqual(plain(x.queue().failed()), [], 'nothing counts as not saved any more');
  await x.take(220); await flush();
  x.sent.at(-1).resolve(answer()); await flush();
  assert.equal(x.queue().pending(), false);
  assert.equal(x.S.decisions.A.decision, 'include');
});

test('a failed save does not jump back while a dialog is open', async () => {
  const x = harness(['A', 'B', 'C']);
  x.openDialog();
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.sent[0].reject(failure(409)); await flush(); await flush();
  assert.equal(x.shown(), 'B', 'the reader stays where they are');
  assert.equal(x.calls.render, 1, 'nothing is drawn again under the dialog');
  assert.equal(x.notice()?.textContent, '有 1 条筛选决定尚未保存：《Study A…》查看未保存的决定');
});

test('a failed save jumps back although other things are not saved: task settings and drafts of other pages do not hold the page', async () => {
  const x = harness(['A', 'B', 'C']);
  x.controls.settingsDirty = () => true;                 // the task workflow settings are changed and not saved
  x.controls.registerDraft('another-page', { dirty: () => true, save: async () => true });   // a draft of another page
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  assert.equal(x.controls.decisionDirty(), true, 'right after the change of record the baseline still belongs to the record before');
  assert.equal(x.controls.reasonEdited(), false, 'that is not the reader editing the record on the screen');
  x.sent[0].reject(failure(403)); await flush(); await flush();
  assert.equal(x.shown(), 'A', 'the page is back on the record that was not saved');
  assert.equal(x.notice(), null);
});

test('the reason of the record on the screen counts as being edited only once the record is drawn and something is picked on it', () => {
  const x = harness(['A', 'B']);
  assert.equal(x.controls.reasonEdited(), false, 'nothing is drawn yet');
  x.drawn();
  assert.equal(x.controls.reasonEdited(), false, 'drawn, nothing picked');
  x.elements['#excReason'].value = '人群不符';
  assert.equal(x.controls.reasonEdited(), true, 'a reason is picked: it is being edited');
  assert.equal(x.controls.decisionDirty(), true);
  x.drawn();                                             // the page carried the reason over as the default of this record
  assert.equal(x.controls.reasonEdited(), false);
  x.S.scrIdx = 1;                                       // the page changes to the next record; it is not drawn yet
  assert.equal(x.controls.decisionDirty(), true, 'the form does not match the baseline of the record before');
  assert.equal(x.controls.reasonEdited(), false, 'but nobody is editing the record on the screen');
  x.drawn();
  x.elements['#excReason'].value = '主题不符合';
  assert.equal(x.controls.reasonEdited(), true);
});

test('a failed save draws nothing for a task the reader has left, and the decision still counts as not saved', async () => {
  const x = harness(['A', 'B', 'C']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.S.task.task_id = 'other';                          // the reader is in another task when the answer comes
  // The page now holds the decisions of that other task or screener, among them its own decision for the same record.
  x.S.decisions = { A: { decision: 'exclude', reason: '人群不符' }, B: { decision: 'include' } };
  x.sent[0].reject(failure(409)); await flush(); await flush();
  assert.equal(x.calls.render, 1, 'nothing is drawn for a task the reader has left');
  assert.deepEqual(plain(x.S.decisions), { A: { decision: 'exclude', reason: '人群不符' }, B: { decision: 'include' } },
    'the decisions the page holds now are not touched: they belong to another task or screener');
  assert.equal(x.notice()?.textContent, '有 1 条筛选决定尚未保存：《Study A…》查看未保存的决定', 'the reminder stays and names the task it belongs to');
  assert.equal(x.queue().pending(), true, 'the decision still counts as not saved');
});

test('a record that was decided before goes back to its earlier decision when the new one is not saved', async () => {
  const x = harness(['A', 'B', 'C']);
  const earlier = { decision: 'include', reason: '', criterion: null, notes: 'kept' };
  x.S.decisions.A = earlier;
  x.S.screenEditingKey = 'A';                      // the reader reopened a decided record to judge it again
  x.elements['#excReason'].value = '人群不符';
  await x.context.screenDecide('exclude');
  assert.equal(x.S.decisions.A.decision, 'exclude');
  await x.take(220); await flush();
  x.sent[0].reject(failure(403)); await flush(); await flush();
  assert.equal(x.S.decisions.A, earlier, 'the earlier decision is back, not "undecided"');
  assert.equal(x.context.nextUndecided(), 1, 'the record is not offered as undecided');
  assert.equal(x.shown(), 'A', 'the reader is back on the record');
  assert.equal(x.S.screenEditingKey, 'A', 'it can be judged again straight away');
  // The same when the reader decides it again and that save is not saved either.
  x.elements['#excReason'].value = '人群不符';
  await x.context.screenDecide('exclude');
  await x.take(220); await flush();
  x.sent[1].reject(failure(403)); await flush(); await flush();
  assert.equal(x.S.decisions.A, earlier);
  assert.equal(x.S.screenEditingKey, 'A');
});

test('a temporary error (no connection, server error) is retried three times, a second, two seconds and four seconds later', async () => {
  const x = harness();
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  assert.equal(x.S.decisions.A.decision, 'include', 'the record stays decided while the save is retried');
  for (const [attempt, wait] of [[1, 1000], [2, 2000], [3, 4000]]) {
    x.sent[attempt - 1].reject(failure(attempt === 2 ? 503 : 0));
    await flush();
    assert.equal(x.sent.length, attempt, 'the next attempt waits');
    assert.equal(x.notice()?.textContent, `《Study A…》的筛选决定尚未保存，正在重试（第 ${attempt} 次）`, 'the reader is told that it is being retried');
    assert.equal(x.queue().busy(), true);
    assert.equal(x.waiting(wait), 1);
    await x.take(wait);
    assert.equal(x.sent.length, attempt + 1, 'attempt ' + (attempt + 1) + ' goes out after ' + wait + ' ms');
  }
  x.sent[3].resolve(answer()); await flush();
  assert.equal(x.queue().pending(), false);
  assert.equal(x.notice(), null, 'the notice goes once the save has gone through');
  assert.equal(errors(x), 0, 'a save that goes through on retry is not an error');
  assert.equal(x.S.decisions.A.decision, 'include');
});

test('a save that still fails after three retries is treated as failed only then', async () => {
  const x = harness(['A', 'B', 'C']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  for (const wait of [1000, 2000, 4000]) { x.sent.at(-1).reject(failure(500)); await flush(); await x.take(wait); }
  assert.equal(x.shown(), 'B', 'while the save is retried the reader is not disturbed');
  assert.equal(x.S.decisions.A.decision, 'include');
  x.sent.at(-1).reject(failure(500)); await flush(); await flush();
  assert.equal(x.sent.filter(request => request.options).length, 4, 'four attempts');
  assert.equal(x.shown(), 'B', 'the page does not move yet: the server is asked whether the decision landed after all');
  // The server says: no such decision. Only then is the save a failure.
  const asking = x.asking();
  assert.equal(asking.route, '/api/tasks/task/work-items/screen/A?screener=u', 'the decision of that one record is read');
  asking.resolve({ saved: null }); await flush(); await flush();
  assert.equal(x.shown(), 'A', 'then the page is back on the record');
  assert.equal(x.S.decisions.A, undefined);
  assert.equal(errors(x), 1);
  assert.equal(x.notice(), null);
});

test('a save the server holds although its answer was lost counts as saved: no failure, no jump, nothing left in the queue', async () => {
  // The request reached the server and was written; every answer was lost on the way back.
  const x = harness(['A', 'B', 'C']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  for (const wait of [1000, 2000, 4000]) { x.sent.at(-1).reject(failure(503)); await flush(); await x.take(wait); }
  x.sent.at(-1).reject(failure(0)); await flush(); await flush();
  assert.equal(x.asking().route, '/api/tasks/task/work-items/screen/A?screener=u');
  x.asking().resolve({ saved: { decision: 'include', exclusion_reason: '' } }); await flush(); await flush();
  assert.equal(x.shown(), 'B', 'the reader is not sent back');
  assert.equal(x.S.decisions.A.decision, 'include', 'the record is decided on the page');
  assert.equal(x.queue().pending(), false, 'nothing counts as not saved');
  assert.equal(x.queue().busy(), false);
  assert.equal(x.notice(), null);
  assert.equal(errors(x), 0, 'nothing went wrong for the reader');
  assert.deepEqual(x.toasts.at(-1), ['inc', '✓ 已纳入《Study A…》'], 'the reader is told it is included, as after any saved decision');
  assert.equal(x.calls.progress, 1, 'the progress bars are read again');
  assert.equal(x.drafts.get('decision-saves').dirty(), false, 'nothing counts as unsaved work');
});

test('what the server holds must be this very decision: another reason or another decision is a failure', async () => {
  for (const saved of [{ decision: 'exclude', exclusion_reason: '主题不符合' }, { decision: 'include', exclusion_reason: '' }]) {
    const x = harness(['A', 'B', 'C']);
    x.elements['#excReason'].value = '人群不符';
    await x.context.screenDecide('exclude');
    await x.take(220); await flush();
    for (const wait of [1000, 2000, 4000]) { x.sent.at(-1).reject(failure(503)); await flush(); await x.take(wait); }
    x.sent.at(-1).reject(failure(503)); await flush(); await flush();
    x.asking().resolve({ saved }); await flush(); await flush();
    assert.equal(x.shown(), 'A', 'the page is back on the record that was not saved');
    assert.equal(x.S.decisions.A, undefined);
    assert.equal(errors(x), 1);
  }
});

test('a decision the server refused is dropped without asking the server', async () => {
  const x = harness(['A', 'B', 'C']);
  x.openDialog();
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.sent[0].reject(failure(409)); await flush(); await flush();
  assert.equal(x.sent.length, 1, 'no attempt again and no read: a refusal means the server did not write it');
  assert.deepEqual(plain(x.queue().failed()), ['《Study A…》']);
  assert.equal(await x.drafts.get('decision-saves').check(), true, 'it can be discarded straight away');
  assert.equal(x.sent.length, 1);
});

test('when the server cannot be asked, the decision counts as not saved and "Discard" asks first: it is not dropped while the answer is missing', async () => {
  const x = harness(['A', 'B', 'C']);
  x.openDialog();                                     // the page must not jump back under the dialog
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  for (const wait of [1000, 2000, 4000]) { x.sent.at(-1).reject(failure(0)); await flush(); await x.take(wait); }
  x.sent.at(-1).reject(failure(0)); await flush(); await flush();
  const asking = x.asking();
  assert.ok(asking, 'the server is asked whether the decision landed');
  asking.reject(failure(0)); await flush(); await flush();          // the network is still down
  assert.deepEqual(plain(x.queue().failed()), ['《Study A…》'], 'so it counts as not saved');
  const draft = x.drafts.get('decision-saves');
  // "Discard" asks the server first; while the answer is missing the decision is not dropped.
  let checked = 'not yet';
  draft.check().then(value => { checked = value; });
  await flush();
  assert.equal(checked, 'not yet', 'the server is asked first');
  assert.notEqual(x.asking(), asking, 'asked again');
  x.asking().reject(failure(0)); await flush();
  assert.equal(checked, false, 'no answer: this one is not discarded');
  assert.deepEqual(plain(x.queue().failed()), ['《Study A…》'], 'it is still there');
  assert.equal(x.toasts.at(-1)[0], 'warn');
  assert.equal(x.toasts.at(-1)[1], '有 1 条筛选决定尚未保存：《Study A…》', 'the reader is told it is still not saved');
  // The server answers: it holds the decision after all. It counts as saved, and is not dropped.
  checked = 'not yet';
  draft.check().then(value => { checked = value; });
  await flush();
  assert.ok(x.asking() !== asking, 'asked again');
  x.asking().resolve({ saved: { decision: 'include' } }); await flush();
  assert.equal(checked, true);
  assert.equal(x.queue().pending(), false);
  assert.equal(x.S.decisions.A.decision, 'include', 'decided on the page, as on the server');
  // The server answers: it does not hold it. Now it may be discarded like any refused decision.
  const y = harness(['A', 'B', 'C']);
  y.openDialog();
  await y.context.screenDecide('include');
  await y.take(220); await flush();
  y.sent[0].reject(failure(0)); await flush();
  for (const wait of [1000, 2000, 4000]) { y.sent.at(-1).reject(failure(0)); await flush(); await y.take(wait); }
  y.sent.at(-1).reject(failure(0)); await flush(); await flush();
  y.asking().reject(failure(0)); await flush(); await flush();
  const askingY = y.asking();
  let answer = null;
  y.drafts.get('decision-saves').check().then(value => { answer = value; });
  await flush();
  const askedAgain = y.asking();
  assert.notEqual(askedAgain, askingY, 'asked again before discarding');
  askedAgain.resolve({ saved: null }); await flush();
  assert.equal(answer, true, 'the server does not hold it: it may be discarded');
  y.drafts.get('decision-saves').discard();
  assert.equal(y.queue().pending(), false);
});

test('a refusal that came after a lost answer is checked too: the first attempt may have been written', async () => {
  const x = harness(['A', 'B', 'C']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.sent[0].reject(failure(0)); await flush(); await x.take(1000);      // written on the server, answer lost
  x.sent[1].reject(failure(409)); await flush(); await flush();         // the second attempt is refused
  assert.equal(x.sent.length, 3, 'no retry after the refusal, but the server is asked');
  x.asking().resolve({ saved: { decision: 'include' } }); await flush(); await flush();
  assert.equal(x.shown(), 'B');
  assert.equal(x.queue().pending(), false, 'the first attempt had saved it: it counts as saved');
});

test('"Discard" in the leave dialog asks the drafts first and stays open while a decision cannot be checked', async () => {
  const x = harness(['A', 'B', 'C']);
  const source = read('workflow_controls.js');
  Object.assign(x.context, {
    W: x.controls, dialogPromise: null, autoReload: null, settingsDirty: false, alDirty: false, libraryDirty: false, dirtyFields: new Set(),
    alIds: [], alBaseline: null, draftBaseline: null, editorRendered: null, registeredDrafts: x.drafts, saveALSettings: async () => true, policyEditor() {},
    literal: (tag, text) => el(tag, { text: String(text ?? '') }), apiPendingWrites: 0,
  });
  x.context.window.WorkflowEvidence = { dirty: () => false, uploading: () => false, discard() {} };
  x.context.window.WorkflowExtraction = { dirty: () => false, saving: () => false, discard() {} };
  x.controls.settingsDirty = () => false;
  x.controls.clearRecovery = () => {};                  // set by the part of the file that is not cut out here
  x.controls.reasonDraft = () => null;
  x.controls.reasonDraftOnly = () => null;
  vm.runInContext(between("  const n = (tag, text, attrs={}) =>", "  document.addEventListener('reviewflow:language-changed'", source), x.context);
  vm.runInContext(between("  const extraDirty = ", "  const stages = ", source), x.context);
  vm.runInContext(between("  W.anyDirty=", "  for(const event of ['input','change'])", source), x.context);
  vm.runInContext(between("  W.guard=async()=>{", "  homeTabs();stages.forEach(tools);", source), x.context);
  x.openDialog();
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  for (const wait of [1000, 2000, 4000]) { x.sent.at(-1).reject(failure(0)); await flush(); await x.take(wait); }
  x.sent.at(-1).reject(failure(0)); await flush(); await flush();
  x.asking().reject(failure(0)); await flush(); await flush();
  let settled = 'not yet';
  x.controls.guard().then(value => { settled = value; });
  await flush(); await flush();
  const dialog = x.context.document.body.children.find(child => child.tag === 'dialog');
  assert.ok(dialog?.open);
  const discard = dialog.children.find(child => child.listeners.click && child.textContent === 'Discard');
  discard.listeners.click[0](); await flush();
  assert.equal(x.sent.length, 6, 'Discard asks the server about the decision that could not be checked');
  assert.equal(dialog.open, true, 'the dialog waits for the answer');
  x.asking().resolve({ saved: { decision: 'include' } }); await flush(); await flush(); await flush();
  assert.equal(settled, true, 'it was saved after all: the decision is kept and the reader may leave');
  assert.equal(x.S.decisions.A.decision, 'include', 'and it is decided on the page');
  assert.equal(x.queue().pending(), false);
});

test('a refusal by the server (4xx) is not retried', async () => {
  for (const status of [400, 403, 404, 409, 422]) {
    const x = harness(['A', 'B', 'C']);
    await x.context.screenDecide('include');
    await x.take(220); await flush();
    x.sent[0].reject(failure(status)); await flush(); await flush();
    assert.equal(x.sent.length, 1, status + ': one attempt');
    assert.equal(x.timers.length, 0, status + ': no retry is waiting');
    assert.equal(x.queue().busy(), false);
    assert.equal(x.shown(), 'A', status + ': back on the record at once');
  }
});

test('a refused decision does not hold back the saves behind it, and those decisions stay', async () => {
  const x = harness(['A', 'B', 'C', 'D']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  assert.equal(x.shown(), 'C');
  x.sent[0].reject(failure(409)); await flush(); await flush();
  assert.equal(x.sent.length, 2, 'the next save goes out');
  assert.equal(x.keyOf(x.sent[1]), 'B');
  assert.equal(x.S.decisions.B.decision, 'include', 'the record decided in between is not touched');
  assert.equal(x.shown(), 'A');
  x.sent[1].resolve(answer()); await flush();
  assert.ok(x.S.decisions.B);
  assert.equal(x.S.decisions.A, undefined);
});

test('a failure on the "everything is screened" page brings the record back', async () => {
  const x = harness(['A']);
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  assert.equal(x.S.scrIdx, -1, 'nothing is left to screen');
  x.sent[0].reject(failure(409)); await flush(); await flush();
  assert.equal(x.shown(), 'A', 'the record that was not saved is back on the screen');
  assert.equal(x.calls.render, 2, 'the page is drawn again');
});

test('skipping a record whose earlier decision was not saved ends that reminder', async () => {
  const x = harness(['A', 'B', 'C']);
  x.openDialog();                                      // the page must not jump back under the dialog
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.sent[0].reject(failure(409)); await flush(); await flush();
  assert.ok(x.notice());
  x.closeDialog();
  x.S.scrIdx = 0;                                       // back on the record
  x.items.screen.key = 'A';
  x.context.skipFormalScreening('screen'); await flush();
  x.sent.at(-1).resolve({ pending: 3, skipped_pending: 1 }); await flush(); await flush();
  assert.equal(x.notice(), null, 'the reminder is gone: the record was skipped on purpose');
  assert.equal(x.queue().pending(), false);
});

test('while the pilot gate is on the page the screening save waits for the answer as before', async () => {
  const x = harness();
  x.elements.pilotGate = node('div');
  x.S.articles.length = 1; x.S.articlesBase = x.S.articles.slice();
  const deciding = x.context.screenDecide('include');
  await flush();
  assert.equal(x.S.decisions.A, undefined, 'nothing is recorded before the answer');
  assert.equal(x.elements['#scrCard'].classList.contains('out'), false, 'the card does not fly out');
  assert.equal(x.waiting(220), 0);
  assert.ok(x.elements['#scrBody'].children.some(child => child.attrs.id === 'scrSaveStatus'), 'the reader sees that it is being saved');
  x.sent[0].resolve(answer()); await deciding;
  assert.equal(x.S.decisions.A.decision, 'include');
  assert.equal(x.waiting(220), 1, 'and then the page changes to the next record');
  await x.take(220); await flush();
  assert.equal(x.S.scrIdx, -1);
});

test('a save refused because the pilot test must be passed first goes to the pilot module, and the page is back on the record', async () => {
  // The pilot gate was not on the page yet (the pilot module shows it with the first refusal), so this decision
  // was switched to first like any other; the refusal brings the reader back and is left to the pilot module.
  const x = harness(['A', 'B', 'C']);
  const handed = [];
  x.context.window.PilotScreening = { intercept: error => { handed.push(error); return true; }, decisionSaved() {} };
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  assert.equal(x.shown(), 'B');
  const refusal = Object.assign(new Error('pilot'), { status: 403, messageKey: 'pilot.enforce_blocked' });
  x.sent[0].reject(refusal); await flush(); await flush();
  assert.deepEqual(handed, [refusal], 'the refusal is handed to the pilot module, which shows its gate');
  assert.equal(x.shown(), 'A', 'the page is back on the record that was not saved');
  assert.equal(x.S.decisions.A, undefined);
  assert.equal(errors(x), 0, 'the pilot module reports it: nothing is reported twice');
  assert.equal(x.sent.length, 1, 'a refusal is not retried');
});

/* ---------- the switch on the server ---------- */

test('with the switch off a screening decision waits for the answer, as before the change', async () => {
  const x = harness(['A', 'B', 'C'], { on: false });
  const deciding = x.context.screenDecide('include');
  await flush();
  assert.equal(x.S.decisions.A, undefined, 'nothing is recorded before the answer');
  assert.equal(x.elements['#scrCard'].classList.contains('out'), false, 'the card does not fly out');
  assert.equal(x.waiting(220), 0);
  assert.ok(x.elements['#scrBody'].children.some(child => child.attrs.id === 'scrSaveStatus'), 'the reader sees that it is being saved');
  assert.equal(x.sent[0].route, '/api/tasks/task/decisions?screener=u');
  assert.equal(x.queue().pending(), false, 'the background queue is not used');
  x.sent[0].resolve(answer()); await deciding;
  assert.equal(x.S.decisions.A.decision, 'include');
  assert.equal(x.waiting(220), 1, 'and then the page changes to the next record');
  await x.take(220); await flush();
  assert.equal(x.shown(), 'B');
});

test('with the switch off a full-text decision waits for the answer, as before the change', async () => {
  const x = harness(['A', 'B', 'C'], { on: false });
  x.S.page = 'fulltext';
  const deciding = x.context.fullDecide('include');
  await flush();
  assert.equal(x.S.ftDec.A, undefined, 'nothing is recorded before the answer');
  assert.equal(x.calls.renderFt, 0, 'the next report is not shown yet');
  assert.equal(x.sent[0].route, '/api/tasks/task/stage2/decisions?screener=u');
  x.sent[0].resolve(answer({ progress: { total: 40, screened: 10, include: 4 } })); await deciding;
  assert.equal(x.S.ftDec.A, 'include');
  assert.equal(x.S.ftIdx, 1, 'then the next report is shown');
  assert.equal(x.calls.renderFt, 1);
  assert.equal(x.elements['#barFull'].style.width, '25.0%');
  assert.deepEqual(x.calls.order, ['save:A', 'refresh:fulltext'], 'and then the queue is refreshed');
  assert.equal(x.queue().pending(), false);
});

test('with the switch off "Skip for now" loads the whole queue again, as before the change', async () => {
  for (const stage of ['screen', 'fulltext']) {
    const x = harness(['A', 'B', 'C'], { on: false });
    x.S.page = stage;
    x.items[stage] = { key: 'A', policy_version: 3 };
    x.context.skipFormalScreening(stage); await flush();
    x.sent[0].resolve({ pending: 2, skipped_pending: 1 }); await flush(); await flush();
    assert.equal(x.calls.loadScreen + x.calls.loadFulltext, 1, stage + ': the queue is loaded again');
    assert.equal(x.calls.skipCounts, undefined, stage + ': the page does not move the record itself');
    assert.equal(stage === 'screen' ? x.calls.render : x.calls.renderFt, 0, stage + ': nothing is drawn from the answer');
  }
});

test('the page reads the switch once when it enters the app; an old server without the item, or a failed read, means off', async () => {
  const context = { reads: [], runtimeMode: 'server', restartSupported: true };
  context.api = route => new Promise((resolve, reject) => { context.reads.push({ route, resolve, reject }); });
  vm.createContext(context);
  vm.runInContext('let saveInBackground = false;', context);
  const enter = () => vm.runInContext('(async () => {' +
    between("  try {\n    const runtime = await api('/api/runtime');", "  $('#rf-restart-button').hidden") + '})()', context);
  const state = () => vm.runInContext('saveInBackground', context);
  assert.equal(state(), false, 'off until the server says otherwise');
  // A server with the switch on.
  enter(); await flush();
  assert.equal(context.reads.at(-1).route, '/api/runtime', 'read together with the other runtime facts: no extra request');
  context.reads.at(-1).resolve({ mode: 'server', restart_supported: false, decision_save_in_background: true }); await flush();
  assert.equal(state(), true);
  // An old server: its answer has no such item.
  enter(); await flush();
  context.reads.at(-1).resolve({ mode: 'server', restart_supported: false }); await flush();
  assert.equal(state(), false, 'the page keeps to the way it worked before the change');
  // The read fails.
  enter(); await flush();
  context.reads.at(-1).resolve({ mode: 'server', restart_supported: true, decision_save_in_background: true }); await flush();
  assert.equal(state(), true);
  enter(); await flush();
  context.reads.at(-1).reject(new Error('offline')); await flush();
  assert.equal(state(), false, 'off when the switch is not known');
  assert.equal(context.runtimeMode, 'desktop', 'the other runtime facts fall back as before');
  assert.equal(context.restartSupported, false);
});

/* ---------- full-text page ---------- */

test('a full-text decision shows the next report first; the save, the progress and the queue refresh follow', async () => {
  const x = harness(['A', 'B', 'C']);
  x.S.page = 'fulltext';
  await x.context.fullDecide('include');
  assert.deepEqual(x.calls.order, ['save:A'], 'the next report is asked for, then the save goes out; nothing is refreshed before the answer');
  assert.equal(x.S.ftIdx, 1, 'the next report is selected at once');
  assert.equal(x.calls.renderFt, 1);
  assert.equal(x.calls.pdf, 1);
  assert.equal(x.S.ftDec.A, 'include');
  assert.equal(x.S.ftDecisionRows.A.decision, 'include');
  assert.equal(x.keyOf(x.sent[0]), 'A');
  assert.equal(x.sent[0].route, '/api/tasks/task/stage2/decisions?screener=u');
  x.sent[0].resolve(answer({ progress: { total: 40, screened: 10, include: 4 } })); await flush();
  assert.equal(x.elements['#barFull'].style.width, '25.0%');
  assert.equal(x.elements['#capFull'].textContent, 'caption 10');
  assert.deepEqual(x.calls.order, ['save:A', 'refresh:fulltext']);
  assert.equal(x.queue().pending(), false);
});

test('a full-text save that fails takes the decision back and jumps to that report', async () => {
  const x = harness(['A', 'B', 'C']);
  const earlier = { decision: 'include', exclusion_reason: '', notes: 'kept' };
  x.S.page = 'fulltext';
  x.S.ftDec.A = 'include'; x.S.ftDecisionRows.A = earlier; x.S.ftUndoSaved = { key: 'A', decision: { notes: 'kept' } };
  x.elements['#ftReason'].value = '人群不符';
  await x.context.fullDecide('exclude');
  assert.deepEqual(plain(x.sent[0].options.body), { zotero_key: 'A', decision: 'exclude', reason: '人群不符', criterion: null,
    expected_policy_version: 3, notes: 'kept' }, 'keep the earlier notes without a legacy tags field');
  x.sent[0].reject(failure(409)); await flush(); await flush();
  assert.equal(x.S.ftIdx, 0, 'the page is back on the report that was not saved');
  assert.equal(x.calls.renderFt, 2, 'it is drawn again');
  assert.equal(x.calls.pdf, 2, 'and its PDF is opened');
  assert.equal(x.S.ftDec.A, 'include', 'the earlier decision is back');
  assert.equal(x.S.ftDecisionRows.A, earlier);
  assert.equal(x.S.ftUndoSaved.decision.notes, 'kept');
  assert.equal(x.elements['#ftCustomReason'].value, '人群不符', 'the reason chosen at the click is back in the form');
  assert.equal(errors(x), 1);
  assert.equal(x.notice(), null, 'no lasting notice: the reader is on the report');
  // With something unsaved on another report there is no jump, only the notice.
  await x.context.fullDecide('exclude');
  x.drawn();                                           // the next report is on the screen with nothing picked
  x.elements['#ftReason'].value = '主题不符合';          // something unsaved is picked on it
  x.sent[1].reject(failure(409)); await flush(); await flush();
  assert.equal(x.S.ftIdx, 1);
  assert.equal(x.notice()?.textContent, '有 1 条筛选决定尚未保存：《Study A…》查看未保存的决定');
});

/* ---------- "Skip for now" ---------- */

test('skipping moves the record to the end of the undecided part and shows the next one without reloading the queue', async () => {
  for (const stage of ['screen', 'fulltext']) {
    const x = harness(['A', 'B', 'C', 'D']);
    x.S.page = stage;
    if (stage === 'screen') x.S.decisions.D = { decision: 'include' };        // a decided record closes the queue
    else x.S.ftDec.D = 'include';
    x.S.scrIdx = 1; x.S.ftIdx = 1;                                            // the second record is on the screen
    x.items[stage] = { key: 'B', policy_version: 3 };
    x.sent.length = 0;
    x.context.skipFormalScreening(stage); await flush();
    assert.equal(x.sent.length, 1);
    assert.equal(x.sent[0].route, '/api/tasks/task/work-queue/' + stage + '/skip');
    assert.deepEqual(plain(x.sent[0].options.body), { zotero_key: 'B' });
    x.sent[0].resolve({ pending: 3, skipped_pending: 1 }); await flush(); await flush();
    const queue = stage === 'screen' ? x.S.articles : x.S.ftQueue;
    assert.deepEqual(queue.map(article => article.zotero_key), ['A', 'C', 'B', 'D'], stage + ': the skipped record is behind the other undecided ones');
    assert.deepEqual(plain(x.calls.skipCounts), { stage, pending: 3, skipped: 1 }, stage + ': the counts come from the answer');
    assert.deepEqual([...(stage === 'screen' ? x.S.screenSkippedKeys : x.S.ftSkippedKeys)], ['B']);
    assert.equal(stage === 'screen' ? x.S.scrIdx : x.S.ftIdx, 0, stage + ': the next undecided record is shown');
    assert.equal(x.calls.loadScreen + x.calls.loadFulltext, 0, stage + ': the queue is not loaded again');
    assert.equal(stage === 'screen' ? x.calls.render : x.calls.renderFt, 1, stage + ': the next record is drawn');
    assert.equal(x.calls.order.filter(step => step.startsWith('refresh:')).length, 0, stage + ': the whole queue is not asked for');
  }
});

test('three skips in a row keep the skip order of the server and the counts it gives', async () => {
  const x = harness(['A', 'B', 'C', 'D', 'E']);
  for (const [pending, skipped] of [[5, 1], [5, 2], [5, 3]]) {
    x.context.skipFormalScreening('screen'); await flush();
    x.sent.at(-1).resolve({ pending, skipped_pending: skipped }); await flush(); await flush();
    assert.deepEqual(plain(x.calls.skipCounts), { stage: 'screen', pending, skipped });
  }
  assert.deepEqual(x.S.articles.map(article => article.zotero_key), ['D', 'E', 'A', 'B', 'C']);
  assert.deepEqual([...x.S.screenSkippedKeys], ['A', 'B', 'C']);
  assert.equal(x.S.scrIdx, 0);
});

test('skipping the last undecided record leaves it on the screen, and skipping a skipped record again does not count it twice', async () => {
  const x = harness(['A']);
  x.context.skipFormalScreening('screen'); await flush();
  x.sent[0].resolve({ pending: 1, skipped_pending: 1 }); await flush(); await flush();
  assert.deepEqual(x.S.articles.map(article => article.zotero_key), ['A']);
  assert.equal(x.S.scrIdx, 0);
  x.context.skipFormalScreening('screen'); await flush();
  x.sent[1].resolve({ pending: 1, skipped_pending: 1 }); await flush(); await flush();
  assert.deepEqual(plain(x.calls.skipCounts), { stage: 'screen', pending: 1, skipped: 1 });
});

test('with a source selected the counts come from the page, because the answer counts all sources', async () => {
  const x = harness(['A', 'B', 'C']);
  x.controls.selectedSource = () => 'journal-1';
  x.context.skipFormalScreening('screen'); await flush();
  x.sent[0].resolve({ pending: 500, skipped_pending: 40 }); await flush(); await flush();
  assert.deepEqual(plain(x.calls.skipCounts), { stage: 'screen', pending: 3, skipped: 1 });
  assert.deepEqual([...x.S.screenSkippedKeys], ['A']);
});

test('an answer other than 200 to a skip keeps the record on the screen and reports the error as before', async () => {
  const x = harness(['A', 'B']);
  const skipping = x.context.skipFormalScreening('screen');
  x.sent[0].reject(failure(409)); await skipping;
  assert.deepEqual(x.S.articles.map(article => article.zotero_key), ['A', 'B']);
  assert.equal(x.S.scrIdx, 0);
  assert.equal(errors(x), 1);
});

test('a skip does not count while a decision is still being saved; it goes through once the save has answered', async () => {
  for (const stage of ['screen', 'fulltext']) {
    const x = harness(['A', 'B', 'C']);
    x.S.page = stage;
    x.items[stage] = { key: 'A', policy_version: 3 };
    if (stage === 'screen') { await x.context.screenDecide('include'); await x.take(220); } else await x.context.fullDecide('include');
    await flush();
    assert.equal(stage === 'screen' ? x.shown() : x.context.curFt().zotero_key, 'B', 'the next record is on the screen');
    const before = x.sent.length;
    await x.context.skipFormalScreening(stage);
    assert.equal(x.sent.length, before, stage + ': no skip request goes out while the save is unanswered');
    assert.equal(x.toasts.at(-1)[1], '请等待当前保存或上传完成。', stage + ': the reader is told why');
    assert.deepEqual((stage === 'screen' ? x.S.articles : x.S.ftQueue).map(article => article.zotero_key), ['A', 'B', 'C']);
    x.sent[0].resolve(answer()); await flush();
    x.items[stage].key = 'B';
    x.context.skipFormalScreening(stage); await flush();
    assert.equal(x.sent.length, before + 1, stage + ': now the skip goes through');
    x.sent.at(-1).resolve({ pending: 2, skipped_pending: 1 }); await flush(); await flush();
    const queue = stage === 'screen' ? x.S.articles : x.S.ftQueue;
    assert.deepEqual(queue.map(article => article.zotero_key), ['A', 'C', 'B'], stage);
  }
});

test('a card in flight does not skip', async () => {
  const x = harness(['A', 'B', 'C']);
  x.elements['#scrCard'].classList.add('out');
  await x.context.skipFormalScreening('screen');
  assert.equal(x.sent.length, 0, 'a card flying out does not skip');
  x.elements['#scrCard'].classList.remove('out');
  x.elements['#scrBody'].setAttribute('aria-busy', 'true');
  await x.context.skipFormalScreening('screen');
  assert.equal(x.sent.length, 0, 'a card still being drawn does not skip');
});

/* ---------- never lose a decision silently ---------- */

test('while a save is unanswered or failed, leaving the page is stopped', () => {
  const source = read('workflow_controls.js');
  for (const state of ['busy', 'failed']) {
    const listeners = {};
    const context = {
      window: { RFSaveQueue: { pending: () => true }, WorkflowEvidence: { uploading: () => false }, WorkflowExtraction: { saving: () => false },
        addEventListener(type, handler) { listeners[type] = handler; } },
      W: { anyDirty: () => state === 'failed' },
    };
    vm.runInNewContext(between("  window.addEventListener('beforeunload'", "  window.addEventListener('load'", source), context);
    let stopped = false;
    listeners.beforeunload({ preventDefault() { stopped = true; } });
    assert.equal(stopped, true, state + ' saves: the browser asks whether to leave');
  }
  const listeners = {};
  const context = {
    window: { RFSaveQueue: { pending: () => false }, WorkflowEvidence: { uploading: () => false }, WorkflowExtraction: { saving: () => false },
      addEventListener(type, handler) { listeners[type] = handler; } },
    W: { anyDirty: () => false },
  };
  vm.runInNewContext(between("  window.addEventListener('beforeunload'", "  window.addEventListener('load'", source), context);
  let stopped = false;
  listeners.beforeunload({ preventDefault() { stopped = true; } });
  assert.equal(stopped, false, 'with nothing unsaved the page is left without asking');
});

test('a decision that was not saved counts as unsaved work: the leave guard lists it and does not let the reader through', async () => {
  const x = harness(['A', 'B', 'C']);
  const source = read('workflow_controls.js');
  Object.assign(x.context, {
    W: x.controls, dialogPromise: null, autoReload: null, settingsDirty: false, alDirty: false, libraryDirty: false, dirtyFields: new Set(),
    alIds: [], alBaseline: null, draftBaseline: null, editorRendered: null, registeredDrafts: x.drafts, saveALSettings: async () => true, policyEditor() {},
    literal: (tag, text) => el(tag, { text: String(text ?? '') }), apiPendingWrites: 0,
  });
  x.context.window.WorkflowEvidence = { dirty: () => false, uploading: () => false, discard() {} };
  x.context.window.WorkflowExtraction = { dirty: () => false, saving: () => false, discard() {} };
  x.controls.settingsDirty = () => false;              // set by the part of the file that is not cut out here
  x.controls.reasonDraft = () => null;                  // no reason is picked on the record on the screen
  x.controls.reasonDraftOnly = () => null;
  vm.runInContext(between("  const n = (tag, text, attrs={}) =>", "  document.addEventListener('reviewflow:language-changed'", source), x.context);
  vm.runInContext(between("  const extraDirty = ", "  const stages = ", source), x.context);
  vm.runInContext(between("  W.anyDirty=", "  for(const event of ['input','change'])", source), x.context);
  vm.runInContext(between("  W.guard=async()=>{", "  homeTabs();stages.forEach(tools);", source), x.context);
  assert.equal(await x.controls.guard(), true, 'nothing unsaved: the guard lets the reader through');
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.drawn();                                            // the next record is drawn with nothing picked on it
  assert.equal(vm.runInContext('pendingWork()', x.context), true, 'a save on its way is work in progress');
  assert.equal(await x.controls.guard(), false, 'the guard does not let the reader through while the save is unanswered');
  assert.equal(x.toasts.at(-1)[1], 'Wait for the current save or upload to finish.', 'the same notice the guard gives for any save in progress');
  // The answer is a refusal while a dialog is open: the page does not jump back, the decision stays "not saved".
  x.openDialog();
  x.sent[0].reject(failure(409)); await flush(); await flush();
  x.closeDialog();
  assert.equal(vm.runInContext('pendingWork()', x.context), false);
  assert.equal(x.controls.anyDirty(), true, 'a decision that was not saved is unsaved work');
  let settled = 'not yet';
  x.controls.guard().then(value => { settled = value; });
  await flush(); await flush();
  assert.equal(settled, 'not yet', 'the guard asks instead of letting the reader through');
  const dialog = x.context.document.body.children.find(child => child.tag === 'dialog');
  assert.ok(dialog?.open, 'the unsaved-changes dialog is open');
  assert.ok(dialog.textContent.includes('有 1 条筛选决定尚未保存：《Study A…》'), 'it says which decision was not saved');
  // "Save" in the dialog sends the failed decision again.
  const save = dialog.children.find(child => child.listeners.click && child.textContent === 'Save');
  save.listeners.click[0](); await flush(); await flush();
  assert.equal(x.sent.length, 2, 'the failed save is sent again');
  x.sent[1].resolve(answer()); await flush(); await flush();
  assert.equal(settled, true, 'and once it has gone through the reader may leave');
  assert.equal(x.controls.anyDirty(), false);
  assert.equal(x.S.decisions.A.decision, 'include', 'the record is decided on the page again');
});

test('"Discard" in the leave dialog drops a decision that was not saved', async () => {
  const x = harness(['A', 'B', 'C']);
  x.openDialog();                                      // the page must not jump back under the dialog
  await x.context.screenDecide('include');
  await x.take(220); await flush();
  x.sent[0].reject(failure(409)); await flush(); await flush();
  const draft = x.drafts.get('decision-saves');
  assert.ok(draft, 'decisions that were not saved are registered as unsaved work');
  assert.equal(draft.dirty(), true);
  draft.discard();
  assert.equal(draft.dirty(), false);
  assert.equal(x.queue().pending(), false);
  assert.equal(x.notice(), null);
});

test('holding a key down does not decide or skip a batch', () => {
  const writes = [];
  const context = {
    window: { RFModalActive: () => false, addEventListener() {} },
    document: { addEventListener(name, handler) { if (name === 'keydown') context.handler = handler; }, querySelector: () => null },
    S: { page: 'screen' }, $: () => ({ style: {} }), showScreenReasonList() {}, closeScreenReasonList() {},
    screenDecide: value => writes.push(['screen', value]), fullDecide: value => writes.push(['fulltext', value]), skipFormalScreening: stage => writes.push([stage, 'skip']),
  };
  vm.runInNewContext(KEYS, context);
  for (const page of ['screen', 'fulltext']) {
    context.S.page = page;
    for (const key of ['1', '2', '3']) {
      context.handler({ key, code: `Digit${key}`, repeat: true, target: { tagName: 'BODY' }, preventDefault() {} });
    }
  }
  assert.deepEqual(writes, [], 'a key that repeats does not count');
  context.S.page = 'screen';
  context.handler({ key: '1', code: 'Digit1', repeat: false, target: { tagName: 'BODY' }, preventDefault() {} });
  assert.deepEqual(writes, [['screen', 'include']], 'the first press counts');
  // Shift+Enter on a focused reason list confirms an exclusion: a repeated one does not.
  const reason = { value: '人群不符', disabled: false, focus() {}, options: [] };
  let confirmed = 0;
  const shortcut = { window: { addEventListener() {} }, document: { addEventListener() {}, querySelector: () => null },
    reasonSlideStart: new WeakMap(), closeScreenReasonList() {}, T: value => value };
  vm.runInNewContext(between('function handleReasonShortcut(', "document.addEventListener('keydown', e => {"), shortcut);
  assert.equal(shortcut.handleReasonShortcut({ code: 'Enter', shiftKey: true, repeat: true, preventDefault() {} }, reason, {}, () => { confirmed++; }), true);
  assert.equal(confirmed, 0, 'a repeated Shift+Enter does not exclude');
  shortcut.handleReasonShortcut({ code: 'Enter', shiftKey: true, repeat: false, preventDefault() {} }, reason, {}, () => { confirmed++; });
  assert.equal(confirmed, 1, 'the first Shift+Enter excludes');
});

/* ---------- words ---------- */

test('the new sentences are in the dictionary in all ten interface languages and in Arabic', () => {
  const rows = [];
  const RFLang = { register: list => rows.push(...list) };
  vm.runInNewContext(read('screening_save_locale.js'), { window: { RFLang }, RFLang });
  const source = ['有 {0} 条筛选决定尚未保存：{1}', '查看未保存的决定', '{0}的筛选决定尚未保存，正在重试（第 {1} 次）'];
  assert.equal(rows.length, source.length);
  for (const sentence of source) {
    const row = rows.find(item => item[0] === sentence);
    assert.ok(row, sentence + ' is registered');
    assert.equal(row.length, 10, sentence + ': one wording per interface language');
    assert.ok(row.slice(1).every(wording => typeof wording === 'string' && wording.trim().length > 0), sentence + ': no language is left empty');
    assert.equal(new Set(row).size, 10, sentence + ': the languages do not repeat one wording by accident');
    for (const index of [0, 1]) if (sentence.includes('{' + index + '}')) {
      assert.ok(row.slice(1).every(wording => wording.includes('{' + index + '}')), sentence + ': every language keeps the place { ' + index + ' }');
    }
  }
  // The Arabic dictionary keeps its words in window.RFArabic, by the same source sentence.
  const window = { RFLang: { get: () => 'zh-CN', register() {} } };
  vm.runInNewContext(read('arabic_locale.js'), { window, RFLang: window.RFLang });
  for (const sentence of source) {
    assert.ok(window.RFArabic.get(sentence), sentence + ' has an Arabic wording');
    assert.equal(window.RFArabic.get('查看未保存的决定') !== undefined, true);
  }
});
