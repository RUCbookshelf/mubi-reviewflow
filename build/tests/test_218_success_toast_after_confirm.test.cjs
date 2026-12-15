'use strict';
/*
 * The success toast of a switch-first save ("included" / "excluded", with the title fragment) is said once the
 * server has confirmed the save, not at the click. The click itself goes on as before: the record counts as
 * decided on the page at once and the page changes to the next one. What is said, and when:
 *
 *  - while the save is unanswered nothing is said;
 *  - an answer of 200 says it once, after that answer: the sentence, the kind and the hold (4500 ms) of before;
 *  - a refusal by the server (4xx) never says it, from the click on: only the refusal is said. On the full-text
 *    page the toast "the full-text queue is complete" of the change of page is taken back as well;
 *  - a save that goes through on a retry, or whose answer was lost while the server holds it, says it once,
 *    after the answer that confirmed it;
 *  - an answer that comes while the reader is in another task, as another screener or account, says nothing
 *    there. The reader may have left the page of the same task meanwhile: it is said all the same (the sentence
 *    names the report).
 *
 * The page scripts are cut out of custom_frontend/index.html between their start and end markers and run on a
 * small fake page (as test_218_settled_refusal_page.test.cjs does): the requests are answered by the test and
 * the timers are run by the test. Run this file against the code before the change with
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

/* What the success toast of a decision says, on either page. */
const SUCCESS = /已纳入《|已排除《|复筛纳入《|复筛排除《/;
const COMPLETE = '🎉 复筛队列全部完成';
const failure = status => Object.assign(new Error('request failed (' + status + ')'), {status});

/* The screening pages on a small fake page. keys: the reports of the queue, all undecided. */
function harness(keys = ['A', 'B', 'C', 'D']) {
  const timers = [], sent = [], toasts = [], elements = {}, items = {}, pageOf = {}, order = [];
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
  /* As the real toast(): the box goes into the corner and is handed back, that the caller may take it back.
     What was said is kept with its kind and its hold, and its place among the requests. */
  const toast = (message, kind, hold) => {
    const box = node('div');
    box.message = message;
    box.kind = kind;
    box.hold = hold;
    $('#toasts').append(box);
    toasts.push(box);
    order.push('toast:' + kind + ':' + message);
    return box;
  };
  const controls = {
    canSave: () => true, renderAllowed: () => true,
    activeItem: stage => items[stage] ||= {key: (stage === 'screen' ? S.articles : S.ftQueue)[0].zotero_key, policy_version: 3, saved: undefined},
    scope: () => 'scope', selectedSource: () => '',
    error: error => toast(error.message, 'warn'),
    markDecisionClean() {},
    updateProgress: stage => { order.push('refresh:' + stage); return Promise.resolve(); },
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
      RFReadingWorkspace: {sync() {}},
      WorkspaceUndo: {isBusy: () => false, sync() {}, refresh() {}, beginSave() {}, endSave() {},
        restoreReason: (select, custom, reason) => { select.value = '__custom__'; custom.value = reason; }},
      addEventListener() {},
    },
    WorkflowControls: controls,
    /* Words come back as they are, with their places filled. */
    T: (template, ...args) => template.replace(/\{(\d+)\}/g, (_, index) => args[index] ?? ''),
    DEC_KEY: {include: 'inc', exclude: 'exc'},
    taskApi: () => '/api/tasks/task', scrQ: () => '?screener=u',
    api: (route, options) => new Promise((resolve, reject) => {
      sent.push({route, options, resolve, reject});
      order.push(((options?.method === 'POST') ? 'save:' : 'get:') + (options?.body?.zotero_key || ''));
    }),
    recordALDecision() {},
    renderScreenHist() {}, renderScreen: async () => { order.push('render'); },
    renderFtDoc: async () => { order.push('renderFt'); }, openFtPdf: async () => {},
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
    context, S, controls, items, timers, sent, toasts, elements, order, take,
    /* Every success toast of a decision that was ever said, in order (taken back or not). */
    said: () => toasts.filter(box => SUCCESS.test(box.message)),
    /* What is on show in the corner now. */
    showing: () => toasts.filter(box => box.isConnected),
    saidSteps: () => order.filter(step => step.startsWith('toast:')),
    place: step => order.indexOf(step),
    queue: () => context.window.RFSaveQueue,
    shown: () => S.articles[S.scrIdx]?.zotero_key || null,
    /* The failed save asks the server for the decision of that record (a separate request from the saves). */
    asking: () => sent.filter(request => request.route.includes('/work-items/')).at(-1) || null,
    notice: () => (pageOf[S.page]?.children || []).find(child => child.attrs.id === 'rfSaveQueueNotice') || null,
    /* A click on the title/abstract page whose card has flown out: the next report is drawn, the save is out. */
    async decided() {
      await context.screenDecide('include');
      await take(220); await flush();
    },
  };
}
const answer = () => ({progress: {total: 4, screened: 1, include: 1}});

