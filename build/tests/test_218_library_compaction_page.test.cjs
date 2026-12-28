'use strict';
/*
 * The task library tidying on the pages (custom_frontend/library_compaction.js): the block in the task
 * settings (the sentence of every state, the progress bar only in the tidying step, when the button
 * may be pressed, what the two refusals of 409 do, when the progress is read again) and the two lines
 * on the import page when the import is refused by a running pass (the button waits, the chosen files
 * stay, nothing is imported again by itself).
 *
 * The page script runs on a small fake page; the server is answered from memory and every request is
 * written down; the clock and the timers belong to the test. What the block looks like on a real page
 * (where it sits, the widths, the Arabic interface) is the business of
 * test_218_library_compaction_browser.cjs.
 */
const suite = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '../..');
const read = name => fs.readFileSync(path.join(root, 'custom_frontend', name), 'utf8').replace(/\r\n/g, '\n');
const script = read('library_compaction.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 16; i += 1) await settle(); };
/* What the page script builds comes from another realm: compare it as plain data. */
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
    get firstElementChild() { return this.children[0] || null; },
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
    removeAttribute(name) { delete this.attrs[name]; if (BOOLEAN.includes(name)) this[name] = false; },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    add(added, at) {
      const flat = added.flat(Infinity).filter(child => child !== null && child !== undefined);
      for (const child of flat) {
        if (child.parentElement) child.parentElement.children.splice(child.parentElement.children.indexOf(child), 1);
        child.parentElement = this;
      }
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

/* ---------- the page and the server (answered from memory) ---------- */
const STATUS = '/api/tasks/T/library-compaction';
/* The clock of the page: a fixed moment, so that "just finished" and the time shown can be said. */
const NOW = Date.parse('2026-12-14T08:00:00.000+00:00');
class PageDate extends Date { static now() { return clock.now; } }
const clock = {now: NOW};
const shownAt = iso => new Date(iso).toLocaleString('zh-CN', {dateStyle: 'medium', timeStyle: 'short'});
const base = () => ({state: 'idle'});
function job(state, extra = {}) {
  return {state, phase: null, trigger: 'manual', records_total: null, records_done: 0, cleared_article_json: 0,
    cleared_original_json: 0, mismatched: 0, unbuildable: 0, backup_kept: false, vacuum: null,
    started_at: '2026-12-14T07:00:00.000+00:00', finished_at: '2026-12-14T07:30:00.000+00:00', error: null, ...extra};
}
const refusal = (code = 'library_compaction_in_progress', message = '系统正在后台整理任务库，请稍后重试。') =>
  Object.assign(new Error(message), {status: 409, errorCode: code, messageKey: code, params: {}});

/* The fake elements close over this one document; the sandbox gets the same object. */
let document = null;
async function openPage({switch: on = true, canManage = true, answer = () => base(), post = () => job('queued')} = {}) {
  const calls = [], toasts = [], listeners = new Map(), timers = new Map(), queue = {rendered: 0, cleared: 0};
  let timerId = 0;
  const policy = {can_manage: canManage};
  const S = {task: {task_id: 'T'}, user: {user_id: 'u'}, page: 'home'};
  const body = node('body');
  body.append(el('section', {class: 'page', 'data-p': 'home'},
    el('div', {id: 'wf-panel-tasks', class: 'wf-panel'}, el('section', {id: 'wf-team-management', class: 'card wf-team-management'},
      el('section', {id: 'wf-sources'}, el('h4', {text: '已导入来源'}))))));
  body.append(el('section', {class: 'page', 'data-p': 'import'}, el('div', {id: 'io-upload', class: 'upload-box'},
    el('div', {id: 'fileList'}, el('div', {class: 'selected-file'}, el('span', {class: 'name', text: 'chosen.ris'}))),
    el('div', {class: 'upload-submit'}, el('button', {id: 'ioImportStart', type: 'button', text: '解析文件并导入'})))));
  document = {
    activeElement: null, body, hidden: false,
    createElement: node, createElementNS: (_, tag) => node(tag),
    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    addEventListener(type, handler) { (listeners.get(type) || listeners.set(type, []).get(type)).push(handler); },
  };
  const page = {
    console, document, el, JSON, Map, Set, WeakMap, Error, encodeURIComponent,
    Date: PageDate,
    /* The timers of the page belong to the test: one is run when the test says so. */
    setTimeout: (run, delay) => { const id = ++timerId; timers.set(id, {run, delay}); return id; },
    clearTimeout: id => timers.delete(id),
    MutationObserver: class { observe() {} },
    /* Words come back as their key: what a sentence is is plain to see. */
    T: (key, ...args) => args.length ? key.replace(/\{(\d)\}/g, (_, index) => args[+index] ?? '') : key,
    RFLang: {get: () => 'zh-CN'},
    RFServerMessage: (key, params) => key === 'library_compaction_in_progress'
      ? '系统正在后台整理任务库，请稍后重试。' + (params && Object.keys(params).length ? ' ' + JSON.stringify(params) : '') : null,
    S, taskApi: () => '/api/tasks/' + encodeURIComponent(S.task.task_id),
    WorkflowControls: {settings: () => policy},
    ImportExportWorkspace: {refreshQueue: () => { queue.rendered += 1; }, clearQueue: () => { queue.cleared += 1; }},
    toast: (message, kind) => toasts.push([message, kind]),
    api: async (url, init = {}) => {
      const method = (init.method || 'GET').toUpperCase();
      calls.push({url, method, body: init.body});
      if (method !== 'GET') return post();
      return answer();
    },
  };
  page.window = page;
  vm.createContext(page);
  vm.runInContext(script, page, {filename: 'library_compaction.js'});
  page.RFLibraryCompaction.setSwitch(on);
  const fire = async () => {
    const [id, timer] = [...timers.entries()][0] || [];
    if (!timer) return false;
    timers.delete(id);
    timer.run();
    await flush();
    return true;
  };
  const emit = async type => { for (const handler of listeners.get(type) || []) handler({}); await flush(); };
  return {page, calls, toasts, timers, fire, emit, queue, policy, S, clock,
    compaction: page.RFLibraryCompaction,
    block: () => document.querySelector('#rf-library-compaction'),
    status: () => document.querySelector('#rf-library-compaction .rf-libcomp-status'),
    lines: () => [...(document.querySelector('#rf-library-compaction .rf-libcomp-status')?.children || [])].map(line => line.textContent),
    button: () => document.querySelector('#rf-library-compaction .rf-libcomp-start'),
    track: () => document.querySelector('#rf-library-compaction .rf-libcomp-track'),
    notice: () => document.querySelector('#rf-libcomp-import'),
    noticeLines: () => [...(document.querySelector('#rf-libcomp-import .rf-libcomp-import-progress')?.children || [])].map(line => line.textContent),
    reads: () => calls.filter(call => call.url.endsWith('/library-compaction') && call.method === 'GET').length,
    posts: () => calls.filter(call => call.method !== 'GET'),
    panel: document.getElementById('wf-panel-tasks')};
}
/* The settings were read: the block hears it, and what it asked comes back. */
const enter = async view => { view.compaction.policy(); await flush(); return view; };

/* ---------- what the page loads and where it is hooked ---------- */

test('the page loads the script and its stylesheet once, after the home tabs and the import page are built, and hands the switch over',
  () => {
    const html = read('index.html');
    const loads = name => [...html.matchAll(new RegExp('\\./' + name + '\\?v=[^"]+', 'g'))].map(match => match[0]);
    same(loads('library_compaction.js'), ['./library_compaction.js?v=' + loads('library_compaction.js')[0].split('?v=')[1]]);
    assert.equal(loads('library_compaction.js').length, 1, 'the script is loaded once');
    assert.equal(loads('library_compaction.css').length, 1, 'the stylesheet is loaded once');
    assert.ok(html.includes('<link rel="stylesheet" href="./library_compaction.css'), 'the stylesheet is a stylesheet');
    assert.ok(html.includes('data-rf-app src="./library_compaction.js'), 'the script is a workspace module');
    const at = name => html.indexOf('data-rf-app src="./' + name);
    assert.ok(at('workflow_controls.js') < at('library_compaction.js'), 'after the home tabs exist');
    assert.ok(at('import_export_workspace.js') < at('library_compaction.js'), 'after the import page exists');
    const enter = html.indexOf('async function enterApp()');
    const hand = html.indexOf('globalThis.RFLibraryCompaction?.setSwitch(runtime.library_compaction === true);');
    assert.ok(enter > 0 && hand > enter && hand < html.indexOf('async function', enter + 10), 'the switch is handed over where the app is entered');
  });

test('the import, the home tabs and the import button are hooked: the page text keeps its three hooks',
  () => {
    const html = read('index.html');
    const hook = html.indexOf("} else if (!(window.RFLibraryCompaction?.importRefused?.(e))) {\n      toast(e.status === 0 ? e.message : T('导入失败：') + e.message, 'warn');");
    assert.ok(hook > 0, 'an import refused by a running pass goes to the block first, the old toast only when it does not take it');
    assert.ok(html.indexOf('async function realImport(') < hook && hook < html.indexOf("$('#importBusyCancel').addEventListener"), 'inside realImport');
    const controls = read('workflow_controls.js');
    assert.ok(controls.includes('settings=result;\n    /* 任务库整理那一块只给负责人看：每次读回设置都告诉它一声（library_compaction.js）。 */\n'
      + '    window.RFLibraryCompaction?.policy?.();'), 'the block hears every read of the workflow settings');
    const workspace = read('import_export_workspace.js');
    assert.ok(workspace.includes("||!!window.RFLibraryCompaction?.importHeld?.();start.title="), 'the import button waits while the block holds it');
    assert.ok(workspace.includes('start.disabled=!allowed||!queued.length||!!window.RFLibraryCompaction?.importHeld?.();'),
      'also where the import page judges by its own policy whether the button may be pressed');
    assert.ok(workspace.includes('UI.refreshQueue=renderQueue;'), 'and the block can have the list of files drawn again');
  });

/* ---------- the switch off: nothing is in the page, nothing is asked ---------- */

test('the switch off (or not reported): no block, not one request, and a refused import is said as before', async () => {
  for (const value of [false, 'true', 1, undefined, null]) {
    const view = await openPage({answer: () => job('running', {phase: 'compact', records_total: 300, records_done: 120})});
    view.compaction.setSwitch(value);
    assert.equal(view.compaction.isOn(), false, `switch ${String(value)} is off`);
    view.compaction.policy();
    await flush();
    view.compaction.wake();
    await view.emit('reviewflow:workspace-changed');
    await view.emit('reviewflow:task-context-changed');
    assert.equal(view.block(), null, `switch ${String(value)}: not even an empty block`);
    assert.equal(view.notice(), null, 'no notice on the import page');
    same(view.calls, [], 'not one request of the tidying');
    view.S.page = 'import';
    assert.equal(view.compaction.importRefused(refusal()), false, 'the page says the refusal as it did before');
    assert.equal(view.compaction.importHeld(), false);
    same(view.timers.size, 0);
    /* Switched on later, then off again with the block on show: the block goes and the reading stops. */
    view.compaction.setSwitch(true);
    view.S.page = 'home';
    await enter(view);
    assert.ok(view.block() && !view.block().hidden, 'on: the block is there');
    same(view.timers.size, 1, 'and a running pass is followed');
    view.compaction.setSwitch(false);
    assert.equal(view.block().hidden, true, 'off again: nothing of it is on show');
    same(view.timers.size, 0, 'nothing is read any more');
    const before = view.calls.length;
    view.compaction.wake();
    await view.emit('reviewflow:workspace-changed');
    view.compaction.policy();
    await flush();
    assert.equal(view.calls.length, before, 'and nothing is asked');
    view.S.page = 'import';
    assert.equal(view.compaction.importRefused(refusal()), false, 'a refused import is left to the page');
  }
});

test('a server that stopped the tidying while the page is open hides the block and asks nothing more', async () => {
  const view = await openPage({answer: () => { throw refusal('library_compaction_disabled', '此服务器未启用任务库整理功能。'); }});
  await enter(view);
  assert.equal(view.block().hidden, true, 'nothing of the block is on show');
  assert.equal(view.status().textContent, '', 'and it says nothing, not even the reason');
  assert.equal(view.reads(), 1);
  assert.equal(view.compaction.isOn(), false, 'from here on the page takes the tidying for off');
  view.compaction.policy();
  view.compaction.wake();
  await flush();
  await view.emit('reviewflow:task-context-changed');
  assert.equal(view.reads(), 1, 'the policy read again and coming back ask nothing');
  assert.equal(view.block().hidden, true, 'and nothing of it is on show');
  same(view.timers.size, 0);
  /* Said off by the start as well: the same. */
  const later = await openPage({post: () => { throw refusal('library_compaction_disabled', '此服务器未启用任务库整理功能。'); }});
  await enter(later);
  await later.button().dispatchEvent({type: 'click'});
  await flush();
  assert.equal(later.compaction.isOn(), false);
  assert.equal(later.block().hidden, true);
  later.compaction.policy();
  await flush();
  assert.equal(later.reads(), 1);
});

/* ---------- who sees the block ---------- */

test('the owner sees the block in the task settings; the status is read once and said', async () => {
  const view = await openPage({answer: () => job('nothing_to_do')});
  await enter(view);
  const block = view.block();
  assert.ok(block, 'the block is in the page');
  assert.equal(block.hidden, false);
  assert.equal(block.parentElement.id, 'wf-team-management', 'in the task settings card');
  assert.equal(block.parentElement.lastElementChild, block, 'as its last part');
  assert.equal(block.querySelector('h4').textContent, '任务库整理');
  assert.equal(block.querySelector('.rf-libcomp-about').textContent,
    '系统在打开任务时和文献导入完成后自动整理任务库。整理时，系统先备份原始数据，再清理导入记录中的冗余内容，以减少存储占用并提高保存效率。');
  same(view.lines(), ['没有需要整理的记录。']);
  assert.equal(view.button().textContent, '现在整理');
  assert.equal(view.button().disabled, false);
  assert.equal(view.track().hidden, true, 'no bar without a tidying step');
  assert.equal(view.status().getAttribute('role'), 'status');
  same(view.calls.map(call => [call.method, call.url]), [['GET', STATUS]]);
  view.compaction.policy();
  assert.equal(view.reads(), 1, 'the policy read again asks nothing while the status is fresh');
});

test('not the owner: no block at all and nothing is asked; who was the owner and is no longer loses it at once', async () => {
  for (const canManage of [false, undefined, null, 'yes']) {
    const view = await openPage({answer: () => job('running', {phase: 'compact', records_total: 300, records_done: 10})});
    view.policy.can_manage = canManage;
    view.compaction.policy();
    await flush();
    view.compaction.wake();
    await view.emit('reviewflow:workspace-changed');
    assert.equal(view.block(), null, `can_manage ${String(canManage)}: not even an empty block`);
    same(view.calls, [], 'not one request');
  }
  const view = await openPage({answer: () => job('running', {phase: 'compact', records_total: 300, records_done: 10})});
  await enter(view);
  assert.ok(view.block() && !view.block().hidden, 'the owner has it, and the progress is followed');
  assert.equal(view.timers.size, 1, 'a read is planned');
  view.policy.can_manage = false;
  view.compaction.policy();
  assert.equal(view.block().hidden, true, 'the settings no longer say owner: the block goes');
  same(view.timers.size, 0, 'and the progress is not read any more');
  const reads = view.reads();
  assert.equal(await view.fire(), false, 'the planned read did not happen');
  assert.equal(view.reads(), reads);
});

test('without a workflow policy (not read, or no task) nobody sees the block', async () => {
  const view = await openPage();
  view.page.WorkflowControls.settings = () => null;
  view.compaction.policy();
  await flush();
  assert.equal(view.block(), null);
  view.page.WorkflowControls.settings = () => ({can_manage: true});
  view.S.task = null;
  view.compaction.policy();
  await flush();
  assert.equal(view.block(), null);
  same(view.calls, []);
  assert.equal(view.compaction.importRefused(refusal()), false, 'no task: a refusal is left to the page');
  view.S.task = {task_id: 'T'};
  assert.equal(view.compaction.importRefused(refusal()), true, 'with a task it is taken');
});

/* ---------- what every state says ---------- */

const STATE_CASES = [
  ['idle', base(), {tone: 'idle', spinner: false, bar: false, lines: ['尚未整理任务库。']}],
  ['queued', job('queued'), {tone: 'busy', spinner: true, bar: false, lines: ['已加入队列，等待整理。']}],
  ['running, checking', job('running', {phase: 'check'}), {tone: 'busy', spinner: true, bar: false, lines: ['正在整理：检查记录…']}],
  ['running, sizing', job('running', {phase: 'size', records_total: 900}), {tone: 'busy', spinner: true, bar: false, lines: ['正在检查待处理记录数…']}],
  ['running, keeping the original', job('running', {phase: 'backup', records_total: 900}), {tone: 'busy', spinner: true, bar: false, lines: ['正在备份任务库…']}],
  ['running, verifying', job('running', {phase: 'verify', records_total: 900, records_done: 900}), {tone: 'busy', spinner: true, bar: false, lines: ['正在检查任务库完整性…']}],
  ['running, tidying', job('running', {phase: 'compact', records_total: 50100, records_done: 22100}),
    {tone: 'busy', spinner: false, bar: true, done: 22100, total: 50100, lines: ['正在整理，已处理 22100 条记录，共 50100 条']}],
  ['done', job('done', {records_total: 1200, records_done: 1200, cleared_article_json: 1200, cleared_original_json: 1180}),
    {tone: 'ok', spinner: false, bar: false,
     lines: [`上次整理时间为 ${shownAt('2026-12-14T07:30:00.000+00:00')}，共处理 1200 条记录，清除 2380 处冗余内容。`]}],
  ['done without vacuum and with the original kept',
   job('done', {records_total: 1200, records_done: 1200, cleared_article_json: 1200, cleared_original_json: 1180,
     vacuum: {done: false, note: 'skipped_by_caller'}, backup_kept: true}),
    {tone: 'ok', spinner: false, bar: false,
     lines: [`上次整理时间为 ${shownAt('2026-12-14T07:30:00.000+00:00')}，共处理 1200 条记录，清除 2380 处冗余内容。`,
       '本次未整理数据库碎片。可手动整理任务库以释放磁盘空间。', '已保留整理前的备份。后续打开任务时，系统会在任务库通过检查后自动删除备份。']}],
  ['done, vacuum ran', job('done', {records_total: 5, records_done: 5, vacuum: {done: true, note: null}}),
    {tone: 'ok', spinner: false, bar: false,
     lines: [`上次整理时间为 ${shownAt('2026-12-14T07:30:00.000+00:00')}，共处理 5 条记录，清除 0 处冗余内容。`]}],
  ['done a moment ago', job('done', {records_total: 300, records_done: 300, cleared_article_json: 300, cleared_original_json: 300,
     finished_at: new Date(NOW - 60_000).toISOString()}),
    {tone: 'fresh', spinner: false, bar: false, lines: ['整理完成。已处理 300 条记录，清除 600 处冗余内容。']}],
  ['nothing_to_do', job('nothing_to_do', {records_total: 0}), {tone: 'ok', spinner: false, bar: false, lines: ['没有需要整理的记录。']}],
  ['needs_manual', job('needs_manual', {trigger: 'auto', records_total: 80214}),
    {tone: 'warn', spinner: false, bar: false, lines: ['待处理记录共 80214 条，超过自动整理上限（5 万条）。请手动整理任务库。']}],
  ['failed, disk', job('failed', {records_total: 900, error: {code: 'insufficient_disk_space', detail: 'x'}}),
    {tone: 'danger', spinner: false, bar: false, lines: ['上次任务库整理未完成。', '磁盘空间不足，本次未执行整理。']}],
  ['failed, backup', job('failed', {error: {code: 'backup_failed', detail: 'x'}}),
    {tone: 'danger', spinner: false, bar: false, lines: ['上次任务库整理未完成。', '无法创建任务库备份。']}],
  ['failed, backup unverified', job('failed', {error: {code: 'backup_unverified', detail: 'x'}}),
    {tone: 'danger', spinner: false, bar: false, lines: ['上次任务库整理未完成。', '任务库备份未通过验证。']}],
  ['failed, busy', job('failed', {error: {code: 'library_busy', detail: 'database is locked'}}),
    {tone: 'danger', spinner: false, bar: false, lines: ['上次任务库整理未完成。', '任务库持续被占用。']}],
  ['failed, integrity', job('failed', {error: {code: 'integrity_check', detail: 'row 3 missing'}}),
    {tone: 'danger', spinner: false, bar: false, lines: ['上次任务库整理未完成。', '整理后的任务库未通过完整性检查。']}],
  ['failed, a reason the page does not know', job('failed', {error: {code: 'compaction_failed', detail: 'boom'}}),
    {tone: 'danger', spinner: false, bar: false, lines: ['上次任务库整理未完成。']}],
  ['failed without an error', job('failed'), {tone: 'danger', spinner: false, bar: false, lines: ['上次任务库整理未完成。']}],
  ['interrupted', job('interrupted', {records_total: 900, records_done: 400, error: {code: 'task_deleted', detail: null}}),
    {tone: 'warn', spinner: false, bar: false, lines: ['上次整理已中断。下次打开任务时，系统将重新检查任务库。']}],
  ['a state the page does not know', {state: 'paused', phase: 'weird', error: {code: 'weird'}},
    {tone: 'idle', spinner: false, bar: false, lines: ['尚未整理任务库。']}],
  ['no answer at all', null, {tone: 'idle', spinner: false, bar: false, lines: ['尚未整理任务库。']}],
];

test('every state says its sentence; the progress bar is there only in the tidying step', async () => {
  for (const [name, answer, expected] of STATE_CASES) {
    const view = await openPage({answer: () => answer});
    await enter(view);
    same(view.page.RFLibraryCompaction.describe(answer, NOW), {tone: expected.tone, spinner: expected.spinner,
      bar: expected.bar ? {done: expected.done, total: expected.total} : null, lines: expected.lines}, `${name}: the description`);
    same(view.lines(), expected.lines, `${name}: the status line`);
    const track = view.track();
    assert.equal(track.hidden, !expected.bar, `${name}: the bar is ${expected.bar ? 'on show' : 'not on show'}`);
    assert.equal(!!view.status().querySelector('.rf-libcomp-spinner'), expected.spinner, `${name}: the spinner`);
    assert.equal(view.status().dataset.tone, expected.tone, `${name}: the tone`);
    const busy = expected.tone === 'busy';
    assert.equal(view.button().disabled, busy, `${name}: the button`);
    assert.equal(view.button().textContent, busy ? '正在整理…' : '现在整理', `${name}: the words of the button`);
    if (expected.bar) {
      assert.equal(track.getAttribute('aria-valuemax'), String(expected.total), `${name}: the most`);
      assert.equal(track.getAttribute('aria-valuenow'), String(expected.done), `${name}: how far`);
      assert.equal(track.firstElementChild.style.width, Math.round(expected.done * 100 / expected.total) + '%', `${name}: the fill`);
      assert.equal(track.getAttribute('role'), 'progressbar');
      assert.equal(track.getAttribute('aria-label'), '任务库整理进度');
    }
    const said = view.block().textContent;
    for (const word of ['paused', 'weird', 'compaction_failed', 'boom', 'database is locked', 'row 3 missing'])
      assert.equal(said.includes(word), false, `${name}: no code or detail of the server is shown (${word})`);
  }
});

test('the tidying step without numbers yet shows the turning circle, not a bar and no made-up figures', async () => {
  for (const answer of [job('running', {phase: 'compact'}), job('running', {phase: 'compact', records_total: null, records_done: 0}),
    job('running', {phase: null}), job('running', {phase: 'something_new'})]) {
    const view = await openPage({answer: () => answer});
    await enter(view);
    same(view.lines(), ['正在整理…'], JSON.stringify(answer));
    assert.equal(view.track().hidden, true);
    assert.ok(view.status().querySelector('.rf-libcomp-spinner'));
  }
  const view = await openPage({answer: () => job('running', {phase: 'compact', records_total: 300, records_done: 450})});
  await enter(view);
  same(view.lines(), ['正在整理，已处理 300 条记录，共 300 条'], 'the page never says more was done than there is');
  assert.equal(view.track().firstElementChild.style.width, '100%');
});

test('"just finished" is five minutes; the line of the finished pass carries the numbers of the answer', async () => {
  const view = await openPage();
  const done = extra => view.page.RFLibraryCompaction.describe(job('done', {records_total: 700, cleared_article_json: 700,
    cleared_original_json: 650, finished_at: new Date(NOW - 4 * 60_000).toISOString(), ...extra}), NOW);
  same(done({records_done: 700}).lines, ['整理完成。已处理 700 条记录，清除 1350 处冗余内容。']);
  /* records_done is missing: the count of the pass stands in. */
  same(done({records_done: null}).lines, ['整理完成。已处理 700 条记录，清除 1350 处冗余内容。']);
  same(done({records_done: '12'}).lines, ['整理完成。已处理 12 条记录，清除 1350 处冗余内容。'], 'a number that comes as text');
  const later = page_time => view.page.RFLibraryCompaction.describe(job('done', {records_total: 700, records_done: 700,
    finished_at: new Date(page_time).toISOString()}), NOW);
  same(later(NOW - 5 * 60_000).lines, [`上次整理时间为 ${shownAt(new Date(NOW - 5 * 60_000).toISOString())}，共处理 700 条记录，清除 0 处冗余内容。`],
    'five minutes or more: the time');
  same(later(NOW + 60_000).lines[0].startsWith('上次整理时间为 '), true, 'a clock that runs behind: the time, not "just finished"');
  same(view.page.RFLibraryCompaction.describe(job('done', {records_total: 700, records_done: 700, finished_at: 'not a time'}), NOW).lines,
    ['整理完成。已处理 700 条记录，清除 0 处冗余内容。'], 'no time to show: the sentence without a time');
});

/* ---------- the button ---------- */

test('"tidy now" sends the start, shows what came back and follows the pass to its end; the end is seen as just finished', async () => {
  const views = [base(), job('running', {phase: 'backup', records_total: 300}), job('running', {phase: 'compact', records_total: 300, records_done: 0}),
    job('running', {phase: 'compact', records_total: 300, records_done: 180}), job('done', {records_total: 300, records_done: 300,
      cleared_article_json: 300, cleared_original_json: 290, backup_kept: true, finished_at: new Date(NOW).toISOString()})];
  const view = await openPage({answer: () => views.length > 1 ? views.shift() : views[0], post: () => job('queued')});
  await enter(view);
  assert.equal(view.posts().length, 0);
  await view.button().dispatchEvent({type: 'click'});
  await flush();
  same(view.posts().map(call => [call.method, call.url]), [['POST', STATUS]], 'one start, nothing else is sent');
  same(view.lines(), ['已加入队列，等待整理。'], 'what the start answered is on show');
  assert.equal(view.button().disabled, true);
  assert.equal(view.button().textContent, '正在整理…');
  assert.equal(view.button().getAttribute('aria-busy'), 'true');
  same([...view.timers.values()].map(timer => timer.delay), [1500], 'the status is read again in a second and a half');
  for (const expected of [['正在备份任务库…'], ['正在整理，已处理 0 条记录，共 300 条'], ['正在整理，已处理 180 条记录，共 300 条']]) {
    assert.equal(await view.fire(), true);
    same(view.lines(), expected);
    assert.equal(view.track().hidden, expected[0].includes('备份任务库'));
    assert.equal(view.posts().length, 1, 'the button sends nothing more while the pass runs');
    assert.equal(await view.button().dispatchEvent({type: 'click'}), undefined);
    await flush();
    assert.equal(view.posts().length, 1, 'pressed while it runs: no second start');
  }
  assert.equal(await view.fire(), true);
  same(view.lines(), ['整理完成。已处理 300 条记录，清除 590 处冗余内容。', '已保留整理前的备份。后续打开任务时，系统会在任务库通过检查后自动删除备份。'], 'it ends on the result');
  assert.equal(view.block().classList.contains('is-fresh'), true, 'seen finishing on this page: the line is marked as just done');
  assert.equal(view.button().disabled, false, 'the button is back');
  assert.equal(view.button().textContent, '现在整理');
  assert.equal(view.button().getAttribute('aria-busy'), 'false');
  same(view.timers.size, 0, 'the pass is over: nothing more is read');
  assert.equal(view.reads(), 5, 'one read per tick, none after the end');
  same(view.toasts, [], 'no toast, no dialog');
});

test('the start refused because a pass is already on its way: the status is read again and followed, no toast', async () => {
  const answers = [base(), job('running', {phase: 'compact', records_total: 40, records_done: 12}), job('nothing_to_do', {records_total: 0})];
  const view = await openPage({answer: () => answers.length > 1 ? answers.shift() : answers[0], post: () => { throw refusal(); }});
  await enter(view);
  await view.button().dispatchEvent({type: 'click'});
  await flush();
  assert.equal(view.reads(), 2, 'the status is read again at once');
  same(view.lines(), ['正在整理，已处理 12 条记录，共 40 条']);
  assert.equal(view.button().disabled, true);
  same(view.toasts, [], 'the refusal of the start is not a toast: the pass on its way is on show');
  await view.fire();
  same(view.lines(), ['没有需要整理的记录。']);
  assert.equal(view.button().disabled, false);
  same(view.timers.size, 0);
});

test('the start refused because the tidying is off on this server: the block goes and nothing more is asked', async () => {
  const view = await openPage({post: () => { throw refusal('library_compaction_disabled', '此服务器未启用任务库整理功能。'); }});
  await enter(view);
  await view.button().dispatchEvent({type: 'click'});
  await flush();
  assert.equal(view.block().hidden, true);
  same(view.toasts, []);
  const before = view.calls.length;
  view.compaction.wake();
  await view.emit('reviewflow:workspace-changed');
  await flush();
  assert.equal(view.calls.length, before);
  same(view.timers.size, 0);
});

test('any other refusal of the start is said the way the page says errors, and the button comes back', async () => {
  const refused = Object.assign(new Error('服务器拒绝了这一次。'), {status: 500});
  const view = await openPage({post: () => { throw refused; }});
  await enter(view);
  await view.button().dispatchEvent({type: 'click'});
  await flush();
  same(view.toasts, [['服务器拒绝了这一次。', 'warn']], 'the sentence of the server');
  assert.equal(view.block().hidden, false);
  assert.equal(view.button().disabled, false);
  same(view.lines(), ['尚未整理任务库。'], 'the status stays what it was');
  const offline = await openPage({post: () => { throw Object.assign(new Error('无法连接服务'), {status: 0}); }});
  await enter(offline);
  await offline.button().dispatchEvent({type: 'click'});
  await flush();
  same(offline.toasts, [['无法连接服务', 'warn']]);
  assert.equal(offline.button().disabled, false);
});

test('a start whose answer belongs to a task that was left meanwhile is not shown', async () => {
  let give;
  const view = await openPage({post: () => new Promise(resolve => { give = resolve; })});
  await enter(view);
  view.button().dispatchEvent({type: 'click'});
  await flush();
  view.S.task = {task_id: 'OTHER'};
  await view.emit('reviewflow:task-context-changed');
  give(job('running', {phase: 'compact', records_total: 10, records_done: 1}));
  await flush();
  assert.equal(view.block().hidden, true, 'the block of the task that was left stays away');
  same(view.timers.size, 0, 'and its pass is not followed');
});

/* ---------- the progress is alive ---------- */

test('while the pass runs the status is read every second and a half; when it is over the reading stops', async () => {
  const answers = [job('running', {phase: 'check'}), job('running', {phase: 'size', records_total: 3}), job('nothing_to_do', {records_total: 3})];
  const view = await openPage({answer: () => answers.length > 1 ? answers.shift() : answers[0]});
  await enter(view);
  assert.equal(view.reads(), 1);
  same([...view.timers.values()].map(timer => timer.delay), [1500]);
  await view.fire();
  assert.equal(view.reads(), 2);
  assert.equal(view.timers.size, 1, 'still running: the next read is planned');
  await view.fire();
  assert.equal(view.reads(), 3);
  assert.equal(view.timers.size, 0, 'over: no read is planned');
  const planned = view.timers.size;
  for (let i = 0; i < 4; i += 1) await settle();
  assert.equal(view.timers.size, planned);
  assert.equal(view.reads(), 3);
});

test('leaving the page stops the reading; coming back reads again and follows on', async () => {
  const answers = [job('running', {phase: 'compact', records_total: 300, records_done: 20}),
    job('running', {phase: 'compact', records_total: 300, records_done: 90}),
    job('running', {phase: 'compact', records_total: 300, records_done: 140}), job('done', {records_total: 300, records_done: 300, finished_at: new Date(NOW).toISOString()})];
  const view = await openPage({answer: () => answers.length > 1 ? answers.shift() : answers[0]});
  await enter(view);
  assert.equal(view.timers.size, 1);
  /* Another page of the app. */
  view.S.page = 'screen';
  await view.emit('reviewflow:workspace-changed');
  same(view.timers.size, 0, 'the page is left: the planned read is not made');
  for (let i = 0; i < 3; i += 1) await settle();
  assert.equal(view.reads(), 1, 'nothing was read after leaving');
  /* Back on the page. */
  view.clock.now += 2000;
  view.S.page = 'home';
  await view.emit('reviewflow:workspace-changed');
  assert.equal(view.reads(), 2, 'coming back reads once');
  same(view.lines(), ['正在整理，已处理 90 条记录，共 300 条']);
  assert.equal(view.timers.size, 1, 'and follows on');
  await view.fire();
  assert.equal(view.reads(), 3);
  /* Another home tab: the block is not on show. */
  view.panel.hidden = true;
  view.compaction.wake();
  same(view.timers.size, 0, 'the tab is left: no read is planned');
  view.panel.hidden = false;
  view.clock.now += 2000;
  view.compaction.wake();
  await flush();
  assert.equal(view.reads(), 4);
  same(view.lines(), ['整理完成。已处理 300 条记录，清除 0 处冗余内容。']);
  assert.equal(view.timers.size, 0);
});

test('a read on its way when the page is left: its answer arriving later is not followed up', async () => {
  let release = null, waiting = 0;
  const answers = [job('running', {phase: 'check'}), job('running', {phase: 'size'}), job('running', {phase: 'backup'})];
  const view = await openPage({answer: async () => {
    const next = answers.length > 1 ? answers.shift() : answers[0];
    if (next.phase === 'size') { waiting += 1; await new Promise(resolve => { release = resolve; }); }
    return next;
  }});
  await enter(view);
  assert.equal(view.timers.size, 1);
  await view.fire();
  await flush();
  assert.equal(waiting, 1, 'the second read is on its way');
  assert.equal(view.timers.size, 0, 'nothing is planned while it is out');
  /* The page is left before the answer comes. */
  view.S.page = 'screen';
  await view.emit('reviewflow:workspace-changed');
  release();
  await flush();
  assert.equal(view.reads(), 2);
  same(view.lines(), ['正在检查待处理记录数…']);
  same(view.timers.size, 0, 'the answer of the page that was left plans no next read');
  /* Back on the page: read again and follow on. */
  view.clock.now += 2000;
  view.S.page = 'home';
  await view.emit('reviewflow:workspace-changed');
  assert.equal(view.reads(), 3);
  same(view.timers.size, 1);
});

test('coming back at once does not read again what was read a moment ago', async () => {
  const view = await openPage();
  await enter(view);
  assert.equal(view.reads(), 1);
  view.compaction.wake();
  await view.emit('reviewflow:workspace-changed');
  assert.equal(view.reads(), 1, 'the status is fresh: no request');
  view.clock.now += 11_000;
  view.compaction.wake();
  await flush();
  assert.equal(view.reads(), 2, 'it went stale: read again');
});

test('another browser tab on top: nothing is read meanwhile; back on this one the pass is followed on', async () => {
  const answers = [job('running', {phase: 'verify', records_total: 8}), job('done', {records_total: 8, records_done: 8, finished_at: new Date(NOW).toISOString()})];
  const view = await openPage({answer: () => answers.length > 1 ? answers.shift() : answers[0]});
  await enter(view);
  assert.equal(view.timers.size, 1);
  view.page.document.hidden = true;
  await view.emit('visibilitychange');
  same(view.timers.size, 0, 'hidden: the planned read is dropped');
  assert.equal(await view.fire(), false, 'and there is nothing left to run');
  view.page.document.hidden = false;
  await view.emit('visibilitychange');
  assert.equal(view.reads(), 2, 'visible again: read at once');
  same(view.lines(), ['整理完成。已处理 8 条记录，清除 0 处冗余内容。']);
  same(view.timers.size, 0);
});

test('another task: the block goes at once, a late answer of the old task is dropped, the new task is read once', async () => {
  let give;
  const view = await openPage({answer: () => new Promise(resolve => { give = resolve; })});
  view.compaction.policy();
  await flush();
  assert.equal(view.reads(), 1, 'the read of the first task is on its way');
  /* The settings of the other task come back with the answer of the first task still on its way. */
  view.page.api = async (url, init = {}) => { view.calls.push({url, method: 'GET', body: undefined}); return job('needs_manual', {trigger: 'auto', records_total: 60000}); };
  view.S.task = {task_id: 'NEXT'};
  view.page.taskApi = () => '/api/tasks/NEXT';
  await view.emit('reviewflow:task-context-changed');
  assert.equal(view.block().hidden, true, 'until the settings of the new task are read');
  view.compaction.policy();
  await flush();
  assert.equal(view.reads(), 2, 'the new task is read at once, the old read not being back is no hindrance');
  same(view.calls.map(call => call.url), [STATUS, '/api/tasks/NEXT/library-compaction']);
  same(view.lines(), ['待处理记录共 60000 条，超过自动整理上限（5 万条）。请手动整理任务库。']);
  give(job('running', {phase: 'compact', records_total: 99, records_done: 1}));
  await flush();
  same(view.lines(), ['待处理记录共 60000 条，超过自动整理上限（5 万条）。请手动整理任务库。'], 'the old answer changed nothing');
  same(view.timers.size, 0, 'the pass of the old task is not followed');
});

test('the status that cannot be read is said in the line; a read that fails does not start a loop', async () => {
  const view = await openPage({answer: () => { throw new Error('暂时读不到'); }});
  await enter(view);
  same(view.lines(), ['暂时读不到']);
  assert.equal(view.status().dataset.tone, 'danger');
  assert.equal(view.button().disabled, false, 'the button stays: a start may still work');
  same(view.timers.size, 0);
  same(view.toasts, [], 'said in the block, not as a toast');
  view.page.api = async (url, init = {}) => { view.calls.push({url, method: 'GET', body: undefined}); throw new Error('x'); };
  view.clock.now += 11_000;
  view.compaction.wake();
  await flush();
  assert.equal(view.lines()[0], 'x', 'said without a status number');
  /* Readable again: the sentence of the status is back. */
  view.page.api = async (url, init = {}) => { view.calls.push({url, method: 'GET', body: undefined}); return job('interrupted'); };
  view.clock.now += 11_000;
  view.compaction.wake();
  await flush();
  same(view.lines(), ['上次整理已中断。下次打开任务时，系统将重新检查任务库。']);
});

test('a page that changes its language says everything in the new words', async () => {
  const view = await openPage({answer: () => job('done', {records_total: 12, records_done: 12, cleared_article_json: 12,
    cleared_original_json: 12, vacuum: {done: false, note: 'skipped_by_caller'}})});
  await enter(view);
  const words = key => 'EN:' + key;
  view.page.T = (key, ...args) => words(args.length ? key.replace(/\{(\d)\}/g, (_, index) => args[+index] ?? '') : key);
  view.page.RFLang.get = () => 'en';
  await view.emit('reviewflow:language-changed');
  assert.equal(view.block().querySelector('h4').textContent, 'EN:任务库整理');
  assert.equal(view.button().textContent, 'EN:现在整理');
  assert.ok(view.block().querySelector('.rf-libcomp-about').textContent.startsWith('EN:系统在打开任务时和文献导入完成后自动整理任务库'));
  same(view.lines().map(line => line.slice(0, 3)), ['EN:', 'EN:']);
  assert.equal(view.lines()[0], 'EN:上次整理时间为 ' + new Date('2026-12-14T07:30:00.000+00:00').toLocaleString('en', {dateStyle: 'medium', timeStyle: 'short'})
    + '，共处理 12 条记录，清除 24 处冗余内容。', 'the sentence is translated again, with its numbers and the time in the new language');
  assert.equal(view.track().getAttribute('aria-label'), 'EN:任务库整理进度');
});

/* ---------- the import refused by a running pass ---------- */

test('a refused import: the sentence of the server, under it the progress; the button waits; the files stay; at the end the button is back',
  async () => {
    const answers = [job('running', {phase: 'compact', records_total: 300, records_done: 60}), job('running', {phase: 'verify', records_total: 300, records_done: 300}),
      job('done', {records_total: 300, records_done: 300})];
    const view = await openPage({answer: () => answers.length > 1 ? answers.shift() : answers[0]});
    view.S.page = 'import';
    const files = document.getElementById('fileList');
    const chosen = files.textContent;
    assert.equal(view.compaction.importRefused(refusal()), true, 'the block takes it: the page does not toast it');
    await flush();
    const notice = view.notice();
    assert.ok(notice, 'the notice is on the import page');
    assert.equal(notice.hidden, false);
    assert.equal(notice.parentElement.id, 'io-upload');
    assert.equal(notice.nextElementSibling.className, 'upload-submit', 'under the chosen files, above the import button');
    assert.equal(notice.querySelector('.rf-libcomp-import-said').textContent, '系统正在后台整理任务库，请稍后重试。', 'the sentence of the server, as it came');
    assert.equal(notice.querySelector('.rf-libcomp-import-said').hidden, false, 'on show while the pass runs');
    same(view.noticeLines(), ['正在整理，已处理 60 条记录，共 300 条'], 'the progress, in the words of the block');
    assert.equal(view.compaction.importHeld(), true, 'the import button waits');
    assert.ok(view.queue.rendered >= 1, 'the list of files was drawn again with the button waiting');
    assert.equal(view.queue.cleared, 0, 'the chosen files are not cleared');
    assert.equal(files.textContent, chosen, 'the files are still listed');
    assert.equal(view.timers.size, 1, 'the pass is followed');
    await view.fire();
    same(view.noticeLines(), ['正在检查任务库完整性…'], 'the step without numbers: no bar');
    await view.fire();
    assert.equal(view.timers.size, 0, 'the pass is over');
    same(view.noticeLines(), ['任务库整理完成，可重新导入文献。']);
    /* The sentence of the server says the tidying is on its way: once the pass is over it would
       contradict the line under it, so it is taken off show. */
    assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, true, 'the sentence of the server is taken off show when the pass is over');
    assert.equal(view.compaction.importHeld(), false, 'the button is let go');
    assert.equal(view.notice().classList.contains('is-over'), true);
    assert.equal(files.textContent, chosen, 'the files are still there for the next try');
    same(view.posts(), [], 'nothing was imported again by itself');
    same(view.calls.map(call => [call.method, call.url]), [['GET', STATUS], ['GET', STATUS], ['GET', STATUS]], 'only the status was read');
    same(view.toasts, []);
  });

test('the status cannot be read: only the sentence of the server, no line of progress, the button is not held', async () => {
  const view = await openPage({answer: () => { throw Object.assign(new Error('没有权限'), {status: 403}); }});
  view.S.page = 'import';
  assert.equal(view.compaction.importRefused(refusal()), true);
  await flush();
  assert.equal(view.notice().hidden, false);
  assert.equal(view.notice().querySelector('.rf-libcomp-import-said').textContent, '系统正在后台整理任务库，请稍后重试。');
  same(view.noticeLines(), []);
  assert.equal(view.compaction.importHeld(), false);
  same(view.timers.size, 0, 'nothing is followed');
  view.compaction.wake();
  await view.emit('reviewflow:workspace-changed');
  assert.equal(view.reads(), 1, 'and nothing is asked again');
});

/* How the pass ended decides the line of the import page: only a pass that ran to its end says "tidied";
   one that did not finish or stopped halfway says so; any other end (too many records for the automatic pass,
   no pass on record, a state the page does not know) says that the tidying stopped and the library is as it
   was. In every case the button is let go, the files stay and nothing is imported again by itself. */
const DONE = '任务库整理完成，可重新导入文献。';
const STOPPED = '任务库整理已停止，可重新导入文献。';
const HALTED = '任务库整理已中断，现可重新导入文献。下次打开任务时，系统将重新检查任务库。';
const END_LINES = [
  ['done', job('done', {records_total: 3, records_done: 3}), DONE],
  ['nothing to do', job('nothing_to_do'), DONE],
  ['failed', job('failed', {records_total: 9, records_done: 4, error: {code: 'library_busy', detail: 'locked'}}), STOPPED],
  ['failed without a reason', job('failed'), STOPPED],
  ['interrupted', job('interrupted', {records_total: 9, records_done: 4, error: {code: 'task_deleted'}}), HALTED],
  ['too many records for the automatic pass', job('needs_manual', {trigger: 'auto', records_total: 80214}), STOPPED],
  ['no pass on record', base(), STOPPED],
  ['a state the page does not know', {state: 'paused_by_server'}, STOPPED],
];

test('the pass is already over when the status is read: the line says how it ended, the button is not held', async () => {
  const chosen = document.getElementById('fileList').textContent;
  for (const [name, answer, line] of END_LINES) {
    const view = await openPage({answer: () => answer});
    view.S.page = 'import';
    assert.equal(view.compaction.importRefused(refusal()), true);
    await flush();
    same(view.noticeLines(), [line], name + ' (' + JSON.stringify(answer.state) + ')');
    assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, true,
      name + ': the sentence of the server (the tidying on its way) is not on show once the pass is over');
    assert.equal(view.compaction.importHeld(), false, name + ': the button is let go');
    assert.equal(view.notice().classList.contains('is-over'), true, name);
    same(view.timers.size, 0, name + ': nothing is followed');
    assert.equal(document.getElementById('fileList').textContent, chosen, name + ': the chosen files are still there');
    same(view.posts(), [], name + ': nothing was imported again by itself');
  }
});

