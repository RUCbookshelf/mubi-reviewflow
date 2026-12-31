'use strict';
/*
 * The article tags on the conflict adjudication page (the third page that has them).
 *
 * The page scripts run together on a small fake page, the way they run on the real one:
 * reading_filters.js, the workspace part of reading_workspace.js, arbitration_reader.js and
 * article_tags.js come from the files; the session, the reveal and the tags are answered from
 * memory and every request is written down. The list of this page is not filtered by the server:
 * its rows are all in the page's memory, so their tags are read at once and the tag groups of the
 * filter panel are counted on them.
 *
 * What is held onto throughout (judge first, show later): before the arbitrator concludes on a
 * report, the page asks for no reveal and shows no tag of either screener — not on a row, not in
 * the filter panel, not through the quick search; the tags of the rows are the arbitrator's own.
 * What the page looks like is the business of test_218_article_tags_browser_arbitration.cjs.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const read = name => fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const filters = read('reading_filters.js');
const workspaceFile = read('reading_workspace.js');
const reader = read('arbitration_reader.js');
const tags = read('article_tags.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 12; i += 1) await settle(); };
/* What the page scripts build comes from another realm: compare it as plain data. */
const plain = value => JSON.parse(JSON.stringify(value));
const same = (actual, expected, message) => assert.deepEqual(plain(actual), plain(expected), message);
/* Every test ends in time or is red: one that never settles is marked failed, it does not hold the suite. */
const test = (name, run) => suite(name, {timeout: 5000}, run);

/* What only the two screeners could ever have tagged. None of it may be on the page before the
   arbitrator concludes on a report; the rows, the filter panel and the quick search never show it. */
const A = '筛选员密名甲', B = '筛选员密名乙';
const ONLY_A = '只有筛选员甲打的标签', ONLY_B = '只有筛选员乙打的标签', SHARED = '两位筛选员都打的标签';
/* What only the arbitrator tagged. */
const MINE = '重点', MINE_TOO = '背景';
const MY_REASON = '只属于我的仲裁理由';
const SERVER_SAYS = '服务器拒绝了这一次。';

const GROUPS = () => [
  {group_id: 'G1', name: '研究设计', selection: 'single', export_name: 'design', position: 0, active: true,
    tags: [{tag_id: 'onlya', name: ONLY_A, position: 0, active: true},
      {tag_id: 'onlyb', name: ONLY_B, position: 1, active: true}]},
  {group_id: 'G2', name: '用途', selection: 'multiple', export_name: 'use', position: 1, active: true,
    tags: [{tag_id: 'key', name: MINE, position: 0, active: true},
      {tag_id: 'background', name: MINE_TOO, position: 1, active: true},
      {tag_id: 'shared', name: SHARED, position: 2, active: true},
      {tag_id: 'old', name: '旧标签', position: 3, active: false}]},
];
const tagOf = id => {
  const group = GROUPS().find(one => one.tags.some(tag => tag.tag_id === id));
  const tag = group.tags.find(one => one.tag_id === id);
  return {tag_id: id, group_id: group.group_id, group_name: group.name, name: tag.name, active: tag.active, group_active: true};
};
/* Five conflicts: two waiting, one decided by the arbitrator, one in effect (decided by the
   arbitrator, final), one decided. The tags of the two screeners are nowhere in this answer. */
const SESSION = () => ({
  stage: 'stage1', status: 'open', snapshot_id: null,
  summary: {total: 5, decided: 3, remaining: 2}, screeners: [A, B],
  items: [
    {zotero_key: 'K1', title: 'Conflict one', year: 2020, journal: 'The Lancet', abstract: 'One abstract.',
      authors: 'Ada; Alan', item_type: 'Journal Article', status: 'pending'},
    {zotero_key: 'K2', title: 'Conflict two', year: 2021, journal: 'BMJ', abstract: 'Two abstract.',
      authors: 'Grace', item_type: 'Journal Article', status: 'pending'},
    {zotero_key: 'K3', title: 'Conflict three', year: 2022, journal: 'JAMA', abstract: '',
      authors: 'Marie', item_type: 'Review', status: 'decided', decision: 'include', decided_at: '2026-12-12T10:00:00'},
    {zotero_key: 'K4', title: 'Conflict four', year: 2019, journal: 'BMJ', abstract: 'Four abstract.',
      authors: 'Ada', item_type: 'Journal Article', status: 'decided', decision: 'exclude', reason: MY_REASON,
      decided_at: '2026-12-12T10:01:00', finalized: true},
    {zotero_key: 'K5', title: 'Conflict five', year: 2023, journal: 'JAMA', abstract: 'Five abstract.',
      authors: 'Alan', item_type: 'Note', status: 'decided', decision: 'include', decided_at: '2026-12-12T10:02:00'},
  ],
});
/* The tags of the arbitrator: on the second conflict and on the one in effect. */
const MINE_ON = {K2: ['key', 'background'], K4: ['key']};
/* What each screener tagged, per conflict: only ever in a reveal. */
const THEIRS = {
  K1: {[A]: ['onlya', 'shared'], [B]: ['onlyb']},
  K3: {[A]: ['onlya'], [B]: []},
  K5: {[A]: [], [B]: []},
};

/* ---------- the fake page ---------- */
const BOOLEAN = ['hidden', 'disabled', 'inert', 'checked'];
const REFLECTED = ['id', 'value', 'title', 'type', 'name', 'tabindex'];
/* Where a node sits among the others (its parent and its neighbours) is kept out of the properties
   a printer lists, see the end of node(): a failed assertion prints its two sides as they are, and
   with more than the children as the way on, the message grows into all the memory of the machine
   instead of turning the test red (test_218_article_tags_page.test.cjs). */
