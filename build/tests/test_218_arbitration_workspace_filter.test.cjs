'use strict';
/*
 * The filters of the conflict adjudication page: the status narrowing holds the
 * arbitrator's own four views (all / to adjudicate / decided) and each option
 * carries its count of the arbitrator's own rows; the quick search narrows by
 * title, DOI, journal and year entirely in the page's memory (no request); the
 * condition groups are worked out from the rows the page already holds — one
 * value per group is enough (OR), all named groups must match (AND), every
 * value is counted, and clearing brings the whole session back. The reasons
 * group speaks the arbitrator's OWN arbitration reasons and never a screener's
 * exclusion reason, and before the arbitrator decides, no screener name,
 * reason or tag is anywhere on the page (judge first, show later).
 *
 * The page scripts run on a small fake page the same way the list suite does:
 * reading_filters.js and the workspace part of reading_workspace.js come from
 * the files, arbitration_reader.js is driven the way the page drives it, and
 * the session request is answered from memory.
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
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

/* What the arbitrator alone has said: the reasons group may only ever show it. */
const MY_REASON = '只属于我的仲裁理由';
/* What only the two screeners could ever have said: the filters must not show
   it, and before a decision the page must not show any of it at all. */
const SCREENER_A = '筛选员密名甲';
const SCREENER_B = '筛选员密名乙';
const SCREENER_REASON_A = '只有筛选员甲写过的排除理由';
const SCREENER_REASON_B = '只有筛选员乙写过的排除理由';
const SCREENER_TAG = '只有筛选员打过的标签';

/* A few words of the shared dictionary, so the labels read like the page's. */
const WORDS = {
  'reading.all': '全部文献', 'reading.pending': '待筛（含跳过）',
  'desk.count': '{0} / {1} 篇',
  'reading.filter_year': '发表年份', 'reading.filter_journal': '刊名 / 出版物',
  'reading.filter_authors': '作者', 'reading.filter_item_type': '文献类型', 'reading.filter_doi': 'DOI',
  'reading.filter_present': '有 DOI', 'reading.filter_missing': '未提供',
  'reading.filter_abstract_state': '摘要',
  'reading.filter_abstract_present': '有摘要', 'reading.filter_abstract_missing': '缺摘要',
  'reading.filter_fulltext_availability': '全文是否可用',
  'reading.filter_fulltext_available': '全文可用', 'reading.filter_fulltext_unavailable': '全文不可用',
  'reading.filter_arbitration_reason': '仲裁理由',
  '无匹配记录': '无匹配记录', '清除条件': '清除条件',
};

/* Five conflicts in the order the session returned them: two still pending,
   one included, one excluded with the arbitrator's own reason, one already in
   effect. `reason` on a row is the arbitrator's own arbitration reason (what
   the reasons group reads); the screener-only fields are poison: the real
   server never sends them before a decision, and nothing of the page may show
   them even if they were there. */