test('the pass is followed and does not finish: the line says the tidying stopped, the button comes back, nothing is imported again',
  async () => {
    for (const [end, line] of [[job('failed', {error: {code: 'insufficient_disk_space', detail: 'x'}}), STOPPED],
      [job('interrupted', {records_total: 30, records_done: 12}), HALTED]]) {
      const answers = [];
      const view = await openPage({answer: () => answers.length ? answers.shift() : job('done')});
      /* The block of the task settings exists (its line is translated on a change of language, and the line
         of the import page with it). */
      await enter(view);
      answers.length = 0;
      answers.push(job('running', {phase: 'compact', records_total: 30, records_done: 6}), end);
      view.S.page = 'import';
      const files = document.getElementById('fileList');
      const chosen = files.textContent;
      assert.equal(view.compaction.importRefused(refusal()), true);
      await flush();
      same(view.noticeLines(), ['正在整理，已处理 6 条记录，共 30 条'], 'while the pass runs: its progress');
      assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, false, 'while the pass runs: the sentence of the server is on show');
      assert.equal(view.compaction.importHeld(), true, 'the import button waits');
      await view.fire();
      assert.equal(view.timers.size, 0, 'the pass is over: nothing more is read');
      same(view.noticeLines(), [line], 'the line says how the pass ended (' + end.state + ')');
      assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, true, 'the pass is over: the sentence of the server is taken off show');
      assert.equal(view.compaction.importHeld(), false, 'the button is let go');
      assert.equal(view.notice().classList.contains('is-over'), true);
      assert.equal(files.textContent, chosen, 'the files are still there for the next try');
      same(view.posts(), [], 'nothing was imported again by itself');
      same(view.toasts, []);
      /* A change of language says the line again in the new words, and keeps the sentence of the server away. */
      const words = key => 'EN:' + key;
      view.page.T = (key, ...args) => words(args.length ? key.replace(/\{(\d)\}/g, (_, index) => args[+index] ?? '') : key);
      view.page.RFLang.get = () => 'en';
      await view.emit('reviewflow:language-changed');
      same(view.noticeLines(), ['EN:' + line], 'translated again after a change of language');
      assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, true, 'a change of language does not bring the sentence back');
    }
  });

