'use strict';
/*
 * Another arbitrator of the team makes a reference take effect while this page
 * is open. The server does not announce it (a seal is not a vote), so the page
 * watches the team progress (the read-only answer the team panel already polls:
 * the line of the other arbitrator changes when they archive) and reopens the
 * session when something changed and when the save of a page was refused
 * because of it. Neither may cost the arbitrator the reason they are typing:
 *  - the reference on show is unchanged: the card is not drawn again (same
 *    input, same text, same focus); the list, the counts and the footer follow;
 *  - the reference that took effect says so in the list with its own word, and
 *    a reference the arbitrator had not decided leaves the list with the counts;
 *  - nothing changed in the answer: nothing is touched and nothing is said;
 *  - the reference being typed on was the one that took effect: the save is
 *    refused, the page reloads and the typed text is shown, never dropped;
 *  - what this page archived itself, what it had archived and waiting, and
 *    what was in effect when the page opened are not named as someone else's;
 *  - an answer asked for before this page wrote something is dropped;
 *  - a failed ask says nothing;
 *  - a tab in front looks at the team every fifteen seconds and reopens the
 *    session only when something changed there; a tab in the background does
 *    not look, and coming back to the tab reopens the session at once.
 * The page scripts run on the small fake page the list, filter, save and card
 * suites drive; the session requests are answered from memory.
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
const panelFile = read('arbitration_pending.js');
const vocabulary = read('interface_locale.js');
const arabicSource = read('arabic_locale.js');
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 8; i += 1) await settle(); };

/* What only the two screeners could ever have said. */
const SCREENER_A = '筛选员密名甲';
const SCREENER_B = '筛选员密名乙';
const SCREENER_REASON = '只有筛选员看得见的理由';
const TYPED = '样本太小，而且结局不是事先登记的那一个';
const FINALIZED_NOTE = '该条目的仲裁已生效，不能改判。';
const PEER_WORD = '其他裁决员已确认生效';
const OWN_WORD = '已生效';
const KEPT_NOTE = '已保留正在编辑的理由，可复制以下内容。';
const TOLD = '其他裁决员已确认 1 条裁决生效，列表已更新。';
const PENDING_SENTENCE = count => `有 ${count} 条已归档的仲裁尚未在团队流程中生效。`;

const row = (key, title, year, extra = {}) => Object.assign({
  zotero_key: key, title, year, journal: 'BMJ', doi: '', abstract: '', authors: 'Ada',
  item_type: 'Journal Article', status: 'pending',
}, extra);
const decided = (key, title, year, extra = {}) => row(key, title, year,
  {status: 'decided', decision: 'include', decided_at: '2026-12-12T10:00:00', ...extra});
const session = (items, summary, extra = {}) => Object.assign({
  stage: 'stage1', status: 'open', snapshot_id: null, summary, items,
  workflow: {sealed: [], pending: {}, error: null, unavailable: null, pending_groups: []},
}, extra);
/* The queue of this arbitrator: one reference already in effect when the page
   opened, one they decided, two waiting. The second is the one on show. */
const OPEN = () => session([
  decided('K0', 'Conflict zero', 2018, {finalized: true}),
  decided('K1', 'Conflict one', 2020),
  row('K2', 'Conflict two', 2021),
  row('K3', 'Conflict three', 2022),
], {total: 4, decided: 2, remaining: 2});
/* The same queue after the other arbitrator archived: the reference decided
   the same way is in effect and stays, the waiting one they decided is gone,
   the one on show is untouched. */
const AFTER = () => session([
  decided('K0', 'Conflict zero', 2018, {finalized: true}),
  decided('K1', 'Conflict one', 2020, {finalized: true}),
  row('K2', 'Conflict two', 2021),
], {total: 3, decided: 2, remaining: 1});
/* Both waiting references were decided by the other arbitrator: they leave. */
const GONE = () => session([
  decided('K0', 'Conflict zero', 2018, {finalized: true}),
  decided('K1', 'Conflict one', 2020),
], {total: 2, decided: 2, remaining: 0});
/* Everything decided, nothing in effect yet: the archive can go through. */
const READY = () => session([
  decided('K0', 'Conflict zero', 2018, {finalized: true}),
  decided('K1', 'Conflict one', 2020),
  decided('K2', 'Conflict two', 2021, {decision: 'exclude', reason: TYPED}),
  decided('K3', 'Conflict three', 2022),
], {total: 4, decided: 4, remaining: 0});
const ARCHIVED = () => session(READY().items.map(item => ({...item, finalized: true})),
  {total: 4, decided: 4, remaining: 0}, {status: 'completed', snapshot_id: 9,
    workflow: {sealed: ['K1', 'K2', 'K3'], pending: {}, error: null, unavailable: null, pending_groups: []}});