const poison = item => Object.assign(item, {
  screener_reasons: [SCREENER_REASON_A, SCREENER_REASON_B],
  screener_tags: [SCREENER_TAG],
});
const SESSION_ONE = () => ({
  stage: 'stage1', status: 'open', snapshot_id: null,
  summary: {total: 5, decided: 3, remaining: 2},
  screeners: [SCREENER_A, SCREENER_B],
  items: [
    poison({zotero_key: 'K1', title: 'Conflict one', year: 2020, journal: 'The Lancet', doi: '10.1/k1',
      abstract: 'One abstract.', authors: 'Ada; Alan', item_type: 'Journal Article', status: 'pending'}),
    poison({zotero_key: 'K2', title: 'Conflict two', year: 2021, journal: 'BMJ', doi: '',
      abstract: 'Two abstract.', authors: 'Grace', item_type: 'Journal Article', status: 'decided',
      decision: 'include', decided_at: '2026-12-12T10:00:00'}),
    poison({zotero_key: 'K3', title: 'Conflict three', year: 2022, journal: 'JAMA', doi: '10.1/k3',
      abstract: '', authors: 'Marie', item_type: 'Review', status: 'decided',
      decision: 'exclude', reason: MY_REASON, decided_at: '2026-12-12T10:01:00'}),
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
    poison({zotero_key: 'F1', title: 'Full conflict one', year: 2020, journal: 'BMJ', doi: '',
      abstract: '', authors: 'Ada', item_type: 'Journal Article', status: 'pending', fulltext_available: true}),
    poison({zotero_key: 'F2', title: 'Full conflict two', year: 2021, journal: 'JAMA', doi: '10.1/f2',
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
let document = null;
async function openPage({data = SESSION_ONE(), stage2 = SESSION_TWO()} = {}) {
  const store = new Map();
  const apiCalls = [];
  const answers = url => {
    if (url.includes('/reason-library')) return {entries: []};
    if (url.includes('/screening-arbitrations/session/reveal')) {
      const key = new URLSearchParams(url.split('?')[1]).get('zotero_key');
      return {zotero_key: key, decision: 'exclude', reason: MY_REASON, decided_at: '2026-12-12',
        screeners: [{name: SCREENER_A, decision: 'include', reason: SCREENER_REASON_A},
          {name: SCREENER_B, decision: 'exclude', reason: SCREENER_REASON_B}]};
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
    T: (key, ...args) => {
      const template = WORDS[key] ?? key;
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
  const list = () => under(body, 'ol.rf-reading-records')[0];
  const rows = () => list().children.map(row => row.children[0]);
  const rowKeys = () => rows().map(row => row.textContent.replace(/\d{4} · .*$/, ''));
  /* The fake query engine only matches one compound (tag, class, id); the
     pieces of the list are found through their containers. */
  const listPanel = () => under(body, '.rf-reading-list')[0];
  const statusSelect = () => listPanel().querySelector('.rf-reading-filters').children
    .find(child => child.tag === 'select');
  const statusOptions = () => statusSelect().options.map(option => [option.value, option.textContent]);
  const searchInput = () => listPanel().querySelector('.rf-reading-filters').children
    .find(child => child.tag === 'input');
  const resultLine = () => under(body, '.rf-reading-result')[0].textContent;
  const openConditions = async () => {
    const panel = under(body, '.rf-reading-conditions')[0];
    if (panel.hidden) {
      document.getElementById('arbitrationConditionsToggle').dispatchEvent({type: 'click'});
      await flush();
    }
    const byName = {};
    for (const details of panel.children.filter(child => child.tag === 'details')) {
      byName[details.children[0].textContent] = details;
    }
    return byName;
  };
  const optionsOf = details => details.children[2].children
    .filter(child => child.tag === 'label')
    .map(label => ({input: label.children[0], text: label.children[1].textContent,
      count: label.children[2].textContent}));
  const pick = async (details, value, on = true) => {
    const option = optionsOf(details).find(entry => entry.input.dataset.filterValue === value);
    assert.ok(option, `the group holds a ${value} value`);
    option.input.checked = on;
    option.input.dispatchEvent({type: 'change'});
    await flush();
  };
  const clearButton = () => under(body, 'button.rf-reading-clear-filters')[0];
  const wholePageText = () => body.textContent;
  await flush();
  return {page, S, apiCalls, body, list, rows, rowKeys, statusSelect, statusOptions, searchInput,
    resultLine, openConditions, optionsOf, pick, clearButton, wholePageText};
}

/* ------------------------------------------------------------------ */

test('the status narrowing holds the own four views, each counted on the own rows', async () => {
  const view = await openPage();
  assert.deepEqual(view.statusOptions().map(([value]) => value), ['all', 'pending', 'draft', 'decided']);
  assert.deepEqual(view.statusOptions().map(([, text]) => text),
    ['全部文献 · 5', '待裁决 · 2', 'desk.draft · 0', '已裁决 · 3'],
    'the counts are the arbitrator own rows: the decided option counts include, exclude and in-effect rows');
});

test('narrowing to a status moves the list, and the counts follow the own rows only', async () => {
  const view = await openPage();
  view.statusSelect().value = 'decided';
  view.statusSelect().dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.rows().length, 3, 'the decided rows stay, the waiting ones step out');
  assert.ok(view.rows().every(row => /已裁决/.test(row.textContent) || /已生效/.test(row.textContent)));
  view.statusSelect().value = 'pending';
  view.statusSelect().dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.rows().length, 2, 'only the rows still waiting stay listed');
  view.statusSelect().value = 'all';
  view.statusSelect().dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.rows().length, 5, 'all brings the whole session back');
});

test('the quick search finds by title, DOI, journal and year, in the page memory, without a request', async () => {
  const view = await openPage();
  const before = view.apiCalls.length;
  const searches = [['10.1/k1', 1], ['Conflict three', 1], ['The Lancet', 1], ['2021', 1], ['这只记录不存在', 0]];
  for (const [term, expected] of searches) {
    view.searchInput().value = term;
    view.searchInput().dispatchEvent({type: 'input'});
    await flush();
    await pause(320); /* the search debounces; the list itself narrows at once */
    assert.equal(view.rows().length, expected, `searching "${term}" leaves ${expected} row(s)`);
  }
  assert.equal(view.apiCalls.length, before, 'the search never asked the server');
});

test('the condition groups: any value within a group, all groups together, every value counted', async () => {
  const view = await openPage();
  const groups = await view.openConditions();
  const years = groups['发表年份'];
  assert.deepEqual(view.optionsOf(groups['摘要']).map(option => [option.text, option.count]),
    [['有摘要', '4'], ['缺摘要', '1']], 'the abstract group counts its values on the rows the session gave');
  assert.deepEqual(view.optionsOf(groups['DOI']).map(option => [option.text, option.count]),
    [['未提供', '3'], ['有 DOI', '2']]);
  assert.deepEqual(view.optionsOf(groups['仲裁理由']).map(option => [option.text, option.count]),
    [[MY_REASON, '1']]);
  /* Within one group any value is enough: 2020 or 2021. */
  await view.pick(years, '2020');
  await view.pick(years, '2021');
  assert.equal(view.rows().length, 2, 'one hit of the group is enough');
  assert.match(view.resultLine(), /2 \/ 5/);
  /* Across groups every named group must match: 2020 or 2021, and BMJ. */
  await view.pick(groups['刊名 / 出版物'], 'bmj');
  assert.equal(view.rows().length, 1, 'the rows must satisfy every group at once');
  assert.deepEqual(view.rowKeys(), ['Conflict two'], 'the surviving row meets both groups');
  /* The status options recount on the narrowed scope. */
  assert.deepEqual(view.statusOptions().map(([, text]) => text),
    ['全部文献 · 1', '待裁决 · 0', 'desk.draft · 0', '已裁决 · 1']);
  /* Clearing brings everything back. */
  view.clearButton().dispatchEvent({type: 'click'});
  await flush();
  assert.equal(view.rows().length, 5, 'clearing returns the whole session');
  assert.equal(view.statusSelect().value, 'all', 'the status returns to all');
  assert.equal(view.searchInput().value, '', 'the quick search is emptied too');
});

test('the reasons group speaks the own arbitration reasons, never a screener exclusion reason', async () => {
  const view = await openPage();
  const groups = await view.openConditions();
  const reasons = view.optionsOf(groups['仲裁理由']).map(option => option.text);
  assert.deepEqual(reasons, [MY_REASON], 'the group holds the arbitrator own reason');
  for (const secret of [SCREENER_REASON_A, SCREENER_REASON_B, SCREENER_TAG]) {
    assert.ok(!reasons.some(text => text.includes(secret)), `the group leaks screener content: ${secret}`);
    assert.ok(!view.wholePageText().includes(secret), `the page leaks screener content: ${secret}`);
  }
  await view.pick(groups['仲裁理由'], MY_REASON.toLowerCase());
  assert.deepEqual(view.rowKeys(), ['Conflict three'], 'picking the own reason keeps its row');
  /* Before any conclusion the page nowhere carries the two screeners' names. */
  for (const name of [SCREENER_A, SCREENER_B]) {
    assert.ok(!view.wholePageText().includes(name), `the page leaks a screener name: ${name}`);
  }
});

test('the full-text stage counts the availability group; the first stage has no use for it', async () => {
  const view = await openPage();
  const groups = await view.openConditions();
  assert.equal(groups['全文是否可用'].hidden, true, 'the first stage carries no availability, so the group stays out of sight');
  assert.equal(groups['摘要'].hidden, false, 'the groups the rows do carry stay visible');
  const stage = view.body.querySelector('#rf-arbitration-stage');
  stage.value = 'stage2';
  stage.dispatchEvent({type: 'change'});
  await flush();
  const stage2Groups = await view.openConditions();
  assert.equal(stage2Groups['全文是否可用'].hidden, false, 'the full-text stage shows the availability group');
  assert.deepEqual(stage2Groups['全文是否可用'].children[2].children.filter(child => child.tag === 'label')
    .map(label => [label.children[1].textContent, label.children[2].textContent]),
    [['全文可用', '1'], ['全文不可用', '1']]);
  const unavailable = stage2Groups['全文是否可用'].children[2].children.filter(child => child.tag === 'label')
    .find(label => label.children[1].textContent === '全文不可用');
  unavailable.children[0].checked = true;
  unavailable.children[0].dispatchEvent({type: 'change'});
  await flush();
  assert.deepEqual(view.rowKeys(), ['Full conflict two'], 'the row without a full text is the one that stays');
});

test('leaving the page with a session loaded clears the list and throws nothing', async () => {
  const view = await openPage();
  assert.equal(view.rows().length, 5, 'the list follows the session while the page is shown');
  /* Another page is shown now: the reader lets go of its session first and then
     tells the list to follow — there is no current item to look up any more. */
  view.S.page = 'home';
  assert.doesNotThrow(() => view.page.window.RFArbitrationReader.sync());
  await flush();
  const list = view.list();
  assert.equal(list ? list.children.length : 0, 0, 'no row is left once the page has been left');
});