/* After a pass is over the person may try again while the next pass is on its way: the sentence of the
   server is on show again, with the progress under it, and goes once more when that pass is over. */
test('a second refusal after the pass was over: the sentence of the server is on show again, then taken off with the end', async () => {
  const answers = [job('failed', {error: {code: 'library_busy'}}), job('running', {phase: 'check'}), job('done', {records_total: 2, records_done: 2})];
  const view = await openPage({answer: () => answers.length > 1 ? answers.shift() : answers[0]});
  view.S.page = 'import';
  assert.equal(view.compaction.importRefused(refusal()), true);
  await flush();
  same(view.noticeLines(), [STOPPED], 'the pass was already over when its status was read');
  assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, true, 'its sentence is not on show');
  assert.equal(view.compaction.importRefused(refusal()), true, 'a second refusal');
  await flush();
  assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, false, 'the sentence of the server is back');
  assert.equal(view.notice().querySelector('.rf-libcomp-import-said').textContent, '系统正在后台整理任务库，请稍后重试。');
  same(view.noticeLines(), ['正在整理：检查记录…'], 'the pass is followed');
  assert.equal(view.compaction.importHeld(), true);
  assert.equal(view.notice().classList.contains('is-over'), false);
  await view.fire();
  assert.equal(view.timers.size, 0);
  same(view.noticeLines(), [DONE]);
  assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, true, 'and taken off again with the end');
  assert.equal(view.compaction.importHeld(), false);
});

