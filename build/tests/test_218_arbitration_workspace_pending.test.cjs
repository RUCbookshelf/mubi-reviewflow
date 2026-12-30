'use strict';
/*
 * The "not yet in effect" count of the conflict adjudication page opens into a
 * panel. The server names, by reason code and reference key, the archived
 * adjudications of the arbitrator that have not taken effect in the team
 * workflow; the page names the reasons, groups the references by reason and
 * says what to do about each group: a reference whose screening votes changed
 * goes back to the queue when the arbitrator asks for it, the other groups
 * carry one sentence of who does what. A count of zero opens nothing and
 * leaves nothing behind. The panel shows the arbitrator's own data only.
 *
 * The page scripts run on a small fake page the way the list, filter, save and
 * card suites drive it: reading_filters.js and the workspace part of
 * reading_workspace.js come from the files, arbitration_pending.js is the real
 * panel file, arbitration_reader.js is driven the way the page drives it, and
 * the session requests are answered from memory.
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
const panelFile = read('arbitration_pending.js');
const reader = read('arbitration_reader.js');
const vocabulary = read('interface_locale.js');
const arabicSource = read('arabic_locale.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 8; i += 1) await settle(); };

/* What only the two screeners could ever have said. */
const SCREENER_A = '筛选员密名甲';
const SCREENER_B = '筛选员密名乙';
const SCREENER_REASON = '只有筛选员看得见的理由';
const SCREENER_TAG = '只有筛选员甲打过的标签';
const MY_REASON = '只属于我的理由';
const PENDING_SENTENCE = count => `有 ${count} 条已归档的仲裁尚未在团队流程中生效。`;

const item = (key, title, year, extra = {}) => Object.assign({
  zotero_key: key, title, year, journal: 'BMJ', doi: '', abstract: '', authors: 'Ada',
  item_type: 'Journal Article', status: 'decided', decision: 'include', decided_at: '2026-12-12T10:00:00',
}, extra);
const poison = row => Object.assign(row, {screener_tags: [SCREENER_TAG]});

/* An archived session of a team task: five references are not in effect yet,
   each for its own reason; the sixth took effect. The codes are the ones the
   server gives; the sentences are the page's business. */
const SESSION = () => ({
  stage: 'stage1', status: 'completed', snapshot_id: 7,
  summary: {total: 6, decided: 6, remaining: 0},
  items: [
    poison(item('K1', 'Conflict one', 2020, {decision: 'exclude', reason: MY_REASON})),
    poison(item('K2', 'Conflict two', 2021)),
    poison(item('K3', 'Conflict three', 2022)),
    poison(item('K4', 'Conflict four', 2019)),
    poison(item('K5', 'Conflict five', 2023)),
    poison(item('K6', 'Conflict six', 2018, {finalized: true})),
  ],
  workflow: {
    sealed: ['K6'], error: null, unavailable: 'task_not_registered',
    pending: {K1: 'pending_screening', K2: 'votes_changed', K3: 'unavailable',
      K4: 'pending_screening', K5: 'not_sealed'},
    pending_groups: [
      {reason: 'not_sealed', code: null, keys: ['K5']},
      {reason: 'pending_screening', code: null, keys: ['K1', 'K4']},
      {reason: 'unavailable', code: 'task_not_registered', keys: ['K3']},
      {reason: 'votes_changed', code: null, keys: ['K2']},
    ],
  },
});
/* The same session as an older server gives it: the reason of each reference, no groups. */
const OLD_SESSION = () => {
  const data = SESSION();
  delete data.workflow.pending_groups;
  return data;
};
const NOTHING_WAITING = () => {
  const data = SESSION();
  data.workflow = {sealed: ['K1', 'K2', 'K3', 'K4', 'K5', 'K6'], pending: {}, error: null, unavailable: null,
    pending_groups: []};
  return data;
};
/* What the server answers once the arbitrator goes back to the reference whose
   screening votes changed: that one is back in the queue, waiting — and so is
   the first reference of the list (a conflict that is new since the archive),
   so the page must have asked for the one it meant and not for "the first one
   waiting". */
const REOPENED = () => {
  const data = SESSION();
  const back = row => Object.assign({}, row, {status: 'pending', decision: undefined, decided_at: undefined});
  data.status = 'open';
  data.snapshot_id = null;
  data.summary = {total: 6, decided: 4, remaining: 2};
  data.items[0] = back(data.items[0]);
  data.items[1] = back(data.items[1]);
  data.workflow = {sealed: ['K6'], error: null, unavailable: 'task_not_registered',
    pending: {K3: 'unavailable', K4: 'pending_screening', K5: 'not_sealed'}};
  return data;
};