function node(tag) {
  const item = {
    tag, children: [], attrs: {}, dataset: {}, listeners: {}, style: {removeProperty() {}, setProperty() {}},
    id: '', value: '', title: '', hidden: false, disabled: false, checked: false, inert: false,
    scrollTop: 0, scrollHeight: 1000, _text: '',
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    get options() { return this.children.filter(child => child.tag === 'option'); },
    get className() { return [...this.classList.names].join(' '); },
    set className(value) { this.classList.names = new Set(String(value).split(/\s+/).filter(Boolean)); },
    classList: {names: new Set(),
      toggle(name, on) { if (on === undefined) on = !this.names.has(name); if (on) this.names.add(name); else this.names.delete(name); return on; },
      add(...names) { for (const name of names) this.names.add(name); },
      remove(...names) { for (const name of names) this.names.delete(name); },
      contains(name) { return this.names.has(name); }},
    get isConnected() { let at = this; while (at) { if (at === document.body) return true; at = at.parentElement; } return false; },
    /* Rows lie 28 pixels apart, as on the page. */
    get offsetTop() { const at = this.parentElement; return at ? at.children.indexOf(this) * 28 : 0; },
    open: false, showModal() { this.open = true; }, close() { this.open = false; this.dispatchEvent({type: 'close'}); },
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
      else if (name.startsWith('data-')) {
        this.dataset[name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = String(value);
      }
    },
    removeAttribute(name) { delete this.attrs[name]; },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    add(added, at) {
      const flat = added.flat(Infinity).filter(child => child !== null && child !== undefined).map(child => typeof child === 'string' ? Object.assign(node('#text'), {textContent: child}) : child);
      for (const child of flat) {
        if (child.parentElement) child.parentElement.children.splice(child.parentElement.children.indexOf(child), 1);
        child.parentElement = this;
      }
      /* Where is asked for after the children are taken out of their old place. */
      this.children.splice(typeof at === 'function' ? at() : at, 0, ...flat);
    },
    append(...added) { this.add(added, () => this.children.length); },
    prepend(...added) { this.add(added, () => 0); },
    before(...added) { const at = this.parentElement; if (at) at.add(added, () => at.children.indexOf(this)); },
    after(...added) { const at = this.parentElement; if (at) at.add(added, () => at.children.indexOf(this) + 1); },
    replaceChildren(...added) {
      for (const child of this.children) child.parentElement = null;
      this.children = []; this._text = ''; this.append(...added);
    },
    contains(other) { return !!other && (other === this || this.children.some(child => child.contains(other))); },
    closest(selector) {
      for (let at = this; at; at = at.parentElement) if (selector.split(',').some(part => compound(at, part))) return at;
      return null;
    },
    getBoundingClientRect() { return {top: 0, bottom: 0, left: 0, right: 0, width: 100, height: 100}; },
    focus() { document.activeElement = this; },
    blur() { if (document.activeElement === this) document.activeElement = null; },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    removeEventListener() {},
    /* An event that bubbles goes up to the body and then to the handlers of the document, unless it was stopped. */
    dispatchEvent(event) {
      /* Where the key or the click started; the node it is at now. */
      event.target ||= this;
      event.currentTarget = this;
      event.stopPropagation ||= () => { event.stopped = true; };
      event.preventDefault ||= () => {};
      for (const handler of this.listeners[event.type] || []) handler(event);
      if (!event.bubbles || event.stopped) return true;
      if (this.parentElement) this.parentElement.dispatchEvent(event);
      else if (this === document.body) for (const handler of document.handlers[event.type] || []) handler(event);
      return true;
    },
    querySelector(selector) { return under(this, selector)[0] || null; },
    querySelectorAll(selector) { return under(this, selector); },
  };
  Object.defineProperties(item, {
    parentElement: {value: null, writable: true},
    nextElementSibling: {get() { const at = this.parentElement; return at ? at.children[at.children.indexOf(this) + 1] || null : null; }},
    lastElementChild: {get() { return this.children[this.children.length - 1] || null; }},
  });
  return item;
}
/* One compound: tag, .class, #id, [attr] and [attr="value"]; ":scope" is the root of the search. */
function compound(element, part, scope) {
  if (part === ':scope') return element === scope;
  const pieces = part.match(/^[a-z][0-9a-z]*|\.[\w-]+|#[\w-]+|\[[^\]]+\]/g) || [];
  return pieces.length > 0 && pieces.every(piece => {
    if (piece[0] === '.') return element.classList.contains(piece.slice(1));
    if (piece[0] === '#') return element.id === piece.slice(1);
    if (piece[0] === '[') {
      const [name, value] = piece.slice(1, -1).split('=');
      return value === undefined ? name in element.attrs : element.attrs[name] === value.replace(/"/g, '');
    }
    return element.tag === piece;
  });
}
/* Compounds joined by a space (somewhere inside) or by " > " (a direct child). */
function matches(element, selector, scope) {
  const tokens = selector.trim().split(/\s+/);
  if (!compound(element, tokens.pop(), scope)) return false;
  let at = element;
  while (tokens.length) {
    const token = tokens.pop();
    const child = token === '>' ? tokens.pop() : token;
    at = at.parentElement;
    if (child !== token) { if (!at || !compound(at, child, scope)) return false; }
    else { while (at && !compound(at, child, scope)) at = at.parentElement; if (!at) return false; }
  }
  return true;
}
function under(rootNode, selector) {
  const found = [];
  const visit = current => {
    for (const child of current.children) {
      if (selector.split(',').some(part => matches(child, part, rootNode))) found.push(child);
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
  if (tag === 'select' && !item.value) item.value = item.options[0]?.value || '';
  return item;
}

/* The workspace as the page loads it, short of the part that mounts the two screening pages. */
const SCREENING_PAGES = '/* ---- The screening pages';
assert.ok(workspaceFile.includes(SCREENING_PAGES), 'reading_workspace.js lost the marker of the screening pages');
const workspaceScript = workspaceFile.slice(0, workspaceFile.indexOf(SCREENING_PAGES)) + '\n})();\n';

/* A few words of the shared dictionary, so the labels read like the page's. */
const WORDS = {
  'reading.all': '全部文献', 'reading.pending': '待筛（含跳过）', 'desk.count': '{0} / {1} 篇',
  '标签': '标签', '已停用': '已停用', '未添加标签': '未添加标签', '纳入': '纳入', '排除': '排除',
  'workspace.report_filtered': '当前阅读的文献不在筛选结果中', '无匹配记录': '无匹配记录',
};

/* ---------- one arbitration page with the workspace and the tags on it ---------- */
let document = null;
async function openPage({switch: on = true, groups = GROUPS(), data = SESSION(), mine = {...MINE_ON}, refusePut = null} = {}) {
  const calls = [];
  const marks = JSON.parse(JSON.stringify(mine));
  const describeAll = ids => ids.map(tagOf);
  /* What the server answers for the tags of the two screeners: only ever inside a reveal. */
  const revealOf = item => ({zotero_key: item.zotero_key, decision: item.decision, reason: item.reason || '',
    decided_at: item.decided_at, screeners: [A, B].map(name => ({name, decision: name === A ? 'include' : 'exclude',
      reason: name === B ? '筛选员的排除理由' : '', ...(THEIRS[item.zotero_key] ? {tags: describeAll(THEIRS[item.zotero_key][name])} : {tags: []})}))});
  const answers = (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    const [route, query = ''] = url.split('?');
    if (route.endsWith('/reason-library')) return {entries: []};
    if (route.endsWith('/article-tags/definitions')) return JSON.parse(JSON.stringify({available: true, can_manage: true, groups}));
    if (route.endsWith('/article-tags/marks/keyed')) {
      return {available: true, marks: Object.fromEntries(init.body.zotero_keys.filter(key => key in marks)
        .map(key => [key, describeAll(marks[key])]))};
    }
    const key = route.split('/article-tags/marks/')[1];
    if (key) {
      if (method === 'GET') return {available: true, article_key: key, tags: describeAll(marks[key] || [])};
      if (refusePut) throw Object.assign(new Error(refusePut.message), {errorCode: refusePut.errorCode});
      const before = [...(marks[key] || [])];
      marks[key] = before.filter(id => !(init.body.remove || []).includes(id));
      for (const id of init.body.add || []) if (!marks[key].includes(id)) marks[key].push(id);
      return {available: true, article_key: key, stage: init.body.stage, saved: true, before: {tag_ids: before},
        after: {tag_ids: [...marks[key]]}, undo: {stage: init.body.stage, add: init.body.remove || [], remove: init.body.add || []}};
    }
    if (route.endsWith('/screening-arbitrations/session')) return JSON.parse(JSON.stringify(data));
    if (route.endsWith('/screening-arbitrations/session/reveal')) {
      const wanted = new URLSearchParams(query).get('zotero_key');
      return revealOf(data.items.find(item => item.zotero_key === wanted) || {});
    }
    if (route.endsWith('/screening-arbitrations/session/item')) {
      const item = data.items.find(one => one.zotero_key === init.body.zotero_key);
      Object.assign(item, {status: 'decided', decision: init.body.decision, reason: init.body.reason || '',
        decided_at: '2026-12-14T05:00:00'});
      data.summary = {...data.summary, decided: data.summary.decided + 1, remaining: data.summary.remaining - 1};
      return JSON.parse(JSON.stringify({item, summary: data.summary, workflow: {pending: {}, sealed: []}, reveal: revealOf(item)}));
    }
    if (route.endsWith('/screening-arbitrations/session/finish')) {
      data.status = 'completed';
      data.snapshot_id = 7;
      for (const item of data.items) if (item.status === 'decided') item.finalized = true;
      return JSON.parse(JSON.stringify(data));
    }
    throw new Error('the fake server does not know ' + method + ' ' + url);
  };
  const store = new Map();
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
    createElement: node, createElementNS: (_, tag) => node(tag), createTextNode: text => Object.assign(node('#text'), {textContent: text}),
    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    handlers: {},
    addEventListener(type, handler) { (this.handlers[type] ||= []).push(handler); },
  };
  /* A key pressed on a box of the tag block reaches the page as the page itself hands it on. */
  class Relay {
    constructor(type, init) { this.type = type; Object.assign(this, init); }
  }
  const page = {
    console, document, el, setTimeout, clearTimeout, Promise, JSON, Map, Set, WeakMap, Error, URLSearchParams,
    KeyboardEvent: Relay,
    /* A narrow page shows fewer groups of the block; nothing else of the page asks the width. */
    matchMedia: query => ({matches: query.includes('min-width'), addEventListener() {}}),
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
    api: async (url, init = {}) => {
      if (url.endsWith('/session/personal')) {
        return {version:init.body.version + 1};
      }
      /* readOnly is written down only where it was set. */
      calls.push({url, method: (init.method || 'GET').toUpperCase(), body: init.body ? JSON.parse(JSON.stringify(init.body)) : undefined,
        ...(init.readOnly === true ? {readOnly: true} : {})});
      return answers(url, init);
    },
    /* Words come back as their key: what a sentence is, is plain to see. */
    T: (key, ...args) => {
      const template = WORDS[key] ?? key;
      return args.length ? template.replace(/\{(\d+)\}/g, (_, index) => args[+index] ?? '') : template;
    },
    $: selector => document.getElementById(selector.slice(1)),
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(filters, page, {filename: 'reading_filters.js'});
  vm.runInContext(workspaceScript, page, {filename: 'reading_workspace.js'});
  vm.runInContext(reader, page, {filename: 'arbitration_reader.js'});
  vm.runInContext(tags, page, {filename: 'article_tags.js'});
  page.RFArticleTags.setSwitch(on);
  page.RFArbitrationReader.sync();
  await flush();
  document.getElementById('arbitrationQueueToggle').dispatchEvent({type:'click'});
  await flush();
  const list = () => under(body, 'ol.rf-reading-records')[0];
  const rows = () => list().children.map(row => row.children[0]);
  const rowKeys = () => rows().map(row => row.textContent.replace(/\d{4} · .*$/, ''));
  const rowTags = title => {
    const row = rows().find(one => one.textContent.startsWith(title));
    return row?.querySelector('.rf-reading-record-tags')?.querySelectorAll('.rf-tag').map(tag => tag.textContent) || [];
  };
  const card = () => document.getElementById('rf-arbitration-card');
  const block = () => card()?.querySelector('.rf-tags') || null;
  const boxIn = name => [...(block()?.querySelectorAll('.rf-tags-option') || [])]
    .find(option => option.querySelector('span').textContent === name)?.querySelector('input') || null;
  const picked = () => {
    const line = card()?.querySelector('.rf-tags-picked');
    return !line || line.hidden ? null : line.querySelectorAll('.chip').map(chip => chip.textContent);
  };
  /* The parts of the card that are on show (a hidden node is left out). */
  const shape = () => card().children.filter(child => !child.hidden)
    .map(child => child.tag + '.' + child.className.split(' ')[0]);
  const openConditions = async () => {
    const panel = under(body, '.rf-reading-conditions')[0];
    if (panel.hidden) {
      document.getElementById('arbitrationConditionsToggle').dispatchEvent({type: 'click'});
      await flush();
    }
    const byName = {};
    for (const details of panel.children.filter(child => child.tag === 'details')) byName[details.children[0].textContent] = details;
    return byName;
  };
  const optionsOf = details => details.children[2].children.filter(child => child.tag === 'label')
    .map(label => ({input: label.children[0], text: label.children[1].textContent, count: label.children[2].textContent}));
  const pick = async (details, value, on = true) => {
    const option = optionsOf(details).find(entry => entry.input.dataset.filterValue === value);
    assert.ok(option, `the group holds a ${value} value`);
    option.input.checked = on;
    option.input.dispatchEvent({type: 'change'});
    await flush();
  };
  const searchInput = () => under(body, '.rf-reading-list')[0].querySelector('.rf-reading-filters').children
    .find(child => child.tag === 'input');
  const notice = () => under(body, '.rf-reading-feedback')[0].textContent;
  const wholePageText = () => body.textContent;
  const openRow = async title => {
    await rows().find(one => one.textContent.startsWith(title)).dispatchEvent({type: 'click'});
    await flush();
  };
  const tick = async (box, checked) => { box.checked = checked; box.dispatchEvent({type: 'change'}); await flush(); };
  const tagCalls = () => calls.filter(call => call.url.includes('/article-tags/')).map(call =>
    call.method + ' ' + call.url.split('/article-tags/')[1] + (call.readOnly ? ' (readOnly)' : ''));
  const revealCalls = () => calls.filter(call => call.url.includes('/session/reveal')).length;
  const puts = () => calls.filter(call => call.method === 'PUT');
  const decideButton = () => document.getElementById('rf-arbitration-include');
  /* A key pressed on a node of the page, the way the browser hands it on: bubbling. */
  const press = async (target, key) => {
    target.dispatchEvent({type: 'keydown', key, code: 'Digit' + key, bubbles: true, cancelable: true});
    await flush();
  };
  /* Wait until the tags of every row are read and the list is drawn with them. */
  await (async () => { for (let round = 0; round < 40 && !calls.some(call => call.url.endsWith('/marks/keyed')); round += 1) await settle(); })();
  await flush();
  return {page, S, calls, data, groups, body, rows, rowKeys, rowTags, card, block, boxIn, picked, shape, openConditions, optionsOf, pick,
    searchInput, notice, wholePageText, openRow, tick, tagCalls, revealCalls, puts, decideButton, press,
    title: () => card()?.querySelector('.scr-title-text')?.textContent || card()?.querySelector('.scr-title')?.textContent || ''};
}
const CARD_ORDER = ['h3', 'div', 'p', 'button', 'section', 'div'];

/* ---------- the tag block on the card ---------- */

test('the tag block sits on the arbitration card under the abstract, before the note row; the line under the title names the arbitrator tags', async () => {
  const view = await openPage();
  /* The first conflict waiting is the report on show. */
  assert.equal(view.title(), 'Conflict one');
  assert.ok(view.block(), 'the card has the block');
  assert.ok(document.querySelector('.arb-judge .rf-tags'), 'tags are in the decision column');
  assert.ok(document.querySelector('.arb-paper .absbox'), 'the abstract stays in the reading column');
  same(view.block().querySelectorAll('.rf-tags-group-name').map(name => name.textContent), ['研究设计', '用途'],
    'the block is the one of the screening pages: every group in use');
  assert.equal(view.block().querySelectorAll('.rf-tags-group')[0].querySelector('input').type, 'checkbox', 'legacy groups allow independent selections');
  assert.equal(view.block().querySelector('.rf-tags-manage').hidden, false, 'the way to the page that manages the groups is in the block');
  assert.equal(view.picked(), null, 'the arbitrator tagged nothing on this report: no line under the title');
  /* The next conflict carries two tags of the arbitrator. */
  await view.openRow('Conflict two');
  assert.equal(view.title(), 'Conflict two');
  assert.ok(document.querySelector('.arb-paper .rf-tags-picked'), 'the reading column carries the selected tags');
  same(view.picked(), [MINE, MINE_TOO], 'the line under the title names the tags of the arbitrator');
  same(view.block().querySelectorAll('input').filter(input => input.checked).map(input => input.parentElement.textContent),
    [MINE, MINE_TOO], 'and they are ticked in the block');
  await view.card().querySelector('.rf-tags-picked .chip').dispatchEvent({type: 'click'});
  assert.equal(under(view.body, '.rf-reading-conditions')[0].hidden, false, 'a picked tag opens the filter panel of this page');
  assert.equal(under(view.body, '#rf-reading-conditions-arbitration > .rf-reading-tag-manage')[0].hidden, false,
    'the way to the page that manages the groups is at the end of the filter panel too');
  same(view.tagCalls().filter(call => call.startsWith('GET marks/')), ['GET marks/K1', 'GET marks/K2'],
    'the tags of the report on show are read with the card');
});

test('the switch off, or a task without a group in use: nothing of the tags on the arbitration page, and nothing asked', async () => {
  const off = await openPage({switch: false});
  assert.equal(off.block(), null);
  assert.equal(off.picked(), null);
  same(off.rows().flatMap(row => row.querySelectorAll('.rf-tag').map(tag => tag.textContent)), [], 'no tag on a row');
  const groups = await off.openConditions();
  assert.ok(!Object.keys(groups).some(name => name.startsWith('标签')), 'no tag group in the filter panel');
  same(off.tagCalls(), [], 'not one request of the tags');
  assert.equal(under(off.body, '.rf-reading-tag-manage').length, 0, 'no way to the page that manages the groups');
  const none = await openPage({groups: []});
  assert.equal(none.block(), null, 'a task that never had a group has no block');
  same(none.tagCalls(), ['GET definitions'], 'a task that never had a group asks for the groups only: nothing about the rows, nothing about the report on show');
});

/* ---------- the rows, the filter panel and the search ---------- */

test('the rows carry the arbitrator own tags, read once for the whole list; no tag of a screener is anywhere on the page', async () => {
  const view = await openPage();
  assert.equal(view.rows().length, 5);
  same(view.rowKeys(), ['Conflict one', 'Conflict two', 'Conflict three', 'Conflict four', 'Conflict five']);
  same(view.rowTags('Conflict one'), [], 'a report only the screeners tagged shows no tag');
  same(view.rowTags('Conflict two'), [MINE, MINE_TOO], 'the tags on a row are the arbitrator own');
  same(view.rowTags('Conflict four'), [MINE]);
  same(view.tagCalls(), ['GET definitions', 'POST marks/keyed (readOnly)', 'GET marks/K1'],
    'the groups, the tags of every row in one read that is marked readOnly, and the tags of the report on show');
  same(plain(view.calls.find(call => call.url.endsWith('/marks/keyed')).body),
    {zotero_keys: ['K1', 'K2', 'K3', 'K4', 'K5']}, 'one read names every report of the list');
  /* The names of the tags of the task are on the page (the block and the panel list every tag in
     use); what must not be on it is any mark of a screener: no row carries one. */
  for (const secret of ['筛选员的排除理由']) {
    assert.ok(!view.wholePageText().includes(secret), `the page leaks a screener reason: ${secret}`);
  }
  /* Opening the row of a report the screeners tagged asks nothing about them. */
  await view.openRow('Conflict three');
  same(view.rowTags('Conflict three'), [], 'still no tag of a screener on the row');
  same(view.block().querySelectorAll('input').filter(input => input.checked), [], 'and no box is ticked for them');
});

test('the tag group of the filter panel counts the rows of the list from memory, with the reports that carry none', async () => {
  const view = await openPage();
  const groups = await view.openConditions();
  assert.ok(groups['标签 · 研究设计'], 'one section per group in use');
  same(view.optionsOf(groups['标签 · 用途']).map(option => [option.text, option.count]),
    [[MINE, '2'], [MINE_TOO, '1'], [SHARED, '0'], ['未添加标签', '3']],
    'each tag with the rows of the arbitrator that carry it, then the rows without one of the group');
  same(view.optionsOf(groups['标签 · 研究设计']).map(option => [option.text, option.count]),
    [[ONLY_A, '0'], [ONLY_B, '0'], ['未添加标签', '5']],
    'the names of the task groups are there, each counted 0: the arbitrator tagged none of them');
  /* A tag out of use is not a column. */
  assert.ok(!view.optionsOf(groups['标签 · 用途']).some(option => option.text === '旧标签'));
  const before = view.tagCalls().length;
  /* Within the group "or": the tag, or the reports without one of the group. */
  await view.pick(groups['标签 · 用途'], 'key');
  same(view.rowKeys(), ['Conflict two', 'Conflict four'], 'the two reports the arbitrator tagged');
  await view.pick(groups['标签 · 用途'], 'tag:none');
  same(view.rowKeys(), ['Conflict one', 'Conflict two', 'Conflict three', 'Conflict four', 'Conflict five'],
    'the tag, or no tag of the group: every report is one of the two');
  await view.pick(groups['标签 · 用途'], 'key', false);
  await view.pick(groups['标签 · 用途'], 'tag:none', false);
  await view.pick(groups['标签 · 用途'], 'background');
  same(view.rowKeys(), ['Conflict two']);
  /* From group to group "and": a group the arbitrator tagged nothing of leaves no row. */
  await view.pick(groups['标签 · 研究设计'], 'onlya');
  same(view.rowKeys(), [], 'both groups must match');
  await view.pick(groups['标签 · 研究设计'], 'onlya', false);
  same(view.rowKeys(), ['Conflict two']);
  assert.equal(view.tagCalls().length, before, 'nothing was asked of the server for the counts');
  await view.pick(groups['标签 · 用途'], 'background', false);
  same(view.rowKeys(), ['Conflict one', 'Conflict two', 'Conflict three', 'Conflict four', 'Conflict five']);
  await view.pick(groups['标签 · 用途'], 'key');
  /* Another report is opened: the page hands the rows to the list again. The counts of the tag
     groups are still there (they are counted on the tags of the rows, not worked out from the rows),
     and so is what was picked. */
  await view.openRow('Conflict four');
  const again = await view.openConditions();
  same(view.optionsOf(again['标签 · 用途']).map(option => [option.text, option.count, option.input.checked]),
    [[MINE, '2', true], [MINE_TOO, '1', false], [SHARED, '0', false], ['未添加标签', '3', false]], 'the counts stay');
  assert.equal(again['标签 · 用途'].hidden, false, 'and the group is still on show');
  same(view.rowKeys(), ['Conflict two', 'Conflict four'], 'the list is still narrowed by the tag');
  await view.pick(again['标签 · 用途'], 'key', false);
});

test('a remembered tag condition is back with the page and narrows the list at once; a tag out of use since leaves it without a word', async () => {
  const view = await openPage();
  const every = ['Conflict one', 'Conflict two', 'Conflict three', 'Conflict four', 'Conflict five'];
  const groups = await view.openConditions();
  await view.pick(groups['标签 · 用途'], 'key');
  await view.pick(groups['标签 · 用途'], 'shared');
  same(view.rowKeys(), ['Conflict two', 'Conflict four'], 'the tag the arbitrator carries, or another one of the group');
  /* That other tag is stopped meanwhile (another window); the page reads the groups again. */
  view.groups[1].tags.find(tag => tag.tag_id === 'shared').active = false;
  assert.equal(await view.page.RFArticleTags.refresh(), true);
  /* Another stage of the adjudication: nothing is picked there. */
  const stage = document.getElementById('rf-arbitration-stage');
  stage.value = 'stage2';
  stage.dispatchEvent({type: 'change'});
  await flush();
  same(view.rowKeys(), every, 'the other stage starts without conditions');
  /* Back to the first stage: what was picked is remembered for it. */
  stage.value = 'stage1';
  stage.dispatchEvent({type: 'change'});
  await flush();
  same(view.rowKeys(), ['Conflict two', 'Conflict four'], 'the condition is back with the page, and the list is narrowed by it');
  const back = await view.openConditions();
  same(view.optionsOf(back['标签 · 用途']).map(option => [option.text, option.input.checked]),
    [[MINE, true], [MINE_TOO, false], ['未添加标签', false]], 'the tag in use is still picked; the one out of use left with its pick');
  assert.equal(back['标签 · 用途'].hidden, false);
  assert.equal(view.calls.filter(call => call.url.endsWith('/article-tags/definitions')).length, 2, 'the groups were read again once');
  /* The tag that is picked now goes out of use as well: its pick leaves, and nothing narrows the list. */
  await view.pick(back['标签 · 用途'], 'key', false);
  await view.pick(back['标签 · 用途'], 'background');
  same(view.rowKeys(), ['Conflict two']);
  view.groups[1].tags.find(tag => tag.tag_id === 'background').active = false;
  assert.equal(await view.page.RFArticleTags.refresh(), true);
  same(view.rowKeys(), every, 'no condition is left that the task still has');
  const last = await view.openConditions();
  same(view.optionsOf(last['标签 · 用途']).map(option => [option.text, option.input.checked]), [[MINE, false], ['未添加标签', false]],
    'the tag that went out of use is not a value any more, and nothing is picked in the group');
});

test('rule 7: in a list narrowed by a tag, taking the tag off on the card makes the row leave, and the card stays', async () => {
  const view = await openPage();
  const groups = await view.openConditions();
  await view.pick(groups['标签 · 用途'], 'background');
  same(view.rowKeys(), ['Conflict two']);
  await view.openRow('Conflict two');
  assert.equal(view.title(), 'Conflict two');
  assert.equal(view.notice(), '');
  await view.tick(view.boxIn(MINE_TOO), false);
  same(plain(view.puts().at(-1).body), {stage: 'arbitration', add: [], remove: ['background']},
    'the change is sent under the stage the server knows for marks');
  same(view.rowKeys(), [], 'the row left the list narrowed by the tag');
  assert.equal(view.title(), 'Conflict two', 'the card did not move to another report');
  assert.equal(view.notice(), '当前阅读的文献不在筛选结果中', 'the list says why its row is gone');
  same(view.picked(), [MINE], 'the card shows what is left');
  /* Undo brings the row back, and the list takes its words back. */
  await view.block().querySelector('.rf-tags-undo').dispatchEvent({type: 'click'});
  await flush();
  same(view.rowKeys(), ['Conflict two']);
  assert.equal(view.notice(), '', 'the report is in the list again');
  assert.equal(view.title(), 'Conflict two');
  /* Moving on to a report that is in the list takes the words back too. */
  await view.tick(view.boxIn(MINE_TOO), false);
  assert.equal(view.notice(), '当前阅读的文献不在筛选结果中');
  await view.tick(view.boxIn(MINE_TOO), true);
  assert.equal(view.notice(), '');
});

test('removing a disabled mark does not block the preceding valid arbitration undo', async () => {
  const view = await openPage({mine: {K1:['old']}});
  await view.tick(view.boxIn(MINE), true);
  await view.tick(view.boxIn('旧标签'), false);
  same(view.picked(), [MINE]);
  await view.block().querySelector('.rf-tags-undo').dispatchEvent({type:'click'});
  await flush();
  same(view.puts().at(-1).body, {stage:'arbitration', add:[], remove:['key']});
  assert.equal(view.picked(), null);
  assert.equal(view.block().querySelector('.rf-tags-undo').disabled, true);
});

test('screening mark changes refresh open counts, text searches and both stages of the same personal list', async () => {
  const view = await openPage();
  view.S.page = 'screen';
  const workspace = view.page.RFReadingWorkspace;
  const article = {zotero_key:'K1', title:'A study', articleTags:[]};
  const queries = [];
  const host = el('section', {'data-p':'screen'}, el('button', {id:'screenQueueToggle'}),
    el('button',{id:'screenConditionsToggle'}), el('div',{class:'rf-reading-workspace'}));
  view.body.append(host);
  workspace.mount({
    stage:'screen', features:{serverList:true}, ready:()=>true, showing:()=>true, current:()=>article,
    owner:()=>({}), token:()=>null, scope:()=>'current', order:()=>'import', ranked:()=>false, shuffled:()=>false,
    sourceName:()=>'', sourceId:()=>null, items:()=>[{article,state:'pending'}],
    query: async body => {
      queries.push(body);
      return {items:[], total_scope:1, total_matched:0, offset:0, facets:{}, tag_facets:[]};
    }
  },'screenQueueToggle');
  workspace.sync('screen');
  let screen;
  workspace.attachScreeningDesk(current => {screen = current;});
  screen.conditions.open();
  await new Promise(resolve => setTimeout(resolve, 15));
  assert.ok(screen.result);
  const tagged = [tagOf('key')];
  const previous = queries.length;
  workspace.tagsChanged('arbitration','K1',tagged);
  await flush();
  assert.equal(queries.length, previous + 1, 'counts are refreshed with no tag selected');
  same(article.articleTags,tagged);
  screen.conditions.close();
  screen.search.value = MINE;
  workspace.tagsChanged('screen','K1',[]);
  await flush();
  assert.equal(queries.at(-1).query.text, MINE, 'text search can depend on tag names');
  screen.search.value = '';
  workspace.tagsRedefined('screen');
  assert.equal(article.articleTags, undefined, 'previous names are discarded before the unfiltered row is read');
});

test('the quick search finds a report by the name of a tag the arbitrator put on it, never by a tag of a screener', async () => {
  const view = await openPage();
  const before = view.calls.length;
  for (const [term, expected] of [[MINE, ['Conflict two', 'Conflict four']], ['重点', ['Conflict two', 'Conflict four']],
    [MINE_TOO, ['Conflict two']], [ONLY_A, []], [ONLY_B, []], [SHARED, []], ['标签', []]]) {
    view.searchInput().value = term;
    view.searchInput().dispatchEvent({type: 'input'});
    await flush();
    same(view.rowKeys(), expected, `searching "${term}"`);
  }
  assert.equal(view.calls.length, before, 'the search asks nothing');
});

/* ---------- the panel of the original screening decisions ---------- */

test('before the conclusion no reveal is asked; after it each screener line carries that screener own tags', async () => {
  const view = await openPage();
  assert.equal(view.revealCalls(), 0, 'nothing was asked of the reveal while no report was concluded');
  assert.equal(document.getElementById('rf-arbitration-reveal'), null, 'no panel');
  await view.openRow('Conflict three');
  assert.equal(view.revealCalls(), 1, 'a report concluded before is opened: its reveal is read');
  await view.openRow('Conflict one');
  assert.equal(view.revealCalls(), 1, 'back on a waiting report: nothing more is asked');
  /* The arbitrator includes the first conflict. */
  await view.decideButton().dispatchEvent({type: 'click'});
  document.getElementById('rf-arbitration-confirm').dispatchEvent({type:'click'});
  await flush();
  assert.equal(view.data.items[0].status, 'decided');
  await view.openRow('Conflict one');
  const panel = document.getElementById('rf-arbitration-reveal');
  assert.ok(panel, 'the panel of the original decisions is on show');
  const lines = panel.querySelectorAll('li');
  same(lines.map(line => line.querySelector('.rf-arbitration-screener > span').textContent), [A + ' · 纳入', B + ' · 排除'],
    'each screener with their decision, on a line of the list like before');
  same(lines[0].querySelector('.rf-screener-tags-lead').textContent, '标签:');
  same(lines[0].querySelectorAll('.chip').map(chip => chip.textContent), [ONLY_A, SHARED], 'the tags of the first screener, on their line');
  assert.equal(lines[0].querySelectorAll('.chip')[0].getAttribute('aria-label'), A + ' · 标签 · 研究设计: ' + ONLY_A,
    'a chip says whose tag it is');
  same(lines[1].querySelectorAll('.chip').map(chip => chip.textContent), [ONLY_B]);
  assert.equal(lines[0].querySelector('.chip').tag, 'span', 'the chips are not buttons: they lead nowhere');
  /* The list and the panel of conditions did not learn the tags of the screeners. */
  same(view.rowTags('Conflict one'), [], 'the row still carries no tag of a screener');
  const groups = await view.openConditions();
  same(view.optionsOf(groups['标签 · 研究设计']).map(option => [option.text, option.count]),
    [[ONLY_A, '0'], [ONLY_B, '0'], ['未添加标签', '5']], 'the counts are the arbitrator own, as before');
  view.searchInput().value = ONLY_A;
  view.searchInput().dispatchEvent({type: 'input'});
  await flush();
  same(view.rowKeys(), [], 'the quick search does not find the tags of the screeners');
});

test('under each screener line of the panel stands the reason that screener wrote, as their own words; none when they gave none', async () => {
  const view = await openPage();
  /* A waiting report: no panel, and no reason of a screener anywhere on the page. */
  await view.openRow('Conflict one');
  assert.equal(document.getElementById('rf-arbitration-reveal'), null, 'no panel before the conclusion');
  assert.equal(view.wholePageText().includes('筛选员的排除理由'), false, 'no screener reason before the conclusion');
  await view.openRow('Conflict three');
  const panel = document.getElementById('rf-arbitration-reveal');
  assert.ok(panel, 'the panel of a report concluded before is on show');
  const lines = panel.querySelectorAll('li');
  const reasons = line => [...line.children].filter(child => child.className === 'rf-arbitration-screener-reason');
  /* The answer: the first screener included without a reason, the second excluded with one. */
  same(lines.map(line => reasons(line).map(node => node.textContent)), [[], ['筛选员的排除理由']],
    'one reason line under the second screener only, with the reason as it was written');
  const reason = reasons(lines[1])[0];
  same(reason.tag, 'p', 'the reason is a line of its own under the line of the name');
  same(lines[1].children[0].className, 'rf-arbitration-screener', 'the line of the name and the decision stays first');
  assert.notEqual(reason.getAttribute('data-rf-verbatim'), null, 'the reason is marked as the words of its writer: the page does not translate it');
  same(lines[1].children.map(child => child.className), ['rf-arbitration-screener', 'rf-arbitration-screener-reason'],
    'the line holds the name line and then the reason line, nothing else');
});

/* ---------- a report in effect ---------- */

test('a report whose arbitration is in effect is read-only: no box on its card, the line under the title shows the arbitrator tags', async () => {
  const view = await openPage();
  await view.openRow('Conflict four');
  assert.equal(view.title(), 'Conflict four');
  assert.equal(view.block(), null, 'no block with boxes');
  same(view.picked(), [MINE], 'the line under the title names what the arbitrator tagged before');
  assert.equal(document.getElementById('rf-arbitration-include'), null, 'as before: no decision buttons on a report in effect');
  assert.equal(view.puts().length, 0, 'nothing is sent');
  /* A report in effect the arbitrator tagged nothing on shows nothing of the tags. */
  const bare = SESSION();
  bare.items[4].finalized = true;
  const quiet = await openPage({data: bare, mine: {}});
  await quiet.openRow('Conflict five');
  assert.equal(quiet.title(), 'Conflict five');
  assert.equal(quiet.block(), null, 'no block');
  assert.equal(quiet.picked(), null, 'no tag, no line under the title');
  assert.equal(quiet.puts().length, 0);
});

/* ---------- keys and refusals ---------- */

test('a number key pressed on a box of the block decides the report on show, as on the card itself', async () => {
  const view = await openPage();
  const box = view.boxIn(MINE);
  assert.ok(box, 'the block has the box');
  await view.press(box, '1');
  assert.equal(view.calls.filter(call => call.url.endsWith('/session/item')).length, 0);
  document.getElementById('rf-arbitration-confirm').dispatchEvent({type:'click'});
  await flush();
  const sent = view.calls.filter(call => call.url.endsWith('/session/item'));
  assert.equal(sent.length, 1, 'the key was handed to the card: the report was included');
  assert.equal(sent[0].body.decision, 'include');
  assert.equal(view.puts().length, 0, 'and no tag was changed');
});

test('a tick the server refuses goes back, the row does not learn it, and the block says why', async () => {
  const view = await openPage({refusePut: {errorCode: 'stage_paused', message: SERVER_SAYS}});
  await view.openRow('Conflict two');
  await view.tick(view.boxIn(SHARED), true);
  assert.equal(view.puts().length, 1);
  assert.equal(view.boxIn(SHARED).checked, false, 'the tick went back');
  same(view.rowTags('Conflict two'), [MINE, MINE_TOO], 'the row shows what is saved, not the refused tick');
  const status = view.block().querySelector('.rf-tags-status');
  assert.equal(status.hidden, false);
  assert.ok(status.textContent.includes(SERVER_SAYS), 'the block says what the server said: ' + status.textContent);
});