/* An archived adjudication that waits for a screener, and the same once that
   screener voted: the page's own archive took effect, nobody else did it. */
const WAITING = (done) => session([decided('K1', 'Conflict one', 2020, done ? {finalized: true} : {})],
  {total: 1, decided: 1, remaining: 0}, {status: 'completed', snapshot_id: 8,
    workflow: done
      ? {sealed: ['K1'], pending: {}, error: null, unavailable: null, pending_groups: []}
      : {sealed: [], pending: {K1: 'pending_screening'}, error: null, unavailable: null,
        pending_groups: [{reason: 'pending_screening', code: null, keys: ['K1']}]}});
/* An archived session with two references waiting for a screener; done names the ones
   that took effect since (the footer count of the page, and its panel, follow). */
const WAITING_TWO = (firstDone, secondDone = false) => {
  const waiting = [];
  if (!firstDone) waiting.push('K1');
  if (!secondDone) waiting.push('K2');
  return session([
    decided('K1', 'Conflict one', 2020, {finalized: firstDone}),
    decided('K2', 'Conflict two', 2021, {finalized: secondDone}),
    decided('K3', 'Conflict three', 2022, {finalized: true}),
  ], {total: 3, decided: 3, remaining: 0}, {status: 'completed', snapshot_id: 8,
    workflow: {sealed: ['K3'], pending: Object.fromEntries(waiting.map(key => [key, 'pending_screening'])),
      error: null, unavailable: null,
      pending_groups: waiting.length ? [{reason: 'pending_screening', code: null, keys: waiting}] : []}});
};
const refusal = () => Object.assign(new Error(FINALIZED_NOTE), {status: 409,
  errorCode: 'arbitration_item_finalized', messageKey: 'team.arbitration_item_finalized', params: {}});
/* The answer of the team progress (what the team panel polls): one line per member with
   the summary of their adjudication sessions. The other arbitrator is still working. */
const PEER_OPEN = {completed: 3, total: 3, status: 'open', updated_at: '2026-12-13T10:00:00'};
const PEER_ARCHIVED = {completed: 3, total: 3, status: 'completed', updated_at: '2026-12-13T10:05:00'};
const teamOf = (data, other = PEER_OPEN) => ({team: true, members: [
  {username: '裁决员', arbitration: {stage1: {completed: data.summary.decided, total: data.summary.total,
    status: data.status, updated_at: '2026-12-13T10:00:01'},
  stage2: {completed: 0, total: 0, status: null, updated_at: null}}},
  {username: '另一个裁决员', arbitration: {stage1: other,
    stage2: {completed: 0, total: 0, status: null, updated_at: null}}},
]});

/* ---------- the sentences of this slice in the dictionaries ---------- */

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