/* ---------- the sentences of the panel in the dictionaries ---------- */

function dictionaryRow(source) {
  const rows = vocabulary.split('\n').filter(line => line.trim().startsWith(`["${source}",`));
  assert.equal(rows.length, 1, `exactly one dictionary row for: ${source}`);
  return rows[0];
}
function cellsOf(source) {
  return vm.runInNewContext(`[${dictionaryRow(source).trim().replace(/,$/, '')}]`)[0];
}
function arabicDictionary() {
  const window = {RFLang: {register() {}, get: () => 'zh-CN', set() {}}};
  vm.runInNewContext(arabicSource, {window}, {filename: 'arabic_locale.js'});
  return Object.fromEntries(window.RFArabic.entries());
}
/* Runs the real panel file once over a session that holds every group and a
   reference the list does not hold, and returns every sentence it asked the
   dictionary for. */
function sentencesAsked() {
  const data = SESSION();
  data.workflow.pending.K9 = 'votes_changed';
  data.workflow.pending_groups.push({reason: 'votes_changed', code: null, keys: ['K2', 'K9']});
  const asked = [];
  const holder = node('footer');
  const context = {window: {RFServerMessage: (key, params) => `sentence ${params.n}`}, document: {},
    el, T: key => { asked.push(key); return key; }};
  vm.runInNewContext(panelFile, context, {filename: 'arbitration_pending.js'});
  const owner = {};
  /* The way the page draws it: the footer is emptied, the count is drawn; the
     arbitrator opens it, and the page draws again. */
  const draw = () => {
    holder.replaceChildren();
    return context.window.RFArbitrationPending.footer(holder,
      {owner, stage: 'stage1', data, count: 6, redraw: draw, jump() {}});
  };
  assert.equal(draw(), true);
  holder.children[0].listeners.click[0]({type: 'click'});
  assert.ok(under(holder, '#rf-arbitration-pending')[0], 'the panel is open');
  return [...new Set(asked)];
}

test('every sentence of the panel is translated in the ten interface languages and in Arabic', async () => {
  /* The panel moves the focus in a microtask: let it land inside this test. */
  const arabic = arabicDictionary();
  const asked = sentencesAsked();
  await settle();
  assert.deepEqual(asked, [
    '筛选意见已变更，请重新裁决', '请选择相应文献，重新裁决。', '已裁决·纳入', '重新裁决',
    '（该文献已不在当前裁决列表中）',
    '部分筛选员尚未提交意见', '所有筛选员提交该文献的筛选意见后，重新打开本页，裁决将自动生效。', '已裁决·排除',
    '工作流程尚未就绪', '请联系任务负责人检查团队设置。重新打开本页后，系统将自动重试。',
    '本次裁决未能确认生效', '重新打开本页后，系统将自动重试。如问题仍未解决，请联系任务负责人检查团队设置。'],
    'the panel asks the dictionary for its four reasons, what to do about each, its button, the not-listed sentence and the own status words');
  /* The two own status words came with the list of the first slice. */
  const own = source => source.startsWith('已裁决·');
  for (const source of asked) {
    const cells = cellsOf(source);
    assert.equal(cells.length, 10, source);
    assert.equal(cells[0], source, `the dictionary row starts with its Chinese sentence: ${source}`);
    if (!own(source)) assert.equal(new Set(cells).size, 10, `no two languages share one wording: ${source}`);
    assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), source);
    assert.ok(cells.every(cell => cell !== source || cells.indexOf(cell) === 0), `the Chinese sentence is not repeated as a translation: ${source}`);
    assert.ok(typeof arabic[source] === 'string' && arabic[source].trim(), `no Arabic for: ${source}`);
    assert.ok(!/^[\u4e00-\u9fff]+$/.test(arabic[source]), `the Arabic cell is not the Chinese sentence: ${source}`);
  }
  assert.equal(asked.filter(source => !own(source)).length, 10, 'ten new sentences, each checked above');
  assert.equal(cellsOf('筛选意见已变更，请重新裁决')[1], 'The screening votes changed; please adjudicate again');
  assert.equal(cellsOf('重新裁决')[1], 'Adjudicate again');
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
    focus() { if (document) document.activeElement = this; },
    blur() { if (document && document.activeElement === this) document.activeElement = null; },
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