/* ---------- nothing is said at the click ---------- */

test('a click says nothing yet: while the save is unanswered no success toast is on show', async () => {
  for (const page of ['screen', 'fulltext']) {
    const x = harness();
    x.S.page = page;
    if (page === 'screen') await x.decided(); else await x.context.fullDecide('include');
    assert.equal(x.sent.length, 1, page + ': the save is out');
    if (page === 'screen') assert.equal(x.shown(), 'B', 'the card flew out and the next report is on show, as before');
    else assert.equal(x.S.ftIdx, 1, 'full text: the next report is shown, as before');
    assert.deepEqual(plain(x.said().map(box => box.message)), [], page + ': nothing is said before the answer');
    assert.equal(x.said().length, 0, page + ': no success toast was ever made');
    assert.equal(x.showing().length, 0, page + ': the corner is empty');
  }
});

/* ---------- the answer is 200 ---------- */

test('an answer of 200 says "included" once, after it: the sentence, the kind and the hold of before', async () => {
  const x = harness();
  await x.decided();
  assert.deepEqual(x.saidSteps(), [], 'nothing is said before the answer');
  x.sent[0].resolve(answer()); await flush();
  assert.deepEqual(plain(x.said().map(box => [box.kind, box.message, box.hold])), [['inc', '✓ 已纳入《Study A…》', 4500]],
    'said once, with the sentence of the click, as "included", held 4.5 seconds');
  assert.ok(x.place('toast:inc:✓ 已纳入《Study A…》') > x.place('save:A'), 'and only after the answer');
  assert.deepEqual(x.showing().map(box => box.message), ['✓ 已纳入《Study A…》'], 'it is on show');
  assert.equal(x.queue().pending(), false);
});

test('an answer of 200 says "excluded" once with its reason, as "excluded"', async () => {
  for (const page of ['screen', 'fulltext']) {
    const x = harness();
    x.S.page = page;
    x.elements[page === 'screen' ? '#excReason' : '#ftReason'].value = '人群不符';
    if (page === 'screen') { await x.context.screenDecide('exclude'); await x.take(220); } else await x.context.fullDecide('exclude');
    await flush();
    assert.deepEqual(x.saidSteps(), [], page + ': nothing is said before the answer');
    const sentence = page === 'screen' ? '✗ 已排除《Study A…》 · 理由：人群不符' : '✗ 复筛排除《Study A…》 · 理由：人群不符';
    x.sent[0].resolve(answer()); await flush();
    assert.deepEqual(plain(x.said().map(box => [box.kind, box.message, box.hold])), [['exc', sentence, 4500]], page);
  }
});

test('full text: an answer of 200 says "included" once, after it, with the sentence of that page', async () => {
  const x = harness();
  x.S.page = 'fulltext';
  await x.context.fullDecide('include');
  assert.deepEqual(x.saidSteps(), [], 'nothing is said before the answer');
  x.sent[0].resolve(answer()); await flush();
  assert.deepEqual(plain(x.said().map(box => [box.kind, box.message, box.hold])), [['inc', '✓ 复筛纳入《Study A…》', 4500]]);
  assert.ok(x.place('toast:inc:✓ 复筛纳入《Study A…》') > x.place('save:A'), 'and only after the answer');
});