test('the three new sentences are translated in the ten interface languages and in Arabic', () => {
  const arabic = arabicDictionary();
  for (const source of [PEER_WORD, TOLD.replace(' 1 条', ' {0} 条'), KEPT_NOTE]) {
    const cells = cellsOf(source);
    assert.equal(cells.length, 10, source);
    assert.equal(cells[0], source, `the dictionary row starts with its Chinese sentence: ${source}`);
    assert.equal(new Set(cells).size, 10, `no two languages share one wording: ${source}`);
    assert.ok(cells.every(cell => typeof cell === 'string' && cell.trim()), source);
    assert.ok(typeof arabic[source] === 'string' && arabic[source].trim(), `no Arabic for: ${source}`);
    assert.ok(!/^[\u4e00-\u9fff]+$/.test(arabic[source]), `the Arabic cell is not the Chinese sentence: ${source}`);
  }
  assert.equal(cellsOf(PEER_WORD)[1], 'In effect by someone else');
  assert.ok(cellsOf(PEER_WORD)[1].startsWith(cellsOf(OWN_WORD)[1]),
    'the new word keeps the word the list already uses for what is in effect');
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

/* ---------- one arbitration page with the workspace on it ---------- */
let document = null;
async function openPage({data = OPEN(), stage2 = null, visible, library = null, withPanel = false} = {}) {
  const store = new Map();
  const apiCalls = [];
  const toasts = [];
  const timers = [];
  const cleared = [];
  const listeners = {};
  /* What the server holds: the answer of each stage, what a write answers or
     throws, and a promise a request waits for before it is answered. */
  const state = {stage1: data, stage2, onPost: null, holdSession: null, holdPost: null, down: false, noTeam: false,
    team: teamOf(data)};
  const answers = (url, init = {}) => {
    if (url.endsWith('/team-progress')) {
      if (state.noTeam) throw Object.assign(new Error('no team here'), {status: 403});
      return state.team;
    }
    if (url.includes('/reason-library')) {
      if (!library) throw Object.assign(new Error('no reason library'), {status: 503});
      return library;
    }
    if (url.includes('/screening-arbitrations/session/reveal')) {
      const key = new URLSearchParams(url.split('?')[1]).get('zotero_key');
      return {zotero_key: key, decision: 'include', reason: '', decided_at: '2026-12-12',
        screeners: [{name: SCREENER_A, decision: 'include'},
          {name: SCREENER_B, decision: 'exclude', reason: SCREENER_REASON}]};
    }
    if ((init.method || 'GET') === 'POST') {
      if (state.onPost) return state.onPost(url, init.body);
      const item = state.stage1.items.find(entry => entry.zotero_key === init.body.zotero_key);
      return {item: {...item, status: 'decided', decision: init.body.decision, reason: init.body.reason || ''},
        summary: state.stage1.summary};
    }
    if (state.down) throw Object.assign(new Error('the server is away'), {status: 503});
    return url.includes('stage=stage2') ? state.stage2 : state.stage1;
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
    activeElement: null, body, visibilityState: visible ? 'visible' : 'hidden',
    hasFocus: () => state.focused !== false,
    createElement: node, createElementNS: (_, tag) => node(tag),
    createTextNode: textContent => Object.assign(node('#text'), {textContent}),
    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    addEventListener(type, handler) { (listeners[type] ||= []).push(handler); },
  };
  const page = {
    console, document, el, setTimeout, clearTimeout, crypto: {},
    matchMedia: () => ({matches: true, addEventListener() {}}),
    localStorage: {getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, String(value)),
      removeItem: key => store.delete(key)},
    sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    addEventListener(type, handler) { (listeners[type] ||= []).push(handler); },
    S, runtimeMode: 'server', mergeBusy: false,
    WorkflowControls: {settings: () => ({task_kind: 'team'}), registerDraft: () => {}, error: () => {}},
    taskApi: () => '/api/tasks/task-9',
    go: async () => true,
    toast: (message, kind) => toasts.push([message, kind]),
    /* The page's own timer: recorded here, fired by the test. */
    setInterval: (fire, every) => { timers.push({fire, every, id: timers.length + 1}); return timers.length; },
    clearInterval: id => cleared.push(id),
    screenTitle: (item, _score, tooltipId) => el('h3', {class: 'scr-title', title: tooltipId,
      text: item.title, 'data-rf-verbatim': ''}),
    DEC_LABEL: {include: '纳入', exclude: '排除'},
    RFServerMessage: (key, params = {}) => key === 'team.arbitration_item_finalized' ? FINALIZED_NOTE
      : key === 'team.arbitration_seal_pending' ? PENDING_SENTENCE(params.n) : null,
    RFModalActive: () => false,
    AbortController: class { constructor() { this.signal = {}; } abort() {} },
    URL: {revokeObjectURL() {}, createObjectURL: () => 'blob:x'},
    URLSearchParams,
    api: async (url, init = {}) => {
      if (url.endsWith('/session/personal')) {
        return {version:init.body.version + 1};
      }
      apiCalls.push({url, method: init.method || 'GET', body: init.body});
      /* The answer is what the server holds at the moment of the question. */
      const answer = answers(url, init);
      let wait = null;
      if ((init.method || 'GET') === 'GET' && url.includes('/screening-arbitrations/session?')) {
        wait = state.holdSession; state.holdSession = null;
      } else if ((init.method || 'GET') === 'POST') {
        wait = state.holdPost; state.holdPost = null;
      }
      return wait ? wait.then(() => answer) : answer;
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
  const list = () => under(body, 'ol.rf-reading-records')[0];
  const rows = () => list().children.map(entry => entry.children[0]);
  const rowTexts = () => rows().map(row => row.textContent);
  const rowStates = () => rows().map(row => row.dataset.status);
  const statusOptions = () => under(body, '.rf-reading-filters')[0].children.find(child => child.tag === 'select')
    .options.map(option => option.textContent);
  const progress = () => under(body, 'progress')[0].attrs['aria-label'];
  const card = () => under(body, '#rf-arbitration-card')[0] || null;
  const cardTitle = () => under(card(), '.scr-title')[0].textContent;
  const reasonBox = () => under(body, '#rf-arbitration-reason')[0] || null;
  const kept = () => under(body, '#rf-arbitration-kept')[0] || null;
  /* The refusal line of the page (the card carries a hidden note status with the same role). */
  const alert = () => under(body, '.mp-error')[0] || null;
  const buttonIn = (scope, text) => under(scope, 'button').find(entry => entry.textContent === text) || null;
  const click = target => target.dispatchEvent({type: 'click'});
  const type = text => {
    const box = reasonBox();
    box.value = text;
    box.listeners.input[0]({type: 'input'});
  };
  const badge = () => document.getElementById('rf-arbitration-position').textContent;
  const stageSelect = () => under(body, '#rf-arbitration-stage')[0];
  /* The count of what has not taken effect yet and its panel (the file of the earlier slice). */
  const trigger = () => under(body, '#rf-arbitration-pending-toggle')[0] || null;
  const panel = () => under(body, '#rf-arbitration-pending')[0] || null;
  const panelRows = () => (panel() ? under(panel(), '.rf-arbitration-pending-title') : [])
    .map(title => title.textContent);
  /* The way the page asks again on its own. */
  const ask = async () => {
    const changed = await page.RFArbitrationReader.refresh();
    await flush();
    return changed;
  };
  const look = async () => {
    const changed = await page.RFArbitrationReader.look();
    await flush();
    return changed;
  };
  const sessionGets = () => apiCalls.filter(call => call.method === 'GET'
    && call.url.includes('/screening-arbitrations/session?')).length;
  const looks = () => apiCalls.filter(call => call.url.endsWith('/team-progress')).length;
  await flush(); /* the session load, the mount of the workspace and the first draw */
  return {page, S, state, apiCalls, toasts, timers, cleared, listeners, body, rows, rowTexts, rowStates,
    statusOptions, progress, card, cardTitle, reasonBox, kept, alert, buttonIn, click, type, badge, ask,
    sessionGets, stageSelect, look, looks, trigger, panel, panelRows};
}

/* ------------------------------------------------------------------ */

test('another arbitrator makes a reference take effect: the reason being typed stays, in the same input, with the focus', async () => {
  const view = await openPage();
  assert.equal(view.cardTitle(), 'Conflict two', 'the page starts on the first reference waiting');
  view.click(view.buttonIn(view.card(), '排除3'));
  view.type(TYPED);
  const box = view.reasonBox(), card = view.card(), stageSelect = view.stageSelect();
  assert.equal(document.activeElement, box, 'the arbitrator is typing in the reason');
  view.state.stage1 = AFTER();
  assert.equal(await view.ask(), true, 'the page reports that the answer changed');
  assert.equal(view.reasonBox(), box, 'the input is not drawn again');
  assert.equal(view.card(), card, 'the card is not drawn again');
  assert.notEqual(view.stageSelect(), stageSelect, 'the bar around it is');
  assert.equal(box.value, TYPED, 'the typed text is still in the input');
  assert.equal(box.disabled, false, 'the input stays usable');
  assert.equal(document.activeElement, box, 'the focus never leaves the input');
  assert.equal(view.cardTitle(), 'Conflict two', 'the arbitrator stays on the reference they were typing for');
  assert.equal(view.badge(), '3 / 3', 'the position follows the shorter list');
  assert.equal(view.card().querySelector('#rf-arbitration-confirm').disabled, false, 'the save can still be pressed');
  assert.equal(view.sessionGets(), 2, 'one question was asked, nothing else');
  assert.equal(view.apiCalls.filter(call => call.method === 'POST').length, 0, 'nothing was written');
});

test('the row of the reference that took effect says whose doing it was; a reference the arbitrator had not decided leaves', async () => {
  const view = await openPage();
  assert.deepEqual(view.rowTexts(), [
    'Conflict zero2018 · 已生效', 'Conflict one2020 · 已裁决·纳入', 'Conflict two2021 · 待裁决',
    'Conflict three2022 · 待裁决']);
  assert.deepEqual(view.rowStates(), ['finalized', 'include', 'pending', 'pending']);
  view.state.stage1 = AFTER();
  await view.ask();
  assert.deepEqual(view.rowTexts(), [
    'Conflict zero2018 · 已生效', `Conflict one2020 · ${PEER_WORD}`, 'Conflict two2021 · 待裁决'],
    'the reference made effective by the other arbitrator is named as such, the one in effect before is not');
  assert.deepEqual(view.rowStates(), ['finalized', 'peer', 'pending']);
  assert.equal(view.rowTexts().join(' ').includes(SCREENER_A), false, 'no screener is named');
  assert.equal(view.rowTexts().join(' ').includes(SCREENER_REASON), false, 'no screener reason is shown');
  assert.deepEqual(view.toasts, [[TOLD, 'info']], 'one line says what happened; it takes no focus');
  assert.equal(document.activeElement?.tag, 'h2', 'nothing was focused by the change');
});

test('the counts follow the new answer: the narrowing options, the progress and the position', async () => {
  const view = await openPage();
  assert.deepEqual(view.statusOptions(), ['reading.all · 4', '待裁决 · 2', 'desk.draft · 0', '已裁决 · 2']);
  assert.equal(view.progress(), '裁决进度 2 / 4 · 剩余 2');
  assert.equal(view.badge(), '3 / 4');
  view.state.stage1 = AFTER();
  await view.ask();
  assert.deepEqual(view.statusOptions(), ['reading.all · 3', '待裁决 · 1', 'desk.draft · 0', '已裁决 · 2'],
    'the reference that left is not counted any more; the one in effect by someone else counts as decided');
  assert.equal(view.progress(), '裁决进度 2 / 3 · 剩余 1');
  assert.equal(view.badge(), '3 / 3', 'the reference on show is now the last of three');
});

test('an answer that changed nothing touches nothing and says nothing', async () => {
  const view = await openPage();
  view.click(view.buttonIn(view.card(), '排除3'));
  view.type(TYPED);
  const card = view.card(), stageSelect = view.stageSelect();
  assert.equal(await view.ask(), false);
  assert.equal(view.card(), card);
  assert.equal(view.stageSelect(), stageSelect, 'not even the bar is drawn again');
  assert.deepEqual(view.toasts, []);
  assert.equal(view.reasonBox().value, TYPED);
});

test('with nothing being typed the page follows the answer as before: a reference on show that took effect can no longer be revised', async () => {
  const view = await openPage();
  view.click(view.rows()[1]);
  await flush();
  assert.equal(view.cardTitle(), 'Conflict one');
  assert.ok(view.buttonIn(view.card(), 'desk.revise'), 'a decided reference that is not in effect can be revised');
  const card = view.card();
  view.state.stage1 = AFTER();
  await view.ask();
  assert.notEqual(view.card(), card, 'the card on show changed: it is drawn again');
  assert.equal(view.cardTitle(), 'Conflict one', 'the arbitrator stays on the same reference');
  assert.equal(view.buttonIn(view.card(), 'desk.revise'), null, 'it cannot be revised any more');
  assert.ok(view.card().textContent.includes(FINALIZED_NOTE), 'the card says why');
  assert.equal(view.rowTexts()[1], `Conflict one2020 · ${PEER_WORD}`);
});

test('with nothing typed, a refused save reloads the page the way it did before', async () => {
  const view = await openPage();
  assert.equal(view.cardTitle(), 'Conflict two');
  view.state.onPost = () => { throw refusal(); };
  view.state.stage1 = GONE();
  view.click(view.card().querySelector('#rf-arbitration-include'));
  view.click(view.card().querySelector('#rf-arbitration-confirm'));
  await flush();
  assert.deepEqual(view.apiCalls.slice(-3).map(call => [call.method, call.url.split('/api/tasks/task-9')[1]]),
    [['POST', '/screening-arbitrations/session/item'], ['GET', '/screening-arbitrations/session?stage=stage1&include_personal=true'],
      ['GET', '/screening-arbitrations/session/reveal?stage=stage1&zotero_key=K0']],
    'the refusal makes the page ask for the session again and land on a decided reference');
  assert.equal(view.alert()?.textContent, FINALIZED_NOTE, 'the refusal is shown');
  assert.equal(view.cardTitle(), 'Conflict zero', 'with nothing waiting left the page lands on the first reference');
  assert.equal(view.kept(), null, 'nothing was typed, so nothing is held back');
  assert.deepEqual(view.rowTexts(), ['Conflict zero2018 · 已生效', 'Conflict one2020 · 已裁决·纳入']);
  assert.deepEqual(view.toasts, [], 'a refusal is not an announcement');
});

test('the reference being typed on was the one that took effect and left: the text is shown, never dropped', async () => {
  const view = await openPage();
  view.click(view.buttonIn(view.card(), '排除3'));
  view.type(TYPED);
  view.state.onPost = () => { throw refusal(); };
  view.state.stage1 = GONE();
  view.click(view.card().querySelector('#rf-arbitration-confirm'));
  await flush();
  assert.equal(view.apiCalls.filter(call => call.method === 'POST').length, 1, 'the save was asked for once');
  assert.equal(view.alert()?.textContent, FINALIZED_NOTE);
  const kept = view.kept();
  assert.ok(kept, 'the typed text is held on the page');
  assert.equal(kept.attrs['data-rf-key'], 'K2', 'it is named after the reference it was typed for');
  assert.equal(under(kept, 'p')[0].textContent, KEPT_NOTE);
  const text = under(kept, '.rf-arbitration-kept-draft')[0];
  assert.equal(text.textContent, TYPED, 'word for word');
  assert.equal('data-rf-verbatim' in text.attrs, true, 'and never translated');
  assert.equal(view.reasonBox(), null, 'the text is not put into the reason of another reference');
  assert.equal(view.cardTitle(), 'Conflict zero');
  assert.deepEqual(view.toasts, []);
  view.click(view.buttonIn(kept, '知道了'));
  await flush();
  assert.equal(view.kept(), null, 'the arbitrator can put the note away');
});

test('the reference being revised was made effective with the conclusion it already had: it stays, is named, and the new reason is shown', async () => {
  const view = await openPage();
  view.click(view.rows()[1]);
  await flush();
  view.click(view.buttonIn(view.card(), 'desk.revise'));
  view.click(view.buttonIn(view.card(), '排除3'));
  view.type(TYPED);
  view.state.onPost = () => { throw refusal(); };
  view.state.stage1 = AFTER();
  view.click(view.card().querySelector('#rf-arbitration-confirm'));
  await flush();
  assert.equal(view.cardTitle(), 'Conflict one', 'the reference is still in the list');
  assert.equal(view.rowTexts()[1], `Conflict one2020 · ${PEER_WORD}`, 'and named as made effective by someone else');
  assert.equal(view.reasonBox(), null, 'it cannot be revised any more');
  assert.ok(view.card().textContent.includes(FINALIZED_NOTE), 'the card says so');
  assert.equal(under(view.kept(), '.rf-arbitration-kept-draft')[0].textContent, TYPED,
    'the reason typed for the revision is not dropped');
});

test('with the reason library the typed reason stays chosen and written', async () => {
  const view = await openPage({library: {entries: [{id: 1, text: '研究设计不对'}]}});
  view.click(view.buttonIn(view.card(), '排除3'));
  const select = view.reasonBox();
  assert.equal(select.tag, 'select', 'the reason comes from the library');
  select.value = '__custom__';
  select.listeners.change[0]({type: 'change'});
  const custom = under(view.body, '#rf-arbitration-custom')[0];
  custom.value = TYPED;
  custom.listeners.input[0]({type: 'input'});
  view.state.stage1 = AFTER();
  await view.ask();
  assert.equal(view.reasonBox(), select);
  assert.equal(select.value, '__custom__', 'the choice stays');
  assert.equal(under(view.body, '#rf-arbitration-custom')[0], custom);
  assert.equal(custom.value, TYPED, 'and so does the text');
  assert.equal(document.activeElement, custom);
});

test('a refused archive while a revision is being typed reloads the page and keeps the form and the text', async () => {
  const view = await openPage({data: READY()});
  view.click(view.rows()[1]);
  await flush();
  view.click(view.buttonIn(view.card(), 'desk.revise'));
  view.click(view.buttonIn(view.card(), '排除3'));
  view.type(TYPED);
  const card = view.card();
  view.state.onPost = () => { throw Object.assign(new Error('still waiting'), {status: 409,
    errorCode: 'arbitration_session_incomplete'}); };
  view.click(view.buttonIn(under(view.body, '#rf-arbitration-footer')[0], '完成并归档仲裁'));
  await flush();
  assert.notEqual(view.card(), card, 'the page reloaded: the card is drawn again');
  assert.equal(view.cardTitle(), 'Conflict one', 'on the same reference');
  assert.equal(view.reasonBox().value, TYPED, 'the text is back in the reason input');
  assert.equal(view.card().querySelector('#rf-arbitration-confirm').disabled, false, 'the form is still open and can be saved');
  assert.equal(view.kept(), null, 'nothing had to be held back');
  assert.equal(view.alert()?.textContent, 'still waiting', 'the refusal is shown');
});

test('what this page archived itself is not named as someone else\'s', async () => {
  const view = await openPage({data: READY()});
  view.state.onPost = url => {
    assert.ok(url.endsWith('/session/finish'));
    return ARCHIVED();
  };
  view.click(view.buttonIn(under(view.body, '#rf-arbitration-footer')[0], '完成并归档仲裁'));
  await flush();
  assert.deepEqual(view.rowTexts(), ['Conflict zero2018 · 已生效', 'Conflict one2020 · 已生效',
    'Conflict two2021 · 已生效', 'Conflict three2022 · 已生效'], 'everything in effect, none of it by someone else');
  assert.deepEqual(view.toasts, []);
});

test('an archived adjudication of this arbitrator that was waiting and now took effect is not someone else\'s either', async () => {
  const view = await openPage({data: WAITING(false)});
  assert.equal(view.rowTexts()[0], 'Conflict one2020 · 已裁决·纳入');
  view.state.stage1 = WAITING(true);
  await view.ask();
  assert.equal(view.rowTexts()[0], 'Conflict one2020 · 已生效');
  assert.deepEqual(view.toasts, []);
});

test('what was already in effect when the page opened is not named as someone else\'s', async () => {
  const view = await openPage({data: AFTER()});
  assert.equal(view.rowTexts()[1], 'Conflict one2020 · 已生效');
  assert.equal(view.rowStates()[1], 'finalized');
  assert.deepEqual(view.toasts, []);
});

test('an answer asked for before this page wrote something is dropped', async () => {
  const view = await openPage();
  let release;
  view.state.holdSession = new Promise(resolve => { release = resolve; });
  view.state.stage1 = AFTER();
  const asking = view.page.RFArbitrationReader.refresh();
  await flush();
  assert.equal(view.sessionGets(), 2, 'the question went out');
  /* Meanwhile the arbitrator includes the reference on show: the page writes. */
  view.click(view.card().querySelector('#rf-arbitration-include'));
  view.click(view.card().querySelector('#rf-arbitration-confirm'));
  await flush();
  assert.equal(view.rowTexts()[2], 'Conflict two2021 · 已裁决·纳入');
  release();
  assert.equal(await asking, false, 'the old answer is not applied');
  await flush();
  assert.deepEqual(view.rowTexts(), ['Conflict zero2018 · 已生效', 'Conflict one2020 · 已裁决·纳入',
    'Conflict two2021 · 已裁决·纳入', 'Conflict three2022 · 待裁决'], 'the page keeps what it wrote');
  assert.deepEqual(view.toasts, [['desk.continued', 'inc']], 'only the local confirmation is announced');
});

test('the page does not ask while one of its own requests is in flight, and a failed ask says nothing', async () => {
  const view = await openPage();
  view.click(view.buttonIn(view.card(), '排除3'));
  view.type(TYPED);
  let release;
  view.state.holdPost = new Promise(resolve => { release = resolve; });
  view.click(view.card().querySelector('#rf-arbitration-confirm'));
  await flush();
  assert.equal(await view.ask(), false);
  assert.equal(await view.look(), false);
  assert.equal(view.looks(), 0, 'nothing is looked at while the save is in flight');
  assert.equal(view.sessionGets(), 1, 'nothing was asked while the save was in flight');
  release();
  await flush();
  assert.equal(view.rowTexts()[2], 'Conflict two2021 · 已裁决·排除', 'the save went through');
  view.state.down = true;
  const card = view.card();
  assert.equal(await view.ask(), false);
  assert.equal(view.card(), card);
  assert.equal(view.alert(), null, 'a failed ask is not an error on the page');
  assert.deepEqual(view.toasts, [['desk.continued', 'inc']], 'only the local confirmation is announced');
});

test('a tab in front looks at the team every fifteen seconds and reopens the session only when another arbitrator changed something; a tab in the background does not look', async () => {
  const quiet = await openPage();
  assert.equal(quiet.timers.length, 0, 'no timer while the tab is in the background');
  assert.equal(quiet.looks(), 0, 'and nothing is looked at');
  const view = await openPage({visible: true});
  assert.deepEqual(view.timers.map(timer => timer.every), [15000], 'one timer, the pace of the team panel');
  assert.equal(view.looks(), 1, 'the starting point is taken down once when the page opens');
  /* Nothing changed in the team: the session is not reopened, whatever the page holds. */
  view.state.stage1 = AFTER();
  view.timers[0].fire();
  await flush();
  assert.equal(view.looks(), 2);
  assert.equal(view.sessionGets(), 1, 'nothing changed in the team: the session is not reopened');
  assert.equal(view.rowTexts()[1], 'Conflict one2020 · 已裁决·纳入', 'the list keeps what the page holds');
  /* The other arbitrator archives: their line of the team progress changes. */
  view.state.team = teamOf(AFTER(), PEER_ARCHIVED);
  view.timers[0].fire();
  await flush();
  assert.equal(view.sessionGets(), 2, 'the session is reopened once');
  assert.equal(view.rowTexts()[1], `Conflict one2020 · ${PEER_WORD}`, 'and the list follows');
  view.timers[0].fire();
  await flush();
  assert.equal(view.sessionGets(), 2, 'and not again while nothing changes');
  /* The arbitrator leaves the page: the timer goes with the session. */
  view.S.page = 'home';
  view.page.RFArbitrationReader.sync();
  assert.deepEqual(view.cleared, [1], 'the timer is cleared');
  /* Back in front: the session reopens at once, and the timer again. */
  view.S.page = 'arbitration';
  view.page.RFArbitrationReader.sync();
  await flush();
  assert.equal(view.looks(), 5);
  view.page.document.visibilityState = 'visible';
  view.state.stage1 = GONE();
  for (const fire of view.listeners.visibilitychange || []) fire();
  await flush();
  assert.equal(view.sessionGets(), 4, 'coming back to the tab reopens the session at once');
  assert.deepEqual(view.rowTexts(), ['Conflict zero2018 · 已生效', 'Conflict one2020 · 已裁决·纳入']);
  assert.deepEqual(view.timers.map(timer => timer.every), [15000, 15000]);
  for (const fire of view.listeners.visibilitychange || []) fire();
  await flush();
  assert.equal(view.sessionGets(), 4, 'coming back twice within ten seconds does not ask again');
  view.S.page = 'home';
  view.page.RFArbitrationReader.sync();
  assert.deepEqual(view.cleared, [1, 2]);
});

test('a window without focus is not looked at on the timer; the starting point was taken at the door, and focus coming back asks at once', async () => {
  const view = await openPage({visible: true});
  assert.equal(view.looks(), 1, 'the starting point is taken down once when the page opens');
  /* The other arbitrator archives before the timer ever looked. */
  view.state.team = teamOf(AFTER(), PEER_ARCHIVED);
  view.state.stage1 = AFTER();
  view.state.focused = false;
  view.timers[0].fire();
  await flush();
  assert.equal(view.looks(), 1, 'no look while the window has no focus');
  assert.equal(view.sessionGets(), 1);
  view.state.focused = true;
  view.timers[0].fire();
  await flush();
  assert.equal(view.looks(), 2);
  assert.equal(view.sessionGets(), 2, 'the first look of the timer sees the change against the starting point');
  assert.equal(view.rowTexts()[1], `Conflict one2020 · ${PEER_WORD}`);
  view.state.stage1 = GONE();
  for (const fire of view.listeners.focus || []) fire();
  await flush();
  assert.equal(view.sessionGets(), 2, 'focus coming back within ten seconds of the last question does not ask again');
});

test('a look that cannot be answered says nothing and reopens nothing', async () => {
  const view = await openPage();
  view.state.noTeam = true;
  const card = view.card();
  assert.equal(await view.look(), false);
  assert.equal(view.sessionGets(), 1, 'the session is not reopened because a look failed');
  assert.equal(view.card(), card);
  assert.equal(view.alert(), null);
  /* Nor is an answer that carries no members yet: it only sets the starting point. */
  view.state.noTeam = false;
  view.state.team = {team: false};
  assert.equal(await view.look(), false);
  assert.equal(view.sessionGets(), 1);
  view.state.team = teamOf(OPEN());
  view.state.stage1 = AFTER();
  assert.equal(await view.look(), true, 'members showing up is a change: the session is reopened once');
  assert.equal(view.sessionGets(), 2);
});

test('the footer count of what has not taken effect follows a reopen, and a panel that is open follows with it', async () => {
  const view = await openPage({data: WAITING_TWO(false), withPanel: true});
  assert.ok(view.trigger().textContent.startsWith(PENDING_SENTENCE(2)));
  view.click(view.trigger());
  await flush();
  assert.deepEqual(view.panelRows(), ['Conflict one', 'Conflict two']);
  view.state.stage1 = WAITING_TWO(true);
  assert.equal(await view.ask(), true);
  assert.ok(view.trigger().textContent.startsWith(PENDING_SENTENCE(1)), 'the count follows the new answer');
  assert.equal(view.trigger().attrs['aria-expanded'], 'true', 'the panel stays open');
  assert.deepEqual(view.panelRows(), ['Conflict two'], 'and shows what is still waiting');
  assert.deepEqual(view.rowTexts(), ['Conflict one2020 · 已生效', 'Conflict two2021 · 已裁决·纳入',
    'Conflict three2022 · 已生效'], 'what took effect from the arbitrator own archive is not someone else\'s');
  assert.deepEqual(view.toasts, []);
  view.state.stage1 = WAITING_TWO(true, true);
  await view.ask();
  assert.equal(view.trigger(), null, 'nothing waiting: no control');
  assert.equal(view.panel(), null, 'and no panel left open');
});

test('switching the stage starts the marks over', async () => {
  /* The other stage holds the same reference, in effect there too. */
  const view = await openPage({stage2: session([decided('K1', 'Full conflict one', 2017, {finalized: true})],
    {total: 1, decided: 1, remaining: 0})});
  view.state.stage1 = AFTER();
  await view.ask();
  assert.equal(view.rowTexts()[1], `Conflict one2020 · ${PEER_WORD}`);
  const stage = view.stageSelect();
  stage.value = 'stage2';
  stage.dispatchEvent({type: 'change'});
  await flush();
  assert.deepEqual(view.rowTexts(), ['Full conflict one2017 · 已生效'],
    'what was in effect in the other stage is not carried over as someone else\'s');
});