/* Whether the pass is over is known only from its status: when the status cannot be read the sentence
   of the server stays on show, it being all the page has. */
test('the status cannot be read after a refusal: the sentence of the server stays on show', async () => {
  const view = await openPage({answer: () => { throw Object.assign(new Error('没有权限'), {status: 403}); }});
  view.S.page = 'import';
  assert.equal(view.compaction.importRefused(refusal()), true);
  await flush();
  assert.equal(view.notice().querySelector('.rf-libcomp-import-said').hidden, false);
  assert.equal(view.notice().querySelector('.rf-libcomp-import-said').textContent, '系统正在后台整理任务库，请稍后重试。');
  same(view.noticeLines(), []);
  assert.equal(view.notice().classList.contains('is-over'), false);
});

test('only the refusal of a running pass is taken; anything else is left to the page', async () => {
  const view = await openPage();
  view.S.page = 'import';
  const notIt = [refusal('library_compaction_disabled'), refusal('workflow_version_conflict'), refusal('library_compaction_in_progres'),
    Object.assign(new Error('x'), {status: 500, errorCode: 'library_compaction_in_progress'}),
    Object.assign(new Error('x'), {status: 409, code: 'library_compaction_in_progress'})];
  for (const error of notIt) {
    assert.equal(view.compaction.importRefused(error), false, JSON.stringify([error.status, error.errorCode, error.messageKey]));
  }
  assert.equal(view.notice(), null, 'no notice was put in the page');
  same(view.calls, []);
  /* The key alone (a server that names the message but not the code) is enough. */
  assert.equal(view.compaction.importRefused(Object.assign(new Error('系统正在后台整理任务库，请稍后重试。'), {status: 409, messageKey: 'library_compaction_in_progress'})), true);
  assert.equal(view.notice().hidden, false);
});