/* ---------- one arbitration page with the workspace and the panel on it ---------- */
let document = null;
async function openPage({data = SESSION(), withPanel = true} = {}) {
  const store = new Map();
  const apiCalls = [];
  const state = {data};
  const answers = url => {
    if (url.includes('/reason-library')) return {entries: []};
    if (url.includes('/screening-arbitrations/session/reveal')) {
      const key = new URLSearchParams(url.split('?')[1]).get('zotero_key');
      return {zotero_key: key, decision: state.data.items.find(row => row.zotero_key === key)?.decision,
        reason: SCREENER_REASON, decided_at: '2026-12-12',
        screeners: [{name: SCREENER_A, decision: 'include', tags: [SCREENER_TAG]}]};
    }
    return state.data;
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
    screenTitle: (row, _score, tooltipId) => el('h3', {class: 'scr-title', title: tooltipId,
      text: row.title, 'data-rf-verbatim': ''}),
    DEC_LABEL: {include: '纳入', exclude: '排除'},
    RFServerMessage: (key, params = {}) => key === 'team.arbitration_seal_pending' ? PENDING_SENTENCE(params.n) : null,
    RFModalActive: () => false,
    AbortController: class { constructor() { this.signal = {}; } abort() {} },
    URL: {revokeObjectURL() {}, createObjectURL: () => 'blob:x'},
    URLSearchParams,
    api: async (url, init = {}) => {
      apiCalls.push({url, method: init.method || 'GET', body: init.body});
      const answer = answers(url);
      return state.hold ? state.hold.then(() => answer) : answer;
    },
    T: (key, ...args) => args.length
      ? key.replace(/\{(\d+)\}/g, (_, index) => String(args[+index] ?? '')) : key,
    $: selector => document.getElementById(selector.slice(1)),
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(filters, page, {filename: 'reading_filters.js'});
  vm.runInContext(workspaceScript, page, {filename: 'reading_workspace.js'});
  if (withPanel) vm.runInContext(panelFile, page, {filename: 'arbitration_pending.js'});
  vm.runInContext(reader, page, {filename: 'arbitration_reader.js'});
  page.window.RFArbitrationReader.sync();
  await flush();
  document.getElementById('arbitrationQueueToggle').dispatchEvent({type:'click'});
  const footer = () => document.getElementById('rf-arbitration-footer');
  const trigger = () => under(body, '#rf-arbitration-pending-toggle')[0] || null;
  const panel = () => under(body, '#rf-arbitration-pending')[0] || null;
  const cardTitle = () => under(body, '#rf-arbitration-card')[0]?.querySelector('.scr-title')?.textContent || '';
  const decideButton = () => under(body, '#rf-arbitration-include')[0] || null;
  const badge = () => document.getElementById('rf-arbitration-position').textContent;
  const listRows = () => under(body, '.rf-reading-record');
  /* The panel as a reader meets it: each group with its sentence, its count,
     what to do and its rows (title, own year and conclusion, and the button
     when there is one). */
  const groups = () => panel().children.map(section => ({
    reason: section.attrs['data-reason'],
    heading: section.children[0].children[0].textContent,
    count: section.children[0].children[1].textContent,
    advice: section.children[1].textContent,
    rows: section.children[2].children.map(row => ({
      title: row.children[0].textContent, verbatim: 'data-rf-verbatim' in row.children[0].attrs,
      meta: row.children.find(child => child.tag === 'small')?.textContent || '',
      button: row.children.filter(child => child.tag === 'button').map(child => child.textContent)[0] || null})),
  }));
  const openPanel = async () => {
    trigger().dispatchEvent({type: 'click'});
    await flush();
    return panel();
  };
  await flush();
  return {page, S, state, apiCalls, body, footer, trigger, panel, groups, openPanel, cardTitle, decideButton,
    badge, listRows};
}
const escapeKey = target => target.dispatchEvent({type: 'keydown', key: 'Escape', defaultPrevented: false,
  preventDefault() { this.defaultPrevented = true; }});

/* ------------------------------------------------------------------ */

test('the count opens into groups by reason: the server gives the codes, the page names them', async () => {
  const view = await openPage();
  assert.equal(view.panel(), null, 'the panel starts closed');
  assert.equal(view.trigger().attrs['aria-expanded'], 'false');
  assert.equal('aria-controls' in view.trigger().attrs, false, 'a closed panel is not pointed at');
  assert.ok(view.trigger().textContent.startsWith(PENDING_SENTENCE(5)),
    'the control keeps the server sentence with the count as its label');
  await view.openPanel();
  assert.equal(view.trigger().attrs['aria-expanded'], 'true');
  assert.equal(view.trigger().attrs['aria-controls'], 'rf-arbitration-pending');
  assert.equal(view.panel().attrs['aria-labelledby'], 'rf-arbitration-pending-toggle', 'the panel is named after its control');
  assert.deepEqual(view.groups(), [
    {reason: 'votes_changed', heading: '筛选意见已变更，请重新裁决', count: '1', advice: '请选择相应文献，重新裁决。',
      rows: [{title: 'Conflict two', verbatim: true, meta: '2021 · 已裁决·纳入', button: '重新裁决'}]},
    {reason: 'pending_screening', heading: '部分筛选员尚未提交意见', count: '2',
      advice: '所有筛选员提交该文献的筛选意见后，重新打开本页，裁决将自动生效。',
      rows: [{title: 'Conflict one', verbatim: true, meta: '2020 · 已裁决·排除', button: null},
        {title: 'Conflict four', verbatim: true, meta: '2019 · 已裁决·纳入', button: null}]},
    {reason: 'unavailable', heading: '工作流程尚未就绪', count: '1',
      advice: '请联系任务负责人检查团队设置。重新打开本页后，系统将自动重试。',
      rows: [{title: 'Conflict three', verbatim: true, meta: '2022 · 已裁决·纳入', button: null}]},
    {reason: 'not_sealed', heading: '本次裁决未能确认生效', count: '1',
      advice: '重新打开本页后，系统将自动重试。如问题仍未解决，请联系任务负责人检查团队设置。',
      rows: [{title: 'Conflict five', verbatim: true, meta: '2023 · 已裁决·纳入', button: null}]},
  ], 'the group the arbitrator acts on comes first; every reference is in one group only, in the order of the list');
  const shown = view.panel().textContent;
  for (const code of ['votes_changed', 'pending_screening', 'unavailable', 'not_sealed', 'task_not_registered']) {
    assert.equal(shown.includes(code), false, `a reason code is never shown: ${code}`);
  }
  assert.equal(view.groups().reduce((sum, group) => sum + group.rows.length, 0), 5,
    'the groups hold the counted references');
});

test('an older server that gives the reason of each reference only is grouped the same way', async () => {
  const view = await openPage({data: OLD_SESSION()});
  await view.openPanel();
  assert.deepEqual(view.groups().map(group => [group.reason, group.count, group.rows.map(row => row.title)]), [
    ['votes_changed', '1', ['Conflict two']], ['pending_screening', '2', ['Conflict one', 'Conflict four']],
    ['unavailable', '1', ['Conflict three']], ['not_sealed', '1', ['Conflict five']]]);
});

test('every code the server may give lands in one of the four groups', () => {
  const module = {window: {}};
  vm.runInNewContext(panelFile, module, {filename: 'arbitration_pending.js'});
  const model = module.window.RFArbitrationPending.model;
  const data = SESSION();
  /* The panel file runs in its own context: its arrays are copied across. */
  const of = pending => JSON.parse(JSON.stringify(
    model({items: data.items, workflow: {pending}}).map(group => [group.reason, group.keys])));
  assert.deepEqual(of({A: 'upstream_pending', B: 'upstream_conflict'}), [['unavailable', ['A', 'B']]],
    'a full-text conflict whose first stage is not settled: the workflow is not ready');
  assert.deepEqual(of({A: 'not_ready', B: 'not_sealed', C: 'something_new'}), [['not_sealed', ['A', 'B', 'C']]],
    'not ready, not sealed and a code this page does not know: it was not confirmed this time');
  assert.deepEqual(model({items: data.items, workflow: {pending: {}, pending_groups: []}}).length, 0,
    'nothing waiting, no group');
  assert.deepEqual(model({items: data.items, workflow: {}}).length, 0, 'no workflow (a personal task), no group');
  assert.deepEqual(model({items: data.items}).length, 0, 'no workflow at all, no group');
  assert.deepEqual(of({}), [], 'an empty answer, no group');
  assert.deepEqual(JSON.parse(JSON.stringify(model({items: data.items,
    workflow: {pending_groups: [{reason: 'votes_changed', keys: ['K2', 'K2']}]}}))),
  [{reason: 'votes_changed', act: true, keys: ['K2']}], 'a reference named twice is listed once');
  assert.deepEqual(of({K5: 'votes_changed', K1: 'votes_changed'}), [['votes_changed', ['K1', 'K5']]],
    'inside a group the references follow the order of the list');
});

test('each reference carries what to do: the one whose votes changed goes back to the queue, the others say who does what', async () => {
  const view = await openPage();
  await view.openPanel();
  assert.equal(view.cardTitle(), 'Conflict one', 'the card starts on the first reference');
  assert.equal(view.panel().querySelectorAll('button').length, 1,
    'only the group the arbitrator acts on holds buttons');
  const before = view.apiCalls.length;
  view.state.data = REOPENED();
  view.panel().querySelectorAll('button')[0].dispatchEvent({type: 'click'});
  await flush();
  assert.deepEqual(view.apiCalls.slice(before).map(call => [call.method, call.url]),
    [['GET', '/api/tasks/task-9/screening-arbitrations/session?stage=stage1&include_personal=true']],
    'going back reopens the session from the server for this stage, nothing else');
  assert.equal(view.cardTitle(), 'Conflict two', 'the card lands on the reference that was asked for, not on the first one waiting');
  assert.ok(view.decideButton(), 'the reference waits again: its decision row is on the card');
  assert.equal(view.badge(), '2 / 6', 'the badge names the row it landed on');
  assert.equal(view.panel(), null, 'the panel closes when the arbitrator leaves for the reference');
  assert.equal(view.trigger().attrs['aria-expanded'], 'false');
  assert.ok(view.trigger().textContent.startsWith(PENDING_SENTENCE(3)), 'the count follows the reopened session');
  await view.openPanel();
  assert.deepEqual(view.groups().map(group => [group.reason, group.rows.map(row => row.title)]), [
    ['pending_screening', ['Conflict four']], ['unavailable', ['Conflict three']],
    ['not_sealed', ['Conflict five']]], 'the reference that went back to the queue is no longer waiting');
  assert.deepEqual(view.groups().map(group => group.advice), [
    '所有筛选员提交该文献的筛选意见后，重新打开本页，裁决将自动生效。', '请联系任务负责人检查团队设置。重新打开本页后，系统将自动重试。',
    '重新打开本页后，系统将自动重试。如问题仍未解决，请联系任务负责人检查团队设置。'],
    'every other group carries one sentence of who does what');
  assert.equal(view.panel().querySelectorAll('button').length, 0, 'no other row is a button');
});

test('a count of zero opens nothing and leaves nothing behind', async () => {
  const view = await openPage({data: NOTHING_WAITING()});
  assert.equal(view.trigger(), null, 'no control without a count');
  assert.equal(view.panel(), null, 'no panel');
  assert.equal(view.footer().textContent.includes('暂未生效'), false, 'the footer holds nothing of the pending sentence');
  assert.ok(view.footer().textContent.includes('仲裁已归档'), 'the rest of the footer is as it was');
  const personal = SESSION();
  delete personal.workflow;
  const alone = await openPage({data: personal});
  assert.equal(alone.trigger(), null, 'a personal task (no workflow in the answer) gets no control');
  assert.equal(alone.footer().textContent.includes('暂未生效'), false);
  const legacy = NOTHING_WAITING();
  delete legacy.workflow.pending_groups;
  const older = await openPage({data: legacy});
  assert.equal(older.trigger(), null, 'an older server with nothing waiting gets no control');
});

test('without the panel file the footer shows the one sentence it showed before', async () => {
  const view = await openPage({withPanel: false});
  assert.equal(view.trigger(), null, 'no control without the panel file');
  assert.equal(view.panel(), null);
  assert.ok(view.footer().textContent.includes(PENDING_SENTENCE(5)), 'the sentence with the count is still there');
  assert.equal(under(view.footer(), 'p.hint').length, 1, 'as one line of hint text, the way it was');
  assert.ok(reader.includes("src = './arbitration_pending.js?v="), 'the page script loads the panel file');
});

test('the control opens and closes from the keyboard and the focus follows', async () => {
  const view = await openPage();
  const first = view.trigger();
  first.focus();
  assert.equal(document.activeElement, first);
  /* The control opens the panel: it is drawn again with the page, and the
     focus moves into the panel — it is not left on a node that is gone. */
  first.dispatchEvent({type: 'click'});
  await flush();
  assert.notEqual(view.trigger(), first, 'the page drew the control again');
  assert.equal(view.panel().attrs.tabindex, '0', 'the panel is one stop on the keyboard');
  assert.equal(document.activeElement, view.panel(), 'the focus moved into the opened panel');
  /* Escape anywhere inside the panel closes it and returns to the control. */
  escapeKey(view.panel());
  await flush();
  assert.equal(view.panel(), null, 'the panel closed');
  assert.equal(view.trigger().attrs['aria-expanded'], 'false');
  assert.equal('aria-controls' in view.trigger().attrs, false);
  assert.equal(document.activeElement, view.trigger(), 'the focus returned to the control');
  /* Escape on a row inside the panel does the same: the key reaches the panel
     from below (the fake page does not bubble, so the panel is addressed). */
  await view.openPanel();
  const row = view.panel().querySelectorAll('.rf-arbitration-pending-row')[1];
  assert.ok(view.panel().contains(row) && row.textContent.length > 0, 'the row is inside the panel');
  escapeKey(view.panel());
  await flush();
  assert.equal(view.panel(), null);
  assert.equal(document.activeElement, view.trigger());
  /* The control closes what it opened, and keeps the focus. */
  await view.openPanel();
  view.trigger().dispatchEvent({type: 'click'});
  await flush();
  assert.equal(view.panel(), null);
  assert.equal(document.activeElement, view.trigger(), 'the control keeps the focus when it closes the panel');
  /* Another key inside the panel is left to the page. */
  await view.openPanel();
  let seen = 0;
  view.panel().addEventListener('keydown', () => { seen += 1; });
  const event = {type: 'keydown', key: 'ArrowDown', defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }};
  view.panel().dispatchEvent(event);
  assert.equal(seen, 1);
  assert.equal(event.defaultPrevented, false, 'the panel does not swallow other keys');
  assert.ok(view.panel(), 'another key does not close the panel');
});

