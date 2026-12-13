'use strict';
/*
 * The conflict page's reading card completed to match the screening card:
 * the authors row, the retraction warning slot, the study-design badge, the
 * keyword highlight and the abstract annotations all come from the article
 * itself and appear when their data is there (and not when it is not); the
 * keyword highlight works on the abstract box only; the personal note is
 * stored per user + task + article on this machine, so another identity does
 * not see it; and before a conclusion none of the card pieces carries
 * anything of the two screeners (judge first, show later).
 *
 * The page scripts run on a small fake page: reading_filters.js, the workspace
 * part of reading_workspace.js and arbitration_reader.js come from the files,
 * abstract_annotations.js is loaded for real (its storage is the thing under
 * test), the study-design part of the screening page's layout script is loaded
 * for real too (the badge of this card comes from it), the highlight and
 * retraction modules are stubbed at their seams, and the session request is
 * answered from memory.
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
const annotations = read('abstract_annotations.js');
/* Only the study-design part of the screening page's layout script: it ends where
   the layout comparison of that page begins. */
const LAYOUT_COMPARE = '/* Preview only. Real screen + pilot DOM, original controls and handlers.';
const layoutFile = read('workflow-layout.js');
assert.ok(layoutFile.includes(LAYOUT_COMPARE), 'workflow-layout.js lost the marker of its second part');
const designScript = layoutFile.slice(0, layoutFile.indexOf(LAYOUT_COMPARE));
const settle = () => new Promise(resolve => setImmediate(resolve));
const flush = async () => { for (let i = 0; i < 8; i += 1) await settle(); };

const SCREENER_A = '筛选员密名甲';
const SCREENER_B = '筛选员密名乙';
const SCREENER_REASON = '只有筛选员看得见的理由';
const SCREENER_TAG = '只有筛选员打过的标签';
const ABSTRACT_ONE = 'Background of the study. Methods: a trial of care.';

const poison = item => Object.assign(item, {
  screener_reasons: [SCREENER_REASON],
  screener_tags: [SCREENER_TAG],
});
const SESSION_ONE = () => ({
  stage: 'stage1', status: 'open', snapshot_id: null,
  summary: {total: 3, decided: 1, remaining: 2},
  screeners: [SCREENER_A, SCREENER_B],
  items: [
    poison({zotero_key: 'K1', title: 'Trial one', year: 2020, journal: 'The Lancet', doi: '10.1/k1',
      abstract: ABSTRACT_ONE, authors: 'Ada; Alan', item_type: 'Journal Article', status: 'pending'}),
    poison({zotero_key: 'K2', title: 'Conflict two', year: 2021, journal: 'BMJ', doi: '',
      abstract: '', authors: 'Grace', item_type: 'Review', status: 'decided',
      decision: 'include', reason: '', decided_at: '2026-12-13T10:00:00'}),
    poison({zotero_key: 'K3', title: 'Conflict three', year: 2022, journal: 'JAMA', doi: '',
      abstract: 'Three abstract.', authors: '', item_type: 'Journal Article', status: 'pending'}),
  ],
});
const revealFor = key => ({zotero_key: key, decision: 'include', reason: '', decided_at: '2026-12-13',
  screeners: [{name: SCREENER_A, decision: 'include', tags: [SCREENER_TAG]},
    {name: SCREENER_B, decision: 'exclude', reason: SCREENER_REASON}]});

