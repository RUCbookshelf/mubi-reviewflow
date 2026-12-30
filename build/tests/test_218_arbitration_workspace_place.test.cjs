'use strict';
/*
 * Position memory and the keyboard of the conflict adjudication page:
 * re-entering the page lands on the reference last looked at, remembered per
 * user + task + stage on this machine (another user or another stage reads
 * their own); the keyboard keeps 1 include, 3 exclude, left/right paging, and
 * pressing 2 does nothing (there is no "skip" here); the reason dropdown stays
 * as it is: common reasons, a custom entry, save as a common reason.
 *
 * The page scripts run on a small fake page the same way the earlier suites
 * do: reading_filters.js, the workspace part of reading_workspace.js and
 * arbitration_reader.js come from the files, the session request is answered
 * from memory, and key events are dispatched on the fake document.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const read = name => fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const filters = read('reading_filters.js');
const workspaceFile = read('reading_workspace.js');
const reader = read('arbitration_reader.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 8; i += 1) await settle(); };

const COMMON_REASON = '人群不符';
const SCREENER_A = '筛选员密名甲';
const SCREENER_B = '筛选员密名乙';

const poison = item => Object.assign(item, {
  screener_reasons: ['只有筛选员看得见的理由'],
  screener_tags: ['只有筛选员打过的标签'],
});
const SESSION_ONE = () => ({
  stage: 'stage1', status: 'open', snapshot_id: null,
  summary: {total: 3, decided: 1, remaining: 2},
  screeners: [SCREENER_A, SCREENER_B],
  items: [
    poison({zotero_key: 'K1', title: 'Conflict one', year: 2020, journal: 'The Lancet', doi: '10.1/k1',
      abstract: 'One abstract.', authors: 'Ada', item_type: 'Journal Article', status: 'pending'}),
    poison({zotero_key: 'K2', title: 'Conflict two', year: 2021, journal: 'BMJ', doi: '',
      abstract: 'Two abstract.', authors: 'Grace', item_type: 'Journal Article', status: 'pending'}),
    poison({zotero_key: 'K3', title: 'Conflict three', year: 2022, journal: 'JAMA', doi: '',
      abstract: '', authors: 'Marie', item_type: 'Review', status: 'decided',
      decision: 'include', reason: '', decided_at: '2026-12-13T10:00:00'}),
  ],
});
const SESSION_TWO = () => ({
  stage: 'stage2', status: 'open', snapshot_id: null,
  summary: {total: 2, decided: 0, remaining: 2},
  items: [
    poison({zotero_key: 'F1', title: 'Full conflict one', year: 2020, journal: 'BMJ', doi: '',
      abstract: '', authors: 'Ada', item_type: 'Journal Article', status: 'pending', fulltext_available: true}),
    poison({zotero_key: 'F2', title: 'Full conflict two', year: 2021, journal: 'JAMA', doi: '',
      abstract: 'F2 abstract.', authors: 'Grace', item_type: 'Journal Article', status: 'pending',
      fulltext_available: false}),
  ],
});

/* ---------- the fake page ---------- */
const BOOLEAN = ['hidden', 'disabled', 'inert', 'checked'];
const REFLECTED = ['id', 'value', 'title', 'type', 'name', 'tabindex'];
function node(tag) {
  return {
    tag, children: [], attrs: {}, dataset: {}, listeners: {}, style: {setProperty(key, value) { this[key] = value; }, removeProperty(key) { delete this[key]; }},
    id: '', value: '', title: '', hidden: false, disabled: false, checked: false, inert: false,
    scrollTop: 0, scrollHeight: 1000, parentElement: null, _text: '',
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
    removeAttribute(name) { delete this.attrs[name]; },
    add(added, at) {
      const flat = added.flat(Infinity).filter(child => child !== null && child !== undefined)
        .map(child => typeof child === 'string' ? document.createTextNode(child) : child);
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
    closest(selector) {
      let node = this;
      while (node) {
        if (matches(node, selector)) return node;
        node = node.parentElement;
      }
      return null;
    },
    getBoundingClientRect() { return {top: 0, bottom: 0, left: 0, right: 0, width: 100, height: 100}; },
    focus() { document.activeElement = this; },
    blur() { if (document.activeElement === this) document.activeElement = null; },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    removeEventListener() {},
    dispatchEvent(event) { event.currentTarget = this; for (const handler of this.listeners[event.type] || []) handler(event); },
    querySelector(selector) { return under(this, selector)[0] || null; },
    querySelectorAll(selector) { return under(this, selector); },
  };
}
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
function under(rootNode, selector) {
  const found = [];
  const visit = current => {
    for (const child of current.children) {
      if (selector.split(',').some(part => matches(child, part))) found.push(child);
      visit(child);
    }
  };
  visit(rootNode);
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
  if (tag === 'select') item.value = item.options[0]?.value || '';
  return item;
}

const SCREENING_PAGES = '/* ---- The screening pages';
assert.ok(workspaceFile.includes(SCREENING_PAGES), 'reading_workspace.js lost the marker of the screening pages');
const workspaceScript = workspaceFile.slice(0, workspaceFile.indexOf(SCREENING_PAGES)) + '\n})();\n';

/* ---------- one arbitration page with the workspace on it ---------- */
let document = null;
async function openPage({
  data = SESSION_ONE(), stage2 = SESSION_TWO(), store = new Map(),
  userId = 7, username = '裁决员', taskId = 'task-9', reasonEntries = [],
  /* The answer for the second stage may wait (while it loads) or fail. */
  holdStage2 = false, failStage2 = '',
} = {}) {
  const apiCalls = [];
  let releaseStage = () => {};
  const stageGate = new Promise(resolve => { releaseStage = resolve; });
  const answers = (url, init = {}) => {
    if (url.includes('/reason-library')) return {entries: reasonEntries.map(text => ({text})), can_manage: true};
    if (url.includes('/screening-arbitrations/session/item') && init.method === 'POST') {
      const body2 = init.body;
      const source = data.items.find(item => item.zotero_key === body2.zotero_key);
      const saved = Object.assign({}, source, {status: 'decided', decision: body2.decision, decided_at: 'now'});
      if (body2.decision === 'exclude') saved.reason = body2.reason || '';
      return {stage: data.stage, status: data.status, snapshot_id: data.snapshot_id,
        summary: {total: data.items.length, decided: 2, remaining: data.items.length - 2},
        item: saved, reveal: {zotero_key:body2.zotero_key, decision:body2.decision, screeners:[]}};
    }
    if (url.includes('/screening-arbitrations/session/reveal')) {
      const key = new URLSearchParams(url.split('?')[1]).get('zotero_key');
      return {zotero_key: key, decision: 'include', reason: '', decided_at: '2026-12-13',
        screeners: [{name: SCREENER_A, decision: 'include'}, {name: SCREENER_B, decision: 'exclude'}]};
    }
    if (url.includes('stage=stage2')) {
      if (failStage2) throw new Error(failStage2);
      return holdStage2 ? stageGate.then(() => stage2) : stage2;
    }
    return data;
  };
  const body = node('body');
  body.append(el('section', {'data-p': 'arbitration', id: 'rf-arbitration-reader', class: 'page'},
    el('h2', {id: 'rf-arbitration-title', tabindex: '-1'}),
    el('p', {class: 'hint', id: 'rf-arbitration-note'}),
    el('div', {class: 'row scr-status', id: 'rf-arbitration-top'},
      el('button', {class: 'btn b-out sm rf-reading-toggle', id: 'arbitrationQueueToggle', type: 'button', hidden: ''}),
      el('button', {class: 'btn b-out sm rf-reading-conditions-toggle', id: 'arbitrationConditionsToggle', type: 'button', hidden: ''})),
    el('div', {class: 'rf-reading-workspace'},
      el('div', {class: 'rf-reading-main'}, el('div', {id: 'rf-arbitration-body'}))),
    el('footer', {class: 'rf-reader-footer', id: 'rf-arbitration-footer', hidden: ''})));
  body.append(el('button', {id: 'mergeSession', type: 'button', hidden: ''}));
  body.append(el('select', {id: 'mergeStage'},
    el('option', {value: 'stage1', text: '文献初筛'}), el('option', {value: 'stage2', text: '文献复筛'})));
  const S = {task: {task_id: taskId}, user: {user_id: userId, username}, page: 'arbitration'};
  const documentListeners = {};
  document = {
    activeElement: null, body, head: node('head'),
    createElement: node, createElementNS: (_, tag) => node(tag),
    createTextNode: textContent => Object.assign(node('#text'), {textContent}),
    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    addEventListener(type, handler) {
      const wrapped = event => { console.log('HANDLER-CALLED', type, event.key || ''); handler(event); };
      (documentListeners[type] ||= []).push(wrapped);
    },
    removeEventListener() {},
    dispatchEvent(event) { event.currentTarget = document;
      for (const handler of documentListeners[event.type] || []) handler(event); },
  };
  const page = {
    console, document, el, setTimeout, clearTimeout, crypto: {},
    matchMedia: () => ({matches: true, addEventListener() {}}),
    localStorage: {getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, String(value)),
      removeItem: key => store.delete(key)},
    sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    addEventListener() {},
    S, runtimeMode: 'server', mergeBusy: false,
    WorkflowControls: {settings: () => ({task_kind: 'team'}), registerDraft: () => {}, error: () => {}},
    taskApi: () => '/api/tasks/' + taskId,
    go: async () => true,
    toast: () => {},
    screenTitle: (item, _score, tooltipId) => el('div', {class: 'scr-title-wrap'},
      el('h3', {class: 'scr-title'},
        el('span', {class: 'scr-title-text', tabindex: '0', 'data-rf-verbatim': '', text: item.title}),
        el('div', {id: tooltipId, class: 'scr-title-full', role: 'tooltip', hidden: '', 'data-rf-verbatim': '', text: item.title}))),
    DEC_LABEL: {include: '纳入', exclude: '排除'},
    RFServerMessage: () => null,
    AbortController: class { constructor() { this.signal = {}; } abort() {} },
    URL: {revokeObjectURL() {}, createObjectURL: () => 'blob:x'},
    URLSearchParams,
    api: async (url, init = {}) => {
      if (url.endsWith('/session/personal')) {
        return {version:init.body.version + 1};
      }
      const sent = init.body ? {...init, body: JSON.parse(JSON.stringify(init.body))} : init;
      apiCalls.push({url, ...sent});
      return answers(url, sent);
    },
    apiRequest: async (url, init = {}) => {
      const sent = init.body ? {...init, body: JSON.parse(JSON.stringify(init.body))} : init;
      apiCalls.push({url, ...sent});
      return answers(url, sent);
    },
    T: (key, ...args) => {
      const template = ({'摘要：': '摘要：'})[key] ?? key;
      return args.length
        ? template.replace(/\{(\d+)\}/g, (_, index) => String(args[+index] ?? '')) : template;
    },
    $: selector => document.getElementById(selector.slice(1)),
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(filters, page, {filename: 'reading_filters.js'});
  vm.runInContext(workspaceScript, page, {filename: 'reading_workspace.js'});
  vm.runInContext(reader, page, {filename: 'arbitration_reader.js'});
  page.window.RFArbitrationReader.sync();
  await flush();
  document.getElementById('arbitrationQueueToggle').dispatchEvent({type:'click'});
  const card = () => under(body, '#rf-arbitration-card')[0];
  const cardTitle = () => card() ? under(card(), '.scr-title-text')[0].textContent : null;
  const rows = () => under(body, 'ol.rf-reading-records')[0].children.map(row => row.children[0]);
  const rowTitles = () => rows().map(row => row.textContent.replace(/\d{4} · .*$/, ''));
  const stageSelect = () => under(body, '#rf-arbitration-stage')[0];
  let lastEvent = null;
  const pressKey = key => {
    lastEvent = {type: 'keydown', key, target: document.body, prevented: false,
      preventDefault() { this.prevented = true; }};
    document.dispatchEvent(lastEvent);
    return lastEvent;
  };
  const wholePageText = () => body.textContent;
  await flush();
  return {page, S, apiCalls, store, body, card, cardTitle, rows, rowTitles, stageSelect,
    pressKey, wholePageText, flush, listeners: documentListeners, lastEvent: () => lastEvent,
    releaseStage};
}

const scopeKey = (userId, username, taskId, stage) =>
  'rf.conflict-view.v1:' + JSON.stringify([userId, username, taskId, stage]);
const stageKey = (userId, username, taskId) =>
  'rf.conflict-stage.v1:' + JSON.stringify([userId, username, taskId]);

/* ------------------------------------------------------------------ */

test('re-entering the page lands on the reference last looked at, remembered per user, task and stage', async () => {
  const store = new Map();
  const first = await openPage({store});
  /* The reader walks to the second reference and the page remembers it. */
  await first.rows()[1].dispatchEvent({type: 'click'});
  await flush();
  const remembered = JSON.parse(first.store.get(scopeKey(7, '裁决员', 'task-9', 'stage1'))).key;
  assert.equal(remembered, 'K2', 'the page remembers the reference last looked at');
  /* A fresh visit of the same task lands on that reference. */
  const again = await openPage({store});
  assert.equal(again.cardTitle(), 'Conflict two', 'the page reopens at the remembered reference');
  /* Another user on the same task starts at the first pending reference. */
  const other = await openPage({store, userId: 8, username: '另一位'});
  assert.equal(other.cardTitle(), 'Conflict one', 'another user is not dropped into the first one\'s place');
  assert.ok(!other.store.has(scopeKey(8, '另一位', 'task-9', 'stage1')) ||
    JSON.parse(other.store.get(scopeKey(8, '另一位', 'task-9', 'stage1'))).key === 'K1',
    'the other user keeps their own place');
});

test('each stage remembers its own place, and switching stages does not mix them up', async () => {
  const store = new Map();
  const view = await openPage({store, data: SESSION_ONE(), stage2: SESSION_TWO()});
  await view.rows()[1].dispatchEvent({type: 'click'});
  await flush();
  const select = view.stageSelect();
  select.value = 'stage2';
  select.dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.cardTitle(), 'Full conflict one', 'the second stage starts at its first pending');
  await view.rows()[1].dispatchEvent({type: 'click'});
  await flush();
  assert.equal(JSON.parse(view.store.get(scopeKey(7, '裁决员', 'task-9', 'stage2'))).key, 'F2',
    'the second stage remembers its own place');
  select.value = 'stage1';
  select.dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.cardTitle(), 'Conflict two', 'switching back lands on the first stage own place');
});

