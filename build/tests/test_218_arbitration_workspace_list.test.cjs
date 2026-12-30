'use strict';
/*
 * The conflict adjudication page wears the reading workspace: the list on the
 * left (one row per conflict, the arbitrator's own four status words only,
 * a click jumps and the current row is marked), the position badge and the
 * remaining count in the top row, and the stage switch. Everything the list
 * shows comes from the session the page already holds in memory: no queue
 * route, no paging, no server-side list. Before the arbitrator decides a
 * reference, no screener name, reason or tag of the two screeners appears
 * anywhere on the page (judge first, show later).
 *
 * The page scripts run on a small fake page: reading_filters.js and the
 * workspace part of reading_workspace.js (up to the marker of the screening
 * pages) come from the files, arbitration_reader.js is driven the way the
 * page drives it, and the session request is answered from memory.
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

const STATUS_WORDS = ['待裁决', '已裁决·纳入', '已裁决·排除', '已生效'];
/* What only the two screeners could ever have said: the page must not show
   any of it before the arbitrator has decided the reference. */
const SCREENER_A = '筛选员密名甲';
const SCREENER_B = '筛选员密名乙';
const SCREENER_REASON = '只有筛选员看得见的理由';
const SCREENER_TAG = '只有筛选员打过的标签';
const SCREENER_NOTE = '只有筛选员写过的笔记';

/* Session one: five conflicts in the order the session returned them — two
   still pending, one included, one excluded, one whose adjudication already
   took effect in the team workflow. The screener-only fields are poison:
   the real server never sends them before a decision, and the page must not
   show them even if they were there. */