test('while a request of the page is in flight, the way back waits with it and nothing is lost', async () => {
  const view = await openPage();
  await view.openPanel();
  let release = () => {};
  /* Another reference is opened from the list and the server is slow. */
  view.state.hold = new Promise(resolve => { release = resolve; });
  view.listRows()[2].dispatchEvent({type: 'click'});
  await settle();
  const waiting = view.panel().querySelectorAll('button')[0];
  assert.equal(waiting.disabled, true, 'the way back cannot start a second request meanwhile');
  assert.ok(view.panel(), 'the panel stays open while the page is busy');
  release();
  view.state.hold = null;
  await flush();
  assert.equal(view.cardTitle(), 'Conflict three');
  assert.equal(view.panel().querySelectorAll('button')[0].disabled, false, 'the way back is back with the page');
});

test('an open panel belongs to one session of one stage', async () => {
  const view = await openPage();
  await view.openPanel();
  assert.ok(view.panel(), 'open on the first stage');
  /* The page draws itself again while the panel is open (here: another
     reference is opened from the list): the panel stays open. */
  view.listRows()[2].dispatchEvent({type: 'click'});
  await flush();
  assert.equal(view.cardTitle(), 'Conflict three');
  assert.equal(view.trigger().attrs['aria-expanded'], 'true', 'the panel stays open');
  assert.deepEqual(view.groups().map(group => group.reason),
    ['votes_changed', 'pending_screening', 'unavailable', 'not_sealed']);
  const stage = document.getElementById('rf-arbitration-stage');
  stage.value = 'stage2';
  stage.dispatchEvent({type: 'change'});
  await flush();
  assert.equal(view.trigger().attrs['aria-expanded'], 'false', 'the other stage starts closed');
  assert.equal(view.panel(), null);
  await view.openPanel();
  assert.ok(view.panel(), 'open on the second stage');
  /* Leaving the page and coming back is a new session: closed. */
  view.S.page = 'home';
  view.page.window.RFArbitrationReader.sync();
  assert.equal(view.panel(), null, 'leaving the page empties the footer');
  view.S.page = 'arbitration';
  view.page.window.RFArbitrationReader.sync();
  await flush();
  assert.equal(view.trigger().attrs['aria-expanded'], 'false', 'a new session starts closed');
  assert.equal(view.panel(), null);
});