test('the keyboard keeps 1 include, 3 exclude, left and right paging, and 2 does nothing', async () => {
  const view = await openPage({data: SESSION_ONE(), reasonEntries: [COMMON_REASON, '研究设计不符']});
  assert.equal(view.cardTitle(), 'Conflict one', 'the first pending reference is on the card');
  /* Left/right page through the session. */
  view.pressKey('ArrowRight');
  await flush();
  assert.equal(view.cardTitle(), 'Conflict two', 'the right arrow pages forward');
  view.pressKey('ArrowLeft');
  await flush();
  assert.equal(view.cardTitle(), 'Conflict one', 'the left arrow pages back');
  /* 1 includes the reference on the card. */
  view.pressKey('1');
  assert.equal(view.apiCalls.some(call=>call.url.endsWith('/session/item')),false);
  view.body.querySelector('#rf-arbitration-confirm').dispatchEvent({type:'click'});
  await flush();
  const post = view.apiCalls.find(call => call.url.includes('/screening-arbitrations/session/item'));
  assert.ok(post && post.body.decision === 'include' && post.body.zotero_key === 'K1',
    'the 1 key includes the reference on the card');
  assert.equal(view.rowTitles().filter(title => title === 'Conflict one').length, 1);
  /* 3 opens the reason UI on a pending reference, Escape closes it. */
  assert.equal(view.cardTitle(), 'Conflict two', 'confirmation advances to the next pending item');
  await flush();
  const before = view.apiCalls.length;
  view.pressKey('3');
  await flush();
  const select = view.body.querySelector('#rf-arbitration-reason');
  assert.ok(select, 'the 3 key opens the reason UI');
  /* The reason dropdown stays as it is: common reasons, custom, save as common. */
  const options = select.options.map(option => option.value);
  assert.ok(options.includes('人群不符'), 'the common reasons are offered');
  assert.ok(options.includes('__custom__'), 'a custom entry is offered');
  assert.ok(options.includes('__save_reason__'), 'save as a common reason is offered');
  view.pressKey('Escape');
  await flush();
  assert.equal(view.body.querySelector('#rf-arbitration-reason'), null, 'escape closes the reason UI');
  /* 2 does nothing: no save, no skip, no state change. */
  const afterEscape = view.apiCalls.length;
  view.pressKey('2');
  await flush();
  assert.equal(view.apiCalls.length, afterEscape, 'the 2 key sends nothing');
  for (const button of under(view.body, 'button')) {
    assert.ok(!/跳过/.test(button.textContent), 'no skip button exists');
  }
  assert.equal(view.rowTitles().filter(title => title === 'Conflict two').length, 1,
    'the reference stays pending');
});

