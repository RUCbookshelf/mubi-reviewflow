'use strict';
/*
 * The reading workspace asks one object, its source, for everything it shows about a page.
 *
 * Part one mounts the workspace on a small fake page whose source keeps a few reports in memory: no
 * queue, no decisions table and no other variable of the screening pages exists there. Part two cuts
 * the source of the title/abstract and full-text pages out of custom_frontend/reading_workspace.js and
 * checks that it answers what the workspace read straight from the page before sources existed.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const repo = process.env.RF_CORE_REPO || path.join(__dirname, '../..');
const read = name => fs.readFileSync(path.join(repo, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const workspace = read('reading_workspace.js');
const filters = read('reading_filters.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
/* Values made inside a context belong to another realm: compare their plain form. */
const plain = value => JSON.parse(JSON.stringify(value));
const statusOf = (article, decision, skipped) => article.retrieval_state === 'not_retrieved' ? 'not_retrieved'
  : decision === 'include' || decision === 'exclude' ? decision
  : article.completed || decision ? 'completed'
  : skipped?.has(article.zotero_key) ? 'skip' : 'pending';

/* ---------- a small fake page ---------- */
/* What the workspace and the filters need of an element: a tree, attributes, text and listeners. */
const BOOLEAN = ['hidden', 'disabled', 'inert', 'checked'];
const REFLECTED = ['id', 'value', 'title', 'type', 'name', 'tabindex'];
function node(tag) {
  return {
    tag, children: [], attrs: {}, dataset: {}, listeners: {}, style: {removeProperty() {}, setProperty() {}},
    id: '', value: '', title: '', hidden: false, disabled: false, checked: false, inert: false, scrollTop: 0,
    parentElement: null, _text: '',
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    get options() { return this.children.filter(child => child.tag === 'option'); },
    get className() { return [...this.classList.names].join(' '); },
    set className(value) { this.classList.names = new Set(String(value).split(/\s+/).filter(Boolean)); },
    classList: {names: new Set(),
      toggle(name, on) { if (on === undefined) on = !this.names.has(name); if (on) this.names.add(name); else this.names.delete(name); },
      add(...names) { for (const name of names) this.names.add(name); },
      remove(...names) { for (const name of names) this.names.delete(name); },
      contains(name) { return this.names.has(name); }},
    open: false, showModal() { this.open = true; }, close() { this.open = false; },
    remove() {
      const at = this.parentElement;
      if (at) at.children.splice(at.children.indexOf(this), 1);
      this.parentElement = null;
    },
    setAttribute(name, value) {
      this.attrs[name] = String(value);
      if (name === 'class') this.className = String(value);
      else if (BOOLEAN.includes(name)) this[name] = true;
      else if (REFLECTED.includes(name)) this[name] = String(value);
    },
    add(added, at) {
      const flat = added.flat(Infinity).filter(child => child !== null && child !== undefined).map(child => typeof child === 'string' ? Object.assign(node('#text'), {textContent: child}) : child);
      for (const child of flat) {
        if (child.parentElement) child.parentElement.children.splice(child.parentElement.children.indexOf(child), 1);
        child.parentElement = this;
      }
      this.children.splice(at, 0, ...flat);
    },
    append(...added) { this.add(added, this.children.length); },
    prepend(...added) { this.add(added, 0); },
    before(...added) { const at = this.parentElement; if (at) at.add(added, at.children.indexOf(this)); },
    after(...added) { const at = this.parentElement; if (at) at.add(added, at.children.indexOf(this) + 1); },
    replaceChildren(...added) {
      for (const child of this.children) child.parentElement = null;
      this.children = []; this._text = ''; this.append(...added);
    },
    contains(other) { return other === this || this.children.some(child => child.contains(other)); },
    getBoundingClientRect() { return {top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0}; },
    focus() { document.activeElement = this; },
    blur() { if (document.activeElement === this) document.activeElement = null; },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { event.currentTarget = this; for (const handler of this.listeners[event.type] || []) handler(event); },
    querySelector(selector) { return under(this, selector)[0] || null; },
    querySelectorAll(selector) { return under(this, selector); },
  };
}
/* Tag, class, id and [attribute] or [attribute="value"], one element at a time or a list of them. */
function matches(element, selector) {
  const parts = selector.match(/^[a-z]+|\.[\w-]+|#[\w-]+|\[[^\]]+\]/g) || [];
  return parts.length > 0 && parts.every(part => {
    if (part[0] === '.') return element.classList.contains(part.slice(1));
    if (part[0] === '#') return element.id === part.slice(1);
    if (part[0] === '[') {
      const [name, value] = part.slice(1, -1).split('=');
      return value === undefined ? name in element.attrs : element.attrs[name] === value.replace(/"/g, '');
    }
    return element.tag === part;
  });
}
function under(root, selector) {
  const found = [];
  const visit = current => {
    for (const child of current.children) {
      if (selector.split(',').some(part => matches(child, part))) found.push(child);
      visit(child);
    }
  };
  visit(root);
  return found;
}
function el(tag, attrs, ...children) {
  const item = node(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined) continue;
    if (name.startsWith('on') && typeof value === 'function') item.addEventListener(name.slice(2), value);
    else if (name === 'text') item.textContent = value;
    else item.setAttribute(name, value);
  }
  item.append(...children);
  // A select on a real page shows its first option until the user picks another one.
  if (tag === 'select') item.value = item.options[0]?.value || '';
  return item;
}
/* The page document: its body is made afresh for every workspace the test mounts. */
const document = {
  activeElement: null, body: null,
  createElement: node, createElementNS: (_, tag) => node(tag), createTextNode: text => Object.assign(node('#text'), {textContent: text}),
  getElementById: id => under(document.body, '#' + id)[0] || null,
  querySelector: selector => under(document.body, selector)[0] || null,
  addEventListener() {},
};

const REPORTS = [
  {zotero_key: 'K1', title: 'Aspirin after a stroke', year: 2019, authors: 'Ada Lovelace; Alan Kay', journal: 'The Lancet', doi: '10.1/k1', item_type: 'Journal Article'},
  {zotero_key: 'K2', title: 'Exercise and recovery', year: 2021, authors: 'Grace Hopper', journal: 'BMJ', doi: '', item_type: 'Journal Article'},
  {zotero_key: 'K3', title: 'Aspirin before exercise', year: 2021, authors: 'Alan Kay', journal: 'JAMA', doi: '10.1/k3', item_type: 'Journal Article'},
  {zotero_key: 'K4', title: 'Sleep after surgery', year: 2018, authors: 'Marie Curie', journal: 'The Lancet', doi: '', item_type: 'Review'},
];
const STATES = ['include', 'pending', 'exclude', 'skip'];

/* A source that keeps its reports in memory: nothing of the screening pages is in it. */
function memorySource({features = {}, current = 'K3', opened = []} = {}) {
  const items = REPORTS.map((article, index) => ({article, state: STATES[index]}));
  return {
    stage: 'memory',
    features: {batch: false, offlinePack: false, serverList: false, ...features},
    showing: () => true, ready: () => true,
    items: () => items,
    current: () => items.find(row => row.article.zotero_key === current)?.article,
    owner: () => ({userId: 7, username: 'ada', taskId: 'task-1'}),
    token: () => null, scope: () => 'reading.memory.test',
    sourceId: () => '', sourceName: () => '',
    order: () => 'import', ranked: () => false, shuffled: () => false,
    canEditRetrieval: () => false,
    open: async key => { opened.push(key); current = key; return true; },
  };
}

/* The workspace as the page loads it, short of the part that mounts it on the two screening pages. */
const SCREENING_PAGES = '/* ---- The screening pages';
assert.ok(workspace.includes(SCREENING_PAGES), 'reading_workspace.js lost the marker of the screening pages');
const script = workspace.slice(0, workspace.indexOf(SCREENING_PAGES)) + '\n})();\n';

function mount(source, toggleId = 'listToggle') {
  const store = new Map();
  document.body = node('body');
  document.activeElement = null;
  document.body.append(el('section', {'data-p': source.stage},
    el('button', {id: toggleId, hidden: ''}), el('button', {id: source.stage + 'ConditionsToggle', hidden: ''}),
    el('div', {class: 'rf-reading-workspace'})));
  const page = {
    console, document, el, setTimeout, clearTimeout, crypto: {},
    matchMedia: () => ({matches: true, addEventListener() {}}),
    localStorage: {getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, String(value)),
      removeItem: key => store.delete(key)},
    addEventListener() {},
    T: (key, ...args) => String(key).replace(/\{(\d+)\}/g, (_, index) => args[index] ?? '{' + index + '}'),
    $: selector => document.getElementById(selector.slice(1)),
  };
  page.window = page;
  vm.createContext(page);
  for (const file of [filters, script]) vm.runInContext(file, page, {filename: 'page.js'});
  page.RFReadingWorkspace.mount(source, toggleId);
  page.RFReadingWorkspace.sync(source.stage);
  const list = () => under(document.body, 'ol.rf-reading-records')[0];
  const panel = () => document.getElementById('rf-reading-list-' + source.stage);
  return {
    page, store, panel,
    rows: () => list().children.map(row => row.children[0]),
    shown: () => under(list(), '.rf-reading-record-title').map(title => title.textContent),
    currentTitles: () => list().children.filter(row => row.children[0].attrs['aria-current'] === 'true')
      .map(row => under(row, '.rf-reading-record-title')[0].textContent),
    marked: () => under(list(), '[aria-current]').length,
    filter: () => under(panel(), 'select')[0],
    search: () => under(panel(), 'input[type="search"]')[0],
    tools: () => under(panel(), 'header')[0].children.slice(1).map(tool => tool.textContent),
  };
}