test('leaving the import page while the pass runs: nothing is read meanwhile; back on the page it is read and the end is shown', async () => {
  const answers = [job('running', {phase: 'check'}), job('running', {phase: 'check'}), job('done', {records_total: 5, records_done: 5})];
  const view = await openPage({answer: () => answers.length > 1 ? answers.shift() : answers[0]});
  view.S.page = 'import';
  view.compaction.importRefused(refusal());
  await flush();
  same(view.noticeLines(), ['正在整理：检查记录…']);
  assert.equal(view.timers.size, 1);
  view.S.page = 'screen';
  await view.emit('reviewflow:workspace-changed');
  same(view.timers.size, 0, 'left: the planned read is dropped');
  assert.equal(view.compaction.importHeld(), true, 'the import still waits');
  view.S.page = 'import';
  await view.emit('reviewflow:workspace-changed');
  assert.equal(view.timers.size, 1, 'back: read again at once, then follow on');
  await view.fire();
  await view.fire();
  same(view.noticeLines(), ['任务库整理完成，可重新导入文献。']);
  assert.equal(view.compaction.importHeld(), false);
  same(view.timers.size, 0);
});

test('another task while the import waits: the notice goes and the button is let go', async () => {
  const view = await openPage({answer: () => job('running', {phase: 'size', records_total: 9})});
  view.S.page = 'import';
  view.compaction.importRefused(refusal());
  await flush();
  assert.equal(view.compaction.importHeld(), true);
  view.S.task = {task_id: 'NEXT'};
  await view.emit('reviewflow:task-context-changed');
  assert.equal(view.notice().hidden, true);
  assert.equal(view.compaction.importHeld(), false);
  same(view.timers.size, 0);
});