test('before a conclusion the keyboard path carries nothing of the screeners', async () => {
  const view = await openPage({data: SESSION_ONE()});
  view.pressKey('1');
  await flush();
  const text = view.wholePageText();
  for (const secret of [SCREENER_A, SCREENER_B, '只有筛选员看得见的理由', '只有筛选员打过的标签']) {
    assert.ok(!text.includes(secret), `the page leaks screener content: ${secret}`);
  }
});

/* ---------- switching the stage: nothing of the old stage stays while the new one loads ---------- */

const positionBadge = view => view.body.querySelector('#rf-arbitration-position');
const listSentence = view => under(view.body, '.rf-reading-empty')[0]?.textContent || '';
const countOptions = view => under(under(view.body, '.rf-reading-filters')[0], 'option').map(option => option.textContent);

test('while the new stage is loading, the list, its counts and the position badge let go of the old stage', async () => {
  const view = await openPage({holdStage2: true});
  assert.equal(view.rows().length, 3, 'the first stage lists its references');
  assert.equal(positionBadge(view).textContent, '1 / 3', 'the position badge speaks of the first stage');
  const select = view.stageSelect();
  select.value = 'stage2';
  select.dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.rows().length, 0, 'the rows of the old stage are gone while the new one loads');
  assert.equal(listSentence(view), '正在载入文献队列…', 'the list says that it is loading');
  assert.equal(positionBadge(view), null, 'the position badge of the old stage is gone');
  assert.ok(countOptions(view).every(text => !/ · \d+$/.test(text)),
    'the counts of the old stage are gone: ' + countOptions(view).join(' | '));
  assert.equal(view.card() || null, null, 'no card of the old stage is left');
  view.releaseStage();
  await flush();
  assert.equal(view.rows().length, 2, 'the rows of the new stage arrive');
  assert.equal(positionBadge(view).textContent, '1 / 2', 'the position badge follows the new stage');
  assert.ok(countOptions(view)[0].endsWith(' · 2'), 'the counts follow too: ' + countOptions(view)[0]);
});

