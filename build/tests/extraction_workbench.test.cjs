'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../../custom_frontend/extraction_workbench.js'), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));

function mountExtraction() {
  const elements = new Map(), events = new Map(), pending = [];
  function el(tag, attrs = {}, ...children) {
    const listeners = new Map();
    const node = {
      tag, children, value: '', dataset: {},
      get options() { return this.children; },
      set textContent(value) { this.children = []; this.text = value; },
      get textContent() { return this.text || ''; },
      append(...nodes) { this.children.push(...nodes); },
      appendChild(n) { this.append(n); }, after() {}, focus() {},
      closest() { return {}; },
      replaceChildren(...nodes) { this.children = nodes; },
      setAttribute(name, value) { this[name] = value; }, removeAttribute(name) { delete this[name]; },
      querySelectorAll() { return []; }, querySelector() { return null; },
      addEventListener(name, fn) { listeners.set(name, fn); },
      fire(name) { listeners.get(name)?.({target: this}); }
    };
    Object.assign(node, attrs);
    if (attrs.id) elements.set(attrs.id, node);
    return node;
  }
  const S = {task: {task_id: 'A'}, user: {user_id: 3}, screener: 'Pat', page: 'bench',
    cbQueue: [{zotero_key: 'K1', title: 'First report'}], cbIdx: 0};
  let repaint;
  const document = {head: el('head'), getElementById: id => elements.get(id),
    createElement: el, querySelector: () => ({}),
    addEventListener(name, fn) { events.set(name, fn); }};
  el('div', {id: 'cbForms'});
  const page = {document, el, S, T: key => key, taskApi: () => '/tasks/' + S.task.task_id,
    api: url => new Promise((resolve, reject) => pending.push({url, resolve, reject})),
    MutationObserver: class { constructor(cb) { repaint = cb; } observe() {} }};
  page.window = page;
  vm.runInNewContext(script, page, {filename: 'extraction_workbench.js'});
  const select = elements.get('rfXTpl');
  return {S, pending, draft: page.WorkflowExtraction, body: elements.get('rfExtractBody'), fire: name => events.get(name)({detail: 'bench'}), repaint, select,
    choices: () => select.options.map(item => item.value).filter(Boolean)};
}
const templates = template_id => ({templates: [{template_id, fields: [], effect_measure: 'RR'}]});

test('The obsolete request finishing first cannot cancel the current list of study designs', async () => {
  const p = mountExtraction();
  p.fire('reviewflow:coding-loaded');
  assert.equal(p.pending.length, 2);
  p.pending[0].resolve(templates('outdated'));
  await flush();
  assert.deepEqual(p.choices(), []);
  p.pending[1].resolve(templates('rct_binary'));
  await flush();
  assert.deepEqual(p.choices(), ['rct_binary']);
  p.fire('reviewflow:workspace-changed');
  assert.equal(p.pending.length, 2, 'a successful list is cached');
});

test('An older failure cannot erase designs or the selection after a successful response', async () => {
  const p = mountExtraction();
  p.fire('reviewflow:workspace-changed');
  assert.equal(p.pending.length, 2);
  p.pending[1].resolve(templates('rct_binary'));
  await flush();
  p.select.value = 'rct_binary';
  p.select.fire('change');
  p.pending[0].reject(new Error('old request failed'));
  await flush();
  assert.deepEqual(p.choices(), ['rct_binary']);
  assert.equal(p.select.value, 'rct_binary');
});

test('An article repaint does not invalidate a template request but a task change does', async () => {
  const p = mountExtraction();
  p.S.task = {task_id: 'B'};
  p.fire('reviewflow:task-context-changed');
  p.pending[0].resolve(templates('old-task'));
  await flush();
  assert.deepEqual(p.choices(), []);
  p.fire('reviewflow:coding-loaded');
  assert.equal(p.pending[1].url, '/tasks/B/extraction/templates');
  p.S.cbQueue = [{zotero_key: 'K2', title: 'Second report'}];
  p.repaint();
  p.pending[1].resolve(templates('rct_binary'));
  await flush();
  assert.deepEqual(p.choices(), ['rct_binary']);
});

test('Loading study designs is clean and an actual template change is guarded until discarded', async () => {
  const p = mountExtraction();
  p.pending[0].resolve(templates('rct_binary'));
  await flush();
  assert.equal(p.draft.dirty(), false);
  p.select.value = 'rct_binary';
  p.select.fire('change');
  p.body.fire('change');
  assert.equal(p.draft.dirty(), true);
  p.fire('reviewflow:coding-loaded');
  await flush();
  assert.equal(p.draft.dirty(), true, 'the same article still has its selection');
  p.draft.discard();
  assert.equal(p.draft.dirty(), false);
  assert.equal(p.select.value, '');
});