test('a second refusal while the first is followed starts afresh; the notice goes when the import is pressed again', async () => {
  const view = await openPage({answer: () => job('running', {phase: 'backup', records_total: 4})});
  view.S.page = 'import';
  view.compaction.importRefused(refusal());
  await flush();
  same(view.noticeLines(), ['正在备份任务库…']);
  view.page.api = async (url, init = {}) => { view.calls.push({url, method: 'GET', body: undefined}); throw new Error('读不到'); };
  view.compaction.importRefused(Object.assign(new Error('系统正在后台整理任务库，请稍后重试。'), {status: 409, errorCode: 'library_compaction_in_progress'}));
  await flush();
  same(view.noticeLines(), [], 'the second refusal: read again, and this time nothing came');
  assert.equal(view.compaction.importHeld(), false);
  same(view.timers.size, 0);
  await document.getElementById('ioImportStart').dispatchEvent({type: 'click'});
  assert.equal(view.notice().hidden, true, 'a new try: the notice of the old refusal goes');
  assert.equal(view.compaction.importHeld(), false);
});

test('without the upload box of the import page the refusal is left to the page', async () => {
  const view = await openPage();
  document.getElementById('io-upload').remove();
  view.S.page = 'import';
  assert.equal(view.compaction.importRefused(refusal()), false);
  same(view.calls, []);
});