test('two decisions in a row: each is said once after its own answer, in the order of the answers', async () => {
  const x = harness(['A', 'B', 'C', 'D']);
  await x.decided();
  await x.decided();
  assert.equal(x.shown(), 'C');
  assert.deepEqual(x.saidSteps(), [], 'nothing is said while both saves are unanswered');
  x.sent[0].resolve(answer()); await flush();
  assert.deepEqual(x.said().map(box => box.message), ['✓ 已纳入《Study A…》'], 'the first answer says the first record, once');
  assert.equal(x.sent.length, 2, 'the second save goes out only now (saves are sent one at a time, so an answer cannot overtake the one before)');
  assert.deepEqual(x.said().map(box => box.message), ['✓ 已纳入《Study A…》'], 'and nothing is said for the second record before its own answer');
  x.sent[1].resolve(answer()); await flush();
  assert.deepEqual(x.said().map(box => box.message), ['✓ 已纳入《Study A…》', '✓ 已纳入《Study B…》'], 'each once, in the order of the answers');
  assert.deepEqual(x.showing().map(box => box.message), ['✓ 已纳入《Study A…》', '✓ 已纳入《Study B…》'], 'both are on show, stacked');
  assert.deepEqual(x.sent.map(request => request.options.body.zotero_key), ['A', 'B']);
});

/* ---------- the answer is a refusal ---------- */

test('a refusal by the server (4xx): the success is never said, from the click on; only the refusal is', async () => {
  for (const status of [403, 409, 422]) {
    for (const page of ['screen', 'fulltext']) {
      const x = harness();
      x.S.page = page;
      if (page === 'screen') await x.decided(); else await x.context.fullDecide('include');
      x.sent[0].reject(failure(status)); await flush();
      assert.deepEqual(plain(x.said().map(box => box.message)), [], page + ' ' + status + ': the success was never said');
      assert.equal(x.toasts.length, 1, page + ' ' + status + ': one toast in all');
      assert.deepEqual(plain(x.showing().map(box => [box.kind, box.message])), [['warn', 'request failed (' + status + ')']],
        page + ' ' + status + ': only the refusal is said');
    }
  }
});

test('the first of two is refused and the second is saved: the first is never said, the second once, after its answer', async () => {
  const x = harness(['A', 'B', 'C', 'D']);
  await x.decided();
  await x.decided();
  x.sent[0].reject(failure(409)); await flush();
  assert.deepEqual(x.said().map(box => box.message), [], 'the refused one is never said');
  assert.equal(x.sent.length, 2, 'the next save goes out');
  assert.deepEqual(x.said().map(box => box.message), [], 'and nothing is said for the second before its answer');
  x.sent[1].resolve(answer()); await flush();
  assert.deepEqual(x.said().map(box => box.message), ['✓ 已纳入《Study B…》']);
  assert.deepEqual(plain(x.showing().map(box => box.message)), ['request failed (409)', '✓ 已纳入《Study B…》']);
});

/* ---------- the answer comes late, or was lost ---------- */

test('a save that goes through on a retry is said once, after the answer that saved it', async () => {
  const x = harness();
  await x.decided();
  x.sent[0].reject(failure(0)); await flush();
  assert.deepEqual(x.saidSteps(), [], 'nothing is said while the save is tried again');
  await x.take(1000);
  x.sent[1].reject(failure(503)); await flush();
  await x.take(2000);
  assert.deepEqual(x.saidSteps(), [], 'still nothing');
  x.sent[2].resolve(answer()); await flush();
  assert.deepEqual(x.said().map(box => box.message), ['✓ 已纳入《Study A…》'], 'said once, when it is saved');
  assert.equal(x.toasts.filter(box => box.kind === 'warn').length, 0, 'a save that goes through on retry is not an error');
});

test('a refusal after a lost answer, when the server does not hold the decision: the success is never said', async () => {
  const x = harness();
  await x.decided();
  x.sent[0].reject(failure(0)); await flush(); await x.take(1000);
  assert.deepEqual(x.saidSteps(), []);
  x.sent[1].reject(failure(409)); await flush(); await flush();
  assert.deepEqual(x.sent.map(request => request.route.includes('/work-items/') ? 'ask' : 'save'), ['save', 'save', 'ask'],
    'the server is asked whether the first attempt was written');
  x.asking().resolve({saved: null}); await flush(); await flush();
  assert.deepEqual(x.said().map(box => box.message), [], 'it was not: the success is never said');
  assert.deepEqual(plain(x.showing().map(box => [box.kind, box.message])), [['warn', 'request failed (409)']], 'only the refusal');
});

