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
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const read = name => fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const tags = read('article_tags.js');
const filters = read('reading_filters.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 12; i += 1) await settle(); };
/* What the page scripts build comes from another realm: compare it as plain data. */
const plain = value => JSON.parse(JSON.stringify(value));
const same = (actual, expected, message) => assert.deepEqual(plain(actual), plain(expected), message);

/* ---------- the fake page ---------- */
const BOOLEAN = ['hidden', 'disabled', 'inert', 'checked'];
const REFLECTED = ['id', 'value', 'title', 'type', 'name', 'tabindex'];
function node(tag) {
  return {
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
    parentElement: null,
    get isConnected() { let at = this; while (at) { if (at === document.body) return true; at = at.parentElement; } return false; },
    get nextElementSibling() { const at = this.parentElement; return at ? at.children[at.children.indexOf(this) + 1] || null : null; },
    get lastElementChild() { return this.children[this.children.length - 1] || null; },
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
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    dispatchEvent(event) { event.currentTarget = this; for (const handler of this.listeners[event.type] || []) handler(event); },
    querySelector(selector) { return under(this, selector)[0] || null; },
    querySelectorAll(selector) { return under(this, selector); },
  };
}
/* tag, .class, #id, [attr] and [attr="value"], joined by spaces for "inside". */
function compound(element, part) {
  const pieces = part.match(/^[a-z]+|\.[\w-]+|#[\w-]+|\[[^\]]+\]/g) || [];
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
async function openPage({switch: on = true, groups = GROUPS(), refuse = () => false} = {}) {
  const marks = {K1: [], K2: ['key', 'background', 'method', 'old'], K3: ['key']};
  const calls = [];
  const workspace = [];
  const relayed = [];
  const clock = {now: 1_000_000};
  let narrow = false;
  const body = node('body');
  body.append(el('section', {'data-p': 'screen'},
    el('div', {class: 'rf-reading-workspace'}, el('div', {class: 'card', id: 'scrCard'}, el('div', {id: 'scrBody'},
      el('div', {class: 'hint scr-meta'}), el('div', {class: 'absbox', text: '摘要'}),
      el('div', {class: 'row scr-decisions rf-screening-decisions'}))))));
  body.append(el('section', {'data-p': 'fulltext'}, el('div', {class: 'ft-decide'},
    el('div', {class: 'row rf-screening-decisions'}))));
  body.append(el('button', {id: 'screenConditionsToggle', type: 'button', hidden: ''}));
  body.append(el('div', {class: 'rf-reading-workspace', id: 'panel-host'}));
  document = {
    activeElement: null, body,
    createElement: node, createElementNS: (_, tag) => node(tag),
    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    addEventListener() {},
  };
  const answer = (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase();
    /* What the server would answer: a copy, so that a change on the server is a new answer. */
    if (url.endsWith('/article-tags/definitions')) return {available: true, groups: JSON.parse(JSON.stringify(groups))};
    if (url.endsWith('/article-tags/marks/keyed')) {
      return {available: true, marks: Object.fromEntries(init.body.zotero_keys.filter(key => key in marks)
        .map(key => [key, marks[key].map(tag_id => ({tag_id, group_id: tag_id in WORDS && tag_id.length === 3 ? 'G1' : 'G2',
          group_name: tag_id.length === 3 ? '研究设计' : '用途', name: WORDS[tag_id], active: tag_id !== 'old', group_active: true}))]))};
    }
    const key = url.split('/article-tags/marks/')[1];
    if (method === 'GET') return {available: true, article_key: key,
      tags: (marks[key] || []).map(tag_id => ({tag_id, name: WORDS[tag_id]}))};
    if (refuse(init.body)) throw new Error('服务器拒绝了这一次。');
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
    /* Words come back as their key: what a sentence is is plain to see. */
    T: (key, ...args) => args.length ? key.replace(/\{(\d)\}/g, (_, index) => args[+index] ?? '') : key,
    api: async (url, init = {}) => {
      calls.push({url, method: (init.method || 'GET').toUpperCase(), body: init.body});
      return answer(url, init);
    },
    RFReadingWorkspace: {
      tagsChanged: (...args) => workspace.push(['tagsChanged', ...args]),
      openFilters: (...args) => workspace.push(['openFilters', ...args]),
    },
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(tags, page, {filename: 'article_tags.js'});
  vm.runInContext(filters, page, {filename: 'reading_filters.js'});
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

test('a task without a group in use has no block', async () => {
  const view = await openPage({groups: GROUPS().map(group => ({...group, active: false}))});
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  assert.equal(view.block(), null);
  same(view.calls.map(call => call.url.split('/article-tags/')[1]), ['definitions'],
    'the groups are read, the tags of the report are not');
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

test('the block sits between the abstract and the decision row; a one-choice group has radio boxes; a tag out of use has no box',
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
    [['研究设计', ['radio:随机对照', 'radio:队列', 'radio:综述']],
      ['用途', ['checkbox:重点', 'checkbox:背景', 'checkbox:方法参考']]],
    'the tag out of use has no box');
    same(view.block().querySelectorAll('input').filter(input => input.checked).map(input => input.parentElement.textContent),
      ['重点', '背景', '方法参考'], 'what the reader tagged before is ticked');
    assert.equal(view.block().querySelectorAll('.rf-tags-group')[0].querySelectorAll('input')[0].name,
      view.block().querySelectorAll('.rf-tags-group')[0].querySelectorAll('input')[1].name, 'the boxes of a one-choice group are one group');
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
    assert.equal(view.block().querySelector('.rf-tags-undo').textContent, '撤销刚才的修改');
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
  assert.equal(status.textContent, '标签没有保存，已改回原来的样子。 服务器拒绝了这一次。');
  same(view.picked().querySelectorAll('.chip'), [], 'nothing picked under the title');
  assert.equal(view.block().querySelector('.rf-tags-undo').hidden, true, 'a refused tick leaves nothing to undo');
  /* A tick that goes through: the page is told, and the box stays ticked. */
  await tick(view.box('队列'), true);
  assert.equal(view.box('队列').checked, true);
  assert.equal(status.hidden, true, 'the message of the refusal goes away with the next tick');
  same(view.workspace.map(call => call.slice(0, 3)), [['tagsChanged', 'screen', 'K1']]);
  same(view.workspace[0][3].map(tag => tag.name), ['队列'], 'the list is told the tags in the order of the task');
});

test('a one-choice group swaps its tick in one request', async () => {
  const view = await openPage();
  await view.page.RFArticleTags.showCard('screen', {zotero_key: 'K1'});
  await tick(view.box('随机对照'), true);
  await tick(view.box('队列'), true);
  same(puts(view).at(-1).body, {stage: 'screen', add: ['cohort'], remove: ['rct']});
  assert.equal(view.box('随机对照').checked, false);
  assert.equal(view.box('队列').checked, true);
  same(view.marks.K1, ['cohort'], 'the server holds the new one only');
  /* Unticking the one that is on empties the group. */
  await tick(view.box('队列'), false);
  same(puts(view).at(-1).body, {stage: 'screen', add: [], remove: ['cohort']});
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
  const lines = () => rows.map(row => row.querySelector('.rf-reading-record-tags')?.children.map(child => child.textContent) || null);
  same(lines(), [['重点', '背景', '方法参考', '+1'], ['重点'], null]);
  /* Drawn again: nothing is asked a second time. */
  for (const at of reports.keys()) view.page.RFArticleTags.rowTags(rows[at], reports[at], 'screen');
  await flush();
  assert.equal(reads().length, 1);
  same(lines(), [['重点', '背景', '方法参考', '+1'], ['重点'], null]);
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
      ['随机对照2', '队列1', '综述0', '未打标签21'], 'every tag with its count, 0 included, then the reports without one');
    assert.equal(sectionOf(board, '研究设计').querySelector('input[type="search"]').hidden, true, 'a tag section has no search box');
    await pick(sectionOf(board, '研究设计'), '队列');
    await pick(sectionOf(board, '研究设计'), '未打标签');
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
      ['研究设计: 队列', '研究设计: 未打标签', '用途: 重点']);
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
    ['重点3+', '背景0', '方法参考0', '未打标签21'], 'the section of the group appears with the tick on its tag');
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
  await pick(sectionOf(board, '用途'), '未打标签');
  await pick(sectionOf(board, '用途'), '背景');
  assert.ok('tags' in board.conditions.query('', 'all'));
  board.conditions.setTagFacets(FACETS().map(block => ({...block, tags: block.tags.filter(tag => tag.tag_id !== 'background')})));
  same(board.conditions.query('', 'all').tags, {groups: [{group_id: 'G2', tag_ids: [], untagged: true}]});
  /* Asked again with the same counts: a pick of "no tag" stays picked. */
  await pick(sectionOf(board, '用途'), '重点');
  board.conditions.setTagFacets(FACETS().map(block => ({...block, tags: block.tags.filter(tag => tag.tag_id !== 'background')})));
  same(board.conditions.query('', 'all').tags, {groups: [{group_id: 'G2', tag_ids: ['key'], untagged: true}]});
  same(values(sectionOf(board, '用途')).map(row => row.textContent + (row.querySelector('input').checked ? '+' : '')),
    ['重点3+', '方法参考0', '未打标签21+'], 'the tag out of use is no longer a value; the ticks are where they were');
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
      ['随机对照2', '队列1', '综述0', '未打标签21']);
  });