/* ------------------------------------------------------------------ *
 * Part one: the workspace on a source that keeps its reports in memory.
 * ------------------------------------------------------------------ */

test('the list draws a row for every report the source gives, titled, with its year and status', () => {
  const view = mount(memorySource());
  assert.deepEqual(view.shown(), REPORTS.map(report => report.title));
  assert.deepEqual(view.rows().map(row => row.dataset.status), STATES);
  assert.deepEqual(view.rows().map(row => row.textContent), [
    'Aspirin after a stroke2019 · 纳入', 'Exercise and recovery2021 · reading.pending',
    'Aspirin before exercise2021 · 排除', 'Sleep after surgery2018 · reading.skipped']);
});

test('clicking a row asks the source to open that report', async () => {
  const opened = [];
  const view = mount(memorySource({opened}));
  await view.rows()[1].dispatchEvent({type: 'click'});
  await settle();
  assert.deepEqual(opened, ['K2']);
});

test('the report the source names as the current one is the one row marked as current', () => {
  const view = mount(memorySource({current: 'K2'}));
  assert.deepEqual(view.currentTitles(), ['Exercise and recovery']);
  assert.equal(view.marked(), 1, 'exactly one row is marked');
  const first = mount(memorySource({current: 'K1'}));
  assert.deepEqual(first.currentTitles(), ['Aspirin after a stroke']);
});