test('an answer that was lost while the server holds the decision: said once, when the page has asked and sees it is saved', async () => {
  const x = harness();
  await x.decided();
  for (const wait of [1000, 2000, 4000]) { x.sent.at(-1).reject(failure(503)); await flush(); await x.take(wait); }
  assert.deepEqual(x.saidSteps(), [], 'nothing is said while every answer is lost');
  x.sent.at(-1).reject(failure(0)); await flush(); await flush();
  assert.deepEqual(x.saidSteps(), [], 'and nothing before the server was asked');
  x.asking().resolve({saved: {decision: 'include', exclusion_reason: ''}}); await flush(); await flush();
  assert.deepEqual(x.said().map(box => box.message), ['✓ 已纳入《Study A…》'], 'said once then: the server has confirmed it');
  assert.equal(x.toasts.filter(box => box.kind === 'warn').length, 0, 'nothing went wrong for the reader');
  assert.equal(x.queue().pending(), false);
});

/* ---------- the answer comes when the reader is elsewhere ---------- */

test('the answer comes while the reader is in another task, as another screener or under another account: nothing is said there', async () => {
  for (const [where, move] of [
    ['another task', s => { s.task = {task_id: 'other'}; }],
    ['another screener', s => { s.screener = 'someone else'; }],
    ['another account', s => { s.user = {username: 'someone else'}; }],
  ]) {
    const x = harness();
    await x.decided();
    move(x.S);
    x.sent[0].resolve(answer()); await flush();
    assert.deepEqual(x.said().map(box => box.message), [], where + ': the toast is not put on another task');
    assert.equal(x.toasts.length, 0, where + ': nothing is said');
  }
});

test('the answer comes while the reader is on another page of the same task: it is said all the same, once, and names the record', async () => {
  const x = harness();
  await x.decided();
  x.S.page = 'export';
  assert.deepEqual(x.saidSteps(), [], 'nothing is said before the answer, wherever the reader is');
  x.sent[0].resolve(answer()); await flush();
  assert.deepEqual(x.said().map(box => box.message), ['✓ 已纳入《Study A…》'], 'the reader is told which record was included');
});

test('a refusal that comes while the reader is in another task: the success is never said there either', async () => {
  const x = harness();
  await x.decided();
  x.S.task = {task_id: 'other'};
  x.sent[0].reject(failure(409)); await flush();
  assert.deepEqual(x.said().map(box => box.message), []);
});

/* ---------- full text: the last report of the queue ---------- */

test('full text: the last report is refused: the toast "the queue is complete" of the change of page is taken back; only the refusal is', async () => {
  for (const status of [403, 409]) {
    const x = harness(['A', 'B']);
    x.S.page = 'fulltext';
    x.S.ftDec.B = 'include';                 // B is decided: A is the last one
    await x.context.fullDecide('include');
    assert.deepEqual(x.showing().map(box => box.message), [COMPLETE], 'the change of page says that the queue is complete');
    assert.deepEqual(x.said().map(box => box.message), [], 'and nothing about the decision yet');
    x.sent[0].reject(failure(status)); await flush();
    assert.deepEqual(plain(x.showing().map(box => [box.kind, box.message])), [['warn', 'request failed (' + status + ')']],
      status + ': the completion toast is gone; only the refusal is on show, nothing beside it');
    assert.deepEqual(x.said().map(box => box.message), [], status + ': the success was never said');
  }
});

test('full text: the last report is saved: the toast "the queue is complete" stays, and the success is said once, after the answer', async () => {
  const x = harness(['A', 'B']);
  x.S.page = 'fulltext';
  x.S.ftDec.B = 'include';
  await x.context.fullDecide('include');
  x.sent[0].resolve(answer()); await flush();
  assert.deepEqual(plain(x.showing().map(box => box.message)), [COMPLETE, '✓ 复筛纳入《Study A…》'], 'both are on show, the success after the answer');
  assert.ok(x.place('toast:inc:✓ 复筛纳入《Study A…》') > x.place('save:A'));
});

test('full text: a report that is not the last one is refused: there was no toast of the queue; the success is never said; only the refusal', async () => {
  const x = harness();
  x.S.page = 'fulltext';
  await x.context.fullDecide('include');
  x.sent[0].reject(failure(409)); await flush();
  assert.equal(x.toasts.length, 1, 'only the refusal');
});
