'use strict';
/*
 * Saving one conflict of the adjudication page: the save asks for "only this
 * one", and when the server answers with just the saved row and the summary,
 * the list row, the counts and the remaining total update in place — the whole
 * session is not fetched again. When the server answers with the whole session
 * (the switch is off), the page recognizes it and replaces its copy wholesale,
 * and stays usable. The original screening decisions appear only after the
 * arbitrator has concluded, and then each screener carries their own tags.
 * The arbitrator's own reason of the saved row lands in the row data, so the
 * reasons group can filter by it.
 *
 * The page scripts run on a small fake page the same way the list and filter
 * suites do: reading_filters.js and the workspace part of reading_workspace.js
 * come from the files, arbitration_reader.js is driven the way the page drives
 * it, and the session requests are answered from memory.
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

const MY_REASON = '只属于我的仲裁理由';
/* What only the two screeners could ever have said. */
const SCREENER_A = '筛选员密名甲';
const SCREENER_B = '筛选员密名乙';
const SCREENER_REASON = '只有筛选员看得见的理由';
const SCREENER_TAG_A = '只有筛选员甲打过的标签';
const SCREENER_TAG_B = '只有筛选员乙打过的标签';

const WORDS = {
  'reading.all': '全部文献',
  'reading.filter_arbitration_reason': '仲裁理由',
  'desk.count': '{0} / {1} 篇',
};

