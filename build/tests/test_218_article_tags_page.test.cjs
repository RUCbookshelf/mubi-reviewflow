'use strict';
/*
 * The article tags on the pages: the tag block of the reading card, the picked tags under the
 * title, the tags on the rows of the list (custom_frontend/article_tags.js) and the tag groups of
 * the filter panel (custom_frontend/reading_filters.js).
 *
 * The page scripts run on a small fake page; the server is answered from memory and every request
 * is written down. What the block looks like on a real page (where it sits, how tall, the Arabic
 * interface, the widths) is the business of test_218_article_tags_browser.cjs.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const read = name => fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const tags = read('article_tags.js');
const filters = read('reading_filters.js');
const manage = read('article_tags_manage.js');
/* The sentences the page keeps for the codes of a refused save (workflow_controls.js): the block of the
   tags asks for them the way the coding page does, through WorkflowControls.reason(code). */
const reasonLine = read('workflow_controls.js').split('\n').find(line => line.includes('const reasonLabels={'));
const REASONS = vm.runInNewContext('(' + reasonLine.slice(reasonLine.indexOf('{'), reasonLine.lastIndexOf('}') + 1) + ')');
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 12; i += 1) await settle(); };
/* What the page scripts build comes from another realm: compare it as plain data. */
const plain = value => JSON.parse(JSON.stringify(value));
const same = (actual, expected, message) => assert.deepEqual(plain(actual), plain(expected), message);
/* Every test ends in time or is red: one that never settles is marked failed, it does not hold the suite. */
const test = (name, run) => suite(name, {timeout: 5000}, run);

/* ---------- the fake page ---------- */
const BOOLEAN = ['hidden', 'disabled', 'inert', 'checked'];
const REFLECTED = ['id', 'value', 'title', 'type', 'name', 'tabindex'];
/* Where a node sits among the others (its parent and its neighbours) is kept out of the properties
   a printer lists, see the end of node(). The message of a failed assertion prints its two sides
   as they are: with every getter run, as deep as the value goes, and without asking a node for a
   shorter form of itself. Nothing of a page is a circle to that printer, so through the parent,
   the neighbours and the children it reaches every node once more for every way there is to it,
   and with one node of this file on one side the message grew into all the memory of the machine
   instead of turning the test red. With the children as the only way on, it prints each node once. */