test('the status filter and the search narrow the list to the reports that match', () => {
  const view = mount(memorySource());
  view.filter().value = 'include';
  view.filter().dispatchEvent({type: 'change'});
  assert.deepEqual(view.shown(), ['Aspirin after a stroke']);
  assert.match(view.filter().options[0].textContent, / · 4$/, 'the option of "all" counts every report');
  assert.match(view.filter().options[1].textContent, /^reading.pending · 2$/, 'skipped reports count as pending');
  view.filter().value = 'all';
  view.filter().dispatchEvent({type: 'change'});
  assert.equal(view.shown().length, REPORTS.length);
  view.search().value = 'aspirin';
  view.search().dispatchEvent({type: 'input'});
  assert.deepEqual(view.shown(), ['Aspirin after a stroke', 'Aspirin before exercise'], 'the title is searched');
  view.search().value = 'LANCET';
  view.search().dispatchEvent({type: 'input'});
  assert.deepEqual(view.shown(), ['Aspirin after a stroke', 'Sleep after surgery'], 'the journal is searched');
  view.search().value = 'hopper';
  view.search().dispatchEvent({type: 'input'});
  assert.deepEqual(view.shown(), ['Exercise and recovery'], 'the authors are searched');
  view.search().value = 'nothing like this';
  view.search().dispatchEvent({type: 'input'});
  assert.deepEqual(view.shown(), []);
});

test('the tools of the list follow what the page has: a page without batch decisions and offline packs gets neither button', () => {
  assert.deepEqual(mount(memorySource()).tools(), []);
  assert.deepEqual(mount(memorySource({features: {batch: true}})).tools(), ['批量筛选判定']);
  assert.deepEqual(mount(memorySource({features: {offlinePack: true}})).tools(), ['保存离线阅读包']);
  assert.deepEqual(mount(memorySource({features: {batch: true, offlinePack: true}})).tools(), ['批量筛选判定', '保存离线阅读包']);
});