test('the panel shows the arbitrator own data only, and a reference nobody lists says so', async () => {
  const view = await openPage();
  await view.openPanel();
  const text = view.footer().textContent;
  for (const secret of [SCREENER_A, SCREENER_B, SCREENER_REASON, SCREENER_TAG, MY_REASON]) {
    assert.equal(text.includes(secret), false, `the panel shows what is not the arbitrator's to see here: ${secret}`);
  }
  assert.equal(text.includes('2021 · 已裁决·纳入'), true, 'the year and the own conclusion are the arbitrator own');
  const stray = SESSION();
  stray.workflow.pending.K9 = 'votes_changed';
  stray.workflow.pending_groups.push({reason: 'votes_changed', code: null, keys: ['K9']});
  const other = await openPage({data: stray});
  await other.openPanel();
  const changed = other.groups().find(group => group.reason === 'votes_changed');
  assert.deepEqual(changed.rows, [
    {title: 'Conflict two', verbatim: true, meta: '2021 · 已裁决·纳入', button: '重新裁决'},
    {title: '（该文献已不在当前裁决列表中）', verbatim: false, meta: '', button: '重新裁决'}],
    'the reference nobody lists comes last and says so');
});

test('the server sentence of the count stays registered under its key', () => {
  const row = vocabulary.split('\n').find(line => line.includes("aliases: ['team.arbitration_seal_pending']"));
  assert.ok(row, 'the footer sentence stays registered under the key the page asks for');
  assert.ok(row.includes('有 {n} 条已归档的仲裁尚未在团队流程中生效。'));
  assert.equal(typeof arabicDictionary()['有 {n} 条已归档的仲裁尚未在团队流程中生效。重新打开本页后，系统将自动重试。如问题仍未解决，请联系任务负责人检查团队设置。'],
    'string', 'and it has its Arabic sentence');
});