test('when the new stage cannot be fetched, the list says what the card says', async () => {
  const view = await openPage({failStage2: '无法连接服务器，请稍后再试。'});
  const select = view.stageSelect();
  select.value = 'stage2';
  select.dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.rows().length, 0, 'the rows of the old stage are gone');
  assert.equal(view.card() || null, null, 'no card of the old stage is left');
  const alert = under(view.body, '.mp-error')[0];
  assert.equal(alert.textContent, '无法连接服务器，请稍后再试。', 'the card names the failure');
  assert.equal(listSentence(view), alert.textContent, 'the list names the same failure');
  assert.equal(positionBadge(view), null, 'the position badge is gone');
  /* The way back is the same for both. */
  assert.ok(under(view.body, 'button').some(button => button.textContent === '重新载入裁决会话'),
    'the page offers to load the session again');
});

test('a fresh page opens at the stage it was left on, remembered per user and task', async () => {
  const store = new Map();
  const first = await openPage({store});
  const select = first.stageSelect();
  select.value = 'stage2';
  select.dispatchEvent({type: 'change'});
  await flush();
  assert.equal(first.cardTitle(), 'Full conflict one', 'the second stage is open');
  assert.equal(store.get(stageKey(7, '裁决员', 'task-9')), 'stage2', 'the stage is written down per user + task');
  /* A fresh page: the same user, the same task. */
  const again = await openPage({store});
  assert.equal(again.body.querySelector('#mergeStage').value, 'stage2', 'the page starts on the remembered stage');
  assert.equal(again.cardTitle(), 'Full conflict one', 'it opens at the second stage');
  const other = await openPage({store, userId: 8, username: '另一位'});
  assert.equal(other.cardTitle(), 'Conflict one', 'another user on the same task starts at the first stage');
  const elsewhere = await openPage({store, taskId: 'task-10'});
  assert.equal(elsewhere.cardTitle(), 'Conflict one', 'the same user on another task starts at the first stage');
});