const poison = item => Object.assign(item, {
  screener_votes: [{name: SCREENER_A, decision: 'include', reason: SCREENER_REASON, tags: [SCREENER_TAG]}],
  screener_notes: SCREENER_NOTE,
});
const SESSION_ONE = () => ({
  stage: 'stage1', status: 'open', snapshot_id: null,
  summary: {total: 5, decided: 3, remaining: 2},
  screeners: [SCREENER_A, SCREENER_B],
  items: [
    poison({zotero_key: 'K1', title: 'Conflict one', year: 2020, journal: 'The Lancet', doi: '10.1/k1',
      abstract: 'One abstract.', authors: 'Ada; Alan', item_type: 'Journal Article', status: 'pending'}),
    poison({zotero_key: 'K2', title: 'Conflict two', year: 2021, journal: 'BMJ', doi: '',
      abstract: '', authors: 'Grace', item_type: 'Journal Article', status: 'decided',
      decision: 'include', decided_at: '2026-12-12T10:00:00'}),
    poison({zotero_key: 'K3', title: 'Conflict three', year: 2022, journal: 'JAMA', doi: '10.1/k3',
      abstract: 'Three abstract.', authors: 'Marie', item_type: 'Review', status: 'decided',
      decision: 'exclude', decided_at: '2026-12-12T10:01:00'}),
    poison({zotero_key: 'K4', title: 'Conflict four', year: 2019, journal: 'BMJ', doi: '',
      abstract: 'Four abstract.', authors: 'Ada', item_type: 'Journal Article', status: 'decided',
      decision: 'include', decided_at: '2026-12-12T10:02:00', finalized: true}),
    poison({zotero_key: 'K5', title: 'Conflict five', year: 2023, journal: 'JAMA', doi: '',
      abstract: 'Five abstract.', authors: 'Alan', item_type: 'Note', status: 'pending'}),
  ],
});
const SESSION_TWO = () => ({
  stage: 'stage2', status: 'open', snapshot_id: null,
  summary: {total: 2, decided: 0, remaining: 2},
  items: [
    {zotero_key: 'F1', title: 'Full conflict one', year: 2020, journal: 'BMJ', doi: '',
      abstract: '', authors: 'Ada', item_type: 'Journal Article', status: 'pending', fulltext_available: true},
    {zotero_key: 'F2', title: 'Full conflict two', year: 2021, journal: 'JAMA', doi: '10.1/f2',
      abstract: 'F2 abstract.', authors: 'Grace', item_type: 'Journal Article', status: 'pending', fulltext_available: false},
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

/* The workspace as the page loads it, short of the part that mounts the two
   screening pages: nothing of them runs here. */
const SCREENING_PAGES = '/* ---- The screening pages';
assert.ok(workspaceFile.includes(SCREENING_PAGES), 'reading_workspace.js lost the marker of the screening pages');
const workspaceScript = workspaceFile.slice(0, workspaceFile.indexOf(SCREENING_PAGES)) + '\n})();\n';

/* ---------- one arbitration page with the workspace on it ---------- */
/* The fake elements close over this one document; the sandbox gets the same object. */
let document = null;
async function openPage({data = SESSION_ONE(), stage2 = SESSION_TWO()} = {}) {
  const store = new Map();
  const apiCalls = [];
  const answers = url => {
    if (url.includes('/reason-library')) return {entries: []};
    if (url.includes('/screening-arbitrations/session/item')) {
      const saved = data;
      saved.summary = {total: 5, decided: 4, remaining: 1};
      saved.items = saved.items.map(item => item.zotero_key === 'K1'
        ? Object.assign(item, {status: 'decided', decision: 'include', decided_at: 'now'}) : item);
      return saved;
    }
    if (url.includes('/screening-arbitrations/session/reveal')) {
      const key = new URLSearchParams(url.split('?')[1]).get('zotero_key');
      return {zotero_key: key, decision: 'exclude', reason: SCREENER_REASON, decided_at: '2026-12-12',
        screeners: [{name: SCREENER_A, decision: 'include'}, {name: SCREENER_B, decision: 'exclude'}]};
    }
    if (url.includes('stage=stage2')) return stage2;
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
  const S = {task: {task_id: 'task-9'}, user: {user_id: 7, username: '裁决员'}, page: 'arbitration'};
  /* The fake elements close over the module-level document; assign it (never shadow it). */
  document = {
    activeElement: null, body,
    createElement: node, createElementNS: (_, tag) => node(tag),
    createTextNode: textContent => Object.assign(node('#text'), {textContent}),
    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    addEventListener() {},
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
    taskApi: () => '/api/tasks/task-9',
    go: async () => true,
    toast: () => {},
    screenTitle: (item, _score, tooltipId) => el('h3', {class: 'scr-title', title: tooltipId,
      text: item.title, 'data-rf-verbatim': ''}),
    DEC_LABEL: {include: '纳入', exclude: '排除'},
    RFServerMessage: () => null,
    AbortController: class { constructor() { this.signal = {}; } abort() {} },
    URL: {revokeObjectURL() {}, createObjectURL: () => 'blob:x'},
    URLSearchParams,
    api: async (url, init = {}) => {
      if (url.endsWith('/session/personal')) {
        return {version:init.body.version + 1};
      }
      apiCalls.push({url, init: {...init, body: init.body ? JSON.parse(JSON.stringify(init.body)) : undefined}});
      return answers(url);
    },
    apiRequest: async (url, init = {}) => {
      apiCalls.push({url, init: {...init, body: init.body ? JSON.parse(JSON.stringify(init.body)) : undefined}});
      return {items: []};
    },
    T: (key, ...args) => args.length
      ? key.replace(/\{(\d+)\}/g, (_, index) => args[+index] ?? '') : key,
    $: selector => document.getElementById(selector.slice(1)),
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(filters, page, {filename: 'reading_filters.js'});
  vm.runInContext(workspaceScript, page, {filename: 'reading_workspace.js'});
  /* The page script may only bring the workspace up through its source: watch
     what it hands over. */
  const mounted = [];
  const realMount = page.RFReadingWorkspace.mount;
  page.RFReadingWorkspace.mount = (source, toggleId) => {
    mounted.push({source, toggleId});
    return realMount(source, toggleId);
  };
  vm.runInContext(reader, page, {filename: 'arbitration_reader.js'});
  page.window.RFArbitrationReader.sync();
  await flush();
  document.getElementById('arbitrationQueueToggle').dispatchEvent({type:'click'});
  const list = () => under(body, 'ol.rf-reading-records')[0];
  const rows = () => list().children.map(row => row.children[0]);
  const rowWords = () => rows().map(row => {
    const word = row.children.find(child => child.tag === 'small');
    return word ? word.textContent.split(' · ').pop() : '';
  });
  const currentRow = () => rows().filter(row => row.attrs['aria-current'] === 'true');
  const badge = () => document.getElementById('rf-arbitration-position');
  const toolbarProgress = () => under(body, '.arb-stats')[0];
  const stageSelect = () => under(body, '#rf-arbitration-stage')[0];
  const cardTitle = () => {
    const card = under(body, '#rf-arbitration-card')[0];
    return card ? under(card, '.scr-title')[0] : null;
  };
  const wholePageText = () => body.textContent;
  await flush(); /* the session load, the mount of the workspace and the first draw */
  return {page, S, apiCalls, mounted, body, list, rows, rowWords, currentRow, badge,
    toolbarProgress, stageSelect, cardTitle, wholePageText};
}

/* ------------------------------------------------------------------ */

test('the list draws one row per conflict of the session, titled, with its year and one of the four own status words', async () => {
  const view = await openPage();
  assert.equal(view.rows().length, 5, 'the session returned five conflicts');
  assert.deepEqual(view.rows().map(row => row.textContent), [
    'Conflict one2020 · 待裁决', 'Conflict two2021 · 已裁决·纳入', 'Conflict three2022 · 已裁决·排除',
    'Conflict four2019 · 已生效', 'Conflict five2023 · 待裁决']);
  for (const word of view.rowWords()) assert.ok(STATUS_WORDS.includes(word), `unknown status word: ${word}`);
  assert.ok(view.rowWords().includes('已生效'), 'a reference whose adjudication took effect is named as such');
});

test('clicking a row jumps to that conflict: the card, the marking and the badge follow', async () => {
  const view = await openPage();
  await view.rows()[4].dispatchEvent({type: 'click'});
  await flush();
  assert.deepEqual(view.currentRow().map(row => row.textContent), ['Conflict five2023 · 待裁决'],
    'the clicked row is the one marked as current');
  assert.equal(view.cardTitle().textContent, 'Conflict five', 'the card shows the clicked conflict');
  assert.equal(view.badge().textContent, '5 / 5', 'the badge counts the position in the session');
  assert.equal(view.currentRow().length, 1, 'exactly one row is marked');
});

test('the top row speaks the position and the remaining count, and the stage switch speaks the two adjudication stages', async () => {
  const view = await openPage();
  assert.equal(view.badge().textContent, '1 / 5');
  assert.equal(view.badge().hidden, false);
  assert.ok(view.toolbarProgress().textContent.includes('待裁决 2'),
    view.toolbarProgress().textContent);
  const select = view.stageSelect();
  assert.deepEqual(select.options.map(option => option.textContent), ['初筛裁决', '复筛裁决']);
  assert.equal(select.value, 'stage1');
});

test('switching the stage loads that stage of the session: badge and rows follow', async () => {
  const view = await openPage();
  const select = view.stageSelect();
  select.value = 'stage2';
  select.dispatchEvent({type: 'change'});
  await flush();
  assert.deepEqual(view.rows().map(row => row.textContent),
    ['Full conflict one2020 · 待裁决', 'Full conflict two2021 · 待裁决']);
  assert.equal(view.badge().textContent, '1 / 2');
  assert.ok(view.toolbarProgress().textContent.includes('待裁决 2'), view.toolbarProgress().textContent);
});

test('every row comes from the session the page already holds: no queue route, no paging, no server list', async () => {
  const view = await openPage();
  assert.equal(view.mounted.length, 1, 'the page mounts the workspace once');
  assert.equal(view.mounted[0].toggleId, 'arbitrationQueueToggle');
  assert.equal(view.mounted[0].source.stage, 'arbitration');
  assert.deepEqual({...view.mounted[0].source.features}, {batch: false, offlinePack: false, serverList: false},
    'the page keeps the server out of its list');
  assert.ok(view.apiCalls.length > 0, 'the session itself was asked for');
  for (const call of view.apiCalls) {
    assert.ok(!call.url.includes('/work-queue'), `a queue route was called: ${call.url}`);
    assert.ok(!/[?&](page|cursor|page_size)=/.test(call.url), `a paging parameter was sent: ${call.url}`);
    assert.ok(call.url.includes('/screening-arbitrations/') || call.url.includes('/reason-library'),
      `an unexpected route was called: ${call.url}`);
  }
  assert.equal(view.rows().length, 5, 'the list shows the whole session');
});

test('before a conclusion the page shows no screener name, reason, tag or note anywhere', async () => {
  const view = await openPage();
  const text = view.wholePageText();
  for (const secret of [SCREENER_A, SCREENER_B, SCREENER_REASON, SCREENER_TAG, SCREENER_NOTE]) {
    assert.ok(!text.includes(secret), `the page leaks screener content: ${secret}`);
  }
  const listText = view.list().textContent;
  for (const secret of [SCREENER_A, SCREENER_B, SCREENER_REASON, SCREENER_TAG, SCREENER_NOTE]) {
    assert.ok(!listText.includes(secret), `the list leaks screener content: ${secret}`);
  }
});

test('after the arbitrator decides, the row, the remaining count and the summary follow', async () => {
  const view = await openPage();
  const include = view.body.querySelector('#rf-arbitration-include');
  assert.ok(include, 'the pending card carries the include button');
  await include.dispatchEvent({type: 'click'});
  view.body.querySelector('#rf-arbitration-confirm').dispatchEvent({type:'click'});
  await flush();
  const words = view.rows().map(row => row.textContent);
  assert.ok(words[0].includes('已裁决·纳入'), `the decided row kept its old word: ${words[0]}`);
  assert.ok(view.toolbarProgress().textContent.includes('待裁决 1'), view.toolbarProgress().textContent);
  for (const word of view.rowWords()) assert.ok(STATUS_WORDS.includes(word), `unknown status word: ${word}`);
});

test('a workspace without the page: nothing of the arbitration page reads the screening pages', async () => {
  const view = await openPage();
  const source = view.mounted[0].source;
  assert.equal(typeof source.query, 'undefined', 'the page has no server list to ask');
  assert.equal(source.token(), null, 'the page needs no token for its list');
  /* Since the position memory joined, the page remembers per user + task and stage. */
  assert.equal(source.scope(),
    'rf.conflict-view.v1:' + JSON.stringify([7, '裁决员', 'task-9', 'stage1']),
    'the list settings are remembered per user, task and stage');
  /* The fifth word (made effective by someone else while the page was open) came with
     the peer suite; the narrowing still holds the own four views. */
  assert.deepEqual({...source.statusLabels}, {pending: '待裁决', include: '已裁决·纳入',
    exclude: '已裁决·排除', finalized: '已生效', decided: '已裁决', draft:'desk.draft', peer: '其他裁决员已确认生效'});
  assert.deepEqual([...source.statusOptions], ['all', 'pending', 'draft', 'decided'],
    'the status narrowing holds the own four views');
  assert.equal(source.ranked(), false, 'the conflicts keep their import order (judge first, show later)');
});