function node(tag) {
  const item = {
    tag, children: [], attrs: {}, dataset: {}, listeners: {}, style: {}, open: false,
    id: '', value: '', title: '', hidden: false, disabled: false, checked: false,
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { this._text = String(value); this.children = []; },
    _text: '',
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
      const flat = added.flat(Infinity).filter(child => child !== null && child !== undefined);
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
    focus() { document.activeElement = this; },
    blur() { if (document.activeElement === this) document.activeElement = null; },
    /* A dialog of the page: shown on top, closed with its word to the page. */
    showModal() { this.open = true; },
    close() { this.open = false; this.dispatchEvent({type: 'close'}); },
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { event.currentTarget = this; for (const handler of this.listeners[event.type] || []) handler(event); },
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
/* tag, .class, #id, [attr] and [attr="value"], joined by spaces for "inside". */
function compound(element, part) {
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
function matches(element, selector) {
  const chain = selector.trim().split(/\s+/);
  if (!compound(element, chain.pop())) return false;
  let at = element;
  for (const part of chain.reverse()) {
    at = at.parentElement;
    while (at && !compound(at, part)) at = at.parentElement;
    if (!at) return false;
  }
  return true;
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
  return item;
}

/* ---------- the task on the server (answered from memory) ---------- */
const WORDS = {rct: '随机对照', cohort: '队列', review: '综述', key: '重点', background: '背景',
  method: '方法参考', old: '旧标签'};
const GROUPS = () => [
  {group_id: 'G1', name: '研究设计', selection: 'single', export_name: 'design', position: 0, active: true,
    tags: [{tag_id: 'rct', name: '随机对照', position: 0, active: true},
      {tag_id: 'cohort', name: '队列', position: 1, active: true},
      {tag_id: 'review', name: '综述', position: 2, active: true}]},
  {group_id: 'G2', name: '用途', selection: 'multiple', export_name: 'use', position: 1, active: true,
    tags: [{tag_id: 'key', name: '重点', position: 0, active: true},
      {tag_id: 'background', name: '背景', position: 1, active: true},
      {tag_id: 'method', name: '方法参考', position: 2, active: true},
      {tag_id: 'old', name: '旧标签', position: 3, active: false}]},
];
const FACETS = () => [
  {group_id: 'G1', name: '研究设计', selection: 'single',
    tags: [{tag_id: 'rct', name: '随机对照', count: 2}, {tag_id: 'cohort', name: '队列', count: 1},
      {tag_id: 'review', name: '综述', count: 0}], untagged: 21},
  {group_id: 'G2', name: '用途', selection: 'multiple',
    tags: [{tag_id: 'key', name: '重点', count: 3}, {tag_id: 'background', name: '背景', count: 0},
      {tag_id: 'method', name: '方法参考', count: 0}], untagged: 21},
];

/* The fake elements close over this one document; the sandbox gets the same object. */
let document = null;
async function openPage({switch: on = true, groups = GROUPS(), refuse = () => false, canManage = false} = {}) {
  const marks = {K1: [], K2: ['key', 'background', 'method', 'old'], K3: ['key']};
  const calls = [];
  const workspace = [];
  const relayed = [];
  const clock = {now: 1_000_000};
  let narrow = false;
  /* What the server numbers new groups and tags with. */
  let made = 0;
  const body = node('body');
  body.append(el('section', {'data-p': 'screen'},
    el('div', {class: 'rf-reading-workspace'}, el('div', {class: 'card', id: 'scrCard'}, el('div', {id: 'scrBody'},
      el('div', {class: 'hint scr-meta'}), el('div', {class: 'absbox', text: '摘要'}),
      el('div', {class: 'row scr-decisions rf-screening-decisions'}))))));
  body.append(el('section', {'data-p': 'fulltext'}, el('div', {class: 'ft-decide'},
    el('div', {class: 'row rf-screening-decisions'}))));
  body.append(el('button', {id: 'screenConditionsToggle', type: 'button', hidden: ''}));
  body.append(el('section', {class: 'page rf-export-page', 'data-p': 'export'},
    ...['dlDecisions', 'dlDecisions2'].map(id =>
      el('div', {class: 'card'}, el('div', {class: 'row'}, el('button', {id, type: 'button'}))))));
  body.append(el('div', {class: 'rf-reading-workspace', id: 'panel-host'}));
  document = {
    activeElement: null, body,
    createElement: node, createElementNS: (_, tag) => node(tag),
    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    handlers: {},
    addEventListener(type, handler) { (this.handlers[type] ||= []).push(handler); },
  };
  const answer = (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    /* What the server would answer: a copy, so that a change on the server is a new answer. */
    if (url.endsWith('/article-tags/definitions')) return {available: true, can_manage: canManage,
      groups: JSON.parse(JSON.stringify(groups))};
    /* Managing the groups: every change is one request; the refusal of a request is the one of the test. */
    const groupOf = id => groups.find(group => group.group_id === id);
    const tagOf = id => groups.flatMap(group => group.tags).find(tag => tag.tag_id === id);
    if (url.endsWith('/article-tags/groups') && method === 'POST') {
      if (refuse(init.body)) throw Object.assign(new Error(refuse.message || '服务器拒绝了这一次。'), {errorCode: refuse.errorCode});
      const group = {group_id: 'N' + ++made, name: init.body.name, selection: init.body.selection || 'multiple',
        export_name: init.body.export_name || init.body.name.replace(/\s+/g, '_'), position: groups.length, active: true, tags: []};
      groups.push(group);
      return {group: JSON.parse(JSON.stringify(group))};
    }
    if (url.endsWith('/article-tags/groups/reorder')) {
      const at = new Map(init.body.group_ids.map((id, index) => [id, index]));
      groups.sort((one, other) => at.get(one.group_id) - at.get(other.group_id));
      groups.forEach((group, index) => { group.position = index; });
      return {groups: JSON.parse(JSON.stringify(groups))};
    }
    const patchGroup = url.match(/\/article-tags\/groups\/([^/]+)$/);
    if (patchGroup && method === 'PATCH') {
      if (refuse(init.body)) throw Object.assign(new Error(refuse.message || '服务器拒绝了这一次。'), {errorCode: refuse.errorCode});
      Object.assign(groupOf(patchGroup[1]), init.body);
      return {group: JSON.parse(JSON.stringify(groupOf(patchGroup[1])))};
    }
    const addTag = url.match(/\/article-tags\/groups\/([^/]+)\/tags$/);
    if (addTag && method === 'POST') {
      if (refuse(init.body)) throw Object.assign(new Error(refuse.message || '服务器拒绝了这一次。'), {errorCode: refuse.errorCode});
      const group = groupOf(addTag[1]);
      const tag = {tag_id: 'n' + ++made, name: init.body.name, position: group.tags.length, active: true};
      group.tags.push(tag);
      return {group_id: group.group_id, tag: JSON.parse(JSON.stringify(tag))};
    }
    const orderTags = url.match(/\/article-tags\/groups\/([^/]+)\/tags\/reorder$/);
    if (orderTags) {
      const group = groupOf(orderTags[1]), at = new Map(init.body.tag_ids.map((id, index) => [id, index]));
      group.tags.sort((one, other) => at.get(one.tag_id) - at.get(other.tag_id));
      group.tags.forEach((tag, index) => { tag.position = index; });
      return {group: JSON.parse(JSON.stringify(group))};
    }
    const patchTag = url.match(/\/article-tags\/tags\/([^/]+)$/);
    if (patchTag && method === 'PATCH') {
      if (refuse(init.body)) throw Object.assign(new Error(refuse.message || '服务器拒绝了这一次。'), {errorCode: refuse.errorCode});
      Object.assign(tagOf(patchTag[1]), init.body);
      return {tag: JSON.parse(JSON.stringify(tagOf(patchTag[1])))};
    }
    if (url.endsWith('/article-tags/marks/keyed')) {
      return {available: true, marks: Object.fromEntries(init.body.zotero_keys.filter(key => key in marks)
        .map(key => [key, marks[key].map(tag_id => ({tag_id, group_id: tag_id in WORDS && tag_id.length === 3 ? 'G1' : 'G2',
          group_name: tag_id.length === 3 ? '研究设计' : '用途', name: WORDS[tag_id], active: tag_id !== 'old', group_active: true}))]))};
    }
    const key = url.split('/article-tags/marks/')[1];
    if (method === 'GET') return {available: true, article_key: key,
      tags: (marks[key] || []).map(tag_id => ({tag_id, name: WORDS[tag_id]}))};
    if (refuse(init.body)) throw Object.assign(new Error(refuse.message || '服务器拒绝了这一次。'), {errorCode: refuse.errorCode, code: refuse.code, status: refuse.status});
    const before = [...marks[key]];
    for (const id of init.body.remove || []) marks[key].splice(marks[key].indexOf(id), 1);
    for (const id of init.body.add || []) if (!marks[key].includes(id)) marks[key].push(id);
    return {available: true, article_key: key, stage: init.body.stage, saved: true,
      before: {tag_ids: before}, after: {tag_ids: [...marks[key]]},
      undo: {stage: init.body.stage, add: init.body.remove || [], remove: init.body.add || []}};
  };
  class Relay {
    constructor(type, init) { this.type = type; Object.assign(this, init); relayed.push(init.key); }
  }
  const page = {
    console, document, el, clearTimeout, Promise, JSON, Map, Set, WeakMap, Error,
    /* The clock of the page is the one of the test. */
    Date: {now: () => clock.now},
    /* A timer asked for "right away" runs right away: the test need not wait for a clock. */
    setTimeout: (run, delay) => { if (!delay) { queueMicrotask(run); return 0; } return setTimeout(run, delay); },
    KeyboardEvent: Relay, relayed,
    matchMedia: query => ({matches: narrow && query.includes('480px'), addEventListener() {}}),
    narrow(value) { narrow = value; },
    localStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    addEventListener() {},
    S: {task: {task_id: 'T'}, user: {user_id: 'u'}, page: 'screen'},
    taskApi: () => '/api/tasks/T',
    /* What the decisions export already asks (the screener). */
    scrQ: () => '',
    /* Words come back as their key: what a sentence is is plain to see. */
    T: (key, ...args) => args.length ? key.replace(/\{(\d)\}/g, (_, index) => args[+index] ?? '') : key,
    api: async (url, init = {}) => {
      /* readOnly is written down only where it was set: the other requests are compared as they are. */
      calls.push({url, method: (init.method || 'GET').toUpperCase(), body: init.body, ...(init.readOnly === true ? {readOnly: true} : {})});
      return answer(url, init);
    },
    RFReadingWorkspace: {
      tagsChanged: (...args) => workspace.push(['tagsChanged', ...args]),
      tagsRedefined: (...args) => workspace.push(['tagsRedefined', ...args]),
      openFilters: (...args) => workspace.push(['openFilters', ...args]),
    },
    /* What workflow_controls.js answers for the code of a refusal: the sentence it keeps, or the code
       itself when it keeps none. */
    WorkflowControls: {reason: (code, stage) => code === 'stage_completed_read_only' ? '只读：' + stage : REASONS[code] || code},
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(tags, page, {filename: 'article_tags.js'});
  vm.runInContext(filters, page, {filename: 'reading_filters.js'});
  vm.runInContext(manage, page, {filename: 'article_tags_manage.js'});
  page.RFArticleTags.setSwitch(on);
  const boxIn = (root, name) => [...document.querySelectorAll(root + ' .rf-tags-option')]
    .find(option => option.textContent === name)?.querySelector('input') || null;
  return {page, calls, marks, body, workspace, relayed, clock, groups,
    block: (root = '#scrBody') => document.querySelector(root + ' .rf-tags'),
    picked: () => document.querySelector('#scrBody .rf-tags-picked'),
    box: name => boxIn('#scrBody', name),
    boxIn};
}
async function tick(box, checked) {
  box.checked = checked;
  box.dispatchEvent({type: 'change'});
  await flush();
}
const puts = view => view.calls.filter(call => call.method === 'PUT');
const writes = view => view.calls.filter(call => call.method !== 'GET');

/* ---------- the reading card ---------- */

test('the switch off: nothing of the tags is in the page and nothing is asked', async () => {
  const view = await openPage({switch: false});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  const row = el('button', {class: 'rf-reading-record'});
  view.page.RFArticleTags.rowTags(row, {zotero_key: 'K2'}, 'screen');
  await flush();
  assert.equal(view.block(), null, 'no block is put in the card');
  assert.equal(view.picked(), null, 'no line of picked tags');
  assert.equal(row.querySelector('.rf-reading-record-tags'), null, 'no line on the row');
  same(view.calls, [], 'not one tag request');
  /* A server that does not say "true" counts as off as well. */
  view.page.RFArticleTags.setSwitch('yes');
  assert.equal(view.page.RFArticleTags.isOn(), false);
});

test('a task without a group in use has no block, unless the report still carries a mark on one', async () => {
  const off = {groups: GROUPS().map(group => ({...group, active: false}))};
  const view = await openPage(off);
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  assert.equal(view.block(), null);
  same(view.calls.map(call => call.url.split('/article-tags/')[1]), ['definitions', 'marks/K1'],
    'the groups and the tags of the report are read, to see whether it carries a mark');
  /* K2 carries tags of the group that is out of use: the block comes with them, grey and ticked. */
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K2'});
  same(view.block().querySelectorAll('.rf-tags-option').map(option => option.className + ':' + option.textContent),
    ['rf-tags-option is-locked:重点已停用', 'rf-tags-option is-locked:背景已停用',
      'rf-tags-option is-locked:方法参考已停用', 'rf-tags-option is-locked:旧标签已停用'],
    'only the group the report carries a mark of is on show, every box grey');
  /* A task that never had a group asks nothing about the tags of the report. */
  const none = await openPage({groups: []});
  await none.page.RFArticleTags.showCard('screen', {zotero_key: 'K2'});
  assert.equal(none.block(), null);
  same(none.calls.map(call => call.url.split('/article-tags/')[1]), ['definitions']);
});

test('the groups are read again after a minute: a group added in another window appears on the next card', async () => {
  const view = await openPage();
  const reads = () => view.calls.filter(call => call.url.endsWith('/article-tags/definitions')).length;
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K3'});
  assert.equal(reads(), 1, 'a minute has not passed: the groups read before are used');
  view.groups.push({group_id: 'G9', name: '新组', selection: 'multiple', export_name: 'new', position: 2, active: true,
    tags: [{tag_id: 'new', name: '新标签', position: 0, active: true}]});
  view.clock.now += 61_000;
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  assert.equal(reads(), 2, 'a minute later they are read again');
  assert.ok(view.box('新标签'), 'the group added in another window is on the card');
  /* A read that fails changes nothing: the groups read before stay. */
  const realApi = view.page.api;
  view.page.api = async (url, init = {}) => {
    if (url.endsWith('/article-tags/definitions')) { view.calls.push({url, method: 'GET', body: undefined}); throw new Error('暂时读不到'); }
    return realApi(url, init);
  };
  view.groups.push({group_id: 'G10', name: '又一组', selection: 'multiple', export_name: 'more', position: 3, active: true,
    tags: [{tag_id: 'more', name: '又一个', position: 0, active: true}]});
  view.clock.now += 61_000;
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  assert.equal(reads(), 3);
  assert.ok(view.box('新标签') && !view.box('又一个'), 'what was read before is still what the card shows');
});

test('the block sits between the abstract and the decision row; a legacy group has independent checkboxes; a tag out of use has no box of its own',
  async () => {
    const view = await openPage();
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K2'});
    const body = document.getElementById('scrBody');
    same(body.children.map(child => child.className),
      ['hint scr-meta', 'rf-tags-picked', 'absbox', 'rf-tags', 'row scr-decisions rf-screening-decisions'],
      'the picked line comes right under the meta line, the block after the abstract and before the decision row');
    same(view.block().querySelectorAll('.rf-tags-group').map(group => [
      group.querySelector('.rf-tags-group-name').textContent,
      group.querySelectorAll('.rf-tags-option').map(option => option.querySelector('input').type + ':' + option.textContent)]),
    [['研究设计', ['checkbox:随机对照', 'checkbox:队列', 'checkbox:综述']],
      ['用途', ['checkbox:重点', 'checkbox:背景', 'checkbox:方法参考', 'checkbox:旧标签已停用']]],
    'the tag out of use that the report carries is a grey ticked box at the end of its group');
    same(view.block().querySelectorAll('input').filter(input => input.checked).map(input => input.parentElement.textContent),
      ['重点', '背景', '方法参考', '旧标签已停用'], 'what the reader tagged before is ticked');
    assert.ok(view.block().querySelectorAll('input').every(input=>input.type === 'checkbox'));
    same(view.picked().querySelectorAll('.chip').map(chip => chip.textContent), ['重点', '背景', '方法参考', '旧标签'],
      'the line under the title names every picked tag, the one out of use included');
    const last = view.picked().querySelectorAll('.chip').at(-1);
    assert.ok(last.classList.contains('is-off'), 'a tag out of use is drawn grey');
    assert.equal(last.title, '用途: 旧标签（已停用）');
    assert.equal(view.picked().querySelectorAll('.chip')[0].title, '用途: 重点');
    await view.picked().querySelectorAll('.chip')[0].dispatchEvent({type: 'click'});
    same(view.workspace, [['openFilters', 'screen']], 'a picked tag opens the filter panel');
    assert.equal(view.block().querySelector('.rf-tags-status').hidden, true);
    assert.equal(view.block().querySelector('.rf-tags-undo').hidden, true, 'nothing to undo yet');
    assert.equal(view.block().querySelector('.rf-tags-undo').textContent, '撤销上次修改');
  });

test('a grey box of a tag out of use can only be unticked: the mark goes, and the box does not come back', async () => {
  const view = await openPage();
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K2'});
  const box = view.box('旧标签已停用');
  const option = box.parentElement;
  assert.ok(option.classList.contains('is-locked'), 'the option is marked as the grey one');
  assert.equal(box.type, 'checkbox', 'it is a box of its own, even in a group with one choice');
  assert.equal(box.disabled, false, 'it can be unticked');
  assert.equal(box.getAttribute('aria-label'), '旧标签（已停用）');
  assert.equal(option.title, '用途: 旧标签（已停用）');
  assert.equal(option.querySelector('small').textContent, '已停用');
  assert.equal(puts(view).length, 0);
  await tick(box, false);
  same(plain(puts(view).at(-1).body), {stage: 'screen', add: [], remove: ['old']}, 'unticking it only takes the mark off');
  assert.equal(view.box('旧标签已停用'), null, 'the box left with the mark');
  assert.ok(view.box('重点'), 'the boxes in use stay');
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K2'});
  assert.equal(view.box('旧标签已停用'), null, 'on the next card there is still no way to tick it again');
  /* A tag of a group that is out of use, carried by the report, is the same grey box. */
  for (const group of view.groups) group.active = group.group_id !== 'G2';
  view.clock.now += 61_000;
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K3'});
  const locked = view.box('重点已停用');
  assert.ok(locked && locked.checked, 'it is on show, ticked');
  locked.checked = true;
  locked.dispatchEvent({type: 'change'});
  await flush();
  assert.equal(puts(view).length, 1, 'nothing is sent to put a tag out of use on');
  await tick(locked, false);
  same(plain(puts(view).at(-1).body), {stage: 'screen', add: [], remove: ['key']}, 'taking the mark off goes all the same');
});

test('a tick the server refuses because its tag was stopped makes the page read the groups again', async () => {
  const refuse = body => body.add.includes('method');
  refuse.errorCode = 'article_tags_tag_unavailable';
  const view = await openPage({refuse});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  /* The tag is stopped while the card is on show; the page does not know yet. */
  view.groups.find(group => group.group_id === 'G2').tags.find(tag => tag.tag_id === 'method').active = false;
  const reads = () => view.calls.filter(call => call.url.endsWith('/article-tags/definitions')).length;
  await tick(view.box('方法参考'), true);
  assert.equal(reads(), 2, 'the groups are read again at once, without waiting a minute');
  assert.equal(view.box('方法参考'), null, 'the tag that was stopped has no box now');
  assert.ok(view.box('重点'), 'the other boxes stay');
  assert.match(view.block().querySelector('.rf-tags-status').textContent, /服务器拒绝了这一次。$/);
});

test('the page tells which tags the task still has once the groups are read; with the switch off nothing is waited for', async () => {
  const view = await openPage();
  const tags = view.page.RFArticleTags;
  assert.equal(tags.knownTags(), null, 'nothing is known before the groups were read');
  const pending = tags.definitionsPending();
  assert.equal(typeof pending?.then, 'function', 'the groups are being read');
  await pending;
  same([...tags.knownTags()].map(([group, ids]) => [group, [...ids]]),
    [['G1', ['rct', 'cohort', 'review']], ['G2', ['key', 'background', 'method']]], 'the tags in use, group by group');
  assert.equal(tags.definitionsPending(), null, 'nothing to wait for now');
  const off = await openPage({switch: false});
  assert.equal(off.page.RFArticleTags.definitionsPending(), null);
  assert.equal(off.page.RFArticleTags.knownTags(), null);
  same(off.calls, [], 'the switch off asks nothing');
});

test('a tick is saved at once; a refusal puts the box back and says why', async () => {
  const view = await openPage({refuse: body => body.add.includes('key')});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  assert.equal(view.picked().hidden, true, 'nothing picked: the line under the title is out of sight');
  await tick(view.box('重点'), true);
  same(puts(view).map(call => [call.url.split('/article-tags/')[1], call.body]),
    [['marks/K1', {stage: 'screen', add: ['key'], remove: []}]], 'one request with the tick');
  assert.equal(view.box('重点').checked, false, 'the box is back');
  const status = view.block().querySelector('.rf-tags-status');
  assert.equal(status.hidden, false);
  assert.equal(status.textContent, '标签未保存，已恢复至修改前的状态。 服务器拒绝了这一次。');
  same(view.picked().querySelectorAll('.chip'), [], 'nothing picked under the title');
  assert.equal(view.block().querySelector('.rf-tags-undo').hidden, true, 'a refused tick leaves nothing to undo');
  /* A tick that goes through: the page is told, and the box stays ticked. */
  await tick(view.box('队列'), true);
  assert.equal(view.box('队列').checked, true);
  assert.equal(status.hidden, true, 'the message of the refusal goes away with the next tick');
  same(view.workspace.map(call => call.slice(0, 3)), [['tagsChanged', 'screen', 'K1']]);
  same(view.workspace[0][3].map(tag => tag.name), ['队列'], 'the list is told the tags in the order of the task');
});

/* The server refuses the save on a task that is read-only with its code alone (task_read_only) and no
   sentence, so the request helper of the page says only the status number. The block says what happened. */
test('a refusal because the task is read-only, answered with its code and no sentence: the block says so, not the status number', async () => {
  const refuse = body => body.add.includes('key');
  refuse.code = 'task_read_only';
  refuse.status = 409;
  refuse.message = '请求失败（409）';
  const view = await openPage({refuse});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  await tick(view.box('重点'), true);
  assert.equal(view.box('重点').checked, false, 'the box is back');
  const status = view.block().querySelector('.rf-tags-status');
  assert.equal(status.hidden, false);
  assert.equal(status.textContent, '标签未保存，已恢复至修改前的状态。 当前任务为只读，无法修改标签。');
  same(view.picked().querySelectorAll('.chip'), [], 'nothing picked under the title');
  /* The sentence is in the dictionary of the ten languages and in the Arabic one, under its Chinese wording. */
  const words = '当前任务为只读，无法修改标签。';
  const row = read('interface_locale.js').split('\n').find(line => line.trim().startsWith(`["${words}",`));
  assert.ok(row, 'a row of the ten languages');
  assert.equal(vm.runInNewContext(`[${row.trim().replace(/,$/, '')}]`)[0].length, 10);
  const window = {RFLang: {register() {}, get: () => 'zh-CN', set() {}}};
  vm.runInNewContext(read('arabic_locale.js'), {window}, {filename: 'arabic_locale.js'});
  assert.equal(typeof Object.fromEntries(window.RFArabic.entries())[words], 'string');
});

/* The Arabic dictionary, loaded the way the page loads it. */
const arabicOf = () => {
  const window = {RFLang: {register() {}, get: () => 'zh-CN', set() {}}};
  vm.runInNewContext(read('arabic_locale.js'), {window}, {filename: 'arabic_locale.js'});
  return Object.fromEntries(window.RFArabic.entries());
};
/* The row of the ten languages whose English wording is this sentence. */
const rowOfEnglish = sentence => {
  const line = read('workflow_locale.js').split('\n').find(text => text.includes(`"${sentence}"`));
  assert.ok(line, 'a row of the ten languages asks for the sentence by its English wording');
  return vm.runInNewContext('[' + line.trim().replace(/,$/, '') + ']')[0];
};

/* The other refusals that name the reason by its code alone and carry no sentence. Each was had from a
   real server (the stage paused; a report that is not eligible for its stage; a report outside the sources
   of the stage; a report whose full text was not retrieved, on the full-text page): the answer is
   {"code", "version", "workflow_settings"}, so the request helper of the page can only say the status
   number. The block says the sentence the page keeps for that code, the one the coding page says under
   its read-only form. The four differ only in the code and the sentence. */
const CODE_ALONE = [
  ['stage_paused', 'This stage is paused.'],
  ['article_not_eligible', 'This article is not eligible for this stage.'],
  ['article_outside_scope', 'This article is outside the permitted sources.'],
  ['fulltext_not_retrieved', 'The full text of this report was not retrieved, so it cannot be assessed. Change its retrieval status first.'],
];
for (const [code, sentence] of CODE_ALONE) {
  test(`a refusal with its code alone (${code}): the block says the sentence of the page for that code, whole, not the status number`, async () => {
    const refuse = body => body.add.includes('key');
    refuse.code = code;
    refuse.status = 409;
    refuse.message = '请求失败（409）';
    const view = await openPage({refuse});
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    await tick(view.box('重点'), true);
    assert.equal(view.box('重点').checked, false, 'the box is back');
    const status = view.block().querySelector('.rf-tags-status');
    assert.equal(status.hidden, false);
    /* Words come back as their key here, so the sentence is the one workflow_controls.js keeps for the code. */
    assert.equal(REASONS[code], sentence, 'the code has its sentence in workflow_controls.js');
    assert.equal(status.textContent, '标签未保存，已恢复至修改前的状态。 ' + sentence);
    same(view.picked().querySelectorAll('.chip'), [], 'nothing picked under the title');
    assert.deepEqual(view.marks.K1, [], 'nothing of it is saved');
    /* That sentence is in the dictionary of the ten languages and in the Arabic one. */
    const row = rowOfEnglish(sentence);
    assert.equal(row.length, 10);
    assert.equal(typeof arabicOf()[row[0]], 'string', 'the Arabic interface has the sentence, under its Chinese wording');
  });
}

test('a refusal with a code the page keeps no sentence for says the status number, as before', async () => {
  const refuse = body => body.add.includes('key');
  refuse.code = 'a_code_of_a_later_version';
  refuse.status = 409;
  refuse.message = '请求失败（409）';
  const view = await openPage({refuse});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  await tick(view.box('重点'), true);
  assert.equal(view.box('重点').checked, false, 'the box is back');
  assert.equal(view.block().querySelector('.rf-tags-status').textContent, '标签未保存，已恢复至修改前的状态。 请求失败（409）');
});

test('a refusal the server words itself, code or no code, is said as the server said it', async () => {
  for (const code of [undefined, 'stage_paused']) {
    const refuse = body => body.add.includes('key');
    refuse.code = code;
    refuse.status = 409;
    refuse.message = '这篇文献不在这一步的范围里，服务器是这么说的。';
    const view = await openPage({refuse});
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    await tick(view.box('重点'), true);
    assert.equal(view.box('重点').checked, false, 'the box is back');
    assert.equal(view.block().querySelector('.rf-tags-status').textContent, '标签未保存，已恢复至修改前的状态。 这篇文献不在这一步的范围里，服务器是这么说的。');
  }
});

test('a legacy group allows multiple tags and can be cleared one mark at a time', async () => {
  const view = await openPage();
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  await tick(view.box('随机对照'), true);
  await tick(view.box('队列'), true);
  same(puts(view).at(-1).body, {stage: 'screen', add: ['cohort'], remove: []});
  assert.equal(view.box('随机对照').checked, true);
  assert.equal(view.box('队列').checked, true);
  same(view.marks.K1, ['rct','cohort']);
  await tick(view.box('队列'), false);
  same(view.marks.K1, ['rct']);
  await tick(view.box('随机对照'), false);
  same(view.marks.K1, []);
});

test('undo sends back what the server handed out and then hides', async () => {
  const view = await openPage();
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  const undo = view.block().querySelector('.rf-tags-undo');
  assert.equal(undo.hidden, true);
  await tick(view.box('重点'), true);
  await tick(view.box('背景'), true);
  assert.equal(undo.hidden, false);
  await undo.dispatchEvent({type: 'click'});
  await flush();
  same(puts(view).at(-1).body, {stage: 'screen', add: [], remove: ['background']},
    'the last change is the one undone');
  assert.equal(view.box('背景').checked, false);
  assert.equal(view.box('重点').checked, true, 'the tick before it stays');
  assert.equal(undo.hidden, true, 'then there is nothing left to undo');
  same(view.marks.K1, ['key']);
});

test('from a box of the block the number keys and Shift with an arrow reach the page; other keys stay with the box',
  async () => {
    const view = await openPage();
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    /* A key pressed on a box of the block bubbles up to the block: that is where it is handed on. */
    const press = init => {
      const event = {type: 'keydown', prevented: false, stopped: false,
        preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; }, ...init};
      view.block().dispatchEvent(event);
      return event;
    };
    for (const key of ['1', '2', '3']) {
      const event = press({key});
      same([event.prevented, event.stopped], [true, true], `${key} is handed on`);
    }
    same([...view.relayed].sort(), ['1', '2', '3'], 'each is handed on once');
    const shift = press({key: 'ArrowDown', shiftKey: true});
    same([shift.prevented, shift.stopped], [true, true], 'Shift with an arrow picks a reason');
    assert.equal(view.relayed.length, 4);
    for (const init of [{key: ' '}, {key: 'ArrowRight'}, {key: 'a'}, {key: '1', ctrlKey: true}, {key: '1', altKey: true},
      {key: '1', isComposing: true}, {key: '1', defaultPrevented: true}]) {
      const event = press(init);
      same([event.prevented, event.stopped], [false, false], JSON.stringify(init) + ' stays with the box');
    }
    assert.equal(view.relayed.length, 4, 'nothing else is handed on');
  });

test('the full-text page has the block above its decision row and saves with its own stage', async () => {
  const view = await openPage();
  await view.page.RFArticleTags.showCard('fulltext', {zotero_key: 'K3'});
  const bar = document.querySelector('section[data-p="fulltext"] .ft-decide');
  same(bar.children.map(child => child.className.split(' ')[0]), ['rf-tags', 'row'],
    'the block is the first thing of the bar');
  assert.equal(view.boxIn('section[data-p="fulltext"]', '重点').checked, true, 'the tags of the report are the same on both pages');
  await tick(view.boxIn('section[data-p="fulltext"]', '背景'), true);
  same(puts(view).at(-1).body, {stage: 'fulltext', add: ['background'], remove: []});
  assert.equal(view.picked(), null, 'the full-text page has no line under a title');
});

test('leaving a report hides its controls and retires slow mark reads and old task writes', async () => {
  const view = await openPage();
  const api = view.page.api, tags = view.page.RFArticleTags;
  const root = 'section[data-p="fulltext"]';
  await tags.showCard('fulltext', {zotero_key: 'K3'});
  const previous = view.boxIn(root, '重点');
  tags.clearCard('fulltext');
  await tick(previous, false);
  assert.equal(puts(view).length, 0);
  assert.equal(view.block(root), null);
  let release;
  view.page.api = async (url, init) => {
    await new Promise(resolve => { release = resolve; });
    return api(url, init);
  };
  const pending = tags.showCard('fulltext', {zotero_key: 'K1'});
  await flush();
  tags.clearCard('fulltext');
  release();
  await pending;
  assert.equal(view.block(root), null, 'a late read cannot restore the previous card');
  view.page.api = api;
  await tags.showCard('screen', {zotero_key: 'K3'});
  view.page.api = async (url, init) => {
    await new Promise(resolve => { release = resolve; });
    return api(url, init);
  };
  await tick(view.box('重点'), false);
  view.page.S.task.task_id = 'another-task';
  for (const handler of document.handlers['reviewflow:task-context-changed']) handler();
  release();
  await flush();
  assert.equal(view.block(), null);
  assert.ok(!view.workspace.some(([action]) => action === 'tagsChanged'), 'no old save published to the new task');
  view.page.api = api;
  await tags.showCard('screen', {zotero_key: 'K3'});
  assert.equal(view.block().querySelector('.rf-tags-undo').hidden, true);
});

test('a disabled group only offers removal of marks already on the article', async () => {
  const groups = GROUPS();
  groups[1].active = false;
  const view = await openPage({groups});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K3'});
  same(textsOf(view.block(), '.is-locked'), ['重点已停用']);
  await tick(view.box('重点已停用'), false);
  same(view.marks.K3, []);
  assert.equal(view.block().querySelector('.rf-tags-undo').hidden, true);
  same(textsOf(view.block(), '.is-locked'), []);
  groups[0].active = false;
  await view.page.RFArticleTags.refresh();
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K2'});
  for (const label of ['重点', '背景', '方法参考', '旧标签']) await tick(view.box(label + '已停用'), false);
  assert.equal(view.block(), null, 'no empty panel remains after the final inactive mark is removed');
});

test('when the card moves on while a tick is on its way, the answer lands on the report it belongs to',
  async () => {
    let release;
    const view = await openPage();
    const realApi = view.page.api;
    view.page.api = async (url, init = {}) => {
      if ((init.method || 'GET') === 'PUT') await new Promise(resolve => { release = resolve; });
      return realApi(url, init);
    };
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    view.box('重点').checked = true;
    view.box('重点').dispatchEvent({type: 'change'});
    await settle();
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K3'});
    assert.equal(view.block().getAttribute('aria-busy'), 'true', 'the block says a change is on its way');
    release();
    await flush();
    assert.equal(view.block().getAttribute('aria-busy'), 'false');
    assert.equal(view.box('重点').checked, true, 'the new report keeps its own tick (it has that tag)');
    assert.equal(view.block().querySelector('.rf-tags-undo').hidden, false, 'the change can still be undone from this card');
    same(view.workspace.at(-1).slice(0, 3), ['tagsChanged', 'screen', 'K1'], 'the list hears about the first report');
  });

test('many groups: the block is cut after three rows; few groups: no limit; a narrow card shows two groups',
  async () => {
    const many = Array.from({length: 6}, (_, index) => ({group_id: 'M' + index, name: '组' + index, selection: 'multiple',
      export_name: 'm' + index, position: index, active: true,
      tags: [{tag_id: 'm' + index, name: '标签' + index, position: 0, active: true}]}));
    const view = await openPage({groups: many});
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    assert.equal(view.block().querySelector('.rf-tags-groups').style.maxHeight, '84px', 'three rows of 28 pixels');
    view.page.narrow(true);
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K3'});
    await flush();
    assert.equal(view.block().querySelector('.rf-tags-groups').style.maxHeight, '56px', 'two groups on a narrow card');
    const few = await openPage();
    await few.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    assert.equal(few.block().querySelector('.rf-tags-groups').style.maxHeight, '', 'two groups fit: nothing is cut');
  });

/* ---------- the rows of the list ---------- */

test('a row shows at most three tags and then +n; a tag out of use is grey; nothing picked: no line', async () => {
  const view = await openPage();
  const many = el('button', {class: 'rf-reading-record'}, el('span', {text: 'A title'}));
  const tags = ['key', 'background', 'method', 'old'].map(tag_id => ({tag_id, group_id: 'G2', group_name: '用途',
    name: WORDS[tag_id], active: tag_id !== 'old', group_active: true}));
  view.page.RFArticleTags.rowTags(many, {zotero_key: 'K2', tags}, 'screen');
  const line = many.querySelector('.rf-reading-record-tags');
  same(line.children.map(child => child.textContent), ['重点', '背景', '方法参考', '+1']);
  assert.ok(line.children.at(-1).classList.contains('rf-tag-more'));
  assert.equal(line.children.length, 4, 'the fourth tag is not drawn, grey or not');
  const some = el('button', {class: 'rf-reading-record'}, el('span', {text: 'B title'}));
  view.page.RFArticleTags.rowTags(some, {zotero_key: 'K9', tags: tags.filter(tag => tag.tag_id === 'old')}, 'screen');
  same(some.querySelector('.rf-reading-record-tags').children.map(child =>
    [child.textContent, child.classList.contains('is-off'), child.title]),
  [['旧标签', true, '用途: 旧标签（已停用）']], 'a tag out of use is drawn grey and says so');
  const none = el('button', {class: 'rf-reading-record'}, el('span', {text: 'C title'}));
  view.page.RFArticleTags.rowTags(none, {zotero_key: 'K4', tags: []}, 'screen');
  assert.equal(none.querySelector('.rf-reading-record-tags'), null, 'no tags: no line at all');
});

test('the plain list reads the tags of its rows in one request and keeps them', async () => {
  const view = await openPage();
  const reports = ['K2', 'K3', 'K4'].map(zotero_key => ({zotero_key}));
  const rows = reports.map(report => el('button', {class: 'rf-reading-record'}, el('span', {text: report.zotero_key})));
  document.body.append(el('ol', {class: 'rf-reading-records'}, ...rows));
  for (const at of reports.keys()) view.page.RFArticleTags.rowTags(rows[at], reports[at], 'screen');
  await flush();
  const reads = () => view.calls.filter(call => call.url.endsWith('/article-tags/marks/keyed'));
  assert.equal(reads().length, 1, 'one request for the whole page');
  same(reads()[0].body, {zotero_keys: ['K2', 'K3', 'K4']});
  /* The read of the rows goes as a POST only because the keys do not fit in the address: it says so
     (readOnly), so that the page does not count it as a save that is on its way. */
  assert.equal(reads()[0].method, 'POST');
  assert.equal(reads()[0].readOnly, true, 'the read of the tags of the rows is marked as a read');
  assert.equal(view.calls.filter(call => call.readOnly).length, 1, 'no other request of the tags is marked so');
  const lines = () => rows.map(row => row.querySelector('.rf-reading-record-tags')?.children.map(child => child.textContent) || null);
  same(lines(), [['重点', '背景', '方法参考', '+1'], ['重点'], null]);
  /* Drawn again: nothing is asked a second time. */
  for (const at of reports.keys()) view.page.RFArticleTags.rowTags(rows[at], reports[at], 'screen');
  await flush();
  assert.equal(reads().length, 1);
  same(lines(), [['重点', '背景', '方法参考', '+1'], ['重点'], null]);
});
test('pending plain rows are read in batches and older replies do not overwrite a saved mark', async () => {
  const view = await openPage();
  const reports = Array.from({length: 201}, (_, index) => ({zotero_key:index === 200 ? 'K3' : 'R' + index}));
  for (const report of reports) view.page.RFArticleTags.rowTags(el('button', {}), report, 'screen');
  reports[0].articleTags = [{tag_id:'key'}];
  await flush();
  same(view.calls.map(call => call.body.zotero_keys.length), [200,1]);
  assert.equal(reports[0].articleTags[0].tag_id, 'key');
  assert.equal(reports[200].articleTags[0].tag_id, 'key');
});

test('a list the page keeps in memory reads its rows through the same read-only request', async () => {
  const view = await openPage();
  const reports = ['K2', 'K3'].map(zotero_key => ({zotero_key}));
  await view.page.RFArticleTags.listTags('screen', reports);
  const reads = () => view.calls.filter(call => call.url.endsWith('/article-tags/marks/keyed'));
  assert.equal(reads().length, 1, 'one request for the whole list');
  same(reads()[0].body, {zotero_keys: ['K2', 'K3']});
  assert.equal(reads()[0].method, 'POST');
  /* The read of a kept list carries the readOnly mark like the read of the plain list: the page
     does not count it as a save that is on its way. */
  assert.equal(reads()[0].readOnly, true, 'the read of the kept list is marked as a read');
  assert.equal(view.calls.filter(call => call.readOnly).length, 1, 'no other request of the tags is marked so');
});

/* ---------- the filter panel ---------- */
/* One filter panel of the title/abstract page on the page of ``view``; the words come back as
   their keys here, so a section is named by what follows "标签 · ". */
function panel(view) {
  const change = [], opened = [];
  const host = document.getElementById('panel-host');
  const conditions = view.page.RFReadingFilters.mount({stage: 'screen', workspace: host, change: () => change.push(1),
    glyph: el('svg'), opened: () => opened.push(1), searchFacet: () => {}, reveal: () => {}});
  conditions.relabel();
  return {conditions, change, opened, node: host.querySelector('#rf-reading-conditions-screen')};
}
const sections = panel_ => [...panel_.node.querySelectorAll('details')];
const sectionOf = (panel_, name) => sections(panel_).find(details => details.children[0].textContent === '标签 · ' + name);
const values = section => [...section.querySelectorAll('.rf-reading-values label')];
async function pick(section, label) {
  const input = values(section).find(row => row.textContent.startsWith(label)).querySelector('input');
  input.checked = true;
  input.dispatchEvent({type: 'change'});
  await settle();
}
const names = panel_ => sections(panel_).map(details => details.children[0].textContent);

test('the filter panel gets a section per tag group with its counts and "no tag"; a pick goes into the request as a tag condition',
  async () => {
    const view = await openPage();
    const board = panel(view);
    assert.deepEqual(plain(names(board)), ['reading.filter_year', 'reading.filter_journal', 'reading.filter_authors',
      'reading.filter_item_type', 'reading.filter_doi', 'reading.filter_source', 'reading.filter_abstract_state',
      'reading.filter_exclusion_reason'], 'the eight groups of before, and no tag section');
    assert.ok(!('tags' in board.conditions.query('', 'all')), 'and the request has no tag condition');
    board.conditions.setTagFacets(FACETS());
    board.conditions.open();
    same(names(board).slice(-2), ['标签 · 研究设计', '标签 · 用途']);
    same(values(sectionOf(board, '研究设计')).map(row => row.textContent),
      ['随机对照2', '队列1', '综述0', '未添加标签21'], 'every tag with its count, 0 included, then the reports without one');
    assert.equal(sectionOf(board, '研究设计').querySelector('input[type="search"]').hidden, true, 'a tag section has no search box');
    await pick(sectionOf(board, '研究设计'), '队列');
    await pick(sectionOf(board, '研究设计'), '未添加标签');
    await pick(sectionOf(board, '用途'), '重点');
    assert.equal(board.change.length, 3, 'each pick asks for the list again');
    same(board.conditions.query('', 'all').tags, {groups: [
      {group_id: 'G1', tag_ids: ['cohort'], untagged: true}, {group_id: 'G2', tag_ids: ['key'], untagged: false}]},
    'within a group "or" (the tag or no tag), from group to group "and"');
    assert.equal(board.conditions.tagsActive(), true);
    assert.equal(board.conditions.active(), true);
    assert.equal(sectionOf(board, '研究设计').open, false, 'a group nothing is picked in stays as it was');
    /* The answer of the server comes back with the counts: a group something is picked in lies open. */
    board.conditions.setTagFacets(FACETS());
    assert.equal(sectionOf(board, '研究设计').open, true, 'a group something is picked in lies open');
    assert.equal(sectionOf(board, '用途').open, true);
    /* The bar names the picks. */
    board.conditions.summarize(2, 24, true, {value: ''}, {value: 'all'}, {}, '', null);
    same(document.querySelectorAll('.rf-reading-condition-chip').map(chip => chip.title),
      ['研究设计: 队列', '研究设计: 未添加标签', '用途: 重点']);
  });

test('nothing picked: the request is the one of before, with no tag key at all', async () => {
  const view = await openPage();
  const board = panel(view);
  const before = JSON.stringify(board.conditions.query('sleep', 'pending'));
  board.conditions.setTagFacets(FACETS());
  board.conditions.open();
  assert.equal(JSON.stringify(board.conditions.query('sleep', 'pending')), before, 'the sections change nothing in the request');
  await pick(sectionOf(board, '用途'), '背景');
  const picked = JSON.parse(JSON.stringify(board.conditions.query('sleep', 'pending')));
  same(picked.tags, {groups: [{group_id: 'G2', tag_ids: ['background'], untagged: false}]});
  delete picked.tags;
  assert.equal(JSON.stringify(picked), before, 'the rest of the request is not touched');
});

test('a remembered tag narrowing comes back by the ids of its tags', async () => {
  const view = await openPage();
  const board = panel(view);
  board.conditions.setTagFacets(FACETS());
  board.conditions.open();
  await pick(sectionOf(board, '用途'), '重点');
  const remembered = JSON.parse(JSON.stringify(board.conditions.selection()));
  same(remembered['tag:G2'], ['key'], 'what is remembered is the id, not the name');
  const again = panel(view);
  again.conditions.setRows([], 'another scope', remembered);
  assert.equal(again.conditions.tagsActive(), true, 'the narrowing counts before the server named the tags');
  same(again.conditions.query('', 'all').tags, {groups: [{group_id: 'G2', tag_ids: ['key'], untagged: false}]});
  again.conditions.setTagFacets(FACETS());
  again.conditions.open();
  same(values(sectionOf(again, '用途')).map(row => row.textContent + (row.querySelector('input').checked ? '+' : '')),
    ['重点3+', '背景0', '方法参考0', '未添加标签21'], 'the section of the group appears with the tick on its tag');
});

test('a remembered tag condition whose tag or group is out of use leaves before the server is asked', async () => {
  const view = await openPage();
  const remembered = {'tag:G1': ['cohort'], 'tag:G2': ['key', 'old', 'tag:none'], 'tag:G9': ['x']};
  /* The groups were not read: the page cannot know, and takes nothing out. */
  const blind = panel(view);
  blind.conditions.setRows([], 'scope', remembered);
  same(blind.conditions.query('', 'all').tags, {groups: [
    {group_id: 'G1', tag_ids: ['cohort'], untagged: false},
    {group_id: 'G2', tag_ids: ['key', 'old'], untagged: true},
    {group_id: 'G9', tag_ids: ['x'], untagged: false}]});
  await view.page.RFArticleTags.definitionsPending();
  /* The tag out of use and the group the task does not have leave; the rest stays. */
  const board = panel(view);
  board.conditions.setRows([], 'scope', remembered);
  same(board.conditions.query('', 'all').tags, {groups: [
    {group_id: 'G1', tag_ids: ['cohort'], untagged: false},
    {group_id: 'G2', tag_ids: ['key'], untagged: true}]});
  same(board.conditions.selection()['tag:G2'], ['key', 'tag:none'], 'what is remembered no longer names the tag out of use');
  /* A group that is out of use leaves whole, its pick of the reports without a tag included. */
  for (const group of view.groups) group.active = group.group_id !== 'G2';
  view.clock.now += 61_000;
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  const stopped = panel(view);
  stopped.conditions.setRows([], 'scope', remembered);
  same(stopped.conditions.query('', 'all').tags, {groups: [{group_id: 'G1', tag_ids: ['cohort'], untagged: false}]});
  same(stopped.conditions.selection()['tag:G2'], [], 'and nothing of it is remembered any more');
});

test('a group the server no longer counts leaves the panel with its picks', async () => {
  const view = await openPage();
  const board = panel(view);
  board.conditions.setTagFacets(FACETS());
  board.conditions.open();
  await pick(sectionOf(board, '研究设计'), '队列');
  board.conditions.setTagFacets(FACETS().filter(block => block.group_id === 'G2'));
  same(names(board).slice(-1), ['标签 · 用途'], 'the section of the group is gone');
  assert.ok(!('tags' in board.conditions.query('', 'all')), 'its pick went with it');
  assert.equal(board.conditions.tagsActive(), false);
  /* And a pick whose tag went out of use goes without a word; the pick of the reports without a tag stays. */
  await pick(sectionOf(board, '用途'), '未添加标签');
  await pick(sectionOf(board, '用途'), '背景');
  assert.ok('tags' in board.conditions.query('', 'all'));
  board.conditions.setTagFacets(FACETS().map(block => ({...block, tags: block.tags.filter(tag => tag.tag_id !== 'background')})));
  same(board.conditions.query('', 'all').tags, {groups: [{group_id: 'G2', tag_ids: [], untagged: true}]});
  /* Asked again with the same counts: a pick of "no tag" stays picked. */
  await pick(sectionOf(board, '用途'), '重点');
  board.conditions.setTagFacets(FACETS().map(block => ({...block, tags: block.tags.filter(tag => tag.tag_id !== 'background')})));
  same(board.conditions.query('', 'all').tags, {groups: [{group_id: 'G2', tag_ids: ['key'], untagged: true}]});
  same(values(sectionOf(board, '用途')).map(row => row.textContent + (row.querySelector('input').checked ? '+' : '')),
    ['重点3+', '方法参考0', '未添加标签21+'], 'the tag out of use is no longer a value; the ticks are where they were');
});

test('a server that did not count the tags leaves the panel as it was; the counts of the other groups do not wipe the tag options',
  async () => {
    const view = await openPage();
    const board = panel(view);
    board.conditions.setTagFacets(undefined);
    board.conditions.setTagFacets(null);
    same(names(board).filter(name => name.startsWith('标签')), []);
    assert.ok(!('tags' in board.conditions.query('', 'all')));
    board.conditions.setTagFacets(FACETS());
    board.conditions.open();
    board.conditions.setFacets({year: {values: [{value: '2024', count: 3}]}});
    same(values(sectionOf(board, '研究设计')).map(row => row.textContent),
      ['随机对照2', '队列1', '综述0', '未添加标签21']);
  });

/* ---------- the page that manages the groups ---------- */

const dialog = () => document.querySelector('.rf-tags-dialog');
const click = async node => { node.focus(); node.dispatchEvent({type: 'click'}); await flush(); };
const submit = async form => { form.querySelector('input')?.focus(); form.dispatchEvent({type: 'submit', preventDefault() {}}); await flush(); };
const textsOf = (root, selector) => [...root.querySelectorAll(selector)].map(node => node.textContent);
const rowNames = root => textsOf(root, '.rf-tags-manage-row .rf-tags-manage-name');
const tagNames = root => textsOf(root, '.rf-tags-manage-tag .rf-tags-manage-name');
/* The button with ``word`` on the line of the group or the tag called ``name``. */
const onLine = (word, name) => [...dialog().querySelectorAll('.rf-tags-manage-row button, .rf-tags-manage-tag button')]
  .find(button => button.textContent === word && button.parentElement.querySelector('.rf-tags-manage-name')?.textContent === name);
const statusOf = () => dialog().querySelector('.rf-tags-dialog-status');

test('the way to the page that manages the groups: on show for whom the server says so, nowhere for anybody else', async () => {
  const view = await openPage();
  panel(view);
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  const line = () => document.getElementById('rf-reading-conditions-screen').querySelector('.rf-reading-tag-manage');
  assert.equal(view.page.RFArticleTags.canManage(), false);
  assert.equal(view.block().querySelector('.rf-tags-manage').hidden, true, 'no way in from the block');
  assert.equal(line(), null, 'no management entry in the screening filters');
  view.page.RFArticleTagsManage.open();
  assert.equal(view.page.RFArticleTagsManage.isOpen(), false, 'called from elsewhere: no page');
  assert.equal(dialog(), null);
  same(writes(view), [], 'nothing was asked');
  /* The server says this reader may manage them. */
  const chief = await openPage({canManage: true});
  await chief.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  assert.equal(chief.block().querySelector('.rf-tags-manage').hidden, false, 'the way in from the block is on show');
  assert.equal(chief.block().querySelector('.rf-tags-manage').textContent, '管理标签组');
  chief.page.RFArticleTagsManage.open();
  assert.equal(chief.page.RFArticleTagsManage.isOpen(), true);
  assert.equal(dialog().open, true);
  assert.equal(dialog().querySelector('h2').textContent, '管理标签组');
  same(rowNames(dialog()), ['研究设计', '用途'], 'a group each, in the order of the task, those out of use included');
  same(tagNames(dialog()), ['随机对照', '队列', '综述', '重点', '背景', '方法参考', '旧标签']);
  same(textsOf(dialog(), '.rf-tags-manage-meta'), ['导出名称: design', '导出名称: use']);
  assert.equal(onLine('重新启用', '旧标签') && onLine('重新启用', '旧标签').parentElement.querySelector('.rf-tags-manage-off').textContent,
    '已停用', 'a tag out of use says so and says how to get it back');
  /* The switch off: nothing of it, for the same reader. */
  chief.page.RFArticleTags.setSwitch(false);
  assert.equal(chief.page.RFArticleTags.canManage(), false);
  await click(dialog().querySelector('.rf-tags-manage-close'));
  assert.equal(dialog(), null, 'closing takes the page away');
  chief.page.RFArticleTagsManage.open();
  assert.equal(chief.page.RFArticleTagsManage.isOpen(), false, 'and it does not open with the switch off');
});

test('a manager can create the first group directly on the screening card',
  async () => {
    const view = await openPage({groups: [], canManage: true});
    const board = panel(view);
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    const line = () => board.node.querySelector('.rf-reading-tag-manage');
    assert.equal(line(), null, 'management stays on the screening card');
    assert.equal(view.block().querySelector('.rf-tags-manage').hidden,false);
    await click(view.block().querySelector('.rf-tags-manage'));
    assert.equal(view.page.RFArticleTagsManage.isOpen(), true);
    const name = dialog().querySelector('.rf-tags-new-group input');
    name.value = '方法';
    await submit(dialog().querySelector('.rf-tags-new-group'));
    /* A group without a tag has nothing to tick: the card waits for its first tag. */
    assert.equal(view.block().querySelectorAll('.rf-tags-group').length,0,'no empty group shown');
    assert.equal(name.disabled, false, 'the form for a new group can be used again after the server answered');
    const made = dialog().querySelector('.rf-tags-manage-group');
    made.querySelector('.rf-tags-add-tag input').value = '随机对照';
    await submit(made.querySelector('.rf-tags-add-tag'));
    /* The card on show gets its block at once. */
    assert.ok(view.block(), 'the block is on the card');
    same(textsOf(view.block(), '.rf-tags-group-name'), ['方法']);
    assert.equal(view.box('随机对照').type, 'checkbox');
    assert.equal(textsOf(view.block(), '.rf-tags-manage')[0], '管理标签组');
    assert.equal(line(), null, 'management stays on the screening card');
  });

test('after the page drew the next report, with every control of the card switched off while it did, the way to the page that manages the groups works again',
  async () => {
    const view = await openPage({canManage: true});
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    const button = view.block().querySelector('.rf-tags-manage');
    /* What the page does when it draws a report: every control of the card off, then the card anew. */
    const body = document.getElementById('scrBody');
    const host = body.querySelector('.scr-decisions');
    body.querySelectorAll('button,input,select').forEach(control => { control.disabled = true; });
    body.replaceChildren();
    body.append(host);
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
    assert.equal(view.block().querySelector('.rf-tags-manage'), button, 'the block is put back as it was');
    assert.equal(button.disabled, false, 'and its button is on again');
    assert.equal(view.box('重点').disabled, false, 'so are the boxes');
    await click(button);
    assert.equal(view.page.RFArticleTagsManage.isOpen(), true, 'it opens the page');
  });

test('while the server is asked nothing on the page that manages the groups can be used; afterwards everything can', async () => {
  const view = await openPage({canManage: true});
  await view.page.RFArticleTags.definitionsPending();
  const realApi = view.page.api;
  let answer;
  view.page.api = (url, init = {}) => new Promise(resolve => { answer = () => resolve(realApi(url, init)); });
  view.page.RFArticleTagsManage.open();
  const form = dialog().querySelector('.rf-tags-new-group');
  form.querySelector('input').value = '新组';
  await submit(form);
  assert.equal(dialog().getAttribute('aria-busy'), 'true');
  assert.equal(form.querySelector('input').disabled, true, 'a field cannot be typed in');
  assert.equal(dialog().querySelector('.rf-tags-manage-close').disabled, true, 'nor can the page be closed');
  /* The server answers, and the groups are read again. */
  for (let step = 0; step < 4 && dialog().getAttribute('aria-busy') === 'true'; step += 1) { answer(); await flush(); }
  assert.equal(dialog().getAttribute('aria-busy'), null);
  assert.equal(form.querySelector('input').disabled, false, 'the form can be used again');
  assert.equal(dialog().querySelector('.rf-tags-manage-close').disabled, false, 'and the page can be closed');
  same(rowNames(dialog()).slice(-1), ['新组']);
});

test('a new group is asked for with its name and how many a record may carry; an export name only when one is typed', async () => {
  const refuse = body => body.name === '第 21 个';
  refuse.message = '每个任务最多可创建 20 个标签组。';
  const view = await openPage({canManage: true, refuse});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  view.page.RFArticleTagsManage.open();
  const form = dialog().querySelector('.rf-tags-new-group');
  const [name, exportName] = form.querySelectorAll('input');
  assert.equal(form.querySelector('select'), null);
  same(textsOf(form, 'label span'), ['标签组名称', '导出名称']);
  await submit(form);
  same(writes(view), [], 'nothing typed as a name: nothing asked');
  name.value = '  全文获取  ';
  await submit(form);
  same(writes(view).map(call => [call.method, call.url.split('/article-tags/')[1], call.body]),
    [['POST', 'groups', {name: '全文获取', selection: 'multiple'}]], 'no export name in the request when none was typed');
  same([view.groups.at(-1).name, view.groups.at(-1).selection, view.groups.at(-1).export_name], ['全文获取', 'multiple', '全文获取'],
    'the server kept the display name as the export name');
  assert.equal(name.value, '', 'the form is empty for the next one');
  assert.equal(name.disabled, false, 'and can be used again');
  /* A group just made has no tag yet, so nothing to tick: it is not on the card before its first tag. */
  same(textsOf(view.block(), '.rf-tags-group-name'), ['研究设计', '用途'], 'nothing of it on the card yet');
  assert.equal(dialog().querySelectorAll('.rf-tags-manage-group')[2].querySelectorAll('.rf-tags-manage-tag').length, 0, 'the page lists it, without a tag');
  const made = dialog().querySelectorAll('.rf-tags-manage-group')[2];
  made.querySelector('.rf-tags-add-tag input').value = '未获取';
  await submit(made.querySelector('.rf-tags-add-tag'));
  same(textsOf(view.block(), '.rf-tags-group-name'), ['研究设计', '用途', '全文获取'],
    'with its first tag the group is on the card at once, without a reload and without waiting a minute');
  assert.equal(view.block().querySelectorAll('.rf-tags-group')[2].querySelector('input').type, 'checkbox', 'each mark is optional');
  same(view.workspace.filter(item => item[0] === 'tagsRedefined').map(item => item[1]),
    ['screen', 'fulltext', 'arbitration', 'screen', 'fulltext', 'arbitration'],
    'after each change the lists of the three pages are asked again, so the counts of the tags follow');
  name.value = '语言'; exportName.value = 'lang';
  await submit(form);
  same(writes(view).at(-1).body, {name: '语言', selection: 'multiple', export_name: 'lang'});
  same(rowNames(dialog()), ['研究设计', '用途', '全文获取', '语言']);
  /* What the server refuses stays on show as the server said it; what was typed stays in the form. */
  name.value = '第 21 个';
  await submit(form);
  assert.equal(statusOf().hidden, false);
  assert.equal(statusOf().textContent, '每个任务最多可创建 20 个标签组。');
  assert.equal(statusOf().getAttribute('role'), 'alert');
  assert.equal(name.value, '第 21 个');
  assert.equal(dialog().getAttribute('aria-busy'), null, 'the page can be used again');
  same(rowNames(dialog()), ['研究设计', '用途', '全文获取', '语言'], 'nothing changed');
});

test('a name is changed in place; what the server refuses stays on show as the server said it; Escape puts the name back', async () => {
  const refuse = body => body.name === '研究类型';
  refuse.message = '已经有一个同名的标签组。';
  const view = await openPage({canManage: true, refuse});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  view.page.RFArticleTagsManage.open();
  await click(onLine('改名', '研究设计'));
  const input = dialog().querySelector('.rf-tags-rename input');
  assert.equal(input.value, '研究设计', 'the name is in the field');
  assert.equal(document.activeElement, input, 'and the field has the keyboard');
  input.value = '设计类型';
  await submit(input.parentElement);
  same(writes(view).at(-1), {method: 'PATCH', url: '/api/tasks/T/article-tags/groups/G1', body: {name: '设计类型'}});
  assert.equal(dialog().querySelector('.rf-tags-rename'), null, 'the form left with the change');
  same(rowNames(dialog()), ['设计类型', '用途']);
  assert.equal(view.groups[0].name, '设计类型');
  /* A name the server refuses. */
  await click(onLine('改名', '用途'));
  const field = dialog().querySelector('.rf-tags-rename input');
  field.value = '研究类型';
  await submit(field.parentElement);
  assert.equal(statusOf().textContent, '已经有一个同名的标签组。');
  assert.equal(dialog().querySelector('.rf-tags-rename input').value, '研究类型', 'the form stays with what was typed');
  assert.equal(document.activeElement, dialog().querySelector('.rf-tags-rename input'), 'and the keyboard with it');
  assert.equal(view.groups[1].name, '用途', 'nothing changed');
  /* Escape ends the changing of the name, and nothing else. */
  const form = dialog().querySelector('.rf-tags-rename');
  form.dispatchEvent({type: 'keydown', key: 'Escape', preventDefault() {}, stopPropagation() {}});
  await flush();
  assert.equal(dialog().querySelector('.rf-tags-rename'), null);
  assert.equal(dialog().open, true, 'the page itself stays open');
  assert.equal(writes(view).length, 2);
  /* A tag is renamed the same way. */
  await click(onLine('改名', '重点'));
  const tagField = dialog().querySelector('.rf-tags-rename input');
  tagField.value = '核心';
  await submit(tagField.parentElement);
  same(writes(view).at(-1), {method: 'PATCH', url: '/api/tasks/T/article-tags/tags/key', body: {name: '核心'}});
  assert.ok(tagNames(dialog()).includes('核心'));
  assert.equal(view.block().querySelector('.rf-tags-picked'), null, 'nothing on this card to show under the title');
});

test('screening and full-text managers can add and edit tag definitions', async () => {
  for (const stage of ['screen', 'fulltext']) {
    const view = await openPage({canManage:true});
    view.page.S.page = stage;
    await view.page.RFArticleTags.showCard(stage, {zotero_key:'K1'});
    view.page.RFArticleTagsManage.open();
    const add = dialog().querySelector('.rf-tags-add-tag');
    const [name, definition] = add.querySelectorAll('input');
    name.value = '干预';
    definition.value = '有预设干预措施';
    await submit(add);
    same(writes(view).at(-1).body, {name: '干预', definition: '有预设干预措施'});
    const editor = dialog().querySelector('.arb-tag-edit');
    editor.querySelector('input').value = '随机分组的对照试验';
    await click(editor.querySelector('button'));
    same(writes(view).at(-1), {method:'PATCH', url:'/api/tasks/T/article-tags/tags/rct', body:{definition:'随机分组的对照试验'}});
    assert.equal(dialog().querySelector('.arb-tag-edit input').value, '随机分组的对照试验');
  }
});

test('the arrows swap neighbours and ask the server for the whole order; the arrow at an end is grey', async () => {
  const view = await openPage({canManage: true});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  view.page.RFArticleTagsManage.open();
  const arrows = root => [...root.querySelectorAll('button')].filter(button => button.getAttribute('aria-label'));
  const rows = () => dialog().querySelectorAll('.rf-tags-manage-group');
  const head = row => row.querySelector('.rf-tags-manage-row');
  assert.deepEqual(arrows(head(rows()[0])).map(button => button.disabled), [true, false], 'the first group cannot go up');
  assert.deepEqual(arrows(head(rows()[1])).map(button => button.disabled), [false, true], 'the last group cannot go down');
  same(textsOf(head(rows()[0]), 'button[aria-label]'), ['↑', '↓']);
  await click(arrows(head(rows()[0]))[1]);
  same(writes(view).at(-1), {method: 'POST', url: '/api/tasks/T/article-tags/groups/reorder', body: {group_ids: ['G2', 'G1']}});
  same(view.groups.map(group => group.group_id), ['G2', 'G1']);
  same(rowNames(dialog()), ['用途', '研究设计'], 'the list on the page follows');
  assert.equal(document.activeElement.getAttribute('aria-label'), '下移', 'the keyboard stays on the arrow that was used');
  same(textsOf(view.block(), '.rf-tags-group-name'), ['用途', '研究设计'], 'and so does the block on show');
  /* The order of the tags of a group: the whole group is sent, those out of use included. */
  const tags = () => rows()[0].querySelectorAll('.rf-tags-manage-tag');
  assert.deepEqual(arrows(tags()[3]).map(button => button.disabled), [false, true]);
  await click(arrows(tags()[1])[0]);
  same(writes(view).at(-1), {method: 'POST', url: '/api/tasks/T/article-tags/groups/G2/tags/reorder',
    body: {tag_ids: ['background', 'key', 'method', 'old']}});
  same(view.groups[0].tags.map(tag => tag.name), ['背景', '重点', '方法参考', '旧标签']);
  same(tagNames(dialog()).slice(0, 4), ['背景', '重点', '方法参考', '旧标签']);
  same(textsOf(view.block().querySelectorAll('.rf-tags-group')[0], '.rf-tags-option span'), ['背景', '重点', '方法参考']);
});

test('a tag is added to its group with one request; a name the group has already is refused as the server says', async () => {
  const refuse = body => body.name === '重点';
  refuse.message = '这个组里已经有一个同名的标签。';
  const view = await openPage({canManage: true, refuse});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  view.page.RFArticleTagsManage.open();
  const add = dialog().querySelectorAll('.rf-tags-manage-group')[0].querySelector('.rf-tags-add-tag');
  await submit(add);
  same(writes(view), [], 'nothing typed: nothing asked');
  add.querySelector('input').value = '质性';
  await submit(add);
  same(writes(view).at(-1), {method: 'POST', url: '/api/tasks/T/article-tags/groups/G1/tags', body: {name: '质性'}});
  same(tagNames(dialog()).slice(0, 4), ['随机对照', '队列', '综述', '质性'], 'the new tag is at the end of its group');
  same(textsOf(view.block().querySelectorAll('.rf-tags-group')[0], '.rf-tags-option span'), ['随机对照', '队列', '综述', '质性'],
    'and on the card on show');
  assert.equal(document.activeElement, dialog().querySelectorAll('.rf-tags-manage-group')[0].querySelector('.rf-tags-add-tag input'),
    'the keyboard is back in the field for the next tag');
  add.querySelector('input').value = '重点';
  await submit(add);
  assert.equal(statusOf().textContent, '这个组里已经有一个同名的标签。');
  same(view.groups[0].tags.map(tag => tag.name), ['随机对照', '队列', '综述', '质性']);
});

test('stopping a group or a tag is one request; the block on show follows at once, and a mark on what is out of use stays as the grey box',
  async () => {
    const view = await openPage({canManage: true});
    await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K2'});
    view.page.RFArticleTagsManage.open();
    assert.equal(onLine('停用', '用途').textContent, '停用');
    await click(onLine('停用', '用途'));
    same(writes(view).at(-1), {method: 'PATCH', url: '/api/tasks/T/article-tags/groups/G2', body: {active: false}});
    assert.equal(onLine('重新启用', '用途').textContent, '重新启用', 'the same place says how to get it back');
    const stopped = dialog().querySelectorAll('.rf-tags-manage-group')[1];
    assert.ok(stopped.className.includes('is-off') && stopped.querySelector('.rf-tags-manage-row .rf-tags-manage-off'));
    /* The card on show (K2 carries marks of the group) keeps them as grey boxes that can only be unticked. */
    const locked = () => view.block().querySelectorAll('.rf-tags-option.is-locked').length;
    assert.equal(locked(), 4, 'every tag of the group out of use is the grey box');
    await click(onLine('重新启用', '用途'));
    same(writes(view).at(-1), {method: 'PATCH', url: '/api/tasks/T/article-tags/groups/G2', body: {active: true}});
    assert.equal(locked(), 1, 'back in use: only the tag that was stopped before is still grey');
    /* One tag. */
    await click(onLine('停用', '重点'));
    same(writes(view).at(-1), {method: 'PATCH', url: '/api/tasks/T/article-tags/tags/key', body: {active: false}});
    assert.equal(locked(), 2);
    assert.ok(view.box('重点已停用'), 'the mark on the tag that was stopped is the grey box');
    await click(onLine('重新启用', '重点'));
    same(writes(view).at(-1), {method: 'PATCH', url: '/api/tasks/T/article-tags/tags/key', body: {active: true}});
    assert.equal(locked(), 1);
    assert.equal(view.box('重点').checked, true, 'and the tick is where it was');
  });

/* ---------- the export option and the trace page ---------- */

test('the two export cards opt in independently and clear both choices when leaving the task or export page', async () => {
  const view = await openPage(), tags = view.page.RFArticleTags;
  const first = document.getElementById('rf-tags-export').querySelector('input');
  const second = document.getElementById('rf-tags-export-fulltext').querySelector('input');
  const selections = () => [first.checked, second.checked, tags.exportQuery(), tags.exportQuery('fulltext')];
  same(selections(), [false,false,'','']);
  await tick(second, true);
  same(selections(), [false,true,'','?with_tags=true']);
  view.page.scrQ = () => '?screener=me';
  await tick(first, true);
  same(selections(), [true,true,'&with_tags=true','&with_tags=true']);
  await tick(second, false);
  same(selections(), [true,false,'&with_tags=true','']);
  for (const event of ['reviewflow:task-context-changed','reviewflow:workspace-changed']) {
    await tick(first, true);
    await tick(second, true);
    for (const handler of document.handlers[event]) handler();
    same(selections(), [false,false,'','']);
  }
  tags.setSwitch(false);
  assert.ok(first.parentElement.hidden && second.parentElement.hidden);
});

test('the option "export the tags" of the export page: on show only with the switch on, off every time, and in the export only when ticked',
  async () => {
    const view = await openPage({switch: false});
    const tags = view.page.RFArticleTags;
    const option = () => document.getElementById('rf-tags-export');
    assert.equal(option().hidden, true, 'the switch off: the option is not on show');
    tags.setSwitch(true);
    assert.equal(option().hidden, false, 'it sits under the export buttons of the decisions');
    assert.equal(document.getElementById('dlDecisions').parentElement.nextElementSibling, option(), 'right after the row of the buttons');
    assert.equal(option().querySelector('input').checked, false, 'off');
    assert.equal(option().lastElementChild.textContent, '同时导出本人添加的文献标签');
    assert.equal(tags.exportQuery(), '', 'the decisions export is asked for as before');
    const box = option().querySelector('input');
    box.checked = true;
    box.dispatchEvent({type: 'change'});
    assert.equal(tags.exportQuery(), '?with_tags=true');
    view.page.scrQ = () => '?screener=me';
    assert.equal(tags.exportQuery(), '&with_tags=true', 'after what the export asks already');
    tags.setSwitch(false);
    assert.equal(option().hidden, true, 'the switch off hides it');
    assert.equal(tags.exportQuery(), '', 'and nothing is asked for');
    tags.setSwitch(true);
    assert.equal(option().querySelector('input').checked, false, 'off again: a tick is never remembered');
    assert.equal(tags.exportQuery(), '');
    same(writes(view), [], 'the option itself asks nothing');
  });

test('the page opened with the switch on: the option "export the tags" is on show from the start and not ticked, and so the next time the page is opened',
  async () => {
    /* The page is loaded with the switch on, as a reader comes to it: nothing is touched before the look. */
    const view = await openPage();
    const option = document.getElementById('rf-tags-export');
    assert.ok(option, 'the option is on the page');
    const box = option.querySelector('input');
    assert.equal(option.hidden, false, 'on show from the start');
    assert.equal(option.lastElementChild.textContent, '同时导出本人添加的文献标签');
    assert.equal(box.type, 'checkbox');
    assert.equal(box.checked, false, 'not ticked when the page is opened');
    assert.equal(view.page.RFArticleTags.exportQuery(), '', 'and the decisions export asks for nothing more');
    same(writes(view), [], 'nothing was asked');
    /* Ticked, then the page opened anew: the tick stays with the page that was left. */
    box.checked = true;
    box.dispatchEvent({type: 'change'});
    assert.equal(view.page.RFArticleTags.exportQuery(), '?with_tags=true');
    const again = await openPage();
    assert.equal(again.page.RFArticleTags.exportQuery(), '', 'the decisions export asks for nothing more on the page opened anew');
    assert.equal(document.getElementById('rf-tags-export').querySelector('input').checked, false,
      'not ticked the next time the page is opened');
    same(again.calls, [], 'nothing was asked');
  });

test('the trace page knows the two tag records and names a tag as the reading card does', () => {
  const source = read('research_trace.js');
  assert.match(source, /actions\.article_tag_added='已添加标签';/);
  assert.match(source, /actions\.article_tag_removed='已移除标签';/);
  assert.equal((source.match(/if\(isTag\(value\)\)return tagText\(value\);/g) || []).length, 2,
    'in the table of the records and in the change of one record');
  assert.match(source, /const tagText=value=>\[value\.group_name\?value\.group_name\+': '\+value\.name:value\.name,value\.active===false\?T\('已停用'\):null\]/);
});