/* ---------- the fake page ---------- */
const BOOLEAN = ['hidden', 'disabled', 'inert', 'checked'];
const REFLECTED = ['id', 'value', 'title', 'type', 'name', 'tabindex'];
function node(tag) {
  return {
    tag, children: [], attrs: {}, dataset: {}, listeners: {}, style: {removeProperty() {}},
    id: '', value: '', title: '', hidden: false, disabled: false, checked: false, inert: false,
    scrollTop: 0, scrollHeight: 1000, parentElement: null, _text: '', isConnected: true,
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
    getAttribute(name) { return name in this.attrs ? String(this.attrs[name]) : null; },
    removeAttribute(name) { delete this.attrs[name]; },
    add(added, at) {
      const flat = added.flat(Infinity).filter(child => child !== null && child !== undefined);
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
    normalize() {},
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

const SCREENING_PAGES = '/* ---- The screening pages';
assert.ok(workspaceFile.includes(SCREENING_PAGES), 'reading_workspace.js lost the marker of the screening pages');
const workspaceScript = workspaceFile.slice(0, workspaceFile.indexOf(SCREENING_PAGES)) + '\n})();\n';

/* ---------- one arbitration page with the workspace on it ---------- */
let document = null;
const DESIGN_SWITCH = 'rf_screen_design_detection';
async function openPage({
  data = SESSION_ONE(), store = new Map(), userId = 7, username = '裁决员', taskId = 'task-9',
  retractionFindings = {}, page: shownPage = 'arbitration',
  /* What the server knows about the study designs of the task (null: it cannot
     classify), whether the local switch is on, and whether the answer waits or
     never comes. */
  designs = null, designOn = false, holdDesigns = false, designFails = false, designTruncated = false,
} = {}) {
  const apiCalls = [];
  const cardPieces = {slots: [], highlights: [], annotations: []};
  if (designOn) store.set(DESIGN_SWITCH, 'true');
  let releaseDesigns = () => {};
  const designsGate = new Promise(resolve => { releaseDesigns = resolve; });
  /* A truncated answer carries part of the catalogue only: the page must not take the
     references it leaves out for ones without a design. */
  const designAnswer = () => designTruncated ? {available: true, truncated: true, items: {K1: TRIAL}}
    : designs && typeof designs === 'object'
    ? {available: true, truncated: false, items: designs} : {available: false, truncated: false, items: {}};
  const answers = (url, init = {}) => {
    if (url.endsWith('/study-designs')) {
      if (designFails) throw new Error('the server is busy');
      return holdDesigns ? designsGate.then(designAnswer) : designAnswer();
    }
    if (url.includes('/reason-library')) return {entries: []};
    if (url.includes('/screening-arbitrations/session/item') && init.method === 'POST') {
      const body2 = init.body;
      const source = data.items.find(item => item.zotero_key === body2.zotero_key);
      const saved = Object.assign({}, source, {status: 'decided', decision: body2.decision, decided_at: 'now'});
      if (body2.decision === 'exclude') saved.reason = body2.reason || '';
      return {stage: data.stage, status: data.status, snapshot_id: data.snapshot_id,
        summary: {total: data.items.length, decided: 2, remaining: data.items.length - 2},
        item: saved, reveal: revealFor(body2.zotero_key)};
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
      el('span', {class: 'chip', id: 'rf-arbitration-position', hidden: '', text: '—'}),
      el('button', {class: 'btn b-out sm rf-reading-toggle', id: 'arbitrationQueueToggle', type: 'button', hidden: ''}),
      el('button', {class: 'btn b-out sm rf-reading-conditions-toggle', id: 'arbitrationConditionsToggle', type: 'button', hidden: ''})),
    el('div', {class: 'rf-reading-workspace'},
      el('div', {class: 'rf-reading-main'}, el('div', {id: 'rf-arbitration-body'}))),
    el('footer', {class: 'rf-reader-footer', id: 'rf-arbitration-footer', hidden: ''})));
  body.append(el('button', {id: 'mergeSession', type: 'button', hidden: ''}));
  /* The study-design script of the screening page starts only when that page is in the document. */
  body.append(el('section', {'data-p': 'screen', class: 'page', id: 'screen-of-the-fake-page', hidden: ''}));
  body.append(el('select', {id: 'mergeStage'},
    el('option', {value: 'stage1', text: '文献初筛'}), el('option', {value: 'stage2', text: '文献复筛'})));
  const S = {task: {task_id: taskId}, user: {user_id: userId, username}, page: shownPage};
  document = {
    activeElement: null, body, head: node('head'),
    createElement: node, createElementNS: (_, tag) => node(tag),
    createTreeWalker: root => {
      let done = false;
      const length = String(root._text ?? '').length;
      return { nextNode() {
        if (done) return null;
        done = true;
        return { __rfRoot: root, length };
      } };
    },
    createRange: () => {
      const range = { startContainer: null, startOffset: 0, endContainer: null, endOffset: 0,
        setStart(node, offset) { this.startContainer = node; this.startOffset = offset; },
        setEnd(node, offset) { this.endContainer = node; this.endOffset = offset; },
        surroundContents(wrapper) {
          const root = this.startContainer && this.startContainer.__rfRoot;
          if (!root) return;
          wrapper._text = String(root._text ?? '').slice(this.startOffset, this.endOffset);
          wrapper.parentElement = root;
          root.append(wrapper);
        } };
      return range;
    },

    getElementById: id => under(body, '#' + id)[0] || null,
    querySelector: selector => under(body, selector)[0] || null,
    querySelectorAll: selector => under(body, selector),
    addEventListener() {},
  };
  const page = {
    console, document, el, setTimeout, clearTimeout, crypto: {},
    requestAnimationFrame: () => 1, cancelAnimationFrame: () => {},
    MutationObserver: class { observe() {} disconnect() {} takeRecords() { return []; } },
    NodeFilter: {SHOW_TEXT: 4},
    matchMedia: () => ({matches: true, addEventListener() {}}),
    localStorage: {getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, String(value)),
      removeItem: key => store.delete(key)},
    sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    /* What the page listens for on the window is kept, so that a test can send it. */
    addEventListener(type, handler) { (windowListeners[type] ||= []).push(handler); },
    S, runtimeMode: 'server', mergeBusy: false,
    WorkflowControls: {settings: () => ({task_kind: 'team'}), registerDraft: () => {}, error: () => {}},
    taskApi: () => '/api/tasks/' + taskId,
    go: async () => true,
    toast: () => {},
    screenTitle: (item, _score, tooltipId) => el('div', {class: 'scr-title-wrap'},
      el('h3', {class: 'scr-title'},
        el('span', {class: 'scr-title-text', tabindex: '0', 'data-rf-verbatim': '', text: item.title}),
        el('div', {id: tooltipId, class: 'scr-title-full', role: 'tooltip', hidden: '', 'data-rf-verbatim': '', text: item.title}))),
    DEC_LABEL: {include: '纳入', exclude: '排除'},
    RFServerMessage: () => null,
    AbortController: class { constructor() { this.signal = {}; } abort() {} },
    URL: {revokeObjectURL() {}, createObjectURL: () => 'blob:x'},
    URLSearchParams,
    /* The retraction slot fills when a finding is recorded and the highlight marks
       the abstract box it was given; the design badge is the real one (the study-design
       part of workflow-layout.js runs on this page, see designScript). */
    RFRetraction: {badgeSlot: key => {
      const slot = el('span', {class: 'rf-retraction-slot', hidden: ''});
      slot.dataset.retractionKey = key;
      cardPieces.slots.push(slot);
      const finding = retractionFindings[key];
      if (finding) {
        slot.append(el('span', {class: 'rf-retraction-badge', text: '⚠ 撤回'}));
        slot.hidden = false;
      }
      return slot;
    }},
    RFKeywordHighlight: {show: (article, nodes) => {
      if (!article || !nodes.abstract || !nodes.title) return;   /* the real module's own guard */
      cardPieces.highlights.push({key: article.zotero_key, nodes});
      /* The real module restructures the box into label + verbatim text before
         any highlighting; the marks module reads exactly that structure. */
      nodes.abstract.replaceChildren(
        el('span', {text: '摘要：'}),
        el('span', {translate: 'no', text: article.abstract || nodes.abstract.textContent}));
      nodes.abstract.setAttribute('data-highlighted', article.zotero_key);
    }},
    RFAbstractAnnotations: {show: (article, box) => {
      cardPieces.annotations.push({key: article.zotero_key, box});
    }},
    api: async (url, init = {}) => {
      apiCalls.push({url, ...init, body: init.body ? JSON.parse(JSON.stringify(init.body)) : undefined});
      return answers(url, init.body ? {...init, body: JSON.parse(JSON.stringify(init.body))} : init);
    },
    apiRequest: async (url, init = {}) => {
      apiCalls.push({url, ...init, body: init.body ? JSON.parse(JSON.stringify(init.body)) : undefined});
      return answers(url, init.body ? {...init, body: JSON.parse(JSON.stringify(init.body))} : init);
    },
    T: (key, ...args) => {
      const template = ({'摘要：': '摘要：'})[key] ?? key;
      return args.length
        ? template.replace(/\{(\d+)\}/g, (_, index) => String(args[+index] ?? '')) : template;
    },
    $: selector => document.getElementById(selector.slice(1)),
  };
  page.window = page;
  const windowListeners = {};
  vm.createContext(page);
  vm.runInContext(filters, page, {filename: 'reading_filters.js'});
  vm.runInContext(workspaceScript, page, {filename: 'reading_workspace.js'});
  vm.runInContext(annotations, page, {filename: 'abstract_annotations.js'});
  vm.runInContext(designScript, page, {filename: 'workflow-layout.js (study design part)'});
  vm.runInContext(reader, page, {filename: 'arbitration_reader.js'});
  page.window.RFArbitrationReader.sync();
  const card = () => under(body, '#rf-arbitration-card')[0];
  const rows = () => under(body, 'ol.rf-reading-records')[0].children.map(row => row.children[0]);
  const authorsRow = () => card() ? (under(card(), '.scr-authors')[0] || null) : null;
  const abstractBox = () => card() ? document.getElementById('rf-arbitration-abstract') : null;
  const noteDialog = () => under(body, 'dialog.rf-personal-note-dialog')[0];
  const openNoteDialog = async () => {
    const noteButton = under(card(), 'button').find(button => button.textContent === '个人笔记');
    assert.ok(noteButton, 'the card carries the personal note button');
    noteButton.dispatchEvent({type: 'click'});
    await flush();
    const dialog = noteDialog();
    assert.ok(dialog && dialog.open, 'the note dialog opened');
    return dialog;
  };
  const wholePageText = () => body.textContent;
  await flush();
  return {page, S, apiCalls, cardPieces, store, body, card, rows, authorsRow, abstractBox,
    noteDialog, openNoteDialog, wholePageText, releaseDesigns,
    /* The window of another page tells this one that a local preference changed. */
    fireStorage: (key, newValue) => { for (const handler of windowListeners.storage || []) handler({key, newValue}); }};
}

/* ------------------------------------------------------------------ */

test('the card carries the screening pieces, and each appears only with its data', async () => {
  const view = await openPage({
    retractionFindings: {K1: {type: 'retraction'}},
    designOn: true,
    designs: {K1: {label: 'rct', recognized: true, matched_keyword: 'trial'}},
  });
  const card = view.card();
  /* The authors row shows the verbatim authors, the retraction slot sits next
     to the title with its badge once a finding is recorded, and the design
     badge renders the classification the server gave. */
  const authors = view.authorsRow();
  assert.ok(authors, 'the authors row is on the card');
  assert.equal(authors.textContent, 'Ada; Alan');
  const slot = under(card, '.rf-retraction-slot')[0];
  assert.ok(slot, 'the retraction slot is on the card');
  assert.equal(slot.hidden, false, 'the slot shows the recorded warning');
  assert.ok(under(slot, '.rf-retraction-badge')[0], 'the warning badge itself is rendered');
  assert.ok(under(card, '.rfl-design-badge')[0], 'the design badge renders the classification');
  /* The pieces the card was given are the ones the stubs received. */
  assert.deepEqual(view.cardPieces.slots.map(slot2 => slot2.dataset.retractionKey), ['K1']);
  /* Without data the pieces stay out of sight. */
  await view.rows()[2].dispatchEvent({type: 'click'});
  await flush();
  assert.equal(view.authorsRow(), null, 'no authors row without authors');
  const slotWithout = under(view.card(), '.rf-retraction-slot')[0];
  assert.ok(slotWithout && slotWithout.hidden, 'no warning badge without a recorded finding');
  assert.equal(under(view.card(), '.rfl-design-badge')[0] || null, null, 'no design badge without a classification');
});

test('the keyword highlight works on the abstract box only', async () => {
  const view = await openPage();
  assert.equal(view.cardPieces.highlights.length, 1, 'the highlight was asked once for this card');
  const {nodes, key} = view.cardPieces.highlights[0];
  assert.equal(key, 'K1');
  assert.ok(nodes.abstract.classList.contains('absbox'), 'the highlight got the abstract box');
  assert.ok(nodes.title.classList.contains('scr-title-text'), 'the highlight got the title text');
  assert.equal(nodes.abstract.getAttribute('data-highlighted'), 'K1', 'the highlight marked the abstract');
  for (const outside of ['rf-reader-meta', 'rf-arbitration-card-actions', 'rf-arbitration-reveal']) {
    const part = under(view.card(), '.' + outside)[0];
    if (part) assert.equal(part.getAttribute('data-highlighted') || null, null,
      `the highlight touched the ${outside}`);
  }
  const metaText = under(view.card(), '.rf-reader-meta')[0]?.textContent || '';
  assert.ok(!metaText.includes('data-highlighted'), 'the meta line keeps its own text');
});

test('the abstract marks are stored per user, task and article on this machine', async () => {
  const mark = {id: 'm1', start: 0, end: 11, quote: ABSTRACT_ONE.slice(0, 11), type: 'highlight'};
  const store = new Map();
  store.set('rf.abstract-marks.v1:' + JSON.stringify([7, '裁决员', 'task-9', 'K1']),
    JSON.stringify({text: ABSTRACT_ONE, marks: [mark]}));
  const own = await openPage({store});
  assert.ok(under(own.abstractBox(), '.rf-abstract-highlight')[0],
    'the own mark is painted onto the abstract');
  const other = await openPage({store, userId: 8, username: '另一位'});
  assert.equal(under(other.abstractBox(), '.rf-abstract-highlight')[0] || null, null,
    'another user reads no marks');
  const elsewhere = await openPage({store, taskId: 'task-10'});
  assert.equal(under(elsewhere.abstractBox(), '.rf-abstract-highlight')[0] || null, null,
    'the same user on another task reads no marks');
});

test('the personal note is stored per user, task and article on this machine', async () => {
  const store = new Map();
  const own = await openPage({store});
  const dialog = await own.openNoteDialog();
  const field = under(dialog, 'textarea')[0];
  assert.equal(field.value, '', 'a fresh note starts empty');
  field.value = 'This trial fits our review question.';
  dialog.querySelector('form').dispatchEvent({type: 'submit', preventDefault() {}});
  await flush();
  const ownKey = 'rf.personal-reading-note.v1:' + JSON.stringify([7, '裁决员', 'task-9', 'K1']);
  assert.equal(store.get(ownKey), 'This trial fits our review question.',
    'the note is stored under user + task + article');
  assert.equal(dialog.open, false, 'the dialog closed after saving');
  const other = await openPage({store, userId: 8, username: '另一位'});
  const otherDialog = await other.openNoteDialog();
  assert.equal(under(otherDialog, 'textarea')[0].value, '', 'another identity reads no note');
  assert.equal(other.noteDialog().open, true);
  other.noteDialog().close();
  const elsewhere = await openPage({store, taskId: 'task-10'});
  const elsewhereDialog = await elsewhere.openNoteDialog();
  assert.equal(under(elsewhereDialog, 'textarea')[0].value, '', 'the same user on another task reads no note');
  elsewhere.noteDialog().close();
});

test('before a conclusion the card pieces carry nothing of the screeners', async () => {
  const view = await openPage({
    retractionFindings: {K1: {type: 'retraction'}},
    designOn: true,
    designs: {K1: {label: 'rct', recognized: true, matched_keyword: 'trial'}},
  });
  const text = view.wholePageText();
  for (const secret of [SCREENER_A, SCREENER_B, SCREENER_REASON, SCREENER_TAG]) {
    assert.ok(!text.includes(secret), `the page leaks screener content: ${secret}`);
  }
  for (const piece of view.cardPieces.highlights) {
    assert.equal(piece.key, 'K1', 'the highlight was asked for the article on show');
  }
  for (const piece of view.cardPieces.annotations) {
    assert.equal(piece.key, 'K1', 'the annotations were asked for the article on show');
  }
});

/* ---------- the study-design badge: the screening page's badge behind the screening page's switch ---------- */

const TRIAL = {label: 'rct', recognized: true, matched_keyword: 'randomized controlled trial'};
const HOVER_TEXT = '本地关键词规则判定为「随机对照试验」（命中：randomized controlled trial）。仅供参考，请人工核对。';
const badgeOf = view => under(view.card(), '.rfl-design-badge')[0] || null;
const titleOf = view => under(view.card(), '.scr-title-text')[0];
const designAsks = view => view.apiCalls.filter(call => call.url.endsWith('/study-designs'));

test('while the switch is off there is no badge, and the page does not ask about study designs at all', async () => {
  const view = await openPage({designs: {K1: TRIAL}});
  assert.equal(badgeOf(view), null, 'no badge while the switch is off');
  assert.deepEqual(designAsks(view), [], 'nothing is asked about study designs while the switch is off');
});

test('with the switch on and a classification the card carries the screening page badge in the authors row', async () => {
  const view = await openPage({designOn: true, designs: {K1: TRIAL}});
  const badge = badgeOf(view);
  assert.ok(badge, 'the badge is on the card');
  assert.ok(badge.classList.contains('rfl-design-badge'), 'the badge wears the class of the screening page');
  assert.equal(badge.dataset.design, 'quan', 'the badge names the family of the design');
  assert.equal(badge.textContent, '量 (Quan-)', 'the badge says what it says on the screening page');
  assert.equal(badge.title, HOVER_TEXT, 'the hover text is the sentence of the screening page');
  assert.equal(badge.getAttribute('aria-label'), '研究设计（本地规则）: 随机对照试验',
    'the badge is named for assistive technology');
  const meta = under(view.card(), '.rf-reader-meta')[0];
  assert.deepEqual(meta.children.map(child => child.className),
    ['scr-authors', 'rfl-design-badge', 'chip scr-journal', 'chip scr-year', 'chip scr-type', 'chip'],
    'the badge stands in the authors row, in front of the year and journal tags');
  assert.equal(designAsks(view).length, 1, 'the designs are asked for once');
});

test('with the switch on but no classification of the reference on show there is no badge and no placeholder', async () => {
  const view = await openPage({designOn: true, designs: {K2: {label: 'other', recognized: false}}});
  assert.equal(badgeOf(view), null, 'a reference the rules did not classify gets no badge');
  await view.rows()[1].dispatchEvent({type: 'click'});
  await flush();
  assert.equal(view.authorsRow().textContent, 'Grace', 'the card moved to the second reference');
  assert.equal(badgeOf(view), null, 'a reference classified as unrecognized gets no badge either');
  assert.equal(under(view.card(), '[data-rf-sd-badge]')[0] || null, null, 'no placeholder is left on the card');
  assert.equal(designAsks(view).length, 1, 'moving between references does not ask again');
});

test('a server that cannot classify, or does not answer, leaves the card without a badge and says nothing', async () => {
  const unavailable = await openPage({designOn: true});
  assert.equal(badgeOf(unavailable), null, 'no badge when the server says it cannot classify');
  const partial = await openPage({designOn: true, designTruncated: true});
  assert.equal(badgeOf(partial), null, 'no badge when the server could classify only part of the catalogue');
  const failing = await openPage({designOn: true, designFails: true});
  await flush();
  assert.equal(badgeOf(failing), null, 'no badge when the request fails');
  assert.equal(under(failing.body, '.mp-error')[0] || null, null, 'a failed request is not an error on the page');
});

test('the badge is the one of the reference on show, never of another reference', async () => {
  const view = await openPage({designOn: true, designs: {K2: TRIAL}});
  assert.equal(badgeOf(view), null, 'the first reference has no design of its own');
  await view.rows()[1].dispatchEvent({type: 'click'});
  await flush();
  assert.ok(badgeOf(view), 'the second reference wears its own badge');
  assert.equal(view.authorsRow().textContent, 'Grace', 'on its own card');
  await view.rows()[2].dispatchEvent({type: 'click'});
  await flush();
  assert.equal(badgeOf(view), null, 'and it does not follow to the third one');
});

test('a classification that arrives after the card joins the card on show without drawing the card again', async () => {
  const view = await openPage({designOn: true, designs: {K1: TRIAL}, holdDesigns: true});
  await flush();
  assert.equal(badgeOf(view), null, 'the card is shown before the classification is there');
  /* Someone opens the reason form of this reference and starts typing. */
  under(view.card(), 'button').find(button => button.textContent === '3 排除').dispatchEvent({type: 'click'});
  await flush();
  const select = document.getElementById('rf-arbitration-reason');
  select.value = '__custom__';
  select.dispatchEvent({type: 'change'});
  const field = document.getElementById('rf-arbitration-custom');
  field.value = '样本太小';
  field.dispatchEvent({type: 'input'});
  const title = titleOf(view);
  view.releaseDesigns();
  await flush();
  assert.ok(badgeOf(view), 'the badge joined the card on show');
  assert.equal(titleOf(view), title, 'the card was not drawn again');
  assert.equal(document.getElementById('rf-arbitration-custom'), field, 'the field being typed in is the same one');
  assert.equal(field.value, '样本太小', 'the text being typed is still there');
});

test('the switch turned in another window adds or removes the badge without drawing the card again', async () => {
  const view = await openPage({designs: {K1: TRIAL}});
  const title = titleOf(view);
  view.store.set(DESIGN_SWITCH, 'true');
  view.fireStorage(DESIGN_SWITCH, 'true');
  await flush();
  assert.ok(badgeOf(view), 'the badge appears once the switch is on');
  assert.equal(titleOf(view), title, 'the card was not drawn again');
  view.store.set(DESIGN_SWITCH, 'false');
  view.fireStorage(DESIGN_SWITCH, 'false');
  await flush();
  assert.equal(badgeOf(view), null, 'the badge leaves once the switch is off');
  assert.equal(titleOf(view), title, 'the card was not drawn again either');
});