const poison = item => Object.assign(item, {
  screener_reasons: [SCREENER_REASON],
  screener_tags: [SCREENER_TAG_A, SCREENER_TAG_B],
});
const SESSION_ONE = () => ({
  stage: 'stage1', status: 'open', snapshot_id: null,
  summary: {total: 5, decided: 3, remaining: 2},
  screeners: [SCREENER_A, SCREENER_B],
  items: [
    poison({zotero_key: 'K1', title: 'Conflict one', year: 2020, journal: 'The Lancet', doi: '10.1/k1',
      abstract: 'One abstract.', authors: 'Ada', item_type: 'Journal Article', status: 'pending'}),
    poison({zotero_key: 'K2', title: 'Conflict two', year: 2021, journal: 'BMJ', doi: '',
      abstract: '', authors: 'Grace', item_type: 'Journal Article', status: 'decided',
      decision: 'include', reason: '', decided_at: '2026-12-12T10:00:00'}),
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
/* The whole-session answer of an old server (the switch is off): the session
   with the saved row, and — so the wholesale replacement is observable — one
   earlier title that only this answer carries. */
const WHOLE_SESSION = () => {
  const data = SESSION_ONE();
  data.items = data.items.map(item => item.zotero_key === 'K1'
    ? Object.assign(item, {status: 'decided', decision: 'include', decided_at: 'now'}) : item);
  data.items = data.items.map(item => item.zotero_key === 'K2'
    ? Object.assign(item, {title: 'Conflict two (renamed by the answer)'}) : item);
  data.summary = {total: 5, decided: 4, remaining: 1};
  return data;
};
const revealFor = key => ({zotero_key: key, decision: 'exclude', reason: MY_REASON, decided_at: '2026-12-12',
  screeners: [{name: SCREENER_A, decision: 'include', tags: [SCREENER_TAG_A]},
    {name: SCREENER_B, decision: 'exclude', reason: SCREENER_REASON, tags: [SCREENER_TAG_B]}]});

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
async function openPage({data = SESSION_ONE(), itemOnlyAnswer = true} = {}) {
  const store = new Map();
  const apiCalls = [];
  const reveals = [];
  const answers = (url, init = {}) => {
    if (url.includes('/reason-library')) return {entries: []};
    if (url.includes('/screening-arbitrations/session/item') && init.method === 'POST') {
      const body = init.body;
      const source = data.items.find(item => item.zotero_key === body.zotero_key);
      const saved = Object.assign({}, source, {status: 'decided', decision: body.decision, decided_at: 'now'});
      if (body.decision === 'exclude') saved.reason = body.reason || '';
      const reveal = revealFor(body.zotero_key);
      reveal.decision = body.decision;
      reveals.push(reveal);
      if (body.item_only && itemOnlyAnswer) {
        /* 只要这一条：整份载荷带队列，这里把队列拿掉、把这一条放进来。 */
        return {stage: data.stage, status: data.status, snapshot_id: data.snapshot_id,
          summary: {total: 5, decided: 4, remaining: 1}, item: saved, reveal};
      }
      const whole = WHOLE_SESSION();
      whole.items = whole.items.map(item => item.zotero_key === body.zotero_key
        ? Object.assign({}, item, {status: 'decided', decision: body.decision, decided_at: 'now',
            reason: body.reason || item.reason}) : item);
      whole.item = {zotero_key: body.zotero_key, status: 'decided'};
      whole.reveal = reveal;
      return whole;
    }
    if (url.includes('/screening-arbitrations/session/reveal')) {
      const key = new URLSearchParams(url.split('?')[1]).get('zotero_key');
      return revealFor(key);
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
      const sent = {...init, body: init.body ? JSON.parse(JSON.stringify(init.body)) : undefined};
      apiCalls.push({url, ...sent});
      return answers(url, sent);
    },
    apiRequest: async (url, init = {}) => {
      const sent = {...init, body: init.body ? JSON.parse(JSON.stringify(init.body)) : undefined};
      apiCalls.push({url, ...sent});
      return answers(url, sent);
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
  const rowWords = () => rows().map(row => {
    const word = row.children.find(child => child.tag === 'small');
    return word ? word.textContent.split(' · ').pop() : '';
  });
  const statusSelect = () => under(body, '.rf-reading-list')[0].querySelector('.rf-reading-filters')
    .children.find(child => child.tag === 'select');
  const statusOptions = () => statusSelect().options.map(option => option.textContent);
  const progressText = () => under(body, 'progress')[0].attrs['aria-label'];
  const badge = () => document.getElementById('rf-arbitration-position').textContent;
  const cardButton = label => {
    const card = under(body, '#rf-arbitration-card')[0];
    return card ? card.querySelectorAll('button').find(button => button.textContent === label) : null;
  };
  const excludeWithReason = async reason => {
    cardButton('排除3').dispatchEvent({type: 'click'});
    await flush();
    const select = document.getElementById('rf-arbitration-reason');
    select.value = '__custom__';
    select.dispatchEvent({type: 'change'});
    await flush();
    const custom = document.getElementById('rf-arbitration-custom');
    custom.value = reason;
    custom.dispatchEvent({type: 'input'});
    await flush();
    document.getElementById('rf-arbitration-confirm').dispatchEvent({type:'click'});
    await flush();
  };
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
  const wholePageText = () => body.textContent;
  await flush();
  return {page, S, apiCalls, reveals, body, list, rows, rowKeys, rowWords, statusSelect, statusOptions,
    progressText, badge, cardButton, excludeWithReason, openConditions, optionsOf, wholePageText};
}

/* ------------------------------------------------------------------ */

test('saving asks for only this one, and the row, counts and summary update in place without a refetch', async () => {
  const view = await openPage();
  view.body.querySelector('#rf-arbitration-include').dispatchEvent({type:'click'});
  view.body.querySelector('#rf-arbitration-confirm').dispatchEvent({type:'click'});
  await flush();
  const post = view.apiCalls.find(call => call.url.includes('/screening-arbitrations/session/item'));
  assert.ok(post, 'the save was sent');
  assert.equal(post.body.item_only, true, 'the save says it wants only this one');
  assert.equal(post.body.decision, 'include');
  const after = view.apiCalls.slice(view.apiCalls.indexOf(post) + 1);
  assert.deepEqual(after, [], 'nothing is fetched again after the save');
  assert.deepEqual(view.rowWords(), ['已裁决·纳入', '已裁决·纳入', '已裁决·排除', '已生效', '待裁决'],
    'the saved row speaks its new word, the others stay as they were');
  assert.equal(view.rows().length, 5, 'the session keeps every row');
  assert.ok(view.progressText().includes('剩余 1'), view.progressText());
  assert.equal(view.badge(), '5 / 5', 'the pager advances to the next pending article');
  assert.deepEqual(view.statusOptions(), ['全部文献 · 5', '待裁决 · 1', 'desk.draft · 0', '已裁决 · 4'],
    'the status options recount in place');
});

test('saving an exclusion puts the own reason on the row and into the reasons group', async () => {
  const view = await openPage();
  const freshReason = '只属于这条排除的新理由';
  /* Walk to the fifth row first, the way the user would. */
  await view.rows()[4].dispatchEvent({type: 'click'});
  await flush();
  await view.excludeWithReason(freshReason);
  const post = view.apiCalls.find(call => call.url.includes('/screening-arbitrations/session/item'));
  assert.equal(post.body.zotero_key, 'K5', 'the save was for the row on show');
  assert.equal(post.body.decision, 'exclude');
  assert.equal(post.body.reason, freshReason, 'the typed reason travels with the save');
  assert.equal(view.rowKeys()[4], 'Conflict five', 'the saved conflict is the fifth row');
  assert.equal(view.rowWords()[4], '已裁决·排除', 'the saved row speaks its new word');
  const groups = await view.openConditions();
  const reasons = view.optionsOf(groups['仲裁理由']).map(option => [option.text, option.count]);
  assert.deepEqual(reasons, [[MY_REASON, '1'], [freshReason, '1']],
    'the reasons group holds the fresh reason next to the earlier one');
  const fresh = view.optionsOf(groups['仲裁理由']).find(option => option.text === freshReason);
  fresh.input.checked = true;
  fresh.input.dispatchEvent({type: 'change'});
  await flush();
  assert.deepEqual(view.rowKeys(), ['Conflict five'], 'the fresh reason filters to its own row');
});

test('a whole-session answer is recognized and replaces the page wholesale, and stays usable', async () => {
  const view = await openPage({itemOnlyAnswer: false});
  view.body.querySelector('#rf-arbitration-include').dispatchEvent({type:'click'});
  view.body.querySelector('#rf-arbitration-confirm').dispatchEvent({type:'click'});
  await flush();
  const post = view.apiCalls.find(call => call.url.includes('/screening-arbitrations/session/item'));
  assert.equal(post.body.item_only, true, 'the save still asks for only this one');
  assert.deepEqual(view.rowKeys(), ['Conflict one', 'Conflict two (renamed by the answer)', 'Conflict three',
    'Conflict four', 'Conflict five'], 'the answer items replace the page wholesale');
  assert.equal(view.rowWords()[0], '已裁决·纳入', 'the saved row shows its new word');
  assert.ok(view.progressText().includes('剩余 1'), view.progressText());
  assert.equal(view.badge(), '5 / 5');
  assert.equal(view.rows().length, 5, 'the page stays usable');
});

test('the original screening decisions appear only after the conclusion, with each screener tags', async () => {
  const view = await openPage();
  assert.equal(view.body.querySelector('#rf-arbitration-reveal'), null,
    'no reveal panel before a conclusion');
  for (const secret of [SCREENER_A, SCREENER_B, SCREENER_REASON, SCREENER_TAG_A, SCREENER_TAG_B]) {
    assert.ok(!view.wholePageText().includes(secret), `the page leaks screener content: ${secret}`);
  }
  view.body.querySelector('#rf-arbitration-include').dispatchEvent({type:'click'});
  view.body.querySelector('#rf-arbitration-confirm').dispatchEvent({type:'click'});
  await flush();
  await view.rows()[0].dispatchEvent({type:'click'});
  await flush();
  const reveal = view.body.querySelector('#rf-arbitration-reveal');
  assert.ok(reveal, 'the reveal panel appears after the conclusion');
  const text = reveal.textContent;
  for (const shown of [SCREENER_A, '纳入', SCREENER_B, '排除']) {
    assert.ok(text.includes(shown), `the reveal panel is missing: ${shown}`);
  }
  /* Each screener of the answer carries their own tags (what the panel shows
     of them is the tags task's business — this page only must not show them
     before a conclusion). */
  const saved = view.reveals[0];
  assert.deepEqual(saved.screeners.map(screener => [screener.name, screener.decision, screener.tags]),
    [[SCREENER_A, 'include', [SCREENER_TAG_A]], [SCREENER_B, 'exclude', [SCREENER_TAG_B]]],
    'the reveal of the saved row carries each screener own tags');
  /* The reason a screener wrote is drawn under their line once the conclusion is made;
     the first screener included without one, so their line has none. */
  const lines = reveal.querySelectorAll('li');
  assert.equal(lines[1].querySelector('.rf-arbitration-screener-reason').textContent, SCREENER_REASON,
    'the reason of the second screener is on its own line under their name');
  assert.equal(lines[0].querySelector('.rf-arbitration-screener-reason'), null,
    'no reason line for a screener who gave none');
});