test('the control names the count alone: it asks for the short sentence first and leaves what to do to the panel', () => {
  const holder = node('footer');
  const asked = [];
  const context = {window: {RFServerMessage: (key, params = {}) => {
    asked.push(key);
    return key === 'team.arbitration_seal_pending_count' ? `count ${params.n}`
      : key === 'team.arbitration_seal_pending' ? `long ${params.n}` : null;
  }}, document: {}, el, T: key => key};
  vm.runInNewContext(panelFile, context, {filename: 'arbitration_pending.js'});
  assert.equal(context.window.RFArbitrationPending.footer(holder,
    {owner: {}, stage: 'stage1', data: SESSION(), count: 6, redraw() {}, jump() {}}), true);
  assert.deepEqual(asked, ['team.arbitration_seal_pending_count'], 'the control asks for the count alone');
  assert.equal(under(holder, '#rf-arbitration-pending-toggle')[0].textContent, 'count 6',
    'the control says how many, not what to do about them');
});

test('a dictionary without the count alone still gives the control the long sentence', () => {
  const holder = node('footer');
  const context = {window: {RFServerMessage: key => key === 'team.arbitration_seal_pending' ? 'long 4' : null},
    document: {}, el, T: key => key};
  vm.runInNewContext(panelFile, context, {filename: 'arbitration_pending.js'});
  assert.equal(context.window.RFArbitrationPending.footer(holder,
    {owner: {}, stage: 'stage1', data: SESSION(), count: 4, redraw() {}, jump() {}}), true);
  assert.equal(under(holder, '#rf-arbitration-pending-toggle')[0].textContent, 'long 4');
});

test('the count alone is registered under its key in ten languages and in Arabic, as the first sentence of the long one', () => {
  const cellsOf = alias => {
    const row = vocabulary.split('\n').find(line => line.includes(`aliases: ['${alias}']`));
    assert.ok(row, `${alias} stays registered`);
    return JSON.parse(row.slice(row.indexOf('["'), row.indexOf('"]') + 2));
  };
  const short = cellsOf('team.arbitration_seal_pending_count');
  const long = cellsOf('team.arbitration_seal_pending');
  assert.equal(short.length, 10, 'ten languages');
  short.forEach((cell, index) => {
    assert.ok(cell.includes('{n}'), `language ${index} keeps the count`);
    assert.ok(long[index].startsWith(cell) && long[index].length > cell.length,
      `language ${index}: the count alone is the first sentence of the long one, without the advice`);
  });
  assert.equal(typeof arabicDictionary()['有 {n} 条已归档的仲裁尚未在团队流程中生效。'], 'string',
    'and it has its Arabic sentence');
});