test('the workspace itself reads no variable of the screening pages: they are read in its sources only', () => {
  assert.doesNotMatch(script, /\bS\.[A-Za-z_$]/, 'the workspace reads the page state through its source');
  assert.doesNotMatch(script, /\bAUTH_TOKEN\b|\bopenReadingArticle\(|\bWorkflowControls\.(selectedSource|order)\(/,
    'the workspace reaches the page through its source');
  const sources = workspace.slice(workspace.indexOf(SCREENING_PAGES));
  for (const stage of ['screen', 'fulltext']) assert.ok(sources.includes("mount(queueSource('" + stage + "'"),
    'the ' + stage + ' page is mounted on the source that reads it');
});

/* ------------------------------------------------------------------ *
 * Part two: the source of the title/abstract and full-text pages.
 * ------------------------------------------------------------------ */
const between = (start, end, source) => {
  const at = source.indexOf(start);
  assert.ok(at >= 0, 'start marker: ' + start);
  const to = source.indexOf(end, at);
  assert.ok(to > at, 'end marker: ' + end);
  return source.slice(at, to);
};
/* What the workspace read straight from the page before sources existed, as the old code had it. The
   decisions of the title/abstract page are rows with a decision in them; those of the full-text page are
   the decision itself. */
function readDirectly(stage, S, selectedSource) {
  const screen = stage === 'screen', taskId = S.task?.task_id;
  const ready = !!taskId && (screen ? S.screenLoadedTask : S.fulltextLoadedTask) === taskId;
  const queue = ready ? (screen ? S.articles : S.ftQueue) : [];
  const skipped = screen ? S.screenSkippedKeys : S.ftSkippedKeys;
  const listed = ready && !screen && S.ftNotRetrieved?.length ? queue.concat(S.ftNotRetrieved) : queue;
  return {
    ready, active: queue[screen ? S.scrIdx : S.ftIdx],
    rows: listed.map(article => ({article,
      state: statusOf(article, screen ? S.decisions[article.zotero_key]?.decision : S.ftDec[article.zotero_key], skipped)})),
    scope: S.user?.user_id && S.task?.task_id ? 'rf.reading-view.v1:' +
      JSON.stringify([S.user.user_id, S.task.task_id, S.screener, stage, selectedSource(stage)]) : '',
  };
}
function pageSource(stage, state, order = 'import') {
  const calls = [];
  const S = {user: {user_id: 5, username: 'ada'}, task: {task_id: 't1'}, screener: null, page: stage,
    screenLoadedTask: 't1', fulltextLoadedTask: 't1', scrIdx: 0, ftIdx: 0, al: {mode: 'import'},
    screenSkippedKeys: undefined, ftSkippedKeys: undefined, decisions: {}, ftDec: {}, articles: [], ftQueue: [],
    ftNotRetrieved: null, ftCanEditRetrieval: false, ...state};
  const WorkflowControls = {selectedSource: () => 'lib-2', order: () => order};
  const sandbox = {
    S, WorkflowControls, AUTH_TOKEN: 'token-1', itemStatus: statusOf,
    document: {getElementById: id => id === 'wf-' + stage + '-source' ? {selectedOptions: [{textContent: 'Library Two'}]} : null},
    openReadingArticle: (...args) => { calls.push(['open', ...args]); return Promise.resolve(true); },
    taskApi: () => '/api/tasks/t1',
    apiRequest: (...args) => { calls.push(['query', ...args]); return Promise.resolve({items: []}); },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(between('function queueSource(stage) {', "  mount(queueSource('screen'", workspace), sandbox,
    {filename: 'page-source.js'});
  return {source: sandbox.queueSource(stage), S, calls, expected: readDirectly(stage, S, WorkflowControls.selectedSource)};
}

test('the title/abstract source answers what the workspace used to read straight from the page', () => {
  const decided = {K1: {decision: 'include'}, K2: {decision: 'exclude'}, K3: {decision: 'maybe'}, K4: {}};
  const reports = [{zotero_key: 'K1', title: 'One', year: 2019}, {zotero_key: 'K2', title: 'Two', completed: true},
    {zotero_key: 'K3', title: 'Three'}, {zotero_key: 'K4', title: 'Four'}, {zotero_key: 'K5', title: 'Five'}];
  const states = [
    {label: 'nothing is loaded', state: {screenLoadedTask: null}},
    {label: 'the queue is loaded', state: {articles: reports, decisions: decided, scrIdx: 2}},
    {label: 'reports are skipped at the end of the queue', state: {screenLoadedTask: 't1', articles: reports, decisions: decided,
      scrIdx: 4, screenSkippedKeys: new Set(['K5'])}},
    {label: 'the index points past the queue', state: {screenLoadedTask: 't1', articles: reports, decisions: decided, scrIdx: 9}},
  ];
  for (const {label, state} of states) {
    const {source, expected} = pageSource('screen', state);
    assert.deepEqual(plain(source.items()), plain(expected.rows), label);
    assert.ok(source.current() === expected.active, label + ': the report on show');
    assert.equal(source.ready(), expected.ready, label);
    assert.equal(source.scope(), expected.scope, label);
  }
});

test('the full-text source lists the reports whose full text was not retrieved after the queue, and never names one as current', () => {
  const reports = [{zotero_key: 'F1', title: 'Full one'}, {zotero_key: 'F2', title: 'Full two', completed: true},
    {zotero_key: 'F3', title: 'Full three'}];
  const missing = [{zotero_key: 'N1', title: 'Not retrieved', retrieval_state: 'not_retrieved'},
    {zotero_key: 'N2', title: 'Not retrieved either', retrieval_state: 'not_retrieved', decision: 'include'}];
  const states = [
    {label: 'nothing is loaded', state: {fulltextLoadedTask: null}},
    {label: 'the queue is loaded', state: {ftQueue: reports, ftDec: {F1: 'include', F2: 'exclude'}, ftIdx: 1}},
    {label: 'reports without their full text follow the queue', state: {ftQueue: reports, ftDec: {F1: 'include'},
      ftIdx: 2, ftNotRetrieved: missing}},
    {label: 'they are left from an earlier load while the queue loads again', state: {fulltextLoadedTask: null, ftNotRetrieved: missing}},
  ];
  for (const {label, state} of states) {
    const {source, expected} = pageSource('fulltext', state);
    assert.deepEqual(plain(source.items()), plain(expected.rows), label);
    assert.ok(source.current() === expected.active, label + ': the report on show');
    assert.equal(source.ready(), expected.ready, label);
  }
  const {source} = pageSource('fulltext', {ftQueue: reports, ftNotRetrieved: missing, ftIdx: 0});
  assert.deepEqual(plain(source.items()).slice(3).map(row => row.state), ['not_retrieved', 'not_retrieved']);
});

test('both sources answer which page, account and task the view belongs to, and what the page has', async () => {
  for (const stage of ['screen', 'fulltext']) {
    const {source, S, calls} = pageSource(stage, {}, 'random');
    assert.equal(source.stage, stage);
    assert.equal(source.showing(), true);
    S.page = 'home';
    assert.equal(source.showing(), false, 'another page is on screen');
    S.page = stage;
    assert.deepEqual(plain(source.owner()), {userId: 5, username: 'ada', taskId: 't1'});
    assert.equal(source.token(), 'token-1');
    assert.equal(source.sourceId(), 'lib-2');
    assert.equal(source.sourceName(), 'Library Two');
    assert.equal(source.order(), 'random');
    assert.equal(source.shuffled(), stage === 'screen', 'only the title/abstract queue can be shuffled');
    assert.equal(source.ranked(), false);
    S.al.mode = 'ai';
    assert.equal(source.ranked(), stage === 'screen', 'only the title/abstract queue can be in the model order');
    assert.equal(source.canEditRetrieval(), false);
    S.ftCanEditRetrieval = true;
    assert.equal(source.canEditRetrieval(), true);
    assert.deepEqual(plain(source.features), {batch: true, offlinePack: true, serverList: true});
    assert.equal(await source.open('K9'), true);
    assert.deepEqual(plain(calls.shift()), ['open', stage, 'K9'], 'a click opens the report through the page');
    await source.query({text: 'sleep'});
    assert.deepEqual(plain(calls.shift()),
      ['query', '/api/tasks/t1/work-queue/' + stage + '/filter', {method: 'POST', body: {text: 'sleep'}}],
      'a filtered list is asked for on the queue route of this page');
  }
});

test('the view of a source belongs to nobody, and remembers nothing, before an account and a task are open', () => {
  for (const stage of ['screen', 'fulltext']) {
    assert.equal(pageSource(stage).source.scope(),
      'rf.reading-view.v1:' + JSON.stringify([5, 't1', null, stage, 'lib-2']));
    const {source} = pageSource(stage, {user: null, task: null});
    assert.equal(source.scope(), '');
    assert.deepEqual(plain(source.ready()), false, 'nothing of a task is loaded');
    assert.deepEqual(plain(source.items()), []);
    assert.deepEqual(plain(source.owner()), {}, 'no account and no task');
    assert.equal(source.current(), undefined);
  }
});
